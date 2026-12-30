# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Replay identical HPC 100 delta streams. Controls measure costs, not solutions."""

import argparse
import collections
import json
import pathlib
import runpy
import time
from unittest.mock import patch

import spack.config

QA = pathlib.Path(__file__).parent


def capture(conflict, mixed=False):
    baseline = runpy.run_path(str(QA / "baseline.py"))
    roots = baseline["ROOTS"][:100]
    if mixed:
        host = baseline["spack"].spec.ArchSpec.default_arch().target
        roots[0] += f" target={host.family}"
        roots[1] += f" target={host}"
    if conflict:
        roots[0] = "hdf5~mpi"
    streams = []
    load = runpy.run_path

    def instrument(path, *args, **kwargs):
        module = load(path, *args, **kwargs)
        if pathlib.Path(path) != QA / "encoding.py":
            return module
        frames = []
        streams.append(frames)
        send = module["_worker"]

        def record(payload, mode, worker=None):
            answer = send(payload, mode, worker)
            if worker is not None:
                frames.append((json.dumps(payload), answer["cost"], answer["selected"].copy()))
            return answer

        module["maxsat"].__globals__["_worker"] = record
        return module

    with patch.object(runpy, "run_path", instrument), spack.config.CONFIG.override(
        "concretizer:duplicates:strategy", "minimal"
    ):
        unify = True if mixed else "when_possible"
        result = baseline["measure_live"](roots, "maxsat", unify=unify)
    if mixed:
        print(json.dumps(dict(levels=result["levels"], phases=result["phase_s"])), flush=True)
        if result["status"] != "sat" or len(streams[0]) != result["total_rounds"]:
            raise RuntimeError("incomplete target capture")
        return streams
    if result["status"] != "sat" or len(streams) != len(result["passes"]):
        raise RuntimeError("incomplete round capture")
    for frames, step in zip(streams, result["passes"]):
        if len(frames) != step["total_rounds"]:
            raise RuntimeError("missing delta frames")
        print(json.dumps(dict(inputs=len(step["indices"]), phases=step["phase_s"])))
    return streams


def replay(encoding, streams, roles, builds, omit=()):
    stats = collections.Counter()
    for frames in streams:
        with encoding["maxsat_worker"]() as worker:
            mapping = {}
            for raw, cost, selected in frames:
                request = json.loads(raw)
                prices = request["objectives"]
                for index in omit:
                    prices[index] = []
                # Coverage, six fresh preferences, then build count. Keep
                # the level even when empty so all other priorities stay put.
                if not builds:
                    prices[7] = []
                if not roles:
                    if "root" in request.get("new_domains", {}):
                        mapping.clear()
                    mapping.update(request.pop("price_roles", {}))
                    roots = {root: key for key, (root, _, _) in mapping.items()}
                    deps = {dep for _, dep, _ in mapping.values()}
                    for level in prices:
                        level[:] = [(roots.get(k, k), i, w) for k, i, w in level if k not in deps]
                    if "variant_prices" in request:
                        request["variant_prices"] = [
                            (level, roots.get(key, key), ids, sources, weight)
                            for level, key, ids, sources, weight in request["variant_prices"]
                            if key not in deps
                        ]
                start = time.perf_counter()
                answer = encoding["_worker"](request, "--maxsat", worker)
                stats["transport_and_worker_s"] += time.perf_counter() - start
                if answer["status"] != "optimal":
                    raise RuntimeError("unexpected replay verdict")
                if roles and builds and not omit and (
                    answer["cost"] != cost or answer["selected"] != selected
                ):
                    raise RuntimeError("full replay diverged")
                for field in ("encode_s", "optimize_s", "sat_calls", "cores"):
                    stats[field] += answer[field]
                if not omit:
                    for field in ("calls", "cores", "seconds", "retained"):
                        stats["build_" + field] += answer["levels"][7][field]
    print(json.dumps(dict(roles=roles, builds=builds, omit=omit, **stats)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument("--conflict", action="store_true")
    cases.add_argument("--mixed-targets", action="store_true")
    args = parser.parse_args()
    streams = capture(args.conflict, args.mixed_targets)
    encoding = runpy.run_path(str(QA / "encoding.py"))
    if args.mixed_targets:
        for omit in [(-5, -3), (-5, -4, -3, -2)]:
            replay(encoding, streams, True, True, omit)
        raise SystemExit
    modes = [(True, True), (False, True), (True, False), (False, False)]
    for roles, builds in modes + modes[::-1]:
        replay(encoding, streams, roles, builds)
