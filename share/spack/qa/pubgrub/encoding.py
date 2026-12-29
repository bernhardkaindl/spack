# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Compile factored conditions and cost bounds for the offline PubGrub solver."""

import collections
import json
import pathlib
import subprocess
import time

BINARY = pathlib.Path(__file__).parent / "target" / "release" / "spack-pubgrub-poc"


def solve(packages, *, measure=False):
    command = [str(BINARY)]
    if measure:
        command.append("--measure")
    return json.loads(
        subprocess.check_output(command, input=json.dumps({"packages": packages}), text=True)
    )


def guard(packages, predicates, requires, *, otherwise=()):
    """Encode a conjunction on already-required keys, partitioned by first false predicate."""
    choices, prefix = [], []
    for name, allowed in predicates:
        other = [c["id"] for c in packages[name] if c["id"] not in allowed]
        choices.append({"id": len(choices), "requires": [*prefix, (name, other), *otherwise]})
        prefix.append((name, allowed))
    choices.append({"id": len(choices), "requires": prefix + requires})
    return choices


def bounded(packages, objectives, limits):
    """Compile one additive upper bound per priority into a chain of budget choices."""
    # Two slots may share the input domain but need independent payment edges.
    graph = {
        name: [{**c, "requires": list(c.get("requires", []))} for c in domain]
        for name, domain in packages.items()
    }
    for level, limit in enumerate(limits):
        prices = objectives[level]
        pending = {limit: [graph["root"][0]]}
        for name, domain in packages.items():
            costs = [prices.get((name, c["id"]), 0) for c in domain]
            if not any(costs):
                continue

            # A shared instance pays once, not per incoming edge. An absent instance
            # must be able to pay zero without a budget edge making it reachable.
            step = f"@budget:{level}:{name}"
            payment = f"@payment:{level}:{name}"
            amounts = sorted({0, *costs})
            ids = {amount: i for i, amount in enumerate(amounts)}
            graph[payment] = [{"id": i} for i in ids.values()]
            for candidate, cost in zip(graph[name], costs):
                candidate["requires"].append((payment, [ids[cost]]))

            # Merge prefixes with the same remaining budget, not whole assignments.
            graph[step] = []
            following = collections.defaultdict(list)
            for remaining, parents in pending.items():
                allowed = []
                for i, amount in enumerate(amounts):
                    if amount > remaining:
                        break
                    choice = {"id": len(graph[step]), "requires": [(payment, [i])]}
                    graph[step].append(choice)
                    allowed.append(choice["id"])
                    following[remaining - amount].append(choice)
                for parent in parents:
                    parent["requires"].append((step, allowed))
            pending = following
    return graph


def minimize(packages, objectives, *, first_limit=None, trace=None):
    """Minimize in priority order, optionally capping the first objective from the start."""
    if first_limit is not None and (
        not objectives or type(first_limit) is not int or first_limit < 0
    ):
        raise ValueError("a cost cap requires a first objective and a nonnegative integer")
    if any(name.startswith(("@budget:", "@payment:")) for name in packages):
        raise ValueError("reserved budget key in fixture")
    keys = {(name, c["id"]) for name, domain in packages.items() for c in domain}
    for prices in objectives:
        for key, cost in prices.items():
            if key not in keys or type(cost) is not int or cost < 0:
                raise ValueError(f"invalid candidate cost: {key} = {cost}")

    def score(selected):
        return tuple(
            sum(prices.get(item, 0) for item in selected.items()) for prices in objectives
        )

    def attempt(limits):
        started = time.perf_counter()
        graph = bounded(packages, objectives, limits) if limits else packages
        encoded = time.perf_counter()
        result = solve(graph, measure=trace is not None)
        if trace is not None:
            trace.append(
                {
                    "limits": limits,
                    "status": result["status"],
                    "encode_s": encoded - started,
                    "worker_s": time.perf_counter() - encoded,
                    "peak_rss_kib": result["peak_rss_kib"],
                    "candidates": sum(map(len, graph.values())),
                    "budget_choices": sum(
                        len(domain) for key, domain in graph.items() if key.startswith("@budget:")
                    ),
                    "expanded": len(result["expanded"]),
                }
            )
        return result

    result = attempt(() if first_limit is None else (first_limit,))
    if result["status"] == "unsat":
        return result
    best = {k: v for k, v in result["selected"].items() if k in packages}
    costs = score(best)
    if first_limit is not None and costs[0] > first_limit:
        raise RuntimeError("PubGrub result violates the initial cost cap")
    solves = 1
    for level in range(len(objectives)):
        lower = 0
        while lower < costs[level]:
            limit = (lower + costs[level]) // 2
            trial = attempt(costs[:level] + (limit,))
            solves += 1
            if trial["status"] == "unsat":
                lower = limit + 1
                continue
            selected = {k: v for k, v in trial["selected"].items() if k in packages}
            improved = score(selected)
            if improved[:level] != costs[:level] or not lower <= improved[level] <= limit:
                raise RuntimeError("PubGrub result violates a cost bound")
            best, costs = selected, improved

    return {"status": "optimal", "selected": best, "cost": costs, "solves": solves}
