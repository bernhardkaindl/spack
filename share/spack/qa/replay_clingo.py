# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Replay a trusted native clingo control from `spack solve --trace-dir DIR --dump-inputs`."""

import argparse
import json
import pathlib
import time

from spack.solver import compat, incremental


def replay_diagnosis(path):
    """Recreate the separate error-causation program, including backend insertion order."""
    module = compat.clingo()
    control = compat.make_error_control()
    start = time.monotonic()
    print(f"clingo {module.__version__}: loading diagnostic facts", flush=True)
    with path.open(encoding="utf-8") as facts, control.backend() as backend:
        for line in facts:
            atom = module.parse_term(json.loads(line))
            backend.add_rule([backend.add_atom(atom)], [], choice=False)
    control.load(str(path.with_suffix(".lp")))
    print(f"{time.monotonic() - start:.3f}s: grounding", flush=True)
    control.ground([("base", []), ("error_messages", [])])
    print(f"{time.monotonic() - start:.3f}s: solving", flush=True)
    symbols = []

    def collect(model):
        symbols.extend(model.symbols(shown=True, terms=True))

    result = control.solve(on_model=collect)
    if not result.satisfiable or result.interrupted:
        raise RuntimeError("incomplete diagnostic search")
    return symbols


def replay(directory):
    """Replay grounding and all saved shots in order. These are NOT Spack verdicts."""
    module = compat.clingo()
    control = compat.default_clingo_control()
    start = time.monotonic()
    print(f"clingo {module.__version__}: loading", flush=True)
    control.add("base", [], (directory / "problem.lp").read_text(encoding="utf-8"))
    for path in sorted(directory.glob("rule-*.lp")):
        control.load(str(path))
    print(f"{time.monotonic() - start:.3f}s: grounding", flush=True)
    control.ground([("base", [])])

    guards = list(control.symbolic_atoms.by_signature(incremental._GUARD, 1))
    shots = sorted(directory.glob("guards-*.json"))
    if bool(guards) != bool(shots):
        raise ValueError("inconsistent guarded program and assignments")
    for call in range(len(shots) or 1):
        if guards:
            values = json.loads((directory / f"guards-{call:02d}.json").read_text())
            if not isinstance(values, list) or len(values) != len(guards):
                raise ValueError("incomplete guard assignment")
            for i, value in enumerate(values):
                symbol = module.Function(incremental._GUARD, [module.Number(i)])
                atom = control.symbolic_atoms[symbol]
                if type(value) is not bool or atom is None or not atom.is_external:
                    raise ValueError("invalid guard assignment")
                control.assign_external(symbol, value)
        print(f"{time.monotonic() - start:.3f}s: solving call {call}", flush=True)
        with control.solve(async_=True) as handle:
            while not handle.wait(1.0):
                pass
            handle.get()
        summary = control.statistics["summary"]
        if summary["call"] != call or summary["signal"] or not summary["exhausted"]:
            raise RuntimeError("incomplete native search")
        yield summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input", type=pathlib.Path, help="trusted clingo-NNNN directory or diagnosis-NN.jsonl"
    )
    path = parser.parse_args().input
    if path.is_file():
        print(f"{len(replay_diagnosis(path))} diagnostic symbols")
    else:
        for result in replay(path):
            print(json.dumps(result, sort_keys=True), flush=True)
