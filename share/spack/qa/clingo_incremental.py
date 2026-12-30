# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Compare fresh Spack solves with a bounded multi-shot replay of Boolean root edits."""

import argparse
import collections
import contextlib
import importlib.metadata
import json
import pathlib
import re
import runpy
import sys
import time

import spack.config
import spack.context
import spack.solver.asp as asp
import spack.solver.compat as compat
import spack.spec
import spack.util.hash

# Accept only ground facts from literal_specs, effect_facts and define_variant_values.
EDIT_FACT = re.compile(
    r'(?:condition_reason\(\d+,"[^"\\]* requested explicitly"\)'
    r'|pkg_fact\("[^"\\]+",effect_msg\("[^"\\]+"\)\)'
    r'|pkg_fact\("[^"\\]+",variant_possible_value\(\d+,"(?:True|False)"\)\)'
    r'|imposed_constraint\(\d+,"variant_(?:set|default_value_from_cli)",'
    r'"[^"\\]+","[^"\\]+","(?:True|False)"\))\.'
)


def statements(program):
    return (line for line in program.split("\n") if not line.startswith("% Spec: "))


class EditControl:
    """Keep one grounded control for the domain of two real Spack inputs."""

    def __init__(self, first, second):
        a, b = (collections.Counter(statements(p)) for p in (first, second))
        self.facts = sorted((a - b) + (b - a))
        if not any(',"variant_set",' in fact for fact in self.facts) or not all(
            EDIT_FACT.fullmatch(fact) for fact in self.facts
        ):
            raise ValueError("expected only Boolean variant edits; need a new ground program")
        self.fixed, _ = self.partition(first)
        self.control = compat.default_clingo_control()
        self.step = 0

    def partition(self, program):
        # An effect_msg can also occur in a recipe. Duplicate facts are true if any copy
        # remains; do not turn off the recipe's copy when removing the root's copy.
        optional = set(self.facts)
        enabled = set()
        fixed = []
        for line in statements(program):
            if line in optional:
                enabled.add(line)
            else:
                fixed.append(line)
        return "\n".join(fixed), enabled

    def prepare(self, program, paths):
        fixed, enabled = self.partition(program)
        rules = asp._make_cache_key("", paths)
        if self.step == 0:
            if any(s in fixed or s in rules for s in ("qa_bit(", "qa_expired(", "qa_step_")):
                raise ValueError("ASP uses the reserved QA predicates")
            self.rules = rules
        if fixed != self.fixed or rules != self.rules:
            raise ValueError("changed ASP outside the edit domain; need a new ground program")

        n = self.step
        text = []
        if n == 0:
            text.append(self.fixed)
            for i, fact in enumerate(self.facts):
                text.extend([f"{{qa_bit({i})}}.", f"{fact[:-1]} :- qa_bit({i})."])

        # No new definitions of old heads. The previous external becomes a fact,
        # permanently disabling just that step's integrity constraints.
        text.extend([f"#program qa_step_{n}.", f"#external qa_expired({n})."])
        if n:
            text.append(f"qa_expired({n - 1}).")
        for i, fact in enumerate(self.facts):
            sign = "not " if fact in enabled else ""
            text.append(f":- not qa_expired({n}), {sign}qa_bit({i}).")
        return "\n".join(text), paths if n == 0 else []

    def ground(self, parts):
        base = parts if self.step == 0 else []
        self.control.ground([*base, (f"qa_step_{self.step}", [])])
        self.step += 1

    def __getattr__(self, name):
        return getattr(self.control, name)


def graph(result):
    """Compare the actual returned values, including variants on duplicate dependencies."""
    cost, _, nodes = min(result.answers)
    return {
        "cost": cost,
        "roots": [s.dag_hash() for s in result.specs],
        "unsolved": [str(s) for s, _ in result.unsolved_specs],
        "nodes": {
            f"{key.pkg}/{key.id}": {
                "hash": s.dag_hash(),
                "version": str(s.version),
                "arch": str(s.architecture),
                "external": s.external,
                "variants": {name: v.value for name, v in s.variants.items()},
                "edges": sorted(
                    (edge.spec.dag_hash(), int(edge.depflag), edge.virtuals)
                    for edge in s.edges_to_dependencies()
                ),
            }
            for key, s in nodes.items()
        },
    }


class Trial(asp.PyclingoDriver):
    """Use Spack's own callbacks, timeout, diagnosis, reconstruction and validation."""

    def __init__(self, edits):
        super().__init__()  # no answer cache
        self.edits = edits

    def _run_clingo(self, specs, setup, problem_str, control_file_paths, timer):
        self.timer = timer
        self.inputs = [str(s) for s in specs]
        self.program = problem_str
        self.paths = control_file_paths
        if self.edits is not None:
            with timer.measure("edit"):
                self.control = self.edits
                problem_str, control_file_paths = self.edits.prepare(
                    problem_str, control_file_paths
                )
        start = time.perf_counter()
        try:
            return super()._run_clingo(specs, setup, problem_str, control_file_paths, timer)
        finally:
            self.clingo_s = time.perf_counter() - start

    def record(self, start, *, result=None, error=None):
        wall = time.perf_counter() - start
        self.timer.stop()
        phases = {p: self.timer.duration(p) for p in self.timer.phases}
        stats = self.control.statistics
        summary = stats["summary"]
        call = int(summary["call"])
        if call != (self.edits.step - 1 if self.edits else 0):
            raise RuntimeError("unexpected clingo solve number")
        if not summary["exhausted"] or not summary["models"]["optimal"] or summary["signal"]:
            raise RuntimeError("incomplete optimization; not a verdict")
        cost = [int(x) for x in summary["costs"]]
        if not cost or bool(cost[0]) != (error is not None):
            raise RuntimeError("inconsistent Spack verdict and error objective")
        if error is not None:
            phases["diagnose"] = self.clingo_s - sum(
                phases[p] for p in ("load", "ground", "solve")
            )
            outcome = {"status": "unsat", "cost": cost, "diagnostic": str(error)}
        else:
            outcome = {"status": "sat", **graph(result)}
            if outcome["cost"] != cost:
                raise RuntimeError("Spack and clingo disagree on the best cost")
        outcome.update(
            inputs=self.inputs,
            asp_id=spack.util.hash.b32_hash(asp._make_cache_key(self.program, self.paths)),
        )
        control = self.edits.control if self.edits else self.control
        return {
            "control": f"{type(control).__module__}.{type(control).__name__}",
            "call": call,
            "asp_bytes": len(self.program.encode()),
            "wall_s": wall,
            "phase_s": phases,
            "models": int(summary["models"]["enumerated"]),
            "conflicts": int(stats["solving"]["solvers"]["conflicts"]),
            "outcome": outcome,
        }


def run(roots, *, edits=None, rounds=False):
    start = time.perf_counter()
    specs = [spack.spec.Spec(s) for s in roots]
    solver = asp.Solver(context=spack.context.default())
    driver = Trial(edits)
    solver.driver = driver
    records = []
    try:
        results = solver.solve_in_rounds(specs) if rounds else [solver.solve(specs)]
        for result in results:
            records.append(driver.record(start, result=result))
            start = time.perf_counter()
    except asp.UnsatisfiableSpecError as error:
        # Setup failures and timeouts can raise this same exception.
        if not str(error).startswith("failed to concretize "):
            raise
        records.append(driver.record(start, error=error))
    return records, driver.program


def runtime():
    module = compat.clingo()
    flavor = compat.clingo_flavor()
    if flavor == compat.ClingoFlavor.V6:
        native = ".".join(map(str, module.core.version()))
        version = importlib.metadata.version("clingo")
        if version.split(".post")[0] != native:
            raise RuntimeError("clingo wheel and native versions disagree")
    else:
        native = version = module.__version__
    return {"version": version, "native": native, "api": flavor.name, "module": module.__file__}


def diagnostic_tree(text):
    """Preserve numbered errors, indentation and multiplicity, ignoring only sibling order."""
    messages = []
    stack = []
    for line in text.splitlines():
        cause = re.match(r"( +)required because ", line)
        indent = len(cause[1]) if cause else 0
        while stack and stack[-1][0] >= indent:
            stack.pop()[1].sort()
        children = []
        parent = stack[-1][1] if stack else messages
        parent.append((line, children))
        stack.append((indent, children))
    while stack:
        stack.pop()[1].sort()
    return messages


def check(expected, actual, label):
    if len(expected) != len(actual):
        raise ValueError(f"{label}: different number of rounds")
    for i, (old, new) in enumerate(zip(expected, actual)):
        left, right = old["outcome"], new["outcome"]
        for key in sorted(left.keys() | right.keys()):
            # A JSON reference encodes tuple-valued variants and dependency edges as lists.
            if json.dumps(left.get(key), sort_keys=True) == json.dumps(
                right.get(key), sort_keys=True
            ):
                continue
            if key == "diagnostic" and key in left and key in right:
                if diagnostic_tree(left[key]) == diagnostic_tree(right[key]):
                    print(f"{label}, round {i}: diagnostic sibling order changed", file=sys.stderr)
                    continue
            raise ValueError(f"{label}, round {i}: different {key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", required=True, help="required clingo build, including .postN")
    parser.add_argument("--reference", type=pathlib.Path, help="check against a previous JSON run")
    parser.add_argument("--hpc", type=int, choices=(10, 100), help="use the QA HPC prefix")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rounds", action="store_true", help="measure fresh when_possible rounds")
    mode.add_argument(
        "--edit", action="append", nargs="+", help="replace a prefix of the original root list"
    )
    parser.add_argument("roots", nargs="*")
    args = parser.parse_args()
    if bool(args.hpc) == bool(args.roots):
        parser.error("specify either --hpc or one or more roots")
    roots = args.roots
    if args.hpc:
        baseline = pathlib.Path(__file__).parent / "pubgrub" / "baseline.py"
        roots = runpy.run_path(str(baseline))["ROOTS"][: args.hpc]
    cases = [roots]
    for change in args.edit or []:
        if len(change) > len(roots):
            parser.error("an edit cannot add roots")
        cases.append(change + roots[len(change) :])

    meta = runtime()
    if meta["version"] != args.expect:
        parser.error(f"expected {args.expect}, loaded {meta}")
    report = {"clingo": meta, "fresh": [], "shots": []}
    settings = {
        "reuse": False,
        "unify": "when_possible" if args.rounds else True,
        "concretization_cache:enable": False,
        "duplicates:strategy": "minimal",
        "timeout": 120,
        "error_on_timeout": True,
    }
    report["settings"] = settings
    with contextlib.ExitStack() as stack, contextlib.redirect_stdout(sys.stderr):
        for key, value in settings.items():
            stack.enter_context(spack.config.CONFIG.override(f"concretizer:{key}", value))
        programs = []
        for case in cases:
            records, program = run(case, rounds=args.rounds)
            report["fresh"].append(records)
            if args.edit and len(programs) < 2:
                programs.append(program)
        if args.edit:
            start = time.perf_counter()
            edits = EditControl(*programs)
            programs.clear()
            report["prepare_s"] = time.perf_counter() - start
            report["switches"] = len(edits.facts)
            for case in cases + [roots]:
                records, _ = run(case, edits=edits)
                report["shots"].append(records)
    print(json.dumps(report, sort_keys=True))
    for index, shot in enumerate(report["shots"]):
        check(report["fresh"][index % len(cases)], shot, f"shot {index}")
    if args.reference:
        fresh = json.loads(args.reference.read_text())["fresh"]
        if len(fresh) != len(cases):
            raise ValueError("different number of reference cases")
        for index, actual in enumerate(report["fresh"]):
            check(fresh[index], actual, f"reference case {index}")


if __name__ == "__main__":
    main()
