# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Offline: nice -n 15 python3 -IB share/spack/qa/check_clingo_diagnostics.py [--builtin]

Run the mock matrix by default, forcing the projection even on small inputs. --builtin
instead captures just the shared HDF5 conflict with the production size gate. Both modes
use the cached Linux clingo 5.5.0 extension and an empty, private store.
"""

import argparse
import collections
import contextlib
import gc
import io
import os
import runpy
import shutil
import statistics
import sys
import time
from pathlib import Path
from unittest.mock import patch

QA = Path(__file__).resolve().parent
ROOT = QA.parents[2]
offline = runpy.run_path(str(QA / "pubgrub" / "check_offline_build.py"))
require = offline["require"]

MOCKS = (
    (("conflict-parent@0.9 ^conflict~foo",), "'^conflict~foo' conflicts with '@0.9'"),
    (("conditional-variant-pkg@1.0+version_based",), "Cannot set variant 'version_based'"),
    (("requires-clang %gcc",), "can only be compiled with Clang"),
    (("quantum-espresso+invino ^fftw~mpi",), "'fftw' requires conflicting variant values"),
    (("quantum-espresso ^fftw@1.1:",), "Cannot satisfy 'fftw@"),
)
BUILTIN = (("hdf5~mpi", "netcdf-c+mpi"), "'hdf5' requires conflicting variant values")


def check_cause_index():
    import clingo

    import spack.solver.asp as asp

    class Model(list):
        scans = 0

        def __iter__(self):
            self.scans += 1
            return super().__iter__()

    rows = (
        'condition_cause(1,"hash",3,0)',
        'condition_reason(1,"target")',
        'condition_cause(1,"hash",2,1)',
        'condition_reason(2,"second")',
        'condition_reason(3,"first")',
    )
    model = Model(map(clingo.parse_term, rows))
    handler = asp.ErrorHandler([], [], [])
    handler.full_model = model
    expected = [
        "        required because target ",
        "          required because first ",
        "          required because second ",
    ]
    require(handler.get_cause_tree(("1", "hash")) == expected, "changed parent order")
    require(handler.get_cause_tree(("1", "0")) == expected[:1], "mixed condition sets")
    require(model.scans == 1, "expected one scan to index reasons and causes")


def check_guards(rules):
    import clingo

    import spack.solver.asp as asp

    model = [
        clingo.parse_term(s)
        for s in (
            "pkg_fact(p,new_rule(1))",
            "pkg_fact(p,unused(1))",
            "condition_reason(1,r)",
            "pkg_fact(p,disabled(1))",
        )
    ]
    require(asp._error_facts(model, rules) is model, "small models should skip analysis")
    with patch.object(asp, "_MIN_FACTS_FOR_PROJECTION", 0):
        rule = "error(P,X) :- pkg_fact(P,new_rule(X)), not pkg_fact(P,disabled(X)).\n"
        simple = rule + "#show error/2.\n"
        rules.write_text(simple)
        require(asp._error_facts(model, rules) == [model[0], *model[2:]], "wrong projection")
        rules.write_text(simple + "error(P,X) :- pkg_fact(P,unused(X)).")
        require(asp._error_facts(model, rules) == model, "stale projection after rule change")
        for program in (
            rule,
            simple + "#show pkg_fact/2.",
            simple + "error(P,X) :- pkg_fact(P,X).",
            simple + "error(P,X) :- pkg_fact(P,(hidden(X);new_rule(X))).",
            simple + "found :- 1 { pkg_fact(P,X) }.",
        ):
            rules.write_text(program)
            require(asp._error_facts(model, rules) is model, f"unsafe projection: {program}")
    print("PASS: small input, positive/negative functors, changed and unsupported rules")


def capture(roots):
    """Stop at the real driver-to-handler boundary after one completed optimization."""
    import spack.context
    import spack.solver.asp as asp
    from spack.spec import Spec

    class Captured(Exception):
        pass

    def stop(handler):
        raise Captured(handler.model, handler.input_specs, handler.refused_deprecations)

    solver = asp.Solver(context=spack.context.default())
    with patch.object(asp.ErrorHandler, "raise_if_errors", stop):
        try:
            solver.solve([Spec(s) for s in roots])
        except Captured as exc:
            args = exc.args
        else:
            raise RuntimeError("expected a fresh solve")
    summary = solver.driver.control.statistics["summary"]
    require(summary["exhausted"] and summary["models"]["optimal"], "incomplete primary solve")
    require(summary["costs"][0] and asp.extract_args(args[0], "error"), "no primary error")
    return args


def replay(args, project):
    """Time the real reporting path, not the oracle comparison or the primary search."""
    import spack.solver.asp as asp

    messages = []
    sizes = []
    production = asp._error_facts

    def facts(model, rules):
        selected = production(model, rules) if project else model
        sizes.append(len(selected))
        return selected

    class RecordingHandler(asp.ErrorHandler):
        def error_messages(self, error_args):
            messages.append(super().error_messages(error_args))
            return messages[-1]

    handler = RecordingHandler(*args)
    out, err = io.StringIO(), io.StringIO()
    gc.collect()
    with patch.object(asp, "_error_facts", facts), contextlib.redirect_stdout(
        out
    ), contextlib.redirect_stderr(err):
        start = time.process_time()
        try:
            handler.raise_if_errors()
        except asp.UnsatisfiableSpecError as exc:
            exception = type(exc), str(exc), exc.args, vars(exc)
            require(exc.printed, "missing printed flag")
        else:
            raise RuntimeError("expected a diagnostic exception")
        cpu = time.process_time() - start
    (size,) = sizes
    model = handler.full_model
    require(len(messages) == 2 and all(messages) and model, "missing final report")
    result = {
        "ordered model": model,
        "messages": messages,
        "exception": exception,
        "stdout": out.getvalue(),
        "stderr": err.getvalue(),
    }
    return cpu, size, result


def compare(roots, expected):
    print(" ".join(roots), flush=True)
    args = capture(roots)
    reference = None
    samples = [[], []]
    for pair in range(5):
        # Warm up each arm once. Alternate which arm runs first in measured pairs.
        order = (True, False) if pair % 2 else (False, True)
        for project in order:
            elapsed, n, actual = replay(args, project)
            if reference is None:
                size, reference = n, actual
                require(expected in reference["exception"][1], reference["exception"][1])
            require(n < size if project else n == size, "projection did not run as expected")
            for field in reference:
                require(reference[field] == actual[field], f"different {field} in pair {pair}")
            if project:
                kept = n
            if pair:
                samples[project].append(elapsed)
    counts = collections.Counter(atom.name for atom in reference["ordered model"])
    for name in ("error", "condition_reason", "condition_cause"):
        require(counts[name], f"missing {name} in secondary model")
    print(f"  PASS {size} -> {kept}; shown: {dict(counts)}")
    savings = []
    for full, subset in zip(*samples):
        savings.append(1 - subset / full)
        print(f"  CPU s {full:.6f} / {subset:.6f} ({savings[-1]:+.1%} saved)")
    full, subset = map(statistics.median, samples)
    print(f"  medians {full:.6f} / {subset:.6f}; paired {statistics.median(savings):+.1%} saved")


def run(base, builtin):
    state = offline["input_home"]("STATE", ".local/state")
    data = offline["input_home"]("DATA", ".local/share")
    config = offline["input_home"]("CONFIG", ".config")
    modules = list(
        state.glob("bootstrap/store/*/clingo-bootstrap-*/lib*/python*/site-packages/clingo*.so")
    )
    require(len(modules) == 1, "requires a unique cached clingo extension")
    os.environ.clear()
    os.environ.update(
        PATH=os.defpath, HOME=str(base), TMPDIR=str(base), PYTHONDONTWRITEBYTECODE="1"
    )
    for key in ("DATA", "CACHE", "STATE", "CONFIG"):
        os.environ[f"SPACK_{key}_HOME"] = str(base / key.lower())
    os.environ["SPACK_SYSTEM_CONFIG_PATH"] = str(base / "system")
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(modules[0].parent), str(ROOT / "lib" / "spack")]

    import clingo

    require(clingo.__version__ == "5.5.0", "requires clingo 5.5.0")
    import spack.compilers.config
    import spack.config
    import spack.paths
    import spack.platforms
    import spack.repo
    import spack.solver.asp as asp
    import spack.solver.compat as compat
    import spack.store

    require(compat.clingo_flavor() is compat.ClingoFlavor.LEGACY, "expected legacy API")
    (base / "config").mkdir()
    platform = spack.platforms.host() if builtin else spack.platforms.Test()
    if builtin:
        for name in ("packages.yaml", "repos.yaml"):
            if (config / name).is_file():
                shutil.copyfile(config / name, base / "config" / name)
        repos = {"builtin": offline["cached_builtin"](spack.config.CONFIG, data)}
    else:
        packages = Path(spack.paths.test_path) / "data" / "config" / "packages.yaml"
        template = packages.read_text().format(linux_os=platform.default_operating_system())
        (base / "config" / "packages.yaml").write_text(template)
        repos = {"builtin_mock": spack.paths.mock_packages_path}
    settings = {
        "repos:": repos,
        "bootstrap": {"enable": False, "sources:": []},
        "mirrors:": {},
        "upstreams:": {},
        "config": {
            "install_tree": {"root": str(base / "store")},
            "misc_cache": str(base / "misc"),
        },
        "concretizer": {"reuse": False, "timeout": 60, "concretization_cache": {"enable": False}},
    }
    scope = spack.config.InternalConfigScope("diagnostics", settings)
    with spack.platforms.use_platform(platform), spack.config.CONFIG.override(scope) as cfg:
        require(cfg.get("repos") == repos, "non-local repository")
        require(Path(spack.store.STORE.root).resolve() == base / "store", "non-private store")
        compilers = spack.compilers.config.all_compilers(
            cfg, repo=spack.repo.PATH, init_config=False
        )
        require(compilers, "no preconfigured compiler")
        print("clingo", clingo.__version__, compat.clingo_flavor().name, flush=True)
        if builtin:
            compare(*BUILTIN)
        else:
            check_cause_index()
            check_guards(base / "test.lp")
            # Exercise the production projection even on tiny models, not a no-op comparison.
            with patch.object(asp, "_MIN_FACTS_FOR_PROJECTION", 0):
                for case in MOCKS:
                    compare(*case)
                policy = [{"spec": "%clang", "message": "must be compiled with clang"}]
                with cfg.override("packages:libelf:require", policy):
                    compare(("mpileaks ^libelf%gcc",), policy[0]["message"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--builtin", action="store_true")
    options = parser.parse_args()
    require(Path.cwd() == ROOT, "run from the checkout root")
    work = Path(".diagnostic-qa")
    work.mkdir(mode=0o700)
    try:
        run(work.resolve(), options.builtin)
    finally:
        shutil.rmtree(work)
