# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Offline: nice -n 15 python3 -IB share/spack/qa/check_clingo_diagnostics.py [--builtin]

Run the mock matrix by default. --builtin instead captures just the shared HDF5 conflict.
Both modes use the cached clingo 5.5.0 extension and an empty, private store.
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


def projected(model, rules):
    """Only project simple rules with explicit #show and fixed pkg_fact functors."""
    import clingo

    ast = clingo.ast.ASTType
    statements = []
    clingo.parse_files([str(rules)], statements.append)
    needed = set()
    shown = False
    for stmt in statements:
        if stmt.type in (ast.Program, ast.Defined):
            continue
        if stmt.type == ast.ShowSignature:
            if not stmt.name or stmt.name == "pkg_fact":
                return model
            shown = True
            continue
        if stmt.type != ast.Rule:
            return model
        for literal in [stmt.head, *stmt.body]:
            if literal.type != ast.Literal:
                return model
            atom = literal.atom
            if atom.type == ast.Comparison:
                continue
            if atom.type != ast.SymbolicAtom:
                return model
            if atom.term.type != ast.Function or atom.term.external:
                return model
            if atom.term.name != "pkg_fact":
                continue
            args = atom.term.arguments
            if len(args) != 2 or args[1].type != ast.Function or args[1].external:
                return model
            needed.add(args[1].name)
    if not shown or not needed:
        return model
    result = []
    for atom in model:
        if atom.name == "pkg_fact":
            args = atom.arguments
            if len(args) == 2 and args[1].name not in needed:
                continue
        result.append(atom)
    return result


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

    class RecordingHandler(asp.ErrorHandler):
        def error_messages(self, error_args):
            messages.append(super().error_messages(error_args))
            if project and self.full_model is None:
                rules = Path(asp.__file__).with_name("error_messages.lp")
                self.model = projected(self.model, rules)
            return messages[-1]

    handler = RecordingHandler(*args)
    out, err = io.StringIO(), io.StringIO()
    gc.collect()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        start = time.process_time()
        try:
            handler.raise_if_errors()
        except asp.UnsatisfiableSpecError as exc:
            exception = type(exc), str(exc), exc.args, vars(exc)
            require(exc.printed, "missing printed flag")
        else:
            raise RuntimeError("expected a diagnostic exception")
        size, model = len(handler.model), handler.full_model
        del handler
        cpu = time.process_time() - start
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
    require(counts["condition_reason"] and counts["error"], "incomplete secondary model")
    print(f"  PASS {size} -> {kept}; shown: {dict(counts)}")
    savings = []
    for full, subset in zip(*samples):
        savings.append(1 - subset / full)
        print(f"  CPU s {full:.6f} / {subset:.6f} ({savings[-1]:+.1%} saved)")
    full, subset = map(statistics.median, samples)
    print(f"  medians {full:.6f} / {subset:.6f}; paired {statistics.median(savings):+.1%} saved")
    return counts["condition_cause"]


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
            causes = compare(*BUILTIN)
        else:
            causes = sum(compare(*case) for case in MOCKS)
            policy = [{"spec": "%clang", "message": "must be compiled with clang"}]
            with cfg.override("packages:libelf:require", policy):
                causes += compare(("mpileaks ^libelf%gcc",), policy[0]["message"])
        require(causes, "no condition_cause atoms exercised")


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
