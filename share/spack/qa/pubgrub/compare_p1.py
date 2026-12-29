# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Compare two independent encodings of a small, offline, unified build problem."""

import argparse
import itertools
import json
import pathlib
import runpy
import statistics
import sys
import time
from typing import NamedTuple

import spack.solver.compat as compat

encoding = runpy.run_path(str(pathlib.Path(__file__).with_name("encoding.py")))
PRIORITIES = ("fresh", "duplicates", "preference")


class Problem(NamedTuple):
    # Each cached client pins its exact library hash: 1 (static) or 2 (shared).
    cached: tuple
    slots: int = 2
    mpi: bool = True
    hashes: tuple = (1, 2)
    priorities: tuple = PRIORITIES


def clingo(problem):
    """Model the build rules directly, without PubGrub's guard or budget keys."""
    rules = [
        f"slot(0..{problem.slots - 1}).",
        *(f"available({h})." for h in problem.hashes),
        *(f"cached({i},{h})." for i, h in enumerate(problem.cached)),
        f"mpi({int(problem.mpi)}).",
        """
        1 { lib(H) : available(H) } 1.
        1 { pick(I,-1) : lib(H); pick(I,S) : slot(S) } 1 :- cached(I,H).
        parallel_static :- mpi(1), lib(1).
        tool(0,1).
        tool(S,2) :- pick(I,S), S >= 0, parallel_static.
        tool(S,1) :- pick(I,S), S >= 0, not parallel_static.
        :- tool(S,1), tool(S,2).
        fresh(I) :- pick(I,S), S >= 0.
        duplicates(S) :- tool(S,V), S != 0.
        preference(2) :- lib(2).
        #show lib/1.
        #show pick/2.
        #show tool/2.
        """,
    ]
    for priority, name in enumerate(reversed(problem.priorities), 1):
        rules.append(f"#minimize {{ 1@{priority},X : {name}(X); 0@{priority} : #true }}.")
    control = compat.default_clingo_control()
    control.add("base", [], "\n".join(rules))
    control.ground([("base", [])])
    models = []

    def record(model):
        models.append((tuple(model.cost), model.symbols(shown=True)))

    result = control.solve(on_model=record)
    if not result.exhausted:
        raise RuntimeError("clingo did not finish optimization")
    stats = {"atoms": int(control.statistics["problem"]["lp"]["atoms"]), "models": len(models)}
    if result.unsatisfiable:
        return {"status": "unsat", **stats}
    cost, symbols = min(models, key=lambda x: x[0])
    atoms = {"lib": [], "pick": [], "tool": []}
    for sym in symbols:
        atoms[compat.symbol_name(sym)].append(tuple(int(str(a)) for a in sym.arguments))
    [(library,)] = atoms["lib"]
    return {
        "status": "optimal",
        "library": library,
        "picks": dict(atoms["pick"]),
        "tools": dict(atoms["tool"]),
        "cost": cost,
        **stats,
    }


def pubgrub(problem):
    roots = [("lib", list(problem.hashes)), ("tool:0", [1]), ("mpi", [int(problem.mpi)])]
    packages = {
        "root": [{"id": 0, "requires": roots}],
        "lib": [{"id": 1}, {"id": 2}],
        "mpi": [{"id": 0}, {"id": 1}],
    }
    prices = {"fresh": {}, "duplicates": {}, "preference": {("lib", 2): 1}}
    for slot in range(problem.slots):
        key = f"tool:{slot}"
        packages[key] = [{"id": 1}, {"id": 2}]
        if slot:
            prices["duplicates"].update({(key, 1): 1, (key, 2): 1})

    for i, cached in enumerate(problem.cached):
        client, guard, pick = f"client:{i}", f"guard:{i}", f"pick:{i}"
        roots.append((client, [0, 1]))
        prices["fresh"][client, 1] = 1
        # Only a fresh client needs a build tool. A reused one imposes its recorded hash.
        packages[client] = [
            {"id": 0, "requires": [("lib", [cached])]},
            {"id": 1, "requires": [(guard, [0, 1, 2])]},
        ]
        packages[pick] = [
            {"id": 2 * slot + version, "requires": [(f"tool:{slot}", [version])]}
            for slot in range(problem.slots)
            for version in (1, 2)
        ]
        packages[guard] = encoding["guard"](
            packages,
            [("mpi", [1]), ("lib", [1])],
            [(pick, [2 * s + 2 for s in range(problem.slots)])],
            otherwise=[(pick, [2 * s + 1 for s in range(problem.slots)])],
        )

    trace = []
    result = encoding["minimize"](packages, [prices[k] for k in problem.priorities], trace=trace)
    if result["status"] == "unsat":
        return {"status": "unsat", "trace": trace}
    selected = result["selected"]
    picks = {}
    for i in range(len(problem.cached)):
        fresh = selected[f"client:{i}"] == 1
        if fresh != (f"pick:{i}" in selected):
            raise RuntimeError("build edge inconsistent with reuse")
        picks[i] = (selected[f"pick:{i}"] - 1) // 2 if fresh else -1
    return {
        "status": "optimal",
        "library": selected["lib"],
        "picks": picks,
        "tools": {
            s: selected[f"tool:{s}"] for s in range(problem.slots) if f"tool:{s}" in selected
        },
        "cost": result["cost"],
        "trace": trace,
    }


def evaluate(problem, library, picks):
    """Replay a proposed assignment. None means an illegal plan, not solver failure."""
    if library not in problem.hashes:
        return None
    tools = {0: 1}
    needed = 2 if problem.mpi and library == 1 else 1
    for cached, slot in zip(problem.cached, picks):
        if slot == -1:
            if library != cached:
                return None
        elif slot not in range(problem.slots) or tools.setdefault(slot, needed) != needed:
            return None
    score = {
        "fresh": len(picks) - picks.count(-1),
        "duplicates": len(tools) - 1,
        "preference": int(library != 1),
    }
    return tuple(score[k] for k in problem.priorities), tools


def exhaustive(problem):
    """Enumerate client actions, not either solver's internal representation."""
    valid = []
    for library in problem.hashes:
        for picks in itertools.product(range(-1, problem.slots), repeat=len(problem.cached)):
            plan = evaluate(problem, library, picks)
            if plan is not None:
                valid.append(plan[0])
    return min(valid, default=None)


def check(problem, results):
    costs = []
    for engine, result in results.items():
        if result["status"] == "unsat":
            costs.append(None)
            continue
        picks = result["picks"]
        if result["status"] != "optimal" or set(picks) != set(range(len(problem.cached))):
            raise ValueError(f"{engine}: incomplete plan for {problem}")
        actual = evaluate(problem, result["library"], [picks[i] for i in range(len(picks))])
        if actual != (result["cost"], result["tools"]):
            raise ValueError(f"{engine}: invalid assignment or cost for {problem}: {result}")
        costs.append(result["cost"])
    if len(problem.cached) <= 4:
        costs.append(exhaustive(problem))
    if len(set(costs)) != 1:
        raise ValueError(f"disagreement for {problem}: {costs}")


def run(case, problem):
    samples = {"clingo": [], "pubgrub": []}
    for pair, engines in enumerate(((clingo, pubgrub), (pubgrub, clingo)), 1):
        results = {}
        for engine in engines:
            start = time.perf_counter()
            result = engine(problem)
            result["wall_s"] = time.perf_counter() - start
            results[engine.__name__] = result
            samples[engine.__name__].append(result["wall_s"])
        check(problem, results)
        print(
            json.dumps(dict(case=case, pair=pair, order=list(results), problem=problem._asdict(), **results)),
            flush=True,
        )
    times = [statistics.median(s) * 1000 for s in samples.values()]
    print(f"{case}: clingo {times[0]:.3f} ms, PubGrub {times[1]:.3f} ms", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[2, 4, 8, 16, 32])
    args = parser.parse_args()
    if min(args.sizes) < 2:
        parser.error("each scale needs at least two clients")
    compat.clingo()
    for size in args.sizes:
        problem = Problem(tuple(1 + i % 2 for i in range(size)))
        run(f"mixed-{size}", problem)
        run(f"conflict-{size}", problem._replace(slots=1, hashes=(1,)))


if __name__ == "__main__":
    main()
