# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Replay a trusted clingo input captured with --trace-dir DIR --dump-inputs.

Use ``spack python -m spack.solver.replay DIR/clingo-0001``. Only run programs
you trust: they are input to clingo, not a passive data format.
"""

import argparse
import json
import pathlib
import time

from spack.solver import compat


def replay(directory: pathlib.Path):
    """Load the exact problem and ordered rules, without evaluating any recipes."""
    manifest = directory / "control.json"
    if not manifest.is_file():
        raise ValueError(f"Missing {manifest}: incomplete capture or not a clingo directory")
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    rules = sorted(directory.glob("rule-*.lp"))
    if not isinstance(metadata, dict) or not {"version", "api", "rules"} <= metadata.keys():
        raise ValueError("Invalid clingo control manifest")
    if len(rules) != metadata["rules"] or any(
        rule.name != f"rule-{i:02d}.lp" for i, rule in enumerate(rules)
    ):
        raise ValueError("Incomplete clingo rules")

    control = compat.default_clingo_control()
    print(f"Captured with clingo {metadata['version']} ({metadata['api']})", flush=True)
    print(
        f"Loading with clingo {compat.clingo_version()} ({compat.clingo_flavor().name})",
        flush=True,
    )
    start = time.monotonic()
    control.add("base", [], (directory / "problem.lp").read_text(encoding="utf-8"))
    for path in rules:
        control.load(str(path))
    print(f"{time.monotonic() - start:.3f}s: grounding", flush=True)
    control.ground([("base", [])])
    print(f"{time.monotonic() - start:.3f}s: solving", flush=True)
    with control.solve(async_=True) as handle:
        while not handle.wait(1.0):
            pass
        result = handle.get()
    if result.interrupted or result.unknown:
        raise RuntimeError("Incomplete clingo search")
    return {
        **control.statistics["summary"],
        "satisfiable": result.satisfiable,
        "exhausted": result.exhausted,
    }


def replay_diagnosis(path: pathlib.Path):
    """Insert the original model facts in backend order before grounding the explanation."""
    control = compat.make_error_control()
    print(f"clingo {compat.clingo_version()}: loading diagnostic facts", flush=True)
    start = time.monotonic()
    with path.open(encoding="utf-8") as facts, control.backend() as backend:
        for line in facts:
            atom = compat.parse_term(json.loads(line))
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
        raise RuntimeError("Incomplete diagnostic search")
    return symbols


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "input", type=pathlib.Path, help="clingo-NNNN directory or diagnosis.jsonl"
    )
    path = parser.parse_args().input
    try:
        if path.name == "diagnosis.jsonl":
            print(f"{len(replay_diagnosis(path))} diagnostic symbols")
        else:
            print(json.dumps(replay(path), sort_keys=True))
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))
