# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Check the release-built PubGrub experiment against exhaustive finite-domain search."""

import io
import itertools
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from typing import Dict, List, Optional, Set
from unittest.mock import patch

import spack.config
from spack.solver import trace
from spack.solver.maxsat import encoding
from spack.solver.maxsat.encoding import BINARY, bounded, guard, minimize, solve

Packages = Dict[str, List[dict]]


class TestMaxSATReplies(unittest.TestCase):
    packages = {
        "root": [{"id": 0, "requires": [("app", [2, 4]), ("app", [2])]}],
        "app": [{"id": 4}, {"id": 2, "requires": [("dep", [0])]}],
        "dep": [{"id": 0}],
        "unused": [{"id": 0}],
    }
    prices = [{("app", 2): 1}, {}]

    def replay(self, reply, **kwargs):
        if not isinstance(reply, bytes):
            reply = json.dumps(reply).encode() + b"\n"
        worker = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(reply))
        return encoding.maxsat(self.packages, self.prices, worker=worker, **kwargs)

    def test_protocol_one_cold_and_stream(self):
        with encoding.maxsat_worker() as worker:
            for limit, status in ((1, "optimal"), (0, "unsat")):
                cold = encoding.maxsat(self.packages, self.prices, first_limit=limit)
                warm = encoding.maxsat(
                    self.packages, self.prices, first_limit=limit, worker=worker
                )
                self.assertEqual((cold["protocol"], cold["status"]), (1, status))
                for key in ("protocol", "status", "selected", "cost", "reason", "lower"):
                    self.assertEqual(cold.get(key), warm.get(key))
            self.assertEqual(warm["reason"], "cap")
            graph = {"root": [{"id": 0, "requires": [("missing", [])]}], "missing": []}
            for mode in (None, worker):
                reply = encoding.maxsat(graph, [{}], worker=mode)
                self.assertEqual((reply["status"], reply["reason"]), ("unsat", "hard"))

    def test_invalid_frame(self):
        for frame in (
            b"",
            b"null\n",
            b"{\n",
            b"\xff\n",
            b"[" * 10000 + b"]" * 10000 + b"\n",
            b'{"protocol":' + b"1" * 10000 + b"}\n",
        ):
            with self.subTest(frame=frame[:20]), self.assertRaises(subprocess.SubprocessError):
                self.replay(frame)
        complete = json.dumps(encoding.maxsat(self.packages, self.prices)).encode()
        with self.assertRaises(subprocess.SubprocessError):
            self.replay(complete)  # EOF without the stream delimiter

    def test_bad_verdict_or_statistics(self):
        valid = encoding.maxsat(self.packages, self.prices)
        self.assertEqual(self.replay(valid)["cost"], (1, 0))
        for field in ("status", "selected", "cost", "levels", "encode_s", "peak_rss_kib"):
            with self.subTest(missing=field), self.assertRaises(subprocess.SubprocessError):
                self.replay({k: v for k, v in valid.items() if k != field})
        level = valid["levels"][0]
        for changes in (
            {"protocol": True},
            {"protocol": 1.0},
            {"status": "unknown"},
            {"reason": "hard"},
            {"error": "failed"},
            {"cost": [True, 0]},
            {"cost": [0, 0]},
            {"cost": [1]},
            {"cost": None},
            {"levels": []},
            {"levels": [level, False]},
            {"levels": [level, dict(level, seconds="bad")]},
            {"levels": [level, dict(level, retained=-1)]},
            {"levels": [level, dict(level, calls=False)]},
            {"sat_calls": 0},
            {"cores": 0},
            {"optimize_s": float("inf")},
            {"encode_s": float("nan")},
        ):
            with self.subTest(changes=changes), self.assertRaises(subprocess.SubprocessError):
                self.replay({**valid, **changes})
        with self.assertRaises(subprocess.SubprocessError):
            self.replay(valid, first_limit=0)
        duplicate = json.dumps(valid).replace('"app": 2', '"app": 4, "app": 2')
        with self.assertRaises(subprocess.SubprocessError):
            self.replay(duplicate.encode() + b"\n")

    def test_invalid_assignment(self):
        valid = encoding.maxsat(self.packages, self.prices)
        chosen = valid["selected"]
        for selected in (
            [],
            {"root": 0},
            {"app": 2, "dep": 0},
            {"root": 0, "app": 2},
            {"root": 0, "app": 4},
            dict(chosen, root=False),
            dict(chosen, dep=-1),
            dict(chosen, dep=1),
            dict(chosen, dep=[]),
            dict(chosen, app=2.0),
            dict(chosen, unknown=0),
            dict(chosen, unused=0),
        ):
            with self.subTest(selected=selected), self.assertRaises(subprocess.SubprocessError):
                price = int(isinstance(selected, dict) and selected.get("app") == 2)
                self.replay(dict(valid, selected=selected, cost=[price, 0]))
        roles = {"dep": ("root-price", "dep-price", ["root"])}
        with self.assertRaises(subprocess.SubprocessError):
            self.replay(valid, price_roles=roles)

    def test_inconsistent_unsat(self):
        reply = encoding.maxsat(self.packages, self.prices, first_limit=0)
        for changes in (
            {"reason": None},
            {"reason": "hard"},
            {"lower": True},
            {"lower": 0},
            {"selected": {}},
            {"cost": [1, 0]},
        ):
            with self.subTest(changes=changes), self.assertRaises(subprocess.SubprocessError):
                self.replay({**reply, **changes}, first_limit=0)
        with self.assertRaises(subprocess.SubprocessError):
            self.replay(reply)
        with self.assertRaises(subprocess.SubprocessError):
            self.replay({"protocol": 1, "status": "unsat", "reason": "hard"})


class TestWorkerTransport(unittest.TestCase):
    packages = {"root": [{"id": 0}]}

    def test_recorded_deltas_replay_after_interrupt(self):
        packages = {"root": [{"id": 0}], "lib": [{"id": 0}]}
        sent = {}
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp) / "trace"
            with self.assertRaises(KeyboardInterrupt), trace.capture(
                str(directory), dump_inputs=True, config=spack.config.CONFIG, specs=[]
            ), encoding.maxsat_worker() as proc:
                for edges in ([], [("lib", [0])]):
                    packages["root"][0]["requires"] = edges
                    encoding.maxsat(packages, [{}], worker=proc, lazy_cycle_checks=True, sent=sent)
                raise KeyboardInterrupt
            frames = sorted((directory / "maxsat-0001").glob("*.jsonl"))
            replay = subprocess.check_output(
                [str(BINARY), "--maxsat-stream"], input=b"".join(f.read_bytes() for f in frames)
            )
            selected = [json.loads(line)["selected"] for line in replay.splitlines()]
            self.assertEqual(selected, [{"root": 0}, {"root": 0, "lib": 0}])

    def faulty_worker(self, script):
        start = subprocess.Popen

        def launch(command, **kwargs):
            proc = start([sys.executable, "-c", script], **kwargs)
            self.addCleanup(lambda: self.assertIsNotNone(proc.returncode))
            return proc

        return patch.object(subprocess, "Popen", side_effect=launch)

    def test_worker_failures(self):
        for script in ("raise SystemExit(5)", "print('not JSON')", "pass"):
            with self.subTest(script=script), self.faulty_worker(script):
                with self.assertRaises(subprocess.SubprocessError):
                    encoding.maxsat(self.packages, [{}])
                with self.assertRaises(subprocess.SubprocessError):
                    with encoding.maxsat_worker() as proc:
                        encoding.maxsat(self.packages, [{}], worker=proc)
        with patch.object(subprocess, "Popen", side_effect=OSError("no file descriptors")):
            with self.assertRaises(subprocess.SubprocessError):
                encoding.maxsat(self.packages, [{}])

    def test_failed_exit_overrides_complete_reply(self):
        reply = json.dumps(encoding.maxsat(self.packages, [{}]))
        script = f"import sys; sys.stdin.readline(); print({reply!r}); raise SystemExit(7)"
        with self.faulty_worker(script):
            with self.assertRaises(subprocess.CalledProcessError):
                encoding.maxsat(self.packages, [{}])
            with self.assertRaises(subprocess.CalledProcessError):
                with encoding.maxsat_worker() as proc:
                    encoding.maxsat(self.packages, [{}], worker=proc)

    def test_pipe_errors(self):
        for pipe in ("stdin", "stdout"):
            worker = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO())
            getattr(worker, pipe).close()
            with self.subTest(pipe=pipe), self.assertRaises(subprocess.SubprocessError):
                encoding.maxsat(self.packages, [{}], worker=worker)

    def test_internal_errors_are_not_transport_failures(self):
        with self.assertRaises(TypeError):
            encoding.maxsat({"root": object()}, [{}])

    def test_stalled_worker(self):
        with self.faulty_worker("import time; time.sleep(5)"):
            with self.assertRaises(encoding.SearchTimeout), encoding.maxsat_worker(
                time.monotonic() + 0.1
            ) as proc:
                encoding.maxsat(self.packages, [{}], worker=proc)
            self.assertIsNotNone(proc.returncode)
            with patch.object(encoding, "WORKER_EXIT_TIMEOUT", 0.1):
                with self.assertRaises(subprocess.TimeoutExpired), encoding.maxsat_worker():
                    pass

    def test_deadline_between_requests(self):
        with self.assertRaises(encoding.SearchTimeout), encoding.maxsat_worker(
            time.monotonic() + 0.1
        ) as proc:
            proc.wait(timeout=3)
            # A failed flush must not turn a timeout into a broken-pipe fallback.
            encoding.maxsat(self.packages, [{}], worker=proc)
        self.assertIsNotNone(proc.returncode)
        with patch.object(subprocess, "Popen", side_effect=AssertionError("late launch")):
            with self.assertRaises(encoding.SearchTimeout), encoding.maxsat_worker(0):
                self.fail("expired worker yielded")

    def test_interrupted_with_pending_write(self):
        for error in (KeyboardInterrupt, RuntimeError):
            with self.subTest(error=error), self.assertRaises(error):
                with encoding.maxsat_worker() as proc:
                    proc.stdin.write(b"pending")
                    raise error
            self.assertIsNotNone(proc.returncode)

    def test_interrupted_cold_worker(self):
        with patch.object(subprocess.Popen, "communicate", side_effect=KeyboardInterrupt):
            with self.faulty_worker("import time; time.sleep(5)"):
                with self.assertRaises(KeyboardInterrupt):
                    encoding.maxsat(self.packages, [{}])

    def test_unexpected_extra_reply(self):
        with self.faulty_worker("print('extra')"), self.assertRaises(subprocess.SubprocessError):
            with encoding.maxsat_worker():
                pass


def solutions(packages):
    """Enumerate all assignments, including absence, and keep only rooted solutions."""
    for choices in itertools.product(*([None, *domain] for domain in packages.values())):
        assignment = dict(zip(packages, choices))
        if not assignment["root"]:
            continue
        reached, pending = set(), ["root"]
        while pending:
            name = pending.pop()
            if name in reached:
                continue
            reached.add(name)
            edges = assignment[name].get("requires", [])
            if any(not assignment[p] or assignment[p]["id"] not in ids for p, ids in edges):
                break
            pending.extend(p for p, _ in edges)
        else:
            if reached == {p for p, choice in assignment.items() if choice}:
                yield {p: assignment[p]["id"] for p in reached}


class TestFiniteDomains(unittest.TestCase):
    def compare(self, packages):
        result = solve(packages)
        valid = list(solutions(packages))
        if valid:
            self.assertEqual(result["status"], "sat")
            self.assertIn(result["selected"], valid)
        else:
            self.assertEqual(result["status"], "unsat")
        return result

    def compare_optimum(self, packages, objectives, *, first_limit=None):
        def score(selection):
            return tuple(
                sum(cost for (key, value), cost in prices.items() if selection.get(key) == value)
                for prices in objectives
            )

        valid = [
            s for s in solutions(packages) if first_limit is None or score(s)[0] <= first_limit
        ]
        for ordered in (False, True):
            result = minimize(packages, objectives, first_limit=first_limit, ordered=ordered)
            if not valid:
                self.assertEqual(result["status"], "unsat")
                continue
            self.assertEqual(result["status"], "optimal")
            self.assertIn(result["selected"], valid)
            self.assertEqual(score(result["selected"]), min(map(score, valid)))
            self.assertEqual(result["cost"], score(result["selected"]))
            if ordered:
                self.assertEqual(result["solves"], 1)
        return result

    def test_factored_guard_and_provider(self):
        # Static parallel HDF5 needs MPI. The first two branches partition the
        # false case without making an otherwise absent provider reachable.
        packages: Packages = {
            "root": [{"id": 0, "requires": []}],
            "mpi": [{"id": 0}, {"id": 1}],
            "shared": [{"id": 0}, {"id": 1}],
            "provider": [{"id": 1, "requires": [("a", [2])]}, {"id": 2, "requires": [("b", [1])]}],
            "a": [{"id": 1}, {"id": 2}],
            "b": [{"id": 1}],
        }
        packages["guard"] = guard(
            packages, [("mpi", [1]), ("shared", [0])], [("provider", [1, 2])]
        )
        for mpi, shared, pin in itertools.product((0, 1), (0, 1), (1, 2)):
            with self.subTest(mpi=mpi, shared=shared, pin=pin):
                packages["root"][0]["requires"] = [
                    ("mpi", [mpi]),
                    ("shared", [shared]),
                    ("a", [pin]),
                    ("guard", [0, 1, 2]),
                ]
                expected: Set[Optional[int]] = {None}
                if mpi and not shared:
                    expected = {2} if pin == 1 else {1, 2}
                self.assertEqual({s.get("provider") for s in solutions(packages)}, expected)
                # Check both real implementations even if the solver prefers just one.
                if mpi and not shared:
                    for preferred in (1, 2):
                        other = 3 - preferred
                        result = self.compare_optimum(packages, [{("provider", other): 1}])
                        self.assertEqual(
                            result["selected"]["provider"],
                            preferred if preferred in expected else other,
                        )
                # Exercise every guard alternative, including inconsistent branches.
                for branch in (0, 1, 2):
                    packages["root"][0]["requires"][-1] = ("guard", [branch])
                    result = self.compare(packages)
                    active = 0 if not mpi else 1 if shared else 2
                    self.assertEqual(result["status"] == "sat", branch == active)
                    if branch == active:
                        self.assertIn(result["selected"].get("provider"), expected)

    def test_large_conjunction(self):
        features = [f"flag{i}" for i in range(20)]
        packages: Packages = {name: [{"id": 0}, {"id": 1}] for name in features}
        packages["payload"] = [{"id": 1}]
        choices = guard(packages, [(name, [1]) for name in features], [("payload", [1])])
        packages["guard"] = choices
        self.assertLessEqual(len(choices), len(features) + 1)
        for disabled in [None, *features]:
            with self.subTest(disabled=disabled):
                pins = [(name, [int(name != disabled)]) for name in features]
                pins.append(("guard", [c["id"] for c in choices]))
                packages["root"] = [{"id": 0, "requires": pins}]
                result = solve(packages)
                self.assertEqual(result["status"], "sat")
                self.assertEqual("payload" in result["selected"], disabled is None)

    def test_build_slots_share_or_split(self):
        domain = [{"id": 1}, {"id": 2}]
        for slots, version in itertools.product((1, 2), (1, 2)):
            with self.subTest(slots=slots, version=version):
                packages = {
                    "root": [{"id": 0, "requires": [("tool:0", [1]), ("second", [0, 1])]}],
                    "second": [
                        {"id": slot, "requires": [(f"tool:{slot}", [version])]}
                        for slot in reversed(range(slots))
                    ],
                    **{f"tool:{slot}": domain for slot in range(slots)},
                }
                charges = {(f"tool:{s}", v): 1 for s in range(slots) for v in (1, 2)}
                result = self.compare_optimum(packages, [charges])
                if slots == 1 and version == 2:
                    self.assertEqual(result["status"], "unsat")
                else:
                    self.assertEqual(result["cost"], (1 if version == 1 else 2,))

    def test_shared_domain_has_independent_slot_costs(self):
        domain = [{"id": 1}, {"id": 2}]
        packages = {
            "root": [{"id": 0, "requires": [("a", [1, 2]), ("b", [1, 2])]}],
            "a": domain,
            "b": domain,
        }
        result = self.compare_optimum(packages, [{("a", 1): 1, ("b", 2): 1}])
        self.assertEqual(result["cost"], (0,))

    def test_global_cost_beats_first_choice(self):
        packages = {
            "root": [{"id": 0, "requires": [("app", [1, 2, 3, 4])]}],
            "app": [
                {"id": 1, "requires": [("x", [1]), ("y", [1])]},
                {"id": 2, "requires": [("x", [1])]},
                {"id": 3, "requires": [("x", [1])]},
                {"id": 4, "requires": [("y", [1])]},
            ],
            "x": [{"id": 1}],
            "y": [{"id": 1}],
        }
        builds = {("x", 1): 1, ("y", 1): 1}
        preferences = {("app", 2): 9, ("app", 3): 3, ("app", 4): 5}
        self.assertEqual(solve(packages)["selected"]["app"], 1)
        result = self.compare_optimum(packages, [builds, preferences])
        self.assertEqual(result["selected"], {"root": 0, "app": 3, "x": 1})
        self.assertEqual(result["cost"], (1, 3))
        reversed_order = self.compare_optimum(packages, [preferences, builds])
        self.assertEqual(reversed_order["selected"]["app"], 1)

    def test_bounds_preserve_each_feasible_choice(self):
        packages = {
            "root": [{"id": 0, "requires": [("app", [1, 2, 3])]}],
            "app": [{"id": 1}, {"id": 2, "requires": [("lib", [1])]}, {"id": 3}],
            "lib": [{"id": 1}],
        }
        costs = {("app", 1): 4, ("app", 2): 1, ("lib", 1): 2}
        for limit in range(5):
            graph = bounded(packages, [costs], [limit])
            expected = {i for i, cost in enumerate((4, 3, 0), 1) if cost <= limit}
            self.assertEqual(
                {(s["app"], "lib" in s) for s in solutions(graph)}, {(i, i == 2) for i in expected}
            )
            for i in (1, 2, 3):
                graph["root"][0]["requires"][0] = ("app", [i])
                self.assertEqual(solve(graph)["status"] == "sat", i in expected)

    def test_ordered_backtracking_with_cap_and_sparse_priorities(self):
        packages = {
            "root": [{"id": 0, "requires": [("z", [0, 1])]}],
            "z": [{"id": 0}, {"id": 1, "requires": [("optional", [1])]}],
            "optional": [{"id": 1}],
        }
        # The first candidate is cheaper at level 10 but loses at level 2.
        objectives = [
            {("z", 0): 2, ("optional", 1): 2},
            {},
            {("z", 0): 3},
            *[{} for _ in range(7)],
            {("optional", 1): 1},
        ]
        self.compare_optimum(packages, objectives, first_limit=1)
        result = self.compare_optimum(packages, objectives, first_limit=2)
        self.assertEqual(result["selected"]["z"], 1)

    def test_weighted_expansion_limit_is_not_unsat(self):
        packages = {
            "root": [{"id": 0, "requires": [("a", [1]), ("b", [1])]}],
            "a": [{"id": 1}],
            "b": [{"id": 1}],
        }
        prices = {("a", 1): 1, ("b", 1): 2}
        # Two choices then four, or only four in total when capped at one.
        with patch.object(encoding, "MAX_BUDGET_CHOICES", 6):
            self.assertEqual(minimize(packages, [prices], ordered=True)["cost"], (3,))
            with self.assertRaisesRegex(ValueError, "offline budget exceeds"):
                minimize(packages, [prices, prices], ordered=True)
        with patch.object(encoding, "MAX_BUDGET_CHOICES", 4):
            with self.assertRaisesRegex(ValueError, "offline budget exceeds"):
                minimize(packages, [prices], ordered=True)
            self.assertEqual(minimize(packages, [prices], first_limit=1)["status"], "unsat")

    def test_conflict_and_backtrack(self):
        packages: Packages = {
            "root": [{"id": 0, "requires": [("a", [2]), ("b", [2])]}],
            "a": [{"id": 2, "requires": [("c", [1])]}],
            "b": [
                {"id": 2, "requires": [("c", [2]), ("z", [1])]},
                {"id": 1, "requires": [("c", [1])]},
            ],
            "c": [{"id": 1}, {"id": 2}],
            "z": [{"id": 1}],
        }
        failure = self.compare(packages)
        for cause in ("a 2", "b 2", "c 1", "c 2"):
            self.assertIn(cause, failure["diagnostic"])
        packages["root"][0]["requires"][1] = ("b", [1, 2])
        success = self.compare(packages)
        self.assertIn(["z", 1], success["expanded"])
        self.assertNotIn("z", success["selected"])

    def test_cycle_is_not_a_solver_verdict(self):
        packages = {
            "root": [{"id": 0, "requires": [("a", [1])]}],
            "a": [{"id": 1, "requires": [("b", [1])]}],
            "b": [{"id": 1, "requires": [("a", [1])]}],
        }
        result = subprocess.run(
            [BINARY], input=json.dumps({"packages": packages}), text=True, capture_output=True
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cyclic", result.stderr)
        self.assertFalse(result.stdout)

    def test_repeated_constraints(self):
        for allowed in ([1, 2], [2, 3], [2], []):
            with self.subTest(allowed=allowed):
                self.compare(
                    {
                        "root": [{"id": 0, "requires": [("c", [1, 3]), ("c", allowed)]}],
                        "c": [{"id": 2}, {"id": 1}, {"id": 3}],
                    }
                )


if __name__ == "__main__":
    unittest.main()
