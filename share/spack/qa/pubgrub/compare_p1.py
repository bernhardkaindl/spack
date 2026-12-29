# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Compare two independent encodings of a small, offline, unified build problem."""

import argparse
import itertools
import json
import multiprocessing
import pathlib
import resource
import runpy
import statistics
import sys
import time
from typing import NamedTuple, Optional

import spack.solver.compat as compat

encoding = runpy.run_path(str(pathlib.Path(__file__).with_name("encoding.py")))
PRIORITIES = ("fresh", "duplicates", "preference")


class Problem(NamedTuple):
    # Each cached client pins its exact library hash: 1 (static) or 2 (shared).
    cached: tuple
    slots: int = 2
    flags: tuple = (True,)
    hashes: tuple = (1, 2)
    priorities: tuple = PRIORITIES
    versions: int = 2
    weights: tuple = ()
    first_limit: Optional[int] = None

    def weight(self, i):
        return self.weights[i] if self.weights else 1


def clingo(problem):
    """Model the build rules directly, without PubGrub's guard or budget keys."""
    rules = [
        f"slot(0..{problem.slots - 1}).",
        *(f"available({h})." for h in problem.hashes),
        *(f"cached({i},{h},{problem.weight(i)})." for i, h in enumerate(problem.cached)),
        *(f"flag({i},{int(enabled)})." for i, enabled in enumerate(problem.flags)),
        f"version(1..{problem.versions}).",
        """
        1 { lib(H) : available(H) } 1.
        1 { pick(I,-1) : lib(H); pick(I,S) : slot(S) } 1 :- cached(I,H,W).
        disabled :- flag(I,0).
        modern :- not disabled, lib(1).
        tool(0,1).
        used(S) :- pick(I,S), S >= 0.
        1 { tool(S,V) : version(V) } 1 :- used(S).
        :- used(S), modern, tool(S,1).
        :- used(S), not modern, tool(S,V), V != 1.
        fresh(I,W) :- pick(I,S), S >= 0, cached(I,H,W).
        duplicates(S,1) :- used(S), S != 0.
        preference(2,1) :- lib(2).
        #show lib/1.
        #show pick/2.
        #show tool/2.
        """,
    ]
    for priority, name in enumerate(reversed(problem.priorities), 1):
        # A zero-weight term retains even priorities eliminated by grounding.
        rules.append(f"#minimize {{ W@{priority},X : {name}(X,W); 0@{priority} : #true }}.")
    if problem.first_limit is not None:
        rules.append(f":- #sum {{ W,X : {problem.priorities[0]}(X,W) }} > {problem.first_limit}.")
    control = compat.default_clingo_control()
    control.add("base", [], "\n".join(rules))
    control.ground([("base", [])])
    models = []

    def record(model):
        models.append((tuple(model.cost), model.symbols(shown=True)))

    result = control.solve(on_model=record)
    if not result.exhausted or result.unknown:
        raise RuntimeError("clingo did not finish optimization")
    stats = {"atoms": int(control.statistics["problem"]["lp"]["atoms"]), "models": len(models)}
    if result.unsatisfiable:
        return {"status": "unsat", **stats}
    cost, symbols = min(models, key=lambda x: x[0])
    atoms = {"lib": [], "pick": [], "tool": []}
    for sym in symbols:
        name = compat.symbol_name(sym)
        if name is None:
            raise ValueError(f"unexpected clingo symbol: {sym}")
        atoms[name].append(tuple(int(str(a)) for a in sym.arguments))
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
    roots = [("lib", list(problem.hashes)), ("tool:0", [1])]
    packages = {"root": [{"id": 0, "requires": roots}], "lib": [{"id": 1}, {"id": 2}]}
    predicates = []
    for i, enabled in enumerate(problem.flags):
        key = f"flag:{i}"
        packages[key] = [{"id": 0}, {"id": 1}]
        roots.append((key, [int(enabled)]))
        predicates.append((key, [1]))
    predicates.append(("lib", [1]))
    versions = range(1, problem.versions + 1)
    prices = {"fresh": {}, "duplicates": {}, "preference": {("lib", 2): 1}}
    for slot in range(problem.slots):
        key = f"tool:{slot}"
        packages[key] = [{"id": v} for v in versions]
        if slot:
            prices["duplicates"].update({(key, v): 1 for v in versions})

    for i, cached in enumerate(problem.cached):
        client, guard, pick = f"client:{i}", f"guard:{i}", f"pick:{i}"
        roots.append((client, [0, 1]))
        prices["fresh"][client, 1] = problem.weight(i)
        # Only a fresh client needs a build tool. A reused one imposes its recorded hash.
        packages[client] = [
            {"id": 0, "requires": [("lib", [cached])]},
            {"id": 1, "requires": [(guard, list(range(len(predicates) + 1)))]},
        ]
        packages[pick] = [
            {"id": 2 * slot + mode, "requires": [(f"tool:{slot}", allowed)]}
            for slot in range(problem.slots)
            for mode, allowed in enumerate(([1], list(versions[1:])))
        ]
        packages[guard] = encoding["guard"](
            packages,
            predicates,
            [(pick, [2 * s + 1 for s in range(problem.slots)])],
            otherwise=[(pick, [2 * s for s in range(problem.slots)])],
        )

    trace = []
    result = encoding["minimize"](
        packages,
        [prices[k] for k in problem.priorities],
        first_limit=problem.first_limit,
        trace=trace,
    )
    if result["status"] == "unsat":
        return {"status": "unsat", "trace": trace}
    selected = result["selected"]
    picks = {}
    for i in range(len(problem.cached)):
        fresh = selected[f"client:{i}"] == 1
        if fresh != (f"pick:{i}" in selected) or fresh != (f"guard:{i}" in selected):
            raise RuntimeError("build edge inconsistent with reuse")
        picks[i] = selected[f"pick:{i}"] // 2 if fresh else -1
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


def evaluate(problem, library, picks, tools=None):
    """Replay a proposed assignment. None means an illegal plan, not solver failure."""
    if library not in problem.hashes:
        return None
    used = {0}
    modern = all(problem.flags) and library == 1
    fresh = 0
    for i, slot in enumerate(picks):
        if slot == -1:
            if library != problem.cached[i]:
                return None
            continue
        if slot not in range(problem.slots) or (modern and (not slot or problem.versions < 2)):
            return None
        if tools is not None:
            version = tools.get(slot, 0)
            if not 1 <= version <= problem.versions or (version > 1) != modern:
                return None
        used.add(slot)
        fresh += problem.weight(i)
    if tools is not None and (set(tools) != used or tools[0] != 1):
        return None
    score = {"fresh": fresh, "duplicates": len(used) - 1, "preference": int(library != 1)}
    costs = tuple(score[k] for k in problem.priorities)
    if problem.first_limit is not None and costs[0] > problem.first_limit:
        return None
    return costs


def exhaustive(problem):
    """Enumerate client actions, not either solver's internal representation."""
    valid = []
    for library in problem.hashes:
        for picks in itertools.product(range(-1, problem.slots), repeat=len(problem.cached)):
            plan = evaluate(problem, library, picks)
            if plan is not None:
                valid.append(plan)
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
        actual = evaluate(
            problem, result["library"], [picks[i] for i in range(len(picks))], result["tools"]
        )
        if actual is None or actual != result["cost"]:
            raise ValueError(f"{engine}: invalid assignment or cost for {problem}: {result}")
        costs.append(result["cost"])
    if len(problem.cached) <= 4:
        costs.append(exhaustive(problem))
    if len(set(costs)) != 1:
        raise ValueError(f"disagreement for {problem}: {costs}")
    return costs[0]


def check_small():
    """Exercise guard branches, sharing, conflicts, exact reuse and priority changes."""
    mixed = Problem((1, 1, 2))
    cases = [
        (Problem((1, 1), slots=1), (0, 0, 0)),
        (mixed, (1, 1, 0)),
        (mixed._replace(first_limit=0), None),
        (mixed._replace(first_limit=1), (1, 1, 0)),
        (mixed._replace(priorities=("duplicates", "fresh", "preference")), (0, 2, 1)),
        (mixed._replace(slots=1, hashes=(1,)), None),
        (mixed._replace(slots=1, hashes=(1,), flags=(True, False)), (1, 0, 0)),
        (Problem((2, 2), hashes=(1,), slots=3, versions=4), (2, 1, 0)),
        (Problem((1, 2), priorities=("fresh", "duplicates")), (1, 0)),
        (Problem((1, 2), priorities=("fresh", "preference")), (1, 0)),
        (Problem((1, 2), weights=(5, 2)), (2, 1, 0)),
    ]
    for problem, expected in cases:
        actual = check(problem, {"clingo": clingo(problem), "pubgrub": pubgrub(problem)})
        if actual != expected:
            raise ValueError(f"{problem}: expected {expected}, got {actual}")
    print(f"{len(cases)} differential fixtures passed", file=sys.stderr)


def measure(engine, problem):
    start = time.perf_counter()
    result = engine(problem)
    result["wall_s"] = time.perf_counter() - start
    result["host_peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return result


def run(case, problem):
    samples = {"clingo": [], "pubgrub": []}
    for pair, engines in enumerate(((clingo, pubgrub), (pubgrub, clingo)), 1):
        results = {}
        for engine in engines:
            # Isolate host high-water marks; keep interpreter and clingo bootstrap out of time.
            with multiprocessing.get_context("fork").Pool(1) as pool:
                result = pool.apply(measure, (engine, problem))
            results[engine.__name__] = result
            samples[engine.__name__].append(result["wall_s"])
        check(problem, results)
        row = dict(case=case, pair=pair, order=list(results), problem=problem._asdict(), **results)
        print(json.dumps(row), flush=True)
    times = [statistics.median(s) * 1000 for s in samples.values()]
    print(f"{case}: clingo {times[0]:.3f} ms, PubGrub {times[1]:.3f} ms", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check small cases without timing")
    parser.add_argument("--sizes", nargs="+", type=int)
    args = parser.parse_args()
    if args.sizes and min(args.sizes) < 2:
        parser.error("each scale needs at least two clients")
    compat.clingo()
    if args.check:
        check_small()
        return
    for size in args.sizes or [2, 4, 8, 16, 32]:
        problem = Problem(tuple(1 + i % 2 for i in range(size)))
        run(f"mixed-{size}", problem)
        run(f"conflict-{size}", problem._replace(slots=1, hashes=(1,)))
        run(f"cap-{size}", problem._replace(first_limit=size // 2 - 1))
    if not args.sizes:
        base = Problem((1, 2) * 4)
        run("flags-16", base._replace(flags=(True,) * 16))
        run("slots-8", base._replace(slots=8))
        run("versions-16", base._replace(versions=16))
        run("fresh-only", base._replace(priorities=("fresh",)))
        run("weighted", base._replace(weights=tuple(range(1, 9))))


if __name__ == "__main__":
    main()
