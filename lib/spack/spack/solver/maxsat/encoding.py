# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Transport candidate graphs to the native solver and check objective costs."""

import bisect
import collections
import contextlib
import json
import math
import pathlib
import subprocess
import threading
import time
from typing import Dict, List, Optional, Tuple

import spack.paths
from spack.solver import trace as solver_trace

MAXSAT_PROTOCOL = 1
WORKER_EXIT_TIMEOUT = 2
BINARY = pathlib.Path(__file__).parent / "worker" / "target" / "release" / "spack-maxsat"
if not BINARY.is_file():
    BINARY = pathlib.Path(spack.paths.opt_path) / "maxsat" / "bin" / "spack-maxsat"
MAX_BUDGET_CHOICES = 32_768


def solve(packages, *, measure=False, lazy_cycle_checks=False):
    fixture = {"packages": packages}
    if lazy_cycle_checks:
        fixture["lazy_cycle_checks"] = True
    return _worker(fixture, "--measure" if measure else None)


class SearchTimeout(Exception):
    """The search deadline expired, not a worker failure or conflict."""


@contextlib.contextmanager
def _worker_process(command):
    try:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    except OSError as exc:
        raise subprocess.SubprocessError(f"could not start worker: {exc}") from exc
    with proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            # Popen.__exit__ would flush pending writes to a dead child and
            # replace the original exception (including a deadline) with EPIPE.
            if proc.stdin is not None and not proc.stdin.closed:
                with contextlib.suppress(OSError):
                    proc.stdin.close()


@contextlib.contextmanager
def maxsat_worker(deadline=None):
    """Stream independent fixtures or the successive deltas of one live graph."""
    if deadline is not None and time.monotonic() >= deadline:
        raise SearchTimeout
    recorder = solver_trace.active.get()
    if recorder is not None:
        recorder.begin("maxsat", protocol=MAXSAT_PROTOCOL)
    with _worker_process([str(BINARY), "--maxsat-stream"]) as proc:
        timer = None
        try:
            if deadline is not None:
                timer = threading.Timer(deadline - time.monotonic(), proc.kill)
                timer.start()
            yield proc
            try:
                proc.stdin.close()
                # No request is outstanding. Even without a search deadline,
                # a worker ignoring EOF must not hang the caller at shutdown.
                if proc.wait(timeout=WORKER_EXIT_TIMEOUT):
                    raise subprocess.CalledProcessError(proc.returncode, proc.args)
                if proc.stdout.read(1):
                    raise subprocess.SubprocessError("unexpected extra MaxSAT reply")
            except (OSError, ValueError) as exc:
                raise subprocess.SubprocessError(f"MaxSAT worker shutdown failed: {exc}") from exc
            if deadline is not None and time.monotonic() >= deadline:
                raise SearchTimeout
        except (BrokenPipeError, subprocess.SubprocessError) as exc:
            if deadline is not None and time.monotonic() >= deadline:
                raise SearchTimeout from exc
            raise
        finally:
            if timer:
                timer.cancel()
                if timer.ident is not None:
                    timer.join()


def _delta(packages, sent):
    """Domains and prices are immutable within a search. Edges are append-only."""
    sizes = {}
    additions: Dict[str, List[dict]] = {}
    for key, domain in packages.items():
        if key not in sent:
            sizes[key] = len(domain)
            sent[key] = [0] * len(domain)
        offsets = sent[key]
        if len(offsets) != len(domain):
            raise ValueError(f"changed live domain {key}")
        for i, candidate in enumerate(domain):
            edges = candidate.get("requires", ())
            if candidate["id"] != i or len(edges) < offsets[i]:
                raise ValueError(f"non-monotonic live candidate {key} {i}")
            if len(edges) > offsets[i]:
                additions.setdefault(key, []).append({"id": i, "requires": edges[offsets[i] :]})
                offsets[i] = len(edges)
    return sizes, additions


def _unique_object(pairs):
    # A duplicate candidate key would silently discard one of the choices.
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate MaxSAT reply field")
    return obj


def _uint(value):
    # In particular, JSON true and false must not stand in for 1 and 0.
    return type(value) is int and 0 <= value < 1 << 64


def _seconds(value):
    return (type(value) is float and 0 <= value < math.inf) or _uint(value)


def _check_reply(result, priorities, first_limit):
    """Check v1 verdicts and the statistics consumed by the live adapter."""
    if (
        not isinstance(result, dict)
        or not _uint(result.get("protocol"))
        or result["protocol"] != MAXSAT_PROTOCOL
    ):
        raise subprocess.SubprocessError("incompatible MaxSAT protocol; rebuild the worker")
    if "error" in result:
        raise subprocess.SubprocessError("MaxSAT worker reported an error")
    status = result.get("status")
    if status == "optimal":
        selected = result.get("selected")
        cost = result.get("cost")
        if (
            "reason" in result
            or "lower" in result
            or not isinstance(selected, dict)
            or selected.get("root") != 0
            or not all(map(_uint, selected.values()))
            or not isinstance(cost, list)
            or len(cost) != priorities
            or not all(map(_uint, cost))
        ):
            raise subprocess.SubprocessError("invalid MaxSAT optimum")
    elif status == "unsat":
        reason = result.get("reason")
        if (
            "selected" in result
            or "cost" in result
            or reason not in ("hard", "cap")
            or (reason == "hard" and "lower" in result)
            or (
                reason == "cap"
                and (
                    first_limit is None
                    or not _uint(result.get("lower"))
                    or result["lower"] <= first_limit
                )
            )
        ):
            raise subprocess.SubprocessError("invalid MaxSAT conflict")
    else:
        raise subprocess.SubprocessError("invalid MaxSAT status")

    levels = result.get("levels")
    if (
        not isinstance(levels, list)
        or not levels
        or len(levels) != (priorities if status == "optimal" else 1)
        or not _seconds(result.get("encode_s"))
        or not _seconds(result.get("optimize_s"))
        or not _uint(result.get("peak_rss_kib"))
        or not _uint(result.get("sat_calls"))
        or not _uint(result.get("cores"))
        or not _uint(result.get("shrink_probes"))
        or not _uint(result.get("largest_core"))
        or not _uint(result.get("removed"))
        or not _uint(result.get("variables"))
        or not isinstance(result.get("solver"), str)
        or not result["solver"]
    ):
        raise subprocess.SubprocessError("invalid MaxSAT statistics")
    calls = cores = probes = 0
    for level in levels:
        if (
            not isinstance(level, dict)
            or not _seconds(level.get("seconds"))
            or not _uint(level.get("retained"))
            or not _uint(level.get("calls"))
            or not level["calls"]
            or not _uint(level.get("cores"))
            or not _uint(level.get("shrink_probes"))
        ):
            raise subprocess.SubprocessError("invalid MaxSAT priority statistics")
        calls += level["calls"]
        cores += level["cores"]
        probes += level["shrink_probes"]
    if (calls, cores, probes) != (result["sat_calls"], result["cores"], result["shrink_probes"]):
        raise subprocess.SubprocessError("inconsistent MaxSAT call counts")


def _check_selection(packages, selected):
    # Match the worker's parent-support clauses. The live adapter cuts cycles
    # separately, including disconnected cycles in intermediate snapshots.
    supported = {"root"}
    for name, value in selected.items():
        domain = packages.get(name, ())
        if value < len(domain) and domain[value]["id"] == value:
            candidate = domain[value]
        else:
            # Only offline fixtures can use sparse or out-of-order IDs.
            candidate = next((c for c in domain if c["id"] == value), None)
            if candidate is None:
                raise subprocess.SubprocessError("unknown MaxSAT candidate")
        for child, allowed in candidate.get("requires", ()):
            if selected.get(child) not in allowed:
                raise subprocess.SubprocessError("unsatisfied MaxSAT dependency")
            supported.add(child)
    if len(supported) != len(selected):
        raise subprocess.SubprocessError("unsupported MaxSAT selection")


def maxsat(
    packages,
    objectives,
    *,
    first_limit=None,
    trace=None,
    shrink=False,
    cardinality=False,
    price_roles=None,
    variant_prices=(),
    worker=None,
    lazy_cycle_checks=False,
    sent=None,
):
    """Send the original candidates and prices, not PubGrub's budget chains."""
    sizes = None
    graph = packages
    if sent is not None:
        if worker is None or not lazy_cycle_checks:
            raise ValueError("live deltas require a persistent worker and lazy cycle checks")
        sizes, graph = _delta(packages, sent)
    roles = {
        key: role for key, role in (price_roles or {}).items() if sizes is None or key in sizes
    }
    projections = {name for root, dep, _ in roles.values() for name in (root, dep)}
    request = {
        "protocol": MAXSAT_PROTOCOL,
        "fixture": {"packages": graph},
        "objectives": [
            [
                (name, value, cost)
                for (name, value), cost in prices.items()
                if sizes is None or name in sizes or name in projections
            ]
            for prices in objectives
        ],
        "first_limit": first_limit,
        "shrink": shrink,
        "cardinality": cardinality,
    }
    if roles:
        request["price_roles"] = roles
    if variant_prices:
        request["variant_prices"] = variant_prices
    if sizes is not None:
        request["new_domains"] = sizes
    if lazy_cycle_checks:
        request["fixture"]["lazy_cycle_checks"] = True
    result = _worker(request, "--maxsat", worker)
    _check_reply(result, len(objectives), first_limit)
    solver_trace.event(
        "maxsat.reply", status=result["status"], calls=result["sat_calls"], cores=result["cores"]
    )
    if trace is not None:
        trace.append({k: v for k, v in result.items() if k != "selected"})
    if result["status"] == "unsat":
        return result
    selected = result["selected"]
    totals = [sum(prices.get(item, 0) for item in selected.items()) for prices in objectives]
    for level, name, ids, sources, weight in variant_prices:
        if selected.get(name) in ids and not any(selected.get(k) == i for k, i in sources):
            totals[level] += weight
    cost = tuple(totals)
    if cost != tuple(result["cost"]) or (first_limit is not None and cost[0] > first_limit):
        raise subprocess.SubprocessError("MaxSAT objective disagrees with the selected candidates")
    for key, (root, dep, inputs) in (price_roles or {}).items():
        active = any(selected.get(name) == 0 for name in inputs)
        actual = selected.pop(root, None), selected.pop(dep, None)
        candidate = selected.get(key)
        if actual != ((candidate, None) if active else (None, candidate)):
            raise subprocess.SubprocessError(f"incorrect price role for {key}")
    _check_selection(packages, selected)
    result["cost"] = cost
    return result


def _worker(payload, mode, worker=None):
    command = [str(BINARY)]
    if mode:
        command.append(mode)
    start = time.perf_counter()
    request = json.dumps(payload, separators=(",", ":")).encode()
    encoded = time.perf_counter()
    if worker is not None:
        launched = encoded
        frame = request + b"\n"
        recorder = solver_trace.active.get()
        if recorder is not None:
            recorder.maxsat_input(frame)
        try:
            if worker.stdin.write(frame) != len(frame):
                raise subprocess.SubprocessError("incomplete MaxSAT request")
            worker.stdin.flush()
            response = worker.stdout.readline()
        except (OSError, ValueError) as exc:
            raise subprocess.SubprocessError(f"MaxSAT worker I/O failed: {exc}") from exc
        if not isinstance(response, bytes) or not response.endswith(b"\n"):
            raise subprocess.SubprocessError("MaxSAT worker exited without a complete answer")
    else:
        with _worker_process(command) as proc:
            launched = time.perf_counter()
            try:
                response, _ = proc.communicate(request)
            except (OSError, ValueError) as exc:
                raise subprocess.SubprocessError(f"worker I/O failed: {exc}") from exc
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, command, output=response)
    received = time.perf_counter()
    if mode == "--maxsat":
        try:
            result = json.loads(response.decode(), object_pairs_hook=_unique_object)
        except (ValueError, RecursionError) as exc:
            raise subprocess.SubprocessError("invalid MaxSAT JSON reply") from exc
        if not isinstance(result, dict):
            raise subprocess.SubprocessError("expected a MaxSAT reply object")
    else:
        result = json.loads(response)
    if mode:
        result.update(
            loads_s=time.perf_counter() - received,
            dumps_s=encoded - start,
            launch_s=launched - encoded,
            communicate_s=received - launched,
            request_bytes=len(request) + int(worker is not None),
            response_bytes=len(response),
        )
    return result


def guard(packages, predicates, requires, *, otherwise=()):
    """Encode a conjunction on already-required keys, partitioned by first false predicate."""
    choices: List[dict] = []
    prefix: List[Tuple[str, List[int]]] = []
    for name, allowed in predicates:
        other = [c["id"] for c in packages[name] if c["id"] not in allowed]
        choices.append({"id": len(choices), "requires": [*prefix, (name, other), *otherwise]})
        prefix.append((name, allowed))
    choices.append({"id": len(choices), "requires": prefix + requires})
    return choices


def bounded(packages, objectives, limits, *, totals=None):
    """Compile additive caps, optionally exposing reachable costs as ordered root choices."""
    # Only the root and charged domains acquire new edges. Copy by key: two
    # slots can share their input domain but need independent payment edges.
    charged = {
        name for prices in objectives[: len(limits)] for (name, _), v in prices.items() if v
    }
    graph = dict(packages)
    for name in charged | {"root"}:
        graph[name] = [{**c, "requires": list(c.get("requires", []))} for c in packages[name]]
    choices = 0
    for level, limit in enumerate(limits):
        prices = objectives[level]
        pending = {0: [graph["root"][0]]}
        for name, domain in packages.items():
            if name not in charged:
                continue
            costs = [prices.get((name, c["id"]), 0) for c in domain]
            if not any(costs):
                continue

            # A shared instance pays once, not per incoming edge. An absent instance
            # must be able to pay zero without a budget edge making it reachable.
            step = f"@budget:{level}:{name}"
            payment = f"@payment:{level}:{name}"
            amounts = sorted({0, *costs})
            # Distinct weights can double the number of reachable sums at each step.
            # Count transitions before allocating them, including all earlier priorities.
            if limit is None:
                choices += len(pending) * len(amounts)
            else:
                choices += sum(bisect.bisect_right(amounts, limit - spent) for spent in pending)
            if choices > MAX_BUDGET_CHOICES:
                raise ValueError(f"offline budget exceeds {MAX_BUDGET_CHOICES} choices")
            ids = {amount: i for i, amount in enumerate(amounts)}
            graph[payment] = [{"id": i} for i in ids.values()]
            for candidate, cost in zip(graph[name], costs):
                candidate["requires"].append((payment, [ids[cost]]))

            # Merge prefixes with the same spend, not whole assignments.
            graph[step] = []
            following = collections.defaultdict(list)
            for spent, parents in pending.items():
                allowed = []
                for i, amount in enumerate(amounts):
                    if limit is not None and spent + amount > limit:
                        break
                    choice = {"id": len(graph[step]), "requires": [(payment, [i])]}
                    graph[step].append(choice)
                    allowed.append(choice["id"])
                    following[spent + amount].append(choice)
                for parent in parents:
                    parent["requires"].append((step, allowed))
            pending = following
        if totals is not None and len(pending) > 1:
            # IDs are ranks, not potentially large integer costs. Every final
            # transition must agree with the root's chosen total.
            key = f"@objective:{level}"
            totals[level] = sorted(pending)
            graph[key] = [{"id": i} for i in range(len(pending))]
            graph["root"][0]["requires"].append((key, list(range(len(pending)))))
            for i, cost in enumerate(totals[level]):
                for parent in pending[cost]:
                    parent["requires"].append((key, [i]))
    return graph


def minimize(packages, objectives, *, first_limit=None, trace=None, ordered=False):
    """Minimize in priority order, optionally capping the first objective from the start."""
    if first_limit is not None and (
        not objectives or type(first_limit) is not int or first_limit < 0
    ):
        raise ValueError("a cost cap requires a first objective and a nonnegative integer")
    if any(name.startswith(("@budget:", "@payment:", "@objective:")) for name in packages):
        raise ValueError("reserved budget key in fixture")
    priced = {name for prices in objectives for name, _ in prices}
    keys = {(name, c["id"]) for name in priced for c in packages.get(name, ())}
    for prices in objectives:
        for key, cost in prices.items():
            if key not in keys or type(cost) is not int or cost < 0:
                raise ValueError(f"invalid candidate cost: {key} = {cost}")

    def score(selected):
        return tuple(
            sum(prices.get(item, 0) for item in selected.items()) for prices in objectives
        )

    totals: Dict[int, List[int]] = {}

    def attempt(limits):
        started = time.perf_counter()
        graph = packages
        if limits:
            graph = bounded(packages, objectives, limits, totals=totals if ordered else None)
        encoded = time.perf_counter()
        result = solve(graph, measure=trace is not None)
        if trace is not None:
            trace.append(
                {
                    "limits": limits,
                    "status": result["status"],
                    "encode_s": encoded - started,
                    "worker_s": time.perf_counter() - encoded,
                    **{k: v for k, v in result.items() if k.endswith(("_s", "_bytes"))},
                    "peak_rss_kib": result["peak_rss_kib"],
                    "candidates": sum(map(len, graph.values())),
                    "budget_choices": sum(
                        len(domain) for key, domain in graph.items() if key.startswith("@budget:")
                    ),
                    "expanded": len(result["expanded"]),
                }
            )
        return result

    limits: Tuple[Optional[int], ...] = () if first_limit is None else (first_limit,)
    if ordered:
        limits += (None,) * (len(objectives) - len(limits))
    result = attempt(limits)
    if result["status"] == "unsat":
        return result
    best = {k: v for k, v in result["selected"].items() if k in packages}
    costs = score(best)
    if first_limit is not None and costs[0] > first_limit:
        raise RuntimeError("PubGrub result violates the initial cost cap")
    if ordered:
        for level, values in totals.items():
            if values[result["selected"][f"@objective:{level}"]] != costs[level]:
                raise RuntimeError("PubGrub objective does not match the selected costs")
        return {"status": "optimal", "selected": best, "cost": costs, "solves": 1}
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
