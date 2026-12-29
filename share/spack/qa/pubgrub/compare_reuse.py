# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Optimize reuse when clients have several cached builds pinning several shared dependencies.

Every client reuses one cached build or is rebuilt. Each shared dependency has one hash, and a
cached build is only usable if all of its pins match. Minimize the weight of rebuilt clients,
then the sum of the chosen dependency hash ranks (lower is preferred).
"""

import argparse
import collections
import itertools
import json
import math
import multiprocessing
import pathlib
import random
import resource
import runpy
import signal
import statistics
import sys
import time
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Set

import spack.solver.compat as compat

encoding = runpy.run_path(str(pathlib.Path(__file__).with_name("encoding.py")))
MAX_PROFILES = 10_000
MAX_TABLE_ROWS = 100_000


class Instance(NamedTuple):
    builds: tuple  # builds[client][build] = flattened ((dependency, hash), ...) closure
    weights: tuple
    deps: int
    hashes: int
    cap: Optional[int] = None


def generate(clients, deps, *, pins=1, hashes=3, builds=3, seed=0, weights=(1,)):
    """Each client pins a window of consecutive dependencies on a ring."""
    rng = random.Random(seed)
    table = []
    for i in range(clients):
        used = sorted({(i + j) % deps for j in range(pins)})
        table.append(tuple(tuple((d, rng.randrange(hashes)) for d in used) for _ in range(builds)))
    return Instance(tuple(table), tuple(rng.choice(weights) for _ in range(clients)), deps, hashes)


def evaluate(instance, ranks, picks):
    """Replay a plan. Return its cost, or None if it is illegal."""
    if len(ranks) != instance.deps or len(picks) != len(instance.builds):
        return None
    if not all(0 <= h < instance.hashes for h in ranks):
        return None
    rebuilt = 0
    for i, pick in enumerate(picks):
        if pick == -1:
            rebuilt += instance.weights[i]
        elif not 0 <= pick < len(instance.builds[i]):
            return None
        elif not all(ranks[d] == h for d, h in instance.builds[i][pick]):
            return None
    if instance.cap is not None and rebuilt > instance.cap:
        return None
    return rebuilt, sum(ranks)


def exhaustive(instance):
    costs = []
    for ranks in itertools.product(range(instance.hashes), repeat=instance.deps):
        choices = [range(-1, len(b)) for b in instance.builds]
        for picks in itertools.product(*choices):
            cost = evaluate(instance, ranks, picks)
            if cost is not None:
                costs.append(cost)
    return min(costs, default=None)


def clingo(instance):
    rules = [f"dep(0..{instance.deps - 1}). rank(0..{instance.hashes - 1})."]
    for i, builds in enumerate(instance.builds):
        rules.append(f"client({i},{instance.weights[i]}).")
        for b, pins in enumerate(builds):
            rules.append(f"build({i},{b}).")
            rules.extend(f"pin({i},{b},{d},{h})." for d, h in pins)
    rules.append(
        """
        1 { hash(D,H) : rank(H) } 1 :- dep(D).
        1 { pick(I,-1); pick(I,B) : build(I,B) } 1 :- client(I,_).
        :- pick(I,B), pin(I,B,D,H), not hash(D,H).
        #minimize { W@2,I : pick(I,-1), client(I,W); 0@2 : #true }.
        #minimize { H@1,D : hash(D,H); 0@1 : #true }.
        #show pick/2.
        #show hash/2.
        """
    )
    if instance.cap is not None:
        rules.append(f":- #sum {{ W,I : pick(I,-1), client(I,W) }} > {instance.cap}.")
    control = compat.default_clingo_control()
    control.add("base", [], "\n".join(rules))
    control.ground([("base", [])])
    best: List[tuple] = []

    def record(model):
        best[:] = [(tuple(model.cost), model.symbols(shown=True))]

    # A synchronous native solve can postpone SIGALRM until well past the deadline.
    with control.solve(on_model=record, async_=True) as handle:
        while not handle.wait(0.05):
            pass
        result = handle.get()
    if not result.exhausted or result.unknown:
        raise RuntimeError("clingo did not finish optimization")
    if result.unsatisfiable:
        return {"status": "unsat"}
    atoms: Dict[str, Dict[int, int]] = {"pick": {}, "hash": {}}
    [(cost, symbols)] = best
    for sym in symbols:
        name = compat.symbol_name(sym)
        if name is None:
            raise ValueError(f"unexpected clingo symbol: {sym}")
        key, value = (int(str(a)) for a in sym.arguments)
        atoms[name][key] = value
    return plan(instance, atoms["hash"], atoms["pick"], expected=cost)


def plan(instance, ranks, picks, *, expected=None, **stats):
    if len(ranks) != instance.deps or len(picks) != len(instance.builds):
        raise RuntimeError("incomplete dependency assignment or client plan")
    ranks = [ranks[d] for d in range(instance.deps)]
    picks = [picks[i] for i in range(len(instance.builds))]
    cost = evaluate(instance, ranks, picks)
    if cost is None:
        raise RuntimeError(f"illegal plan: {ranks} {picks}")
    if expected is not None and cost != expected:
        raise RuntimeError(f"replayed cost {cost} disagrees with optimizer cost {expected}")
    return {"status": "optimal", "cost": cost, "ranks": ranks, "picks": picks, **stats}


def fixture(instance):
    """One candidate per cached build, followed by a rebuild without pins."""
    roots = [(f"dep:{d}", list(range(instance.hashes))) for d in range(instance.deps)]
    packages = {"root": [{"id": 0, "requires": roots}]}
    for d in range(instance.deps):
        packages[f"dep:{d}"] = [{"id": h} for h in range(instance.hashes)]
    for i, builds in enumerate(instance.builds):
        candidates = [
            {"id": b, "requires": [(f"dep:{d}", [h]) for d, h in pins]}
            for b, pins in enumerate(builds)
        ]
        candidates.append({"id": len(builds)})
        packages[f"client:{i}"] = candidates
        roots.append((f"client:{i}", list(range(len(builds) + 1))))
    return packages


def decode(instance, selected, **stats):
    ranks = {d: selected[f"dep:{d}"] for d in range(instance.deps)}
    picks = {}
    for i, builds in enumerate(instance.builds):
        choice = selected[f"client:{i}"]
        picks[i] = -1 if choice == len(builds) else choice
    return plan(instance, ranks, picks, **stats)


def rank_prices(instance):
    return {(f"dep:{d}", h): h for d in range(instance.deps) for h in range(instance.hashes)}


def rebuild_prices(instance):
    return {
        (f"client:{i}", len(builds)): instance.weights[i]
        for i, builds in enumerate(instance.builds)
    }


def explicit(instance):
    """Ordered cost chains over the direct encoding."""
    return optimize(instance, fixture(instance), rebuild_prices(instance))


def maxsat(instance, *, shrink=False, cardinality=False):
    """One incremental SAT worker over the identical unmodified candidate graph."""
    result = encoding["maxsat"](
        fixture(instance),
        [rebuild_prices(instance), rank_prices(instance)],
        first_limit=instance.cap,
        shrink=shrink,
        cardinality=cardinality,
    )
    result["rust_peak_kib"] = result.pop("peak_rss_kib")
    result["calls"] = 1
    if result["status"] == "unsat":
        if instance.cap is None or result.get("lower", 0) <= instance.cap:
            raise RuntimeError(f"expected a proof of the rebuild cap: {result}")
        return result
    selected, cost = result.pop("selected"), result.pop("cost")
    del result["status"]
    return decode(instance, selected, expected=cost, **result)


def trimmed(instance):
    return maxsat(instance, shrink=True)


def totalizer(instance):
    return maxsat(instance, cardinality=True)


def combined(instance):
    return maxsat(instance, shrink=True, cardinality=True)


def optimize(instance, packages, fresh, **stats):
    trace: List[dict] = []
    result = encoding["minimize"](
        packages,
        [fresh, rank_prices(instance)],
        first_limit=instance.cap,
        ordered=True,
        trace=trace,
    )
    stats.update(calls=len(trace), rust_peak_kib=max(t["peak_rss_kib"] for t in trace))
    if result["status"] == "unsat":
        return {"status": "unsat", **stats}
    return decode(instance, result["selected"], expected=result["cost"], **stats)


def compatible(build, assignment):
    """Whether a build agrees with a partial dependency assignment."""
    return all(assignment.get(d, h) == h for d, h in build)


def profiles(instance):
    """Enumerate every shared hash assignment, then price each as one choice."""
    count = instance.hashes**instance.deps
    if count > MAX_PROFILES:
        return {"status": "limit", "profiles": count}
    packages = fixture(instance)
    assignments = list(itertools.product(range(instance.hashes), repeat=instance.deps))
    forced = []
    blocked: List[List[int]] = [[] for _ in instance.builds]
    for k, ranks in enumerate(assignments):
        assignment = dict(enumerate(ranks))
        total = 0
        for i, builds in enumerate(instance.builds):
            if not any(compatible(b, assignment) for b in builds):
                total += instance.weights[i]
                blocked[i].append(k)
        forced.append(total)
    packages["profile"] = [
        {"id": k, "requires": [(f"dep:{d}", [h]) for d, h in enumerate(ranks)]}
        for k, ranks in enumerate(assignments)
    ]
    packages["root"][0]["requires"].append(("profile", list(range(count))))
    for i, builds in enumerate(instance.builds):
        # A rebuild is dominated unless the profile rules out every cached build.
        packages[f"client:{i}"][-1]["requires"] = [("profile", blocked[i])]
    prices = {("profile", k): cost for k, cost in enumerate(forced)}
    return optimize(instance, packages, prices, profiles=count)


def hitting_set(cores, weights):
    """Minimum weight set intersecting every core, by branch and bound."""
    best = [math.inf, frozenset()]

    def search(chosen, cost, excluded):
        open_cores = [core - excluded for core in cores if not core & chosen]
        if not open_cores:
            if cost < best[0]:
                best[0], best[1] = cost, chosen
            return
        bound = cost
        used: Set[str] = set()
        for core in sorted(open_cores, key=len):
            if not core:
                return
            if not core & used:
                used |= core
                bound += min(weights[x] for x in core)
        if bound >= best[0]:
            return
        tried: Set[str] = set()
        for x in sorted(min(open_cores, key=len), key=lambda x: (weights[x], x)):
            search(chosen | {x}, cost + weights[x], excluded | tried)
            tried.add(x)

    search(frozenset(), 0, frozenset())
    return best[1]


def cores(instance):
    """Implicit hitting set optimization driven by PubGrub's conflict derivations."""
    packages = fixture(instance)
    # One weighted objective: any rebuild outweighs every possible rank penalty.
    scale = instance.deps * (instance.hashes - 1) + 1
    weights = {}
    for i, builds in enumerate(instance.builds):
        weights[f"keep:{i}"] = instance.weights[i] * scale
        packages[f"keep:{i}"] = [
            {"id": 0, "requires": [(f"client:{i}", list(range(len(builds))))]}
        ]
    for d in range(instance.deps):
        for r in range(instance.hashes - 1):
            weights[f"pref:{d}:{r}"] = 1
            packages[f"pref:{d}:{r}"] = [{"id": 0, "requires": [(f"dep:{d}", list(range(r + 1)))]}]
    hard = packages["root"][0]["requires"]
    found: List[FrozenSet[str]] = []
    calls = peak = 0
    while True:
        relaxed = hitting_set(found, weights)
        lower = sum(weights[x] for x in relaxed) // scale
        stats = {"cores": len(found), "rust_peak_kib": peak}
        if instance.cap is not None and lower > instance.cap:
            return {"status": "unsat", "calls": calls, **stats}
        # Collect disjoint cores before paying for another hitting set.
        removed = set(relaxed)
        first = True
        while True:
            packages["root"][0]["requires"] = hard + [
                (key, [0]) for key in weights if key not in removed
            ]
            result = encoding["solve"](packages, measure=True)
            calls += 1
            peak = max(peak, result["peak_rss_kib"])
            if result["status"] == "sat":
                break
            core = frozenset(
                child
                for parent, _, child in result["causes"]
                if parent == "root" and child in weights
            )
            if not core:
                # Rebuilding everything is always feasible without soft constraints.
                raise RuntimeError("missing soft constraints in the PubGrub conflict")
            found.append(core)
            removed |= core
            first = False
        if first:
            return decode(
                instance, result["selected"], calls=calls, cores=len(found), rust_peak_kib=peak
            )


def best_assignment(clients, order, hashes):
    """Lexicographic branch and bound over one connected set of dependencies."""
    best_cost = (math.inf, math.inf)
    best = {}

    def search(assignment, depth, ranks):
        nonlocal best_cost, best
        cost = sum(
            weight
            for weight, builds in clients
            if not any(compatible(b, assignment) for b in builds)
        )
        if (cost, ranks) >= best_cost:
            return
        if depth == len(order):
            best_cost, best = (cost, ranks), dict(assignment)
            return
        for h in range(hashes):
            assignment[order[depth]] = h
            search(assignment, depth + 1, ranks + h)
            del assignment[order[depth]]

    search({}, 0, 0)
    return best_cost, best


def decompose(instance):
    """Solve independent dependency components exactly, then let PubGrub build the plan."""
    parent = list(range(instance.deps))

    def find(d):
        while parent[d] != d:
            parent[d] = parent[parent[d]]
            d = parent[d]
        return d

    for builds in instance.builds:
        linked = [d for build in builds for d, _ in build]
        for d in linked[1:]:
            parent[find(d)] = find(linked[0])
    components = collections.defaultdict(list)
    degree = collections.Counter(d for builds in instance.builds for b in builds for d, _ in b)
    for d in range(instance.deps):
        components[find(d)].append(d)
    clients = collections.defaultdict(list)
    total = 0
    for i, builds in enumerate(instance.builds):
        if not builds:
            total += instance.weights[i]
        elif all(builds):
            clients[find(builds[0][0][0])].append((instance.weights[i], builds))

    assignment = {}
    for root, members in components.items():
        order = sorted(members, key=lambda d: (-degree[d], d))
        (cost, _), chosen = best_assignment(clients[root], order, instance.hashes)
        total += cost
        assignment.update(chosen)
    return materialize(instance, assignment, total, components=len(components))


def materialize(instance, assignment, total, **stats):
    """Verify the optimizer's bound and recover concrete build IDs with one PubGrub call."""
    if instance.cap is not None and total > instance.cap:
        return {"status": "unsat", "calls": 0, "lower": total, **stats}
    start = time.perf_counter()
    packages = fixture(instance)
    roots = packages["root"][0]["requires"]
    roots.extend((f"dep:{d}", [h]) for d, h in assignment.items())
    for i, builds in enumerate(instance.builds):
        usable = [b for b, build in enumerate(builds) if compatible(build, assignment)]
        roots.append((f"client:{i}", usable or [len(builds)]))
    result = encoding["solve"](packages, measure=True)
    if result["status"] != "sat":
        raise RuntimeError("PubGrub rejected the optimizer's assignment")
    stats.update(
        calls=1,
        rust_peak_kib=result["peak_rss_kib"],
        materialize_s=time.perf_counter() - start,
        search_s=result["search_s"],
    )
    return decode(
        instance, result["selected"], expected=(total, sum(assignment.values())), **stats
    )


def eliminate(instance):
    """Minimize local cost tables, keeping only the boundary to unsolved dependencies."""
    start = time.perf_counter()
    if instance.hashes < 1:
        raise ValueError("expected at least one hash per dependency")
    if len(instance.weights) != len(instance.builds) or any(
        type(w) is not int or w < 0 for w in instance.weights
    ):
        raise ValueError("expected one nonnegative integer weight per client")
    scale = instance.deps * (instance.hashes - 1) + 1
    domain = range(instance.hashes)
    groups = collections.defaultdict(list)
    for weight, builds in zip(instance.weights, instance.builds):
        # Alternatives are a disjunction. Never split the same client across factors.
        scope = tuple(sorted({d for build in builds for d, _ in build}))
        groups[scope].append((weight, builds))

    rows = 0
    factors = []
    lower = 0
    for scope, clients in groups.items():
        rows += instance.hashes ** len(scope)
        if rows > MAX_TABLE_ROWS:
            return {"status": "limit", "rows": rows, "calls": 0}
        costs = {}
        for values in itertools.product(domain, repeat=len(scope)):
            assignment = dict(zip(scope, values))
            costs[values] = scale * sum(
                w for w, builds in clients if not any(compatible(b, assignment) for b in builds)
            )
        lower += min(costs.values())
        factors.append((scope, costs))

    # An independent minimum per factor is a lower bound, not necessarily attainable.
    initial = lower // scale
    remaining = set(range(instance.deps))
    history = []
    while remaining:
        if instance.cap is not None and lower // scale > instance.cap:
            return {
                "status": "unsat",
                "calls": 0,
                "initial_lower": initial,
                "lower": lower // scale,
                "rows": rows,
            }
        neighbours: Dict[int, Set[int]] = {d: set() for d in remaining}
        for scope, _ in factors:
            for d in scope:
                neighbours[d].update(scope)
        d = min(remaining, key=lambda x: (len(neighbours[x]), x))
        remaining.remove(d)
        boundary = tuple(sorted(neighbours[d] - {d}))
        rows += instance.hashes ** (len(boundary) + 1)
        if rows > MAX_TABLE_ROWS:
            return {"status": "limit", "rows": rows, "calls": 0}

        positions = {key: i for i, key in enumerate((*boundary, d))}
        local = []
        rest = []
        for scope, costs in factors:
            if d in scope:
                lower -= min(costs.values())
                local.append((tuple(positions[key] for key in scope), costs))
            else:
                rest.append((scope, costs))
        reduced, choices = {}, {}
        for values in itertools.product(domain, repeat=len(boundary)):
            best = 0
            for h in domain:
                row = (*values, h)
                # Count the hash preference exactly once, when its variable disappears.
                cost = h + sum(table[tuple(row[j] for j in idx)] for idx, table in local)
                if h == 0 or cost < best:
                    best = cost
                    choices[values] = h
            reduced[values] = best
        lower += min(reduced.values())
        history.append((d, boundary, choices))
        factors = rest
        if boundary:
            factors.append((boundary, reduced))

    assignment = {}
    for d, boundary, choices in reversed(history):
        assignment[d] = choices[tuple(assignment[k] for k in boundary)]
    total, rank_cost = divmod(lower, scale)
    if rank_cost != sum(assignment.values()):
        raise RuntimeError("reconstructed assignment does not match the minimum rank cost")
    return materialize(
        instance,
        assignment,
        total,
        initial_lower=initial,
        rows=rows,
        optimize_s=time.perf_counter() - start,
    )


DEFAULT_ENGINES = (clingo, explicit, profiles, cores, decompose, eliminate)
NATIVE_ENGINES = (maxsat, trimmed, totalizer, combined)
ENGINES = {f.__name__: f for f in (*DEFAULT_ENGINES, *NATIVE_ENGINES)}


class Deadline(Exception):
    pass


def expired(_signum, _frame):
    raise Deadline


def peak_rss_kib():
    with open("/proc/self/status") as status:
        return int(next(x for x in status if x.startswith("VmHWM:")).split()[1])


def measure(engine, instance, timeout):
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, timeout)
    start = time.perf_counter()
    try:
        result = ENGINES[engine](instance)
    except Deadline:
        result = {"status": "timeout"}
    except ValueError as error:
        if "offline budget" not in str(error):
            raise
        result = {"status": "limit"}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    stats = dict(wall_s=time.perf_counter() - start, host_peak_kib=peak_rss_kib())
    # Workers stopped mid-solve cannot report their own peak. The kernel's figure for them
    # is floored at this process's size, so it only matters once it grows beyond that.
    return {
        "rust_peak_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        **result,
        **stats,
    }


def check(instance, results):
    """Every finished engine must agree; plans were already replayed by plan()."""
    answers = {
        name: tuple(r["cost"]) if r["status"] == "optimal" else None
        for name, r in results.items()
        if r["status"] in ("optimal", "unsat")
    }
    if len(instance.builds) <= 5 and instance.hashes**instance.deps <= MAX_PROFILES:
        answers["exhaustive"] = exhaustive(instance)
    if len(set(answers.values())) > 1:
        raise ValueError(f"disagreement for {instance}: {answers}")
    return answers


def check_all(instance, engines):
    results = {engine.__name__: engine(instance) for engine in engines}
    answers = check(instance, results)
    if results.keys() - answers.keys():
        raise ValueError(f"incomplete small-instance comparison for {instance}: {results}")
    return results["eliminate"]


def check_small(count, engines):
    # Alternatives can pin different subsets, pin nothing, or be absent.
    mixed = Instance(
        builds=((((0, 0),), ((1, 1),)), (((0, 1), (1, 0)),), (((1, 0),), ((1, 1),)), ((),), ()),
        weights=(2, 5, 1, 3, 1),
        deps=3,
        hashes=2,
    )
    # The first two factors have incompatible minima for dependency 1.
    # Dependency 3 is independent but still contributes to the rank objective.
    overlap = Instance(
        builds=((((0, 0), (1, 0)),), (((1, 1), (2, 1)), ((1, 1), (2, 0))), (((3, 1),),)),
        weights=(2, 5, 1),
        deps=4,
        hashes=2,
    )
    # Any two of the first three can reuse together, but not all three.
    # Keeping the last client forces all three penalties, not just the core minimum.
    multiple = Instance(
        builds=(
            (((0, 0),), ((0, 1),)),
            (((0, 0),), ((0, 2),)),
            (((0, 1),), ((0, 2),)),
            (((0, 3),),),
        ),
        weights=(2, 3, 4, 15),
        deps=1,
        hashes=4,
    )
    for problem, optimum in ((mixed, (3, 1)), (overlap, (2, 2)), (multiple, (9, 3))):
        for cap in (None, optimum[0], optimum[0] - 1):
            result = check_all(problem._replace(cap=cap), engines)
            if cap is not None and cap < optimum[0]:
                if result["status"] != "unsat" or result["lower"] <= cap or result["calls"]:
                    raise ValueError(f"missing rebuild-cap proof: {result}")
            elif result["cost"] != optimum or result["calls"] != 1:
                raise ValueError(f"wrong optimum or materialization count: {result}")
    # Check both initial table width and growth when several narrow tables join.
    for wide in (generate(1, 18, pins=18, hashes=2), generate(16, 16, pins=5)):
        if eliminate(wide)["status"] != "limit":
            raise ValueError("wide table was not rejected before allocation")
    rng = random.Random(1)
    for seed in range(count):
        instance = generate(
            rng.randint(1, 5),
            rng.randint(1, 4),
            pins=rng.randint(1, 2),
            hashes=rng.randint(2, 3),
            builds=rng.randint(1, 3),
            seed=seed,
            weights=(1, 2, 5),
        )
        instance = instance._replace(cap=rng.choice((None, None, 0, 1, 3)))
        check_all(instance, engines)
    print(f"{count} seeded instances and directed checks passed", file=sys.stderr)


def run(case, instance, timeout, names):
    samples = collections.defaultdict(list)
    verified = {}
    for pair, order in enumerate((names, names[::-1]), 1):
        results = {}
        for name in order:
            with multiprocessing.get_context("fork").Pool(1) as pool:
                results[name] = pool.apply(measure, (name, instance, timeout))
            samples[name].append(results[name])
        answers = check(instance, results)
        verified.update({(pair, k): v for k, v in answers.items()})
        if len(set(verified.values())) > 1:
            raise ValueError(f"replay disagreement for {case}: {verified}")
        row = dict(
            case=case,
            pair=pair,
            order=order,
            instance=instance._asdict(),
            timeout_s=timeout,
            complete=all(name in answers for name in names),
            **results,
        )
        print(json.dumps(row), flush=True)
    summary = []
    for name, rows in samples.items():
        # A conservative sum of separate high-water marks, not simultaneous RSS.
        peak = max(r["host_peak_kib"] + r["rust_peak_kib"] for r in rows) / 1024
        if all(r["status"] in ("optimal", "unsat") for r in rows):
            outcome = f"{statistics.median(r['wall_s'] for r in rows) * 1e3:.1f} ms"
        else:
            outcome = "/".join(r["status"] for r in rows)
        summary.append(f"{name} {outcome} {peak:.0f} MiB")
    print(f"{case}: {', '.join(summary)}", file=sys.stderr)
    return verified.get((1, "clingo")) or verified.get((2, "clingo"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=int, metavar="N", help="check N random instances")
    parser.add_argument("--timeout", type=float, default=10.0, help="per engine run, seconds")
    parser.add_argument(
        "--engines",
        nargs="+",
        choices=ENGINES,
        default=[f.__name__ for f in DEFAULT_ENGINES],
        help="maxsat, trimmed, totalizer and combined require --features maxsat",
    )
    parser.add_argument(
        "--width",
        type=int,
        nargs="?",
        const=16,
        metavar="CLIENTS",
        help="vary the pin window with 16 dependencies (default: 16 clients)",
    )
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and positive")
    if args.check is not None and args.check < 1:
        parser.error("--check requires a positive count")
    if args.width is not None and args.width < 1:
        parser.error("--width requires a positive number of clients")
    if (
        "clingo" not in args.engines
        or len(args.engines) < 2
        or len(set(args.engines)) != len(args.engines)
    ):
        parser.error("provide clingo as the reference and each engine at most once")
    compat.clingo()
    if args.check:
        native = tuple(f for f in NATIVE_ENGINES if f.__name__ in args.engines)
        check_small(args.check, DEFAULT_ENGINES + native)
        return
    sizes = [(8, 2), (32, 4), (100, 4), (100, 8), (100, 16)]
    windows = [(1, "independent"), (2, "coupled")]
    if args.width:
        sizes = [(args.width, 16)]
        windows = [(n, f"pins{n}") for n in range(2, 6)]
    for clients, deps in sizes:
        for pins, kind in windows:
            instance = generate(clients, deps, pins=pins)
            case = f"{kind}-{clients}x{deps}"
            optimum = run(case, instance, args.timeout, args.engines)
            if optimum is None:
                print(f"{case}: no reference optimum; cannot set a cap", file=sys.stderr)
            elif optimum[0]:
                run(
                    f"{case}-cap",
                    instance._replace(cap=optimum[0] - 1),
                    args.timeout,
                    args.engines,
                )


if __name__ == "__main__":
    main()
