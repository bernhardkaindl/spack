# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Compare two independent encodings of a small, offline, unified build problem."""

import argparse
import contextlib
import gc
import itertools
import json
import multiprocessing
import pathlib
import resource
import runpy
import statistics
import sys
import time
from typing import Dict, List, NamedTuple, Optional, Tuple

import spack.solver.compat as compat

encoding = runpy.run_path(str(pathlib.Path(__file__).with_name("encoding.py")))
PRIORITIES = ("fresh", "duplicates", "preference")
STRATEGIES = ("binary", "factored", "ordered")
SAT_STRATEGIES = ("maxsat", "maxsat-factored")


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
    when: tuple = ()  # Per-client library condition; zero means unconditional.
    paths: tuple = ()  # Recorded (adapter hash, runtime hash) or None per cached client.
    runtime_pin: Optional[int] = None

    def weight(self, i):
        return self.weights[i] if self.weights else 1

    def condition(self, i):
        return self.when[i] if self.when else 0

    def path(self, i):
        return self.paths[i] if self.paths else None

    def adapters(self):
        """One recorded runtime edge per adapter, even when several clients reuse it."""
        for values in (self.when, self.paths, self.weights):
            if values and len(values) != len(self.cached):
                raise ValueError("expected one entry per cached client")
        edges: Dict[int, int] = {}
        for path in self.paths:
            if path is not None:
                adapter, runtime = path
                if edges.setdefault(adapter, runtime) != runtime:
                    raise ValueError(f"inconsistent recorded edges for adapter {adapter}")
        return edges


def clingo(problem):
    """Model the build rules directly, without PubGrub's guard or budget keys."""
    rules = [
        f"slot(0..{problem.slots - 1}).",
        *(f"available({h})." for h in problem.hashes),
        *(f"edge({a},{r})." for a, r in problem.adapters().items()),
        *(f"via({i},{path[0]})." for i, path in enumerate(problem.paths) if path is not None),
        *(
            f"cached({i},{h},{problem.weight(i)},{problem.condition(i)})."
            for i, h in enumerate(problem.cached)
        ),
        *(f"flag({i},{int(enabled)})." for i, enabled in enumerate(problem.flags)),
        f"version(1..{problem.versions}).",
        """
        #defined via/2.
        #defined edge/2.
        1 { lib(H) : available(H) } 1.
        active(I) :- cached(I,_,_,0).
        active(I) :- cached(I,_,_,C), lib(C).
        1 { pick(I,-1) : lib(H); pick(I,S) : slot(S) } 1 :- active(I), cached(I,H,_,_).
        adapter(A) :- pick(I,-1), via(I,A).
        runtime(R) :- adapter(A), edge(A,R).
        :- runtime(R), runtime(S), R != S.
        disabled :- flag(I,0).
        modern :- not disabled, lib(1).
        tool(0,1).
        used(S) :- pick(I,S), S >= 0.
        1 { tool(S,V) : version(V) } 1 :- used(S).
        :- used(S), modern, tool(S,1).
        :- used(S), not modern, tool(S,V), V != 1.
        fresh(I,W) :- pick(I,S), S >= 0, cached(I,_,W,_).
        duplicates(S,1) :- used(S), S != 0.
        preference(2,1) :- lib(2).
        #show lib/1.
        #show pick/2.
        #show tool/2.
        #show adapter/1.
        #show runtime/1.
        """,
    ]
    if problem.runtime_pin is not None:
        rules.append(f"runtime({problem.runtime_pin}).")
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
    atoms: Dict[str, List[tuple]] = {
        name: [] for name in ("lib", "pick", "tool", "adapter", "runtime")
    }
    for sym in symbols:
        name = compat.symbol_name(sym)
        if name is None:
            raise ValueError(f"unexpected clingo symbol: {sym}")
        atoms[name].append(tuple(int(str(a)) for a in sym.arguments))
    [(library,)] = atoms["lib"]
    [(runtime,)] = atoms["runtime"] or [(None,)]
    return {
        "status": "optimal",
        "library": library,
        "picks": dict(atoms["pick"]),
        "tools": dict(atoms["tool"]),
        "adapters": sorted(a for (a,) in atoms["adapter"]),
        "runtime": runtime,
        "cost": cost,
        **stats,
    }


def rebuild_profiles(problem, runtimes):
    """Factor costs only after fixing every shared pin that can limit reuse."""
    if runtimes:
        witnesses = [problem.runtime_pin] if problem.runtime_pin is not None else runtimes
        profiles = dict(enumerate(itertools.product(problem.hashes, witnesses)))
    else:
        profiles = {h: (h, None) for h in problem.hashes}
    forced = dict.fromkeys(profiles, 0)
    rebuild = []
    for i, cached in enumerate(problem.cached):
        path = problem.path(i)
        choices = []
        for key, (library, runtime) in profiles.items():
            if problem.condition(i) not in (0, library):
                continue
            if cached != library or (path is not None and path[1] != runtime):
                forced[key] += problem.weight(i)
                choices.append(key)
        rebuild.append(choices)
    return profiles, forced, rebuild


def solve_fixture(problem, strategy, worker=None):
    """Compile the same guards, slots and active clients for both native solvers."""
    if strategy not in (*STRATEGIES, *SAT_STRATEGIES, "maxsat-warm", "maxsat-combined"):
        raise ValueError(f"unknown strategy: {strategy}")
    factored = (
        strategy in ("factored", "ordered", "maxsat-factored") and "fresh" in problem.priorities
    )
    cap = problem.first_limit
    if cap is not None and (type(cap) is not int or cap < 0):
        raise ValueError("the first cost cap must be a nonnegative integer")
    if any(type(w) is not int or w < 0 for w in problem.weights):
        raise ValueError("rebuild weights must be nonnegative integers")
    adapters = problem.adapters()
    runtimes = sorted(set(adapters.values()))
    roots = [("lib", list(problem.hashes)), ("tool:0", [1])]
    packages: Dict[str, List[dict]] = {
        "root": [{"id": 0, "requires": roots}],
        "lib": [{"id": 1}, {"id": 2}],
    }
    if problem.runtime_pin is not None:
        roots.append(("runtime", [problem.runtime_pin]))
        if problem.runtime_pin not in runtimes:
            runtimes.append(problem.runtime_pin)
    if runtimes:
        packages["runtime"] = [{"id": r} for r in runtimes]
    for adapter, runtime in adapters.items():
        packages[f"adapter:{adapter}"] = [{"id": adapter, "requires": [("runtime", [runtime])]}]

    prices = {"fresh": {}, "duplicates": {}, "preference": {("lib", 2): 1}}
    floor = 0
    rebuild_edges = None
    if factored:
        profiles, forced, rebuild = rebuild_profiles(problem, runtimes)
        floor = min(forced.values())
        if cap is not None and problem.priorities[0] == "fresh":
            if cap < floor:
                proof = {"status": "unsat", "fresh_floor": floor, "trace": []}
                if runtimes:
                    proof["forced_by_profile"] = [
                        {"library": h, "runtime": r, "cost": forced[k]}
                        for k, (h, r) in profiles.items()
                    ]
                else:
                    proof["forced_by_hash"] = forced
                return proof
            cap -= floor
        decision = "lib"
        if runtimes:
            decision = "profile"
            roots.append((decision, list(profiles)))
            packages[decision] = [
                {"id": k, "requires": [("lib", [h])]} for k, (h, _) in profiles.items()
            ]
            # A witness is not a dependency. Only a reachable runtime constrains it.
            for candidate in packages["runtime"]:
                allowed = [k for k, (_, r) in profiles.items() if r == candidate["id"]]
                candidate["requires"] = [(decision, allowed)]
        prices["fresh"] = {(decision, k): cost - floor for k, cost in forced.items()}
        rebuild_edges = [(decision, choices) for choices in rebuild]

    predicates = []
    for i, enabled in enumerate(problem.flags):
        key = f"flag:{i}"
        packages[key] = [{"id": 0}, {"id": 1}]
        roots.append((key, [int(enabled)]))
        predicates.append((key, [1]))
    predicates.append(("lib", [1]))
    versions = range(1, problem.versions + 1)
    for slot in range(problem.slots):
        key = f"tool:{slot}"
        packages[key] = [{"id": v} for v in versions]
        if slot:
            prices["duplicates"].update({(key, v): 1 for v in versions})

    for i, cached in enumerate(problem.cached):
        client, guard, pick = f"client:{i}", f"guard:{i}", f"pick:{i}"
        condition = problem.condition(i)
        if condition:
            active = f"active:{i}"
            roots.append((active, [0, 1]))
            packages[active] = encoding["guard"](
                packages, [("lib", [condition])], [(client, [0, 1])]
            )
        else:
            roots.append((client, [0, 1]))
        build = [(guard, list(range(len(predicates) + 1)))]
        if rebuild_edges is not None:
            build.append(rebuild_edges[i])
        else:
            prices["fresh"][client, 1] = problem.weight(i)
        reuse = [("lib", [cached])]
        path = problem.path(i)
        if path is not None:
            reuse.append((f"adapter:{path[0]}", [path[0]]))
        packages[client] = [{"id": 0, "requires": reuse}, {"id": 1, "requires": build}]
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

    trace: List[dict] = []
    objectives = [prices[k] for k in problem.priorities]
    if strategy.startswith("maxsat"):
        if strategy == "maxsat-warm" and worker is None:
            raise ValueError("maxsat-warm requires a persistent worker")
        result = encoding["maxsat"](
            packages,
            objectives,
            first_limit=cap,
            trace=trace,
            shrink=strategy == "maxsat-combined",
            cardinality=strategy == "maxsat-combined",
            worker=worker if strategy == "maxsat-warm" else None,
        )
    else:
        result = encoding["minimize"](
            packages, objectives, first_limit=cap, trace=trace, ordered=strategy == "ordered"
        )
    stats = {"fresh_floor": floor, "trace": trace}
    if result["status"] == "unsat":
        return {"status": "unsat", **stats}
    selected = result["selected"]
    picks = {}
    for i in range(len(problem.cached)):
        choice = selected.get(f"client:{i}")
        fresh = choice == 1
        if fresh != (f"pick:{i}" in selected) or fresh != (f"guard:{i}" in selected):
            raise RuntimeError("build edge inconsistent with reuse")
        if choice is not None:
            picks[i] = selected[f"pick:{i}"] // 2 if fresh else -1
    return {
        "status": "optimal",
        "library": selected["lib"],
        "picks": picks,
        "adapters": sorted(v for k, v in selected.items() if k.startswith("adapter:")),
        "runtime": selected.get("runtime"),
        "tools": {
            s: selected[f"tool:{s}"] for s in range(problem.slots) if f"tool:{s}" in selected
        },
        "cost": tuple(
            cost + (floor if name == "fresh" else 0)
            for name, cost in zip(problem.priorities, result["cost"])
        ),
        **stats,
    }


def active_clients(problem, library):
    return [i for i in range(len(problem.cached)) if problem.condition(i) in (0, library)]


def evaluate(problem, library, picks, result=None):
    """Replay a proposed assignment. None means an illegal plan, not solver failure."""
    if library not in problem.hashes or set(picks) != set(active_clients(problem, library)):
        return None
    adapters = set()
    runtime = problem.runtime_pin
    used = {0}
    modern = all(problem.flags) and library == 1
    fresh = 0
    for i, slot in picks.items():
        if slot == -1:
            if library != problem.cached[i]:
                return None
            path = problem.path(i)
            if path is not None:
                if runtime is not None and path[1] != runtime:
                    return None
                adapters.add(path[0])
                runtime = path[1]
            continue
        if slot not in range(problem.slots) or (modern and (not slot or problem.versions < 2)):
            return None
        if result is not None:
            version = result["tools"].get(slot, 0)
            if not 1 <= version <= problem.versions or (version > 1) != modern:
                return None
        used.add(slot)
        fresh += problem.weight(i)
    if result is not None:
        if set(result["tools"]) != used or result["tools"][0] != 1:
            return None
        if result["adapters"] != sorted(adapters) or result["runtime"] != runtime:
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
        active = active_clients(problem, library)
        for picks in itertools.product(range(-1, problem.slots), repeat=len(active)):
            plan = evaluate(problem, library, dict(zip(active, picks)))
            if plan is not None:
                valid.append(plan)
    return min(valid, default=None)


def check(problem, results):
    costs: List[Optional[tuple]] = []
    for engine, result in results.items():
        if result["status"] == "unsat":
            costs.append(None)
            continue
        if result["status"] != "optimal":
            raise ValueError(f"{engine}: incomplete plan for {problem}")
        actual = evaluate(problem, result["library"], result["picks"], result)
        if actual is None or actual != result["cost"]:
            raise ValueError(f"{engine}: invalid assignment or cost for {problem}: {result}")
        costs.append(result["cost"])
    if len(problem.cached) <= 4:
        costs.append(exhaustive(problem))
    if len(set(costs)) != 1:
        raise ValueError(f"disagreement for {problem}: {costs}")
    return costs[0]


def check_small(strategies, worker):
    """Exercise guard branches, sharing, conflicts, exact reuse and priority changes."""
    mixed = Problem((1, 1, 2))
    optional = Problem((2,), when=(1,), paths=((11, 7),))
    pinned = Problem((1, 1), hashes=(1,), paths=((11, 7), (12, 8)), weights=(1, 3))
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
        # The cheaper hash cannot build its mismatched client with only one slot.
        (mixed._replace(slots=1), (2, 0, 1)),
        (mixed._replace(slots=1, first_limit=1), None),
        (mixed._replace(slots=1, first_limit=2), (2, 0, 1)),
        (mixed._replace(priorities=("duplicates", "fresh"), first_limit=0), (0, 2)),
        (Problem((1, 2), weights=(0, 3), first_limit=0), (0, 0, 1)),
        # Choosing shared disables the only client, including its cached closure.
        (optional._replace(first_limit=0), (0, 0, 1)),
        (optional._replace(priorities=("preference", "fresh", "duplicates")), (0, 1, 1)),
        # The library matches both clients; their recorded runtimes cannot coexist.
        (pinned, (1, 1, 0)),
        (pinned._replace(first_limit=0), None),
        (pinned._replace(slots=1), None),
        (pinned._replace(runtime_pin=7), (3, 1, 0)),
        (pinned._replace(runtime_pin=9), (4, 1, 0)),
        (pinned._replace(when=(0, 2), first_limit=0), (0, 0, 0)),
        (pinned._replace(paths=((11, 7), (11, 7))), (0, 0, 0)),
        (pinned._replace(paths=(None, (12, 8)), runtime_pin=7), (3, 1, 0)),
        (pinned._replace(paths=((11, 7), (12, 7))), (0, 0, 0)),
        (pinned._replace(flags=(False,), slots=1), (1, 0, 0)),
    ]
    for problem, expected in cases:
        results = {s: solve_fixture(problem, s, worker) for s in strategies}
        actual = check(problem, {"clingo": clingo(problem), **results})
        if actual != expected:
            raise ValueError(f"{problem}: expected {expected}, got {actual}")
        if len(results["ordered"]["trace"]) > 1:
            raise ValueError(f"ordered optimization restarted for {problem}")
    print(f"{len(cases)} differential fixtures passed", file=sys.stderr)


def measure(engine, problem, worker=None):
    # A fork inherits the parent's GC counters. A collection can dominate a short trial.
    gc_s = 0.0
    gc_start = 0.0

    def collection(phase, _info):
        nonlocal gc_start, gc_s
        if phase == "start":
            gc_start = time.perf_counter()
        else:
            gc_s += time.perf_counter() - gc_start

    gc.callbacks.append(collection)
    start = time.perf_counter()
    try:
        result = clingo(problem) if engine == "clingo" else solve_fixture(problem, engine, worker)
    finally:
        gc.callbacks.remove(collection)
    result["wall_s"] = time.perf_counter() - start
    result["gc_s"] = gc_s
    result["host_peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return result


def run(case, problem, strategy, strategies, worker):
    order = ("clingo", *strategies)
    samples: Dict[str, List[float]] = {engine: [] for engine in order}
    for pair, engines in enumerate((order, order[::-1]), 1):
        results = {}
        for engine in engines:
            if worker is None:
                with multiprocessing.get_context("fork").Pool(1) as pool:
                    result = pool.apply(measure, (engine, problem))
            else:
                # Compare all strategies in the same interpreter, without forking open pipes.
                result = measure(engine, problem, worker)
            key = engine if len(strategies) > 1 or engine == "clingo" else "pubgrub"
            results[key] = result
            samples[engine].append(result["wall_s"])
        check(problem, results)
        row = dict(
            case=case,
            pair=pair,
            strategy=strategy,
            order=list(results),
            problem=problem._asdict(),
            **results,
        )
        print(json.dumps(row), flush=True)
    times = [f"{key} {statistics.median(s) * 1000:.3f} ms" for key, s in samples.items()]
    print(f"{case}: {', '.join(times)}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check small cases without timing")
    parser.add_argument("--reuse", action="store_true", help="time conditional cached DAGs")
    parser.add_argument("--maxsat", action="store_true", help="also run the optional SAT worker")
    parser.add_argument(
        "--persistent", action="store_true", help="compare cold and shared MaxSAT processes"
    )
    parser.add_argument("--sizes", nargs="+", type=int)
    parser.add_argument("--strategy", choices=(*STRATEGIES, "all"), default="ordered")
    args = parser.parse_args()
    if args.sizes and min(args.sizes) < 2:
        parser.error("each scale needs at least two clients")
    compat.clingo()
    session = encoding["maxsat_worker"]() if args.persistent else contextlib.nullcontext()
    with session as worker:
        benchmark(args, worker)


def benchmark(args, worker):
    extra: Tuple[str, ...] = SAT_STRATEGIES if args.maxsat else ()
    if worker is not None:
        extra = (*extra, "maxsat-warm") if extra else ("maxsat", "maxsat-warm")
    if args.check:
        check_small(STRATEGIES + extra + (("maxsat-combined",) if extra else ()), worker)
        return

    strategies = STRATEGIES if args.strategy == "all" else (args.strategy,)

    def compare(case, problem):
        run(case, problem, args.strategy, strategies + extra, worker)

    for size in args.sizes or [2, 4, 8, 16, 32]:
        if args.reuse:
            groups = (size + 3) // 4
            dag = Problem(
                ((1, 1, 1, 2) * groups)[:size],
                when=((0, 0, 1, 2) * groups)[:size],
                paths=(((11, 7), (12, 8), (13, 7), (14, 8)) * groups)[:size],
            )
            limit = dag.paths.count((12, 8))
            compare(f"reuse-{size}", dag)
            compare(f"reuse-cap-{size}", dag._replace(first_limit=limit - 1))
            compare(f"reuse-blocked-{size}", dag._replace(slots=1, first_limit=limit))
            continue
        problem = Problem(tuple(1 + i % 2 for i in range(size)))
        compare(f"mixed-{size}", problem)
        compare(f"conflict-{size}", problem._replace(slots=1, hashes=(1,)))
        compare(f"cap-{size}", problem._replace(first_limit=size // 2 - 1))
        if size >= 3:
            # The cheaper static hash needs an unavailable slot. The shared
            # alternative requires more rebuilds than the exact floor allows.
            shared = (size - 1) // 2
            blocked = Problem((1,) * (size - shared) + (2,) * shared, slots=1, first_limit=shared)
            compare(f"blocked-{size}", blocked)
    if not args.sizes and not args.reuse:
        base = Problem((1, 2) * 4)
        compare("flags-16", base._replace(flags=(True,) * 16))
        compare("slots-8", base._replace(slots=8))
        compare("versions-16", base._replace(versions=16))
        compare("fresh-only", base._replace(priorities=("fresh",)))
        compare("weighted", base._replace(weights=tuple(range(1, 9))))


if __name__ == "__main__":
    main()
