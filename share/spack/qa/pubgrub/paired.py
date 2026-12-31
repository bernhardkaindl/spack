# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Run alternating fresh-process trials on Linux. Write one checked pair per JSON line."""

import argparse
import collections
import json
import os
import pathlib
import resource
import statistics
import subprocess
import sys
import time
from typing import Dict, List, Tuple

QA = pathlib.Path(__file__).resolve().parent
SPACK = QA.parents[3] / "bin" / "spack"
ROOTS = """
m4+sigsegv gsl zip unzip gzip libffi pkgconf sed grep which
patch ed gawk patchelf tree libmd libcap libaio gperf xxhash
""".split()
CASES = {
    "m4": ROOTS[:1],
    "tools10": ROOTS[:10],
    "tools20": ROOTS,
    "conflict": ROOTS + ["libiconv@1.14", "gcc@5:"],
    "parallel-io": ["hdf5+mpi", "netcdf-c+mpi"],
    "serial-hdf5": ["hdf5~mpi", "netcdf-c+mpi"],
}
IO_ADDITIONS = ["netcdf-fortran", "parallel-netcdf", "h5bench", "openpmd-api"]
for count in range(1, len(IO_ADDITIONS) + 1):
    for base in ("parallel-io", "serial-hdf5"):
        CASES[f"{base}-{count + 2}"] = CASES[base] + IO_ADDITIONS[:count]
DEFAULT_CASES = tuple(CASES)
CASES["shared-hdf5"] = ["libsplash~mpi", "netcdf-c+mpi"]
CASES["wheel-bootstrap"] = ["py-wheel@0.48.0"]
CASES["m4-rebuild"] = ["m4+sigsegv", "libsigsegv@2.15"]
CASES["independent-reuse"] = ["m4+sigsegv", "libsigsegv", "m4~sigsegv"]
CASES["independent-conflict"] = ["m4+sigsegv", "libiconv@1.14"]
CASES["rounds-conflict"] = CASES["independent-conflict"]
CASES["rounds-split"] = ["hdf5~mpi", "netcdf-c+mpi", "h5bench"]
CASES["rounds-versions"] = ["libsigsegv@2.14", "libsigsegv@2.16", "libsigsegv@2.15"]
CASES["rounds-variants"] = ["m4+sigsegv", "m4~sigsegv"]
CASES["rounds-target"] = ["m4+sigsegv target=x86_64", "m4~sigsegv"]
HPC = {f"hpc-{size}": size for size in (10, 30, 100)}
HPC["serial-hdf5-100"] = 100
HPC["shared-hdf5-100"] = 100
HPC["target-10"] = 10
HPC["target-100"] = 100
HPC["jupyter-control"] = HPC["jupyter-conflict"] = 100
HPC["fftw-control"] = HPC["fftw-quad"] = HPC["fftw-exact"] = 100
HPC["fftw-split"] = HPC["fftw-split-control"] = 100
ENGINES = ("clingo", "pubgrub")
# The standalone adapter and Spack render the same concrete spec differently.
NODE_FIELDS = ("package", "version", "target", "external", "variants", "edges")


def rust_rss(pid):
    """Sample only the solver child, not transient probes or the fork before exec."""
    try:
        children = pathlib.Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
        for child in children:
            path = pathlib.Path("/proc") / child
            if os.path.basename(os.readlink(path / "exe")) == "spack-maxsat":
                return (
                    int((path / "statm").read_text().split()[1])
                    * os.sysconf("SC_PAGE_SIZE")
                    // 1024
                )
    except ProcessLookupError:
        pass
    except FileNotFoundError:
        pass
    return 0


def tree_pss(pid):
    """Sample the pool and Rust workers without counting shared pages once per fork."""
    pending = [pid]
    seen = set()
    total = 0
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        path = pathlib.Path("/proc") / str(current)
        try:
            for children in path.glob("task/*/children"):
                pending.extend(map(int, children.read_text().split()))
            with (path / "smaps_rollup").open() as stream:
                for line in stream:
                    if line.startswith("Pss:"):
                        total += int(line.split()[1])
                        break
        except (ProcessLookupError, FileNotFoundError):
            continue  # The worker exited between enumeration and sampling.
    return total


def trial(
    engine,
    case,
    duplicates,
    reuse="false",
    inventory=None,
    unify="true",
    jobs=None,
    buildcache=False,
    config_scope=None,
    assess_quality=False,
):
    command = [
        str(SPACK),
        "python",
        str(QA / "baseline.py"),
        "--engine",
        engine,
        "--duplicates",
        duplicates,
        "--reuse",
        reuse,
        "--unify",
        unify,
    ]
    if assess_quality:
        command.append("--quality")
    if config_scope:
        command[1:1] = ["-C", str(config_scope)]
    if jobs:
        command.extend(("--jobs", str(jobs)))
    if inventory:
        command.extend(("--buildcache" if buildcache else "--inventory", str(inventory)))
    if case in HPC:
        command.extend(("--size", str(HPC[case])))
        if case.startswith("serial-hdf5"):
            command.append("--conflict")
        elif case.startswith("shared-hdf5"):
            command.append("--shared-conflict")
        elif case.startswith("target-"):
            command.append("--mixed-targets")
        elif case.startswith("jupyter-"):
            command.extend(("--jupyter", case.split("-")[1]))
        elif case.startswith("fftw-"):
            command.extend(("--fftw", case.split("-", 1)[1]))
    else:
        command.extend(("--roots", *CASES[case]))
    # Trials run serially. Include the Spack interpreter and its reaped worker
    # descendants, not just the Python time inside the selected solver.
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter()
    peak = 0
    separate = unify == "false"
    limit = 180 * (HPC.get(case) or len(CASES[case])) if separate else 180
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    ) as proc:
        while True:
            try:
                stdout, stderr = proc.communicate(timeout=0.2 if separate else 0.02)
                break
            except subprocess.TimeoutExpired:
                if time.perf_counter() - start > limit:
                    proc.kill()
                    proc.communicate()
                    return {"status": "timeout", "diagnostic": f"{limit} s worker limit"}
                if separate:
                    peak = max(peak, tree_pss(proc.pid))
                elif engine != "clingo":
                    peak = max(peak, rust_rss(proc.pid))
        if proc.returncode:
            # A native solver can terminate the interpreter before it writes a verdict.
            return {
                "status": "process_error",
                "engine": engine,
                "returncode": proc.returncode,
                "diagnostic": stderr,
            }
    elapsed = time.perf_counter() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    record = json.loads(stdout)
    record["process_wall_s"] = elapsed
    record["process_cpu_s"] = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    record["tree_sampled_peak_pss_kib" if separate else "rust_sampled_peak_kib"] = peak
    return record


def same_io_conflicts(clingo, pubgrub):
    roots = clingo["roots"]
    diagnostic = clingo["diagnostic"]
    reasons = pubgrub["reasons"]
    if "hdf5~mpi requested explicitly" not in diagnostic or "root 0: hdf5~mpi" not in reasons:
        return False
    if "netcdf-fortran" in roots and "netcdf-fortran depends on netcdf-c" not in diagnostic:
        return False

    # PubGrub proves one contradiction. The adapter also checks all direct root pairs.
    forced = pubgrub["direct_conflicts"]
    conditional = pubgrub.get("conditional_conflicts", [])
    if {roots[c["root"]] for c in forced} != {"netcdf-c+mpi", "h5bench"}.intersection(roots):
        return False
    optional = {"openpmd-api", "py-h5py", "py-netcdf4"}
    if {roots[c["root"]] for c in conditional} != optional.intersection(roots):
        return False
    primary = False
    for cause in forced + conditional:
        i, requirement = cause["root"], cause["requires"]
        consumer = roots[i].split("+")[0]
        if (
            cause["against"] != 0
            or not requirement.startswith("hdf5")
            or "+mpi" not in requirement
        ):
            return False
        when = f" when {cause['when']}" if cause["when"] else ""
        if f"{consumer} depends on {requirement}{when}" not in diagnostic:
            return False
        if (
            cause in forced
            and f"root {i}: {roots[i]}" in reasons
            and any(
                r.startswith((f"{consumer}@", f"{roots[i]} "))
                and f"depends_on({requirement}){when}" in r
                for r in reasons
            )
        ):
            primary = True
    return primary


def same_jupyter_conflict(clingo, pubgrub):
    if clingo["status"] != "unsat" or pubgrub["status"] != "unsat":
        return False
    if pubgrub.get("explanation_engine") != "pubgrub" or pubgrub["total_rounds"] < 2:
        return False
    diagnostic = clingo["diagnostic"]
    reasons = pubgrub["reasons"]
    for root in ("py-jupyterlab@4.6", "py-jsonschema~format-nongpl"):
        if f"{root} requested explicitly" not in diagnostic:
            return False
        if f"root {clingo['roots'].index(root)}: {root}" not in reasons:
            return False
    for parent, requirement in (
        ("py-jupyterlab", "py-jupyter-server@2.19:2"),
        ("py-jupyter-server", "py-jupyter-events@0.11:"),
        ("py-jupyter-events", "py-jsonschema@4.18:+format-nongpl"),
    ):
        if f"{parent} depends on {requirement}" not in diagnostic or not any(
            r.startswith(f"{parent}@") and f"depends_on({requirement})" in r for r in reasons
        ):
            return False
    return True


def same_factory_conflict(case, clingo, native):
    """Require the actual contradiction, not just two UNSAT exceptions."""
    if clingo["status"] != "unsat" or native["status"] != "unsat":
        return False
    reference, proof = clingo.get("diagnostic", ""), native.get("diagnostic", "")
    if case in ("fftw-quad", "fftw-split"):
        root = "fftw precision:=quad" if case == "fftw-split" else "fftw+mpi precision:=quad"
        message = "fftw: Quad precision is not supported in MPI"
        if not (
            root in clingo["roots"]
            and message in reference
            and message in proof
            and f"{root} requested explicitly" in reference
            and "conflict constraint +mpi" in reference
            and "conflict is triggered when precision=quad" in reference
            and f"'{root}' was requested explicitly" in proof
            and "'fftw' conflicts with 'precision=quad' when '+mpi'" in proof
        ):
            return False
        if case == "fftw-quad":
            return True
        return (
            "pfft" in clingo["roots"]
            and "pfft requested explicitly" in reference
            and "pfft depends on fftw+mpi+pfft_patches" in reference
            and "'pfft' was requested explicitly" in proof
            and "'pfft' requires 'fftw+mpi+pfft_patches'" in proof
            and "'fftw+mpi+pfft_patches' was requested explicitly" not in proof
        )
    if case == "fftw-exact":
        # Stock names the excluded value but does not print its dependency path.
        return (
            all(
                root in clingo["roots"] and f"'{root}' was requested explicitly" in proof
                for root in ("fftw precision:=double", "libemos")
            )
            and any(
                "variant precision" in line
                and "pkg='fftw'" in line
                and "specified as := has the extra value float" in line
                for line in reference.splitlines()
            )
            and "'precision:=double' excludes the extra value float" in proof
            and "'libemos' requires 'fftw precision=double,float'" in proof
        )
    if case.startswith("serial-hdf5"):
        parent, root = "netcdf-c+mpi", "hdf5~mpi"
        chain = [(parent, "hdf5+mpi")]
    elif case.startswith("shared-hdf5"):
        parent, root = "netcdf-c+mpi", "libsplash~mpi"
        chain = [(parent, "hdf5+mpi"), (root, "hdf5@1.8.6:~mpi")]
    elif case == "jupyter-conflict":
        parent, root = "py-jupyterlab@4.6", "py-jsonschema~format-nongpl"
        chain = [
            (parent, "py-jupyter-server@2.19:2"),
            ("py-jupyter-server@2.19:2", "py-jupyter-events@0.11:"),
            ("py-jupyter-events@0.11:", "py-jsonschema@4.18:+format-nongpl"),
        ]
    else:
        return False
    for source, required in chain:
        name = source.split("@")[0].split("+")[0].split("~")[0]
        if (
            f"{name} depends on {required}" not in reference
            or f"'{source}' requires '{required}'" not in proof
        ):
            return False
    return all(
        f"{spec} requested explicitly" in reference
        and f"'{spec}' was requested explicitly" in proof
        for spec in (parent, root)
    )


def variant_regressions(left, right):
    """Compare corresponding consumers even if a changed flag adds or drops edges."""
    seen = set()
    differences = []
    pending = list(zip(left["root_hashes"], right["root_hashes"]))
    while pending:
        a, b = pending.pop()
        if (a, b) in seen:
            continue
        seen.add((a, b))
        before, after = left["nodes"][a], right["nodes"][b]
        if before["package"] != after["package"]:
            continue
        if before["variants"] != after["variants"]:
            differences.append((before["package"], before["variants"], after["variants"]))
        x, y = consumer_edges(left, a), consumer_edges(right, b)
        for edge in x.keys() & y.keys():
            if len(x[edge]) == len(y[edge]) == 1:
                pending.append((x[edge][0], y[edge][0]))
    return sorted(differences, key=lambda difference: difference[0])


def consumer_edges(step, key):
    nodes = step["nodes"]
    edges = collections.defaultdict(list)
    for h, flags, virtuals in nodes[key]["edges"]:
        edges[nodes[h]["package"], flags, tuple(virtuals)].append(h)
    return edges


def same_dag(clingo, pubgrub):
    if clingo["status"] != "sat" or pubgrub["status"] != "sat":
        return "unexpected verdict"
    if clingo.get("eligible_hashes", []) != pubgrub.get("eligible_hashes", []):
        return "different inventories"
    differences = variant_regressions(clingo, pubgrub)
    if differences:
        return "variant regression: " + ", ".join(sorted({p for p, _, _ in differences}))
    if clingo.get("reused_hashes", []) != pubgrub.get("reused_hashes", []):
        return "different reuse decisions"
    if clingo["root_hashes"] != pubgrub["root_hashes"]:
        return "different roots"
    graphs = [
        {h: tuple(node[k] for k in NODE_FIELDS) for h, node in r["nodes"].items()}
        for r in (clingo, pubgrub)
    ]
    return "same DAG" if graphs[0] == graphs[1] else "different graphs"


def split_fftw_control(clingo, native):
    """PFFT must link to the explicit FFTW root with both of its required flags."""
    if not native.get("worker_starts") or not native.get("ipc_bytes"):
        return "missing MaxSAT worker evidence"
    check = same_dag(clingo, native)
    if check != "same DAG":
        return check
    request = "fftw precision:=double,float"
    if request not in clingo["roots"]:
        return "missing FFTW control input"
    key = clingo["root_hashes"][clingo["roots"].index(request)]
    fftw = clingo["nodes"][key]
    pfft = clingo["nodes"][clingo["root_hashes"][-1]]
    if not (
        pfft["package"] == "pfft"
        and fftw["package"] == "fftw"
        and any(child == key for child, _, _ in pfft["edges"])
        and fftw["variants"].get("mpi") is True
        and fftw["variants"].get("pfft_patches") is True
        and fftw["variants"].get("precision") == ["double", "float"]
    ):
        return "missing PFFT dependency or FFTW variants"
    return check


def quality(record):
    nodes = {}
    builds = set()
    for step in record.get("passes", [record]):
        nodes.update(step["nodes"])
        reused = set(step.get("reused_hashes", ()))
        builds.update(
            h for h, node in step["nodes"].items() if not node["external"] and h not in reused
        )
    return {
        "nodes": len(nodes),
        "builds": len(builds),
        "mismatches": sum(n["mismatches"] for n in nodes.values()),
        "targets": {
            role: dict(collections.Counter(
                n["target"] for n in nodes.values() if n["runtime"] == runtime
            ))
            for role, runtime in (("runtime", True), ("build_only", False))
        },
        "selections": sorted(
            (n["package"], n["version"], n["target"], n["external"]) for n in nodes.values()
        ),
    }


def align_consumers(left, right):
    """Follow corresponding dependency edges from ordered roots, preserving sharing."""
    if len(left["root_hashes"]) != len(right["root_hashes"]):
        return None
    pending = list(zip(left["root_hashes"], right["root_hashes"]))
    forward, reverse = {}, {}
    while pending:
        a, b = pending.pop()
        if a in forward or b in reverse:
            if forward.get(a) != b:
                return None
            continue
        forward[a], reverse[b] = b, a
        x, y = consumer_edges(left, a), consumer_edges(right, b)
        if left["nodes"][a]["package"] != right["nodes"][b]["package"]:
            return None
        if x.keys() != y.keys() or any(len(x[k]) != 1 or len(y[k]) != 1 for k in x):
            return None
        pending.extend((x[k][0], y[k][0]) for k in x)
    if len(forward) != len(left["nodes"]) or len(reverse) != len(right["nodes"]):
        return None
    return forward


def compare_quality(reference, candidate):
    """Pareto comparison, not an assertion that a changed DAG is valid."""
    if any(r["status"] != "sat" for r in (reference, candidate)):
        return "incomparable"
    for field in ("roots", "settings", "spack", "recipes", "python", "arch"):
        if reference[field] != candidate[field]:
            return "incomparable"
    left = reference.get("passes", [reference])
    right = candidate.get("passes", [candidate])
    if len(left) != len(right):
        return "incomparable"
    deltas = []
    for a, b in zip(left, right):
        if a.get("indices") != b.get("indices") or a.get("eligible_hashes", []) != b.get(
            "eligible_hashes", []
        ):
            return "incomparable"
        agreement = same_dag(a, b)
        if agreement.startswith("variant regression"):
            return agreement
        if agreement == "same DAG":
            continue
        aligned = align_consumers(a, b)
        if aligned is None:
            return "incomparable"
        for h, k in aligned.items():
            node, other = a["nodes"][h], b["nodes"][k]
            if (node["external"] or other["external"]) and h != k:
                return "incomparable"
            for field in ("version", "target"):
                if node[field] != other[field]:
                    rank = field + "_rank"
                    if node[rank] is None or other[rank] is None:
                        return "incomparable"
                    deltas.append(other[rank] - node[rank])
    before, after = quality(reference), quality(candidate)
    deltas.extend(after[k] - before[k] for k in ("builds", "mismatches"))
    if min(deltas) < 0:
        return "superior" if max(deltas) <= 0 else "incomparable"
    return "inferior" if max(deltas) > 0 else "equivalent"


def complete_graph(graph):
    """Require exactly the transitive closure of the reported roots."""
    nodes = graph.get("nodes", {})
    pending = list(graph["root_hashes"])
    seen = set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        node = nodes.get(key)
        if not node or any(k not in node for k in NODE_FIELDS):
            return False
        if not isinstance(node["variants"], dict):
            return False
        seen.add(key)
        pending.extend(h for h, _, _ in node["edges"])
    return len(seen) == len(nodes)


def factory_problem(record, backend):
    """One backend per solve, one graph and reuse trace per successful round."""
    for step in record.get("results", [record]):
        if "fallback_reason" in step:
            return f"clingo fallback: {step['fallback_reason']}"
        if step.get("backend") != backend:
            return f"unverified {backend} backend"
        for graph in step.get("passes", [step]):
            if "eligible_hashes" not in graph:
                return f"missing {backend} inventory"
            if graph["status"] != "sat":
                continue
            count = (
                len(graph.get("indices", record["roots"])) if record["settings"]["unify"] else 1
            )
            if (
                not count
                or len(graph.get("root_hashes", ())) != count
                or "reused_hashes" not in graph
                or not complete_graph(graph)
            ):
                return f"incomplete {backend} evidence"
    return None


def agreement(case, clingo, pubgrub):
    for record in (clingo, pubgrub):
        if record["status"] == "process_error":
            code = record["returncode"]
            reason = f"signal {-code}" if code < 0 else f"exit code {code}"
            return f"{record['engine']} process failed: {reason}"
    for status in ("timeout", "unsupported"):
        if status in (clingo["status"], pubgrub["status"]):
            return status
    for field in ("roots", "settings", "spack", "recipes", "python", "arch", "clingo"):
        if clingo[field] != pubgrub[field]:
            return "different inputs"
    factory = pubgrub.get("engine") == "maxsat-factory"
    if factory:
        problem = factory_problem(pubgrub, "maxsat") or factory_problem(clingo, "clingo")
        if problem:
            return problem
    if clingo.get("eligible_hashes", []) != pubgrub.get("eligible_hashes", []):
        return "different inventories"
    if clingo["settings"]["unify"] == "when_possible":
        if len(clingo["passes"]) != len(pubgrub["passes"]):
            return "different number of rounds"
        remaining = set(range(len(clingo["roots"])))
        for i, (left, right) in enumerate(zip(clingo["passes"], pubgrub["passes"])):
            indices = left["indices"]
            if (
                not indices
                or len(set(indices)) != len(indices)
                or indices != right["indices"]
                or not remaining.issuperset(indices)
            ):
                return f"round {i}: different coverage"
            remaining.difference_update(indices)
            check = same_dag(left, right)
            if check != "same DAG":
                return f"round {i}: {check}"
        if case not in ("rounds-conflict", "conflict"):
            if not remaining and clingo["status"] == pubgrub["status"] == "sat":
                return "same DAG"
            return "incomplete round solve"
        if remaining != {clingo["roots"].index("libiconv@1.14")} or not all(
            r.get("remaining") == sorted(remaining) for r in (clingo, pubgrub)
        ):
            return "wrong failing remainder"
        case = "conflict"
    if not clingo["settings"]["unify"]:
        if case in ("conflict", "independent-conflict"):
            index = clingo["roots"].index("libiconv@1.14")
            if not all(r.get("failed_index") == index for r in (clingo, pubgrub)):
                return "wrong failing root"
            case = "conflict"
        else:
            if not all(
                r["status"] == "sat" and len(r["results"]) == len(r["roots"])
                for r in (clingo, pubgrub)
            ):
                return "incomplete independent solve"
            for i, (left, right) in enumerate(zip(clingo["results"], pubgrub["results"])):
                if left["root"] != right["root"] or left["root"] != clingo["roots"][i]:
                    return f"root {i}: different input order"
                check = same_dag(left, right)
                if check != "same DAG":
                    return f"root {i} ({left['root']}): {check}"
            return "same DAG"
    if factory and case in ("fftw-split", "fftw-split-control"):
        roots = clingo["roots"]
        if len(roots) != 101 or roots[-1] != "pfft":
            return "unexpected PFFT inputs"
        if clingo.get("worker_starts") != 0:
            return "unverified stock worker count"
        if case == "fftw-split-control":
            return split_fftw_control(clingo, pubgrub)
        if pubgrub.get("worker_starts") != 0:
            return "expected proof without worker startup"
    if factory and (
        "unsat" in (clingo["status"], pubgrub["status"])
        or case in ("fftw-quad", "fftw-exact", "fftw-split")
    ):
        if same_factory_conflict(case, clingo, pubgrub):
            return "same conflict"
        return "unexpected conflict result"
    if case == "jupyter-conflict":
        if same_jupyter_conflict(clingo, pubgrub):
            return "same conflict"
        return "unexpected transitive conflict result"
    if case == "hpc-100" and clingo["settings"]["duplicates:strategy"] == "none":
        if clingo["status"] == pubgrub["status"] == "unsat":
            proof = pubgrub.get("build_conflict", {})
            sibling = proof.get("sibling")
            if (
                sibling
                and proof.get("excluded")
                and proof.get("cycles")
                and any(
                    "version_deprecated" in labels
                    and f"'{sibling}@={version}': deprecated spec is not allowed"
                    in clingo["diagnostic"]
                    for version, labels in proof["deprecated"].items()
                )
            ):
                return "same conflict"
        return "unexpected build conflict result"
    if case.startswith("serial-hdf5"):
        if clingo["status"] == pubgrub["status"] == "unsat" and same_io_conflicts(clingo, pubgrub):
            return "same conflict"
        return "unexpected conflict result"
    if case == "conflict":
        if clingo["status"] == pubgrub["status"] == "unsat":
            if "libiconv: '@1.14' conflicts with '%gcc@5:'" in clingo["diagnostic"] and any(
                "libiconv@1.14" in r and "conflicts(@1.14) when %gcc@5:" in r
                for r in pubgrub["reasons"]
            ):
                return "same conflict"
        return "unexpected conflict result"
    return same_dag(clingo, pubgrub)


def cold_difference(live, cold, *, strict):
    if "passes" in live:
        for i, (left, right) in enumerate(zip(live["passes"], cold["passes"])):
            difference = cold_difference(left, right, strict=strict)
            if difference:
                return f"round {i}: {difference}"
        if live["status"] == "sat":
            return None
    if "results" in live:
        for i, (left, right) in enumerate(zip(live["results"], cold["results"])):
            difference = cold_difference(left, right, strict=strict)
            if difference:
                return f"root {i}: {difference}"
        return None
    if live["status"] == "unsat":
        if strict and live["reasons"] != cold["reasons"]:
            return "different conflict reasons"
        return None
    if live["objective_costs"] != cold["objective_costs"]:
        return "different rank cost"

    def decisions(result):
        # A cut can have several witnesses for exactly the same package choices.
        return {
            key: value
            for key, value in result["selected"].items()
            if not key.startswith(("@unify:", "@cycle:"))
        }

    if strict and decisions(live) != decisions(cold):
        return "different candidate decisions"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pairs", type=int, default=2, help="pairs per case (default: %(default)s)"
    )
    parser.add_argument("--case", action="append", choices=(*CASES, *HPC))
    parser.add_argument("--config-scope", type=pathlib.Path, help="Spack -C scope for both")
    parser.add_argument("--duplicates", choices=("none", "minimal"), default="none")
    parser.add_argument("--reuse", choices=("false", "true", "dependencies"), default="false")
    parser.add_argument("--unify", choices=("true", "false", "when_possible"), default="true")
    parser.add_argument("--jobs", type=int, help="limit independent-root workers")
    parser.add_argument("--inventory", type=pathlib.Path, help="frozen local store JSON")
    parser.add_argument("--buildcache", action="store_true", help="use inventory as mirror specs")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--maxsat", action="store_true", help="compare persistent and cold lazy MaxSAT as well"
    )
    modes.add_argument("--maxsat-only", action="store_true", help="pair clingo with lazy MaxSAT")
    modes.add_argument(
        "--factory", action="store_true",
        help="exercise configured backends, recording and failing on any clingo retry",
    )
    modes.add_argument("--factored", action="store_true", help="pair clingo with two-pass MaxSAT")
    modes.add_argument("--sparse", action="store_true", help="probe downward target propagation")
    modes.add_argument("--target-first", action="store_true", help="prefer rank to matching")
    parser.add_argument(
        "--check-cold", action="store_true", help="also check --maxsat-only against cold solves"
    )
    args = parser.parse_args()
    assess = args.factored or args.sparse or args.target_first
    if args.pairs < 1:
        parser.error("--pairs must be positive")
    if args.buildcache and (not args.inventory or args.reuse == "false"):
        parser.error("--buildcache requires --inventory and reuse")
    if args.unify != "true" and not (
        args.factory or args.maxsat_only or (args.factored and args.unify == "when_possible")
    ):
        parser.error("use --factory, --maxsat-only or (for rounds) --factored")
    if args.unify != "when_possible" and any(c.startswith("rounds-") for c in args.case or ()):
        parser.error("round cases require --unify when_possible")
    if args.jobs is not None and (args.unify != "false" or args.jobs < 1):
        parser.error("--jobs requires --unify false and a positive limit")
    if args.unify != "false" and any(c.startswith("independent-") for c in args.case or ()):
        parser.error("independent cases require --unify false")
    if args.check_cold and not args.maxsat_only:
        parser.error("--check-cold requires --maxsat-only")
    if args.reuse != "false" and not (
        (args.factory or args.maxsat_only or assess) and args.inventory
    ):
        parser.error("local reuse comparisons require a MaxSAT mode and --inventory")
    if args.duplicates != "minimal" and any(c.startswith("jupyter-") for c in args.case or ()):
        parser.error("Jupyter cases require --duplicates minimal to avoid the build conflict")
    if any(c.startswith("shared-hdf5") for c in args.case or ()) and (
        not args.factory or args.unify != "true"
    ):
        parser.error("shared HDF5 cases require --factory --unify true")
    if any(c.startswith("fftw-") for c in args.case or ()) and (
        not args.factory or args.unify != "true" or args.duplicates != "minimal"
    ):
        parser.error("FFTW cases require --factory --unify true --duplicates minimal")
    if os.environ.get("SPACK_ENV"):
        parser.error("deactivate the Spack environment before benchmarking")
    engines = ENGINES + (("maxsat", "maxsat-cold") if args.maxsat else ())
    if args.factored:
        engines = ("clingo", "maxsat-factored")
    if args.sparse:
        engines = ("clingo", "maxsat-sparse")
    if args.target_first:
        engines = ("clingo", "maxsat-target-first")
    if args.maxsat_only:
        engines = ("clingo", "maxsat")
        if args.check_cold:
            engines += ("maxsat-cold",)
    if args.factory:
        engines = ("clingo", "maxsat-factory")
    failed = []
    for case in args.case or DEFAULT_CASES:
        times: Dict[str, List[Tuple[float, float, float]]] = {engine: [] for engine in engines}
        for i in range(args.pairs):
            order = engines if i % 2 == 0 else engines[::-1]
            results = {
                engine: trial(
                    engine,
                    case,
                    args.duplicates,
                    args.reuse,
                    args.inventory,
                    args.unify,
                    args.jobs,
                    args.buildcache,
                    args.config_scope,
                    assess,
                )
                for engine in order
            }
            checks = {
                name: agreement(case, results["clingo"], results[name]) for name in engines[1:]
            }
            if (
                "maxsat-cold" in checks
                and checks["maxsat"] == checks["maxsat-cold"]
                and checks["maxsat"] in ("same DAG", "same conflict")
            ):
                difference = cold_difference(
                    results["maxsat"], results["maxsat-cold"], strict=args.check_cold
                )
                if difference:
                    checks["maxsat"] = difference
            check = next(
                (v for v in checks.values() if v not in ("same DAG", "same conflict")),
                checks[engines[1]],
            )
            row = dict(case=case, pair=i + 1, order=order, agreement=check, **results)
            if assess and all(
                r["status"] == "sat" for r in results.values()
            ):
                row["quality"] = {name: quality(r) for name, r in results.items()}
                row["comparison"] = compare_quality(results["clingo"], results[engines[1]])
            if args.maxsat or args.maxsat_only:
                row["checks"] = checks
            print(json.dumps(row, sort_keys=True), flush=True)
            if check not in ("same DAG", "same conflict"):
                if args.factory:
                    failed.append(f"{case} pair {i + 1}: {check}")
                    print(failed[-1], file=sys.stderr)
                    continue
                sys.exit(f"{case} pair {i + 1}: {checks}; not comparable")
            for engine, result in results.items():
                times[engine].append(
                    (result["process_wall_s"], result["wall_s"], result["process_cpu_s"])
                )
        if len(times["clingo"]) != args.pairs:
            continue
        print(case, check, file=sys.stderr)
        for engine, samples in times.items():
            process, api, cpu = zip(*samples)
            print(
                f"  {engine}: {statistics.median(process):.3f} s process median "
                f"({min(process):.3f}–{max(process):.3f}), "
                f"{statistics.median(api):.3f} s API median ({min(api):.3f}–{max(api):.3f}), "
                f"{statistics.median(cpu):.3f} s process tree CPU median",
                file=sys.stderr,
            )
    if failed:
        sys.exit(f"{len(failed)} factory pair(s) did not establish native parity")


if __name__ == "__main__":
    main()
