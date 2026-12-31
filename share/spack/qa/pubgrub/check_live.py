# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Run with `spack -m python` for mock parity, `spack python` for builtin Linux/GCC parity."""

import contextlib
import functools
import io
import json
import os
import pathlib
import runpy
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from typing import Dict, List
from unittest.mock import patch

import spack.binary_distribution
import spack.caches
import spack.concretize
import spack.config
import spack.context
import spack.deptypes as dt
import spack.environment as ev
import spack.externals
import spack.hash_lookup
import spack.paths
import spack.repo
import spack.solver.asp as asp
import spack.spec_filter
import spack.store
import spack.traverse
import spack.variant
from spack.enums import Deprecation, DeprecationReason, DeprecationSeverity
from spack.environment.environment import DEFAULT_USER_SPEC_GROUP, ReusableSpecsFactory
from spack.main import SpackCommand
from spack.solver import trace
from spack.solver.maxsat import adapter as live
from spack.solver.maxsat import encoding
from spack.spec import Spec

USE_MAXSAT = "--maxsat" in sys.argv
resolve = live.resolve


def reference(roots, provider=None, *, duplicates="none"):
    with contextlib.ExitStack() as stack:
        for path, value in (
            ("concretizer:reuse", False),
            ("concretizer:concretization_cache:enable", False),
            ("concretizer:duplicates:strategy", duplicates),
        ):
            stack.enter_context(spack.config.CONFIG.override(path, value))
        if provider:
            stack.enter_context(spack.config.CONFIG.override("packages:mpi:require", [provider]))
        spack.concretize.ensure_compilers_in_configuration()
        solver = asp.Solver(context=spack.context.default())
        return solver.solve([Spec(root) for root in roots]).specs


class MockRecipes(unittest.TestCase):
    def test_stale_worker_reply(self):
        worker = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(b'{"status":"optimal"}\n'))
        with self.assertRaisesRegex(subprocess.SubprocessError, "incompatible MaxSAT protocol"):
            encoding.maxsat({"root": [{"id": 0}]}, [{}], worker=worker)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_cycle_cut_rechecks_current_edges(self):
        previous = live.Metadata([], None, None)
        first = {
            "a": [{"id": 0, "requires": [("b", [0])]}],
            "b": [{"id": 0, "requires": [("a", [0])]}],
        }
        self.assertTrue(live.cut_cycle(previous, first, {"a": 0, "b": 0}))
        (cycle,) = previous.cycle_paths

        metadata = live.Metadata([], None, None)
        packages = {
            "root": [{"id": 0, "requires": [("a", [0, 1]), ("b", [0])]}],
            "a": [{"id": 0, "requires": []}, {"id": 1, "requires": [("b", [0])]}],
            "b": [{"id": 0}],
        }
        prices = [{("a", 0): 1}]
        # The return edge has not been revealed in this domain yet.
        self.assertFalse(live.add_cycle_cut(metadata, packages, cycle))
        self.assertFalse(metadata.cuts)
        result = encoding.maxsat(packages, prices, lazy_cycle_checks=True)
        self.assertEqual(result["selected"]["a"], 1)

        # The new domain puts the cyclic choice at ID 1, not ID 0.
        packages["b"][0]["requires"] = [("a", [0, 1])]
        self.assertTrue(live.add_cycle_cut(metadata, packages, cycle))
        result = encoding.maxsat(packages, prices, lazy_cycle_checks=True)
        self.assertEqual(result["selected"]["a"], 0)

    def test_transitive_discounts(self):
        def recipe(name, child, when="", flags=dt.LINK):
            dep = SimpleNamespace(spec=Spec(child), depflag=flags)
            return SimpleNamespace(name=name, dependencies={Spec(when): {child: dep}})

        metadata = SimpleNamespace(
            packages={
                "a": recipe("a", "b", "@2:", dt.BUILD),
                "b": recipe("b", "lib+shared", flags=dt.RUN),
                "lib": recipe("lib", "a", flags=dt.TEST),
            },
            domains={"a": [Spec("a@=1"), Spec("a@=2")], "b": [Spec("b")], "lib": [Spec("lib")]},
            externals={},
            virtuals={},
            cache=live.RecipeCache(),
        )
        groups = [(0, "lib", "lib", ("shared", value), 1) for value in (True, False)]
        unseen = [("a", 0), ("a", 1), ("lib", 0)]
        self.assertEqual(live.reachable_discounts(metadata, unseen, groups), [[("a", 1)], []])
        metadata.cache = live.RecipeCache(tests=["lib"])
        self.assertEqual(
            live.reachable_discounts(metadata, unseen, groups), [[("a", 1), ("lib", 0)], []]
        )

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_hidden_variant_sources_against_enumeration(self):
        for mask in range(8):
            packages = {
                "root": [{"id": 0, "requires": [("lib", [0]), ("parent", [0, 1, 2])]}],
                "lib": [{"id": 0, "requires": []}],
                "parent": [{"id": i} for i in range(3)],
            }
            prices = [{}, {("parent", 1): 1, ("parent", 2): 2}]
            sources = []
            variants = [(0, "lib", [0], sources, 3)]
            for _ in range(4):
                trial = encoding.maxsat(
                    packages, prices, variant_prices=variants, lazy_cycle_checks=True
                )
                chosen = trial["selected"]["parent"]
                pending = (
                    [("parent", chosen)] if "requires" not in packages["parent"][chosen] else []
                )
                if not pending:
                    pending = live.hidden_imposers(
                        encoding, packages, prices, {}, variants, trial["cost"], set()
                    )
                if not pending:
                    break
                for name, i in pending:
                    packages[name][i]["requires"] = [("lib", [0])]
                    if mask & (1 << i):
                        sources.append((name, i))
            else:
                self.fail("variant refinement did not converge")
            expected = min((0 if mask & (1 << i) else 3, i) for i in range(3))
            self.assertEqual(trial["cost"], expected)

    def test_ordered_and_missing_default_prices(self):
        definition = spack.variant.Variant(
            "features", default="a,b", description="test", values=("a", "b", "c", "d"), multi=True
        )
        spec = Spec("example features=b,d")
        prices = live.RecipeDomains.variant_costs(spec, {"features": definition})
        self.assertEqual(
            list(prices), [(("features", "a"), 1, True), (("features", "d"), 4, False)]
        )

    def test_fresh_prices_follow_the_active_definition(self):
        domains = live.RecipeDomains([], {}, live.RecipeCache())
        spec = Spec("example mode=b")
        first, second = (
            spack.variant.Variant("mode", default=v, description="test", values=("a", "b"))
            for v in ("a", "b")
        )
        with patch.object(first, "make_default", wraps=first.make_default) as parse:
            self.assertEqual(
                domains.variant_changes(spec, {"mode": first}, fresh=True),
                ((("mode", "b"), 2, False),),
            )
            self.assertEqual(domains.variant_changes(spec, {"mode": second}, fresh=True), ())
            domains.defaults["example"] = {"mode": ("b",)}
            self.assertEqual(domains.variant_changes(spec, {"mode": first}, fresh=True), ())
            parse.assert_called_once_with()

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_imposed_variant_prices(self):
        packages = {
            "root": [{"id": 0, "requires": [("lib", [0]), ("parent", [0, 1])]}],
            "lib": [{"id": 0}],
            "parent": [{"id": 0}, {"id": 1}],
        }
        sources = []
        solve = functools.partial(
            encoding.maxsat, packages, [{}, {("parent", 1): 1}],
            variant_prices=[(0, "lib", [0], sources, 1)], lazy_cycle_checks=True,
        )
        sent = {}
        with encoding.maxsat_worker() as worker:
            for source, expected in (
                (None, (1, 0)),
                (("parent", 1), (0, 1)),
                (("root", 0), (0, 0)),
            ):
                if source:
                    sources.append(source)
                self.assertEqual(solve(worker=worker, sent=sent)["cost"], expected)
                self.assertEqual(solve()["cost"], expected)
            sources.clear()
            self.assertEqual(solve(worker=worker, sent=sent)["cost"], (1, 0))

    def compare(self, roots, provider="multi-provider-mpi", toolchain=None):
        trial = resolve(roots, [provider], toolchain)
        self.assertEqual(trial["status"], "sat", trial)
        expected = reference(roots, provider)
        self.assertEqual(trial["roots"], [s.dag_hash() for s in expected])
        self.assertEqual(
            set(trial["nodes"]), {s.dag_hash() for r in expected for s in r.traverse()}
        )
        return trial

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_live_deltas_match_fresh_snapshots(self):
        solve = functools.partial(encoding.maxsat, lazy_cycle_checks=True)
        packages: Dict[str, List[dict]] = {
            "root": [{"id": 0, "requires": [("app", [0, 1])]}],
            "app": [{"id": 0, "requires": []}, {"id": 1}],
            "tool": [{"id": 0}],
        }
        prices = [{("app", 1): 1}, {("app", 0): 1}, {("app", 0): 2}]
        sent: Dict[str, List[int]] = {}

        def check():
            cold = solve(packages, prices)
            live = solve(packages, prices, worker=worker, sent=sent)
            for key in ("status", "selected", "cost"):
                self.assertEqual(live.get(key), cold.get(key))
            return live

        with encoding.maxsat_worker() as worker:
            self.assertEqual(check()["cost"], (0, 1, 2))
            # A new parent for an old domain, plus a newly priced dependency.
            packages["app"][0]["requires"].append(("tool", [0]))
            packages["tool"][0]["requires"] = [("lib", [0])]
            packages["lib"] = [{"id": 0}]
            prices[2]["lib", 0] = 3
            result = check()
            self.assertEqual(result["cost"], (0, 1, 5))
            self.assertEqual(result["levels"][1]["retained"], 1)
            # A cut invalidates the earlier optimum, lowering its secondary cost.
            packages["blocked"] = []
            packages["app"][0]["requires"].append(("blocked", []))
            self.assertEqual(check()["cost"], (1, 0, 0))
            packages["app"][1]["requires"] = [("blocked", [])]
            self.assertEqual(check()["status"], "unsat")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_role_prices_follow_selected_inputs_across_deltas(self):
        packages = {
            "root": [{"id": 0, "requires": [("a", [0, 1]), ("b", [0, 1]), ("lib", [0])]}],
            "lib": [{"id": 0}],
            "a": [{"id": 0}, {"id": 1}],
            "b": [{"id": 0}, {"id": 1}],
        }
        solve = functools.partial(
            encoding.maxsat,
            packages,
            [{("a", 1): 1, ("b", 1): 1}, {("root-price", 0): 2}, {("dep-price", 0): 3}],
            price_roles={"lib": ("root-price", "dep-price", ["a", "b"])},
            lazy_cycle_checks=True,
        )
        sent = {}
        with encoding.maxsat_worker() as worker:
            for expected, forced in [((0, 2, 0), None), ((1, 2, 0), "a"), ((2, 0, 3), "b")]:
                if forced:
                    packages["root"][0]["requires"].append((forced, [1]))
                self.assertEqual(solve(worker=worker, sent=sent)["cost"], expected)
                self.assertEqual(solve()["cost"], expected)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_replay_disjoint_cores_across_domain_changes(self):
        solve = functools.partial(encoding.maxsat, lazy_cycle_checks=True)
        roots = [("app", [0, 1]), ("shared", [0])]
        packages: Dict[str, List[dict]] = {
            "root": [{"id": 0, "requires": roots}],
            "app": [{"id": 0, "requires": [("a", [0])]}, {"id": 1, "requires": [("b", [0])]}],
            "a": [{"id": 0}],
            "b": [{"id": 0}],
            "shared": [{"id": 0}],
        }
        prices = [{("shared", 0): 1, ("a", 0): 1, ("b", 0): 1}, {("app", 1): 1}]
        sent: Dict[str, List[int]] = {}

        def check(cost, retained):
            cold = solve(packages, prices)
            trial = solve(packages, prices, worker=worker, sent=sent)
            self.assertEqual(trial["selected"], cold["selected"])
            self.assertEqual(trial["cost"], cold["cost"])
            self.assertEqual(trial["cost"], (cost, 0))
            self.assertEqual(trial["levels"][0]["retained"], retained)

        with encoding.maxsat_worker() as worker:
            check(2, 0)
            # The old a-or-b core must still charge the second member when both are required.
            roots.extend([("a", [0]), ("b", [0])])
            check(3, 2)
            # Replacing the domain invalidates a-or-b but not the shared dependency.
            sent.clear()
            del roots[2:]
            packages["app"] = [{"id": 0}, {"id": 1}, {"id": 2}]
            roots[0] = ("app", [0])
            check(1, 1)
            sent.clear()
            del prices[0]["shared", 0]
            check(0, 0)

    def test_inactive_mpi_and_version_preferences(self):
        result = self.compare(["hdf5~mpi", "python", "zlib"])
        self.assertNotIn("virtual:mpi", result["domains"])
        self.assertNotIn("builtin_mock.multi-provider-mpi", result["domains"])
        self.assertFalse(result["reasons"])

    def test_local_conflict_retries_or_explains(self):
        success = self.compare(["unsat-provider"])
        if "rounds" in success:
            self.assertEqual(success["rounds"][0]["cost"], (0,))
            self.assertEqual(success["rank_cost"], 1)
            self.assertEqual(len(success["expanded"]), len(set(success["expanded"])))
        trial = resolve(["unsat-provider+foo"])
        self.assertEqual(trial["status"], "unsat")
        self.assertIn("conflicts(+foo)", str(trial["reasons"]))
        with self.assertRaises(asp.UnsatisfiableSpecError):
            reference(["unsat-provider+foo"])

    def test_shared_provider_with_fixed_c_toolchain(self):
        template = reference(["mpich2"], "mpich2")[0]
        trial = self.compare(["hdf5+mpi", "fftw+mpi", "mpich2@1.2"], "mpich2", template)
        hdf5, fftw, mpi = trial["roots"]
        for root in (hdf5, fftw):
            self.assertIn((mpi, ("build", "link"), ("mpi",)), trial["nodes"][root]["edges"])
        self.assertIn("when +mpi", str(trial["reasons"]))

    def test_virtual_range_and_direct_pin(self):
        trial = resolve(["mpi@3.1"], ["mpich2", "multi-provider-mpi"])
        self.assertEqual(trial["status"], "sat")
        self.assertNotIn("builtin_mock.mpich2", [p for p, _ in trial["expanded"]])
        roots = ["mpi@3.1", "multi-provider-mpi@1.6.5"]
        failure = resolve(roots)
        self.assertEqual(failure["status"], "unsat")
        for root in roots:
            self.assertIn(root, str(failure["reasons"]))
        with self.assertRaises(asp.UnsatisfiableSpecError):
            reference(roots, "multi-provider-mpi")

    def test_repeated_roots_do_not_blame_unrelated_packages(self):
        failure = resolve(["python", "zlib+pic", "zlib~pic"])
        self.assertEqual(failure["status"], "unsat")
        reasons = str(failure["reasons"])
        self.assertIn("zlib+pic", reasons)
        self.assertIn("zlib~pic", reasons)
        self.assertNotIn("python", reasons)

    def test_generic_build_slots(self):
        repo = pathlib.Path(spack.paths.test_repos_path) / "spack_repo" / "duplicates_test"
        with spack.repo.use_repositories(str(repo), override=False):
            with spack.config.CONFIG.override("concretizer:duplicates:max_dupes:gmake", 2):
                result = resolve(["hdf5"], duplicates="minimal")
                expected = reference(["hdf5"], duplicates="minimal")
                self.assertEqual(result["roots"], [expected[0].dag_hash()])
                tools = {
                    n["spec"].split()[0]
                    for n in result["nodes"].values()
                    if n["spec"].startswith("gmake@")
                }
                self.assertEqual(tools, {"gmake@4.1", "gmake@3.0"})
                self.assertEqual(resolve(["hdf5"], duplicates="none")["status"], "unsat")
            with spack.config.CONFIG.override("concretizer:duplicates:max_dupes:gmake", 1):
                self.assertEqual(resolve(["hdf5"], duplicates="minimal")["status"], "unsat")

    def test_sibling_build_dependencies_share_a_unification_set(self):
        repo = pathlib.Path(spack.paths.test_repos_path) / "spack_repo" / "duplicates_test"
        limit = "concretizer:duplicates:max_dupes:unify-build-deps-c"
        with spack.repo.use_repositories(str(repo), override=False), spack.config.CONFIG.override(
            limit, 2
        ):
            failure = resolve(["unify-build-deps-a@1"], duplicates="minimal")
            self.assertEqual(failure["status"], "unsat")
            self.assertIn("one build environment", str(failure["reasons"]))
            with self.assertRaises(asp.UnsatisfiableSpecError):
                reference(["unify-build-deps-a@1"], duplicates="minimal")
            roots = ["unify-build-deps-a@2"]
            self.assertEqual(
                resolve(roots, duplicates="minimal")["roots"],
                [reference(roots, duplicates="minimal")[0].dag_hash()],
            )

    def test_out_of_scope_is_not_unsat(self):
        for root in ("multivalue-variant", "hdf5 ^mpich2", "fftw+mpi"):
            with self.subTest(root=root):
                self.assertEqual(resolve([root])["status"], "unsupported")


class BuiltinRecipes(unittest.TestCase):
    def assert_variant_parity(self, expected, actual):
        baseline = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))

        def graph(roots):
            return {
                "root_hashes": [s.dag_hash() for s in roots],
                "nodes": baseline["graph"](roots),
            }

        left, right = graph(expected), graph(actual)
        self.assertEqual(paired["variant_regressions"](left, right), [])
        self.assertIsNotNone(paired["align_consumers"](left, right))

    def test_native_solver_guards(self):
        from spack.solver import maxsat

        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_with_stats"
        ) as fallback, patch.object(
            maxsat.Solver, "_run", side_effect=AssertionError("unexpected worker invocation")
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            self.assertIsInstance(solver, maxsat.Solver)
            inputs = [Spec("m4")]
            solver.solve_with_stats(inputs, tests=True, out=io.StringIO())
            self.assertTrue(fallback.call_args.kwargs["tests"])
            with spack.config.CONFIG.override("packages:mpi:variants", "~sigsegv"):
                solver.solve_with_stats(inputs)
            with spack.config.CONFIG.override(
                "concretizer:timeout", 1
            ), spack.config.CONFIG.override("concretizer:error_on_timeout", False):
                solver.solve_with_stats(inputs)
            with patch.object(encoding, "BINARY", pathlib.Path("missing-worker")):
                solver.solve_with_stats(inputs)
            with patch.object(maxsat, "sys", SimpleNamespace(version_info=(3, 8))):
                solver.solve_with_stats(inputs)
            self.assertEqual(fallback.call_count, 5)

    def test_native_settings_retry(self):
        config = spack.config.CONFIG
        for path, value in (
            ("concretizer:splice:automatic", True),
            ("concretizer:duplicates:strategy", "full"),
        ):
            with self.subTest(path=path), config.override(path, value), config.override(
                "concretizer:solver", "maxsat"
            ):
                solver = spack.solver.create_solver(context=spack.context.default())
                inputs = [Spec("zlib~shared"), Spec("zlib+shared")]
                with patch.object(
                    solver, "_cache", side_effect=AssertionError("native setup")
                ), patch.object(asp.Solver, "solve_with_stats") as unified, patch.object(
                    asp.Solver, "solve_in_rounds", return_value=()
                ) as partial:
                    solver.solve_with_stats(inputs, tests=iter(["zlib"]))
                    self.assertEqual(solver.fallback_reason, f"unsupported {path}")
                    with config.override("concretizer:unify", "when_possible"):
                        list(solver.solve_in_rounds(inputs, tests=iter(["zlib"])))
                    self.assertEqual(solver.fallback_reason, f"unsupported {path}")
                for retry in (unified, partial):
                    retry.assert_called_once()
                    self.assertIs(retry.call_args.args[0], inputs)
                    self.assertEqual(retry.call_args.kwargs["tests"], ("zlib",))
                self.assertEqual(inputs, [Spec("zlib~shared"), Spec("zlib+shared")])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_static_analysis(self):
        measure = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["measure"]
        config = spack.config.CONFIG
        with config.override("packages:zlib-api:require", ["zlib"]), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False):
            expected = None
            for enabled in (False, True):
                for backend in ("clingo", "maxsat"):
                    with self.subTest(enabled=enabled, backend=backend), config.override(
                        "concretizer:static_analysis", enabled
                    ), config.override("concretizer:solver", backend):
                        trial = measure(["libpng"])
                        self.assertEqual(trial["backend"], backend, trial.get("fallback_reason"))
                        self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
                        if expected is None:
                            expected = trial
                            self.assertIn("zlib", {n["package"] for n in trial["nodes"].values()})
                        else:
                            self.assertEqual(trial["root_hashes"], expected["root_hashes"])
                            self.assertEqual(trial["nodes"], expected["nodes"])
                            self.assertEqual(trial["reused_hashes"], expected["reused_hashes"])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_injected_context(self):
        config = spack.config.create()
        context = spack.context.default()._replace(config=config)
        inputs = [Spec("m4")]
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "packages:m4:variants", "~sigsegv"
        ):
            expected = asp.Solver(context=context).solve(inputs).specs
            with contextlib.ExitStack() as stack:
                for module, attr in (
                    (spack.config, "CONFIG"),
                    (spack.repo, "PATH"),
                    (spack.store, "STORE"),
                    (spack.caches, "MISC_CACHE"),
                    (spack.binary_distribution, "BINARY_INDEX"),
                ):
                    stack.enter_context(patch.object(module, attr, None))
                stack.enter_context(
                    patch.object(spack.context, "default", side_effect=AssertionError("global"))
                )
                for method in ("solve_with_stats", "solve_in_rounds"):
                    stack.enter_context(
                        patch.object(asp.Solver, method, side_effect=AssertionError("fallback"))
                    )
                solver = spack.solver.create_solver(context=context)
                result = solver.solve(inputs)
                (partial,) = solver.solve_in_rounds(inputs)
            self.assertTrue(result.specs[0].satisfies("~sigsegv"))
            self.assert_variant_parity(expected, result.specs)
            self.assertEqual(result.specs, partial.specs)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_hash_roots(self):
        config = spack.config.create()
        context = spack.context.default()._replace(config=config)
        entry = {"spec": "libsigsegv@2.15", "prefix": "/opt/libsigsegv"}
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "packages:libsigsegv:externals", [entry]
        ):
            solver = spack.solver.create_solver(context=context)
            pin = next(s for s in solver.selector.reusable_specs([]) if s.name == "libsigsegv")
            prefix = pin.dag_hash()[:10]
            app = Spec("m4+sigsegv")
            expected = asp.Solver(context=context).solve([Spec(f"/{prefix}"), app])
            with patch.object(
                spack.context, "default", side_effect=AssertionError("global lookup")
            ), patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ), patch.object(asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")):
                for name in ("", "libsigsegv@2.15"):
                    request = Spec(f"{name}/{prefix}")
                    inputs = [request, app]
                    result, _, stats = solver.solve_with_stats(inputs)
                    self.assertIn(pin.dag_hash(), stats["reused_hashes"])
                    (partial,) = solver.solve_in_rounds(inputs)
                    for actual in (result, partial):
                        self.assertEqual(
                            list(actual.specs_by_input), list(expected.specs_by_input)
                        )
                        self.assert_variant_parity(expected.specs, actual.specs)
                        self.assertEqual(
                            [s.dag_hash() for s in actual.specs],
                            [s.dag_hash() for s in expected.specs],
                        )
                        self.assertIs(actual.specs[0], actual.specs[1]["libsigsegv"])
                    self.assertEqual(request.abstract_hash, prefix)
                    self.assertFalse(request.concrete)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_hash_errors_and_retry(self):
        entry = {"spec": "libsigsegv@2.15", "prefix": "/opt/libsigsegv"}
        pin = spack.externals.external_spec(entry, repo=spack.repo.PATH)
        digest = pin.dag_hash()
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("packages:libsigsegv:externals", [entry]):
            solver = spack.solver.create_solver(context=spack.context.default())
            inputs = [Spec(f"/{digest}"), Spec("m4+sigsegv")]
            with patch.object(asp.Solver, "solve_with_stats") as retry, patch.object(
                asp.Solver, "solve_in_rounds", return_value=iter([])
            ) as rounds, patch.object(
                solver, "_run_round", return_value={"status": "unsupported", "diagnostic": "late"}
            ) as run:
                solver.solve_with_stats(inputs)
                list(solver.solve_in_rounds(inputs))
                self.assertEqual(run.call_count, 2)
                self.assertEqual(run.call_args.args[0][0].dag_hash(), digest)
                self.assertIs(retry.call_args.args[0], inputs)
                self.assertIs(rounds.call_args.args[0], inputs)
                self.assertEqual(inputs[0].abstract_hash, digest)
                solver.solve_with_stats([Spec(f"m4 ^libsigsegv/{digest}")])
                self.assertIn("concrete dependency", solver.fallback_reason)
                self.assertEqual(run.call_count, 2)
            with patch.object(asp.Solver, "solve_with_stats", side_effect=AssertionError("retry")):
                with patch.object(
                    spack.binary_distribution, "BinaryCacheQuery", return_value=lambda s: []
                ):
                    with self.assertRaises(spack.spec.InvalidHashError):
                        solver.solve([Spec(f"libsigsegv@2.14/{digest}")])
                with patch.object(
                    spack.hash_lookup, "_matching_external_specs", return_value=[pin, pin]
                ):
                    with self.assertRaises(spack.spec.AmbiguousHashError):
                        solver.solve(inputs)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_named_dependencies(self):
        graph = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["graph"]
        cases = (
            ("none", ["m4 ^libsigsegv@2.14"]),
            ("minimal", ["readline ^ncurses+symlinks", "gdbm ^readline@8.2 ^ncurses@6.4~termlib"]),
        )
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False):
            for duplicates, roots in cases:
                with self.subTest(roots=roots), spack.config.CONFIG.override(
                    "concretizer:duplicates:strategy", duplicates
                ):
                    expected = reference(roots, duplicates=duplicates)
                    inputs = list(map(Spec, roots))
                    solver = spack.solver.create_solver(context=spack.context.default())
                    with patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        result = solver.solve(inputs)
                    self.assertIsNone(solver.fallback_reason)
                    self.assertEqual(
                        [s.dag_hash() for s in result.specs], [s.dag_hash() for s in expected]
                    )
                    self.assertEqual(graph(result.specs), graph(expected))
                    self.assertEqual(list(result.specs_by_input), list(map(Spec, roots)))
                    for request, root in zip(inputs, result.specs):
                        self.assertIs(result.specs_by_input[request], root)
                        self.assertTrue(root.satisfies(request))

    def test_mpi_matches_follow_the_provider_domain(self):
        roots = ["mpi", "mpi@2.3:"]

        def expand(metadata):
            ((key, allowed),) = metadata.expand("root", 0)["requires"]
            domain = metadata.domains[key]
            self.assertEqual(allowed, [i for i, s in enumerate(domain) if s.satisfies(roots[1])])
            self.assertLess(len(allowed), len(domain))
            return allowed

        first = live.Metadata(roots, ["openmpi"], None)
        before = expand(first)
        with self.assertRaises(live.DomainChanged):
            first.domain(Spec("openmpi+debug"))
        restarted = live.Metadata(roots, ["openmpi"], None, first.cache)
        restarted.recipes = first.recipes
        after = expand(restarted)
        self.assertGreater(len(after), len(before))
        with patch.object(
            restarted.domains[live.MPI][0], "satisfies", side_effect=AssertionError("rescan")
        ):
            self.assertEqual(restarted.expand("root", 0)["requires"], [(live.MPI, after)])

    def test_guard_matches_follow_the_child_domain(self):
        roots = ["netcdf-c~mpi"]
        when = Spec("^hdf5+mpi~shared")
        first = live.Metadata(roots, ["openmpi"], None)

        def restart():
            metadata = live.Metadata(roots, ["openmpi"], None, first.cache)
            metadata.recipes = first.recipes
            return metadata

        def expand(metadata, truth):
            key = metadata.domain(Spec(roots[0]))
            index = next(
                i
                for i, spec in enumerate(metadata.domains[key])
                if spec.satisfies(roots[0]) and metadata.recipes.guards[key, i].get(when) is truth
            )
            ids = dict(metadata.expand(key, index)["requires"])["builtin.hdf5"]
            domain = metadata.domains["builtin.hdf5"]
            self.assertTrue(ids)
            for i in ids:
                self.assertEqual(domain[i].satisfies("hdf5+mpi~shared"), truth)
            return ids

        before = expand(first, False)
        with self.assertRaises(live.DomainChanged):
            first.domain(Spec("hdf5~shared"))
        widened = restart()
        after = expand(widened, False)
        # Some of the old IDs now refer to static parallel HDF5 instead.
        self.assertTrue(set(before).intersection(expand(widened, True)))
        with patch.object(first.recipes, "matches", side_effect=AssertionError("guard rescan")):
            self.assertEqual(expand(restart(), False), after)

    def test_impossible_version_guards_share_one_required_child(self):
        metadata = live.Metadata(["py-libcst@=1.8.6"], None, None)
        key = metadata.domain(metadata.roots[0])
        index, node = next(
            (i, s) for i, s in enumerate(metadata.domains[key]) if s.satisfies(metadata.roots[0])
        )
        self.assertTrue(metadata.expand(key, index)["unavailable"])
        # Every surviving combination has a witness, including the two overlapping ranges.
        witnesses = [Spec(f"python@={v}") for v in ("3.9.1", "3.12.1", "3.13.1", "3.14.1")]
        for i, candidate in enumerate(metadata.domains[key]):
            if candidate is not node:
                self.assertNotIn((key, i), metadata.rejected)
                continue
            guesses = metadata.recipes.guards[key, i].items()
            self.assertEqual(
                (key, i) not in metadata.rejected,
                any(metadata.recipes.matches(child, 0, guesses) for child in witnesses),
            )

    def test_version_guards_need_an_independent_link_or_run_edge(self):
        metadata = live.Metadata(["py-libcst"], None, None)
        key = metadata.domain(metadata.roots[0])
        child = metadata.domain(Spec("python"))
        pkg = metadata.packages[key]
        # Neither a build tool nor a conditional edge establishes the required child.
        deps = {
            Spec(): {"python": SimpleNamespace(spec=Spec("python"), depflag=dt.BUILD)},
            Spec("^python@3.13"): {
                "python": SimpleNamespace(spec=Spec("python@3.13"), depflag=dt.RUN)
            },
        }
        with patch.dict(pkg.dependencies, deps, clear=True):
            metadata._reject_impossible_guards(key, 0, child)
            self.assertFalse(metadata.rejected)
            deps[Spec()]["python"].depflag = dt.RUN
            with patch.dict(metadata.recipes.providers, {"python-api": "python"}):
                metadata._reject_impossible_guards(key, 0, child)
                self.assertFalse(metadata.rejected)
            metadata._reject_impossible_guards(key, 0, child)
            self.assertTrue(metadata.rejected)

    def test_version_guards_intersect_only_active_mandatory_bounds(self):
        metadata = live.Metadata(["py-libcst@=1.8.6"], None, None)
        key = metadata.domain(metadata.roots[0])
        child = metadata.domain(Spec("python"))
        index, node = next(
            (i, s) for i, s in enumerate(metadata.domains[key]) if s.satisfies(metadata.roots[0])
        )
        deps = {
            Spec(): {"python": SimpleNamespace(spec=Spec("python@3.9,3.12,3.14"), depflag=dt.RUN)},
            Spec("@1.8:"): {
                "python": SimpleNamespace(spec=Spec("python@3.11:3.13"), depflag=dt.LINK)
            },
            Spec("@:1.7"): {"python": SimpleNamespace(spec=Spec("python@:3.9"), depflag=dt.RUN)},
        }
        with patch.dict(metadata.packages[key].dependencies, deps, clear=True):
            metadata._reject_impossible_guards(key, index, child)
        # The two active directives admit exactly the 3.12 series.
        witness = Spec("python@=3.12.1")
        for i, candidate in enumerate(metadata.domains[key]):
            if candidate is node:
                guesses = metadata.recipes.guards[key, i].items()
                self.assertEqual(
                    (key, i) not in metadata.rejected,
                    metadata.recipes.matches(witness, 0, guesses),
                )

    def test_version_guards_do_not_imply_edge_attributes(self):
        metadata = live.Metadata(["py-libcst"], None, None)
        pkg = metadata.repo.get_pkg_class("py-libcst")
        run = {"python": SimpleNamespace(spec=Spec("python"), depflag=dt.RUN)}
        version = Spec("^python@3.12")
        build = Spec("^[deptypes=build] python@3.11:")
        with patch.dict(pkg.dependencies, {Spec(): run, version: run, build: run}, clear=True):
            key = metadata.domain(metadata.roots[0])
            child = metadata.domain(Spec("python"))
            metadata._reject_impossible_guards(key, 0, child)
        # A run-only Python 3.12 satisfies the version, not the build-edge test.
        self.assertFalse(metadata.rejected)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_virtual_roots(self):
        from spack.solver import maxsat

        graph = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["graph"]
        cases = [
            (["zlib-api"], False, None),
            (["libpng", "zlib-api@1.2", "zlib-ng+compat", "zlib-api", "zlib-api"], False, None),
            (["mpi"], False, None),
            (["hdf5+mpi", "mpi@3:", "zlib-api"], True, None),
            (["zlib-api", "zlib"], True, ("zlib-api", "zlib")),
            (["mpi@4:"], False, ("mpi", "mpich")),
        ]
        for roots, partial, policy in cases:
            with self.subTest(roots=roots), contextlib.ExitStack() as stack:
                for key, value in (
                    ("reuse", False),
                    ("concretization_cache:enable", False),
                    ("duplicates:strategy", "minimal"),
                    ("unify", "when_possible" if partial else True),
                ):
                    stack.enter_context(spack.config.CONFIG.override(f"concretizer:{key}", value))
                if policy:
                    stack.enter_context(
                        spack.config.CONFIG.override(f"packages:{policy[0]}:require", [policy[1]])
                    )

                def solve(solver, specs):
                    if partial:
                        (result,) = solver.solve_in_rounds(specs)
                        return result
                    return solver.solve(specs)

                reference_solver = asp.Solver(context=spack.context.default())
                expected = solve(reference_solver, list(map(Spec, roots)))
                stack.enter_context(spack.config.CONFIG.override("concretizer:solver", "maxsat"))
                solver = spack.solver.create_solver(context=spack.context.default())
                self.assertIsInstance(solver, maxsat.Solver)
                inputs = list(map(Spec, roots))
                with patch.object(
                    asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                ), patch.object(
                    asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
                ), patch.object(
                    spack.context, "default", side_effect=AssertionError("global context")
                ):
                    actual = solve(solver, inputs)
                self.assertIsNone(solver.fallback_reason)
                self.assertFalse(actual.unsolved_specs)
                hashes = [s.dag_hash() for s in expected.specs]
                self.assertEqual([s.dag_hash() for s in actual.specs], hashes)
                self.assertEqual([actual.specs_by_input[s].dag_hash() for s in inputs], hashes)
                self.assertEqual(graph(expected.specs), graph(actual.specs))
                for request, node in zip(inputs, actual.specs):
                    self.assertFalse(request.concrete)
                    self.assertTrue(node.satisfies(request))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_virtual_root_guards(self):
        external = {"spec": "zlib@1.3", "prefix": "/opt/z"}
        cases = [
            (["c"], None),
            (["blas"], None),
            (["mpi+debug"], None),
            (["mpi target=x86_64"], None),
            (["builtin.zlib-api"], None),
            (["zlib-api", "libpng ^zlib"], None),
            (["zlib-api", "zlib"], None),
            (["mpich", "mpi", "openmpi"], None),
            (["zlib-api@1", "zlib-api@2"], None),
            (["mpi"], ("packages:mpi:prefer", ["mpich"])),
            (["mpi"], ("packages:mpi:require", [{"one_of": ["mpich", "openmpi"]}])),
            (["zlib-api"], ("packages:zlib-ng:require", "~shared")),
            (["zlib-api"], ("packages:zlib-ng:version", ["2.2.4"])),
            # Even reuse:false includes configured external providers.
            (["zlib-api"], ("packages:zlib:externals", [external])),
        ]
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            encoding, "maxsat_worker", side_effect=AssertionError("search")
        ):
            for roots, policy in cases:
                with self.subTest(roots=roots, policy=policy), contextlib.ExitStack() as stack:
                    if policy:
                        stack.enter_context(spack.config.CONFIG.override(*policy))
                    solver = spack.solver.create_solver(context=spack.context.default())
                    inputs = list(map(Spec, roots))
                    with patch.object(asp.Solver, "solve_with_stats") as fallback:
                        self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                    fallback.assert_called_once()
                    self.assertEqual(fallback.call_args.args[0], inputs)
                    self.assertIn("virtual root", solver.fallback_reason)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_virtual_root_retry(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False):
            solver = spack.solver.create_solver(context=spack.context.default())
            for roots, reason in (
                (["mpi@4:"], "outside declared domain"),
                (["zlib-api", "zlib-ng~shared"], "non-default selection"),
            ):
                with self.subTest(roots=roots), patch.object(
                    asp.Solver, "solve_with_stats"
                ) as fallback:
                    inputs = list(map(Spec, roots))
                    self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                    self.assertEqual(fallback.call_args.args[0], inputs)
                    self.assertIn(reason, solver.fallback_reason)

            inputs = list(map(Spec, ["m4+sigsegv", "zlib-api", "m4~sigsegv"]))
            with patch.object(
                asp.Solver, "solve_in_rounds", return_value=iter(["clingo"])
            ) as fallback:
                self.assertEqual(list(solver.solve_in_rounds(inputs)), ["clingo"])
                self.assertEqual(fallback.call_args.args[0], inputs)
                self.assertIn("partial coverage", solver.fallback_reason)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_named_dependency_retry(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False):
            solver = spack.solver.create_solver(context=spack.context.default())
            for roots in (
                # A matching node elsewhere is not a path from the requesting root.
                ["m4~sigsegv ^libsigsegv@2.14", "libsigsegv@2.14"],
                ["m4 ^libsigsegv@99"],
                ["readline ^ncurses+symlinks", "gdbm ^ncurses~symlinks"],
                ["readline ^ncurses termlib=invalid"],
                ["m4 ^libsigsegv %gcc"],
                ["m4 ^libsigsegv target=x86_64"],
                ["m4 ^[deptypes=build] libsigsegv"],
                ["m4++sigsegv ^libsigsegv"],
                ["m4 ^gmake"],
                ["pigz ^zlib-ng"],
            ):
                with self.subTest(roots=roots), patch.object(
                    asp.Solver, "solve_with_stats"
                ) as fallback:
                    inputs = list(map(Spec, roots))
                    self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                    fallback.assert_called_once()
                    self.assertIs(fallback.call_args.args[0], inputs)
                    self.assertEqual(fallback.call_args.args[0], list(map(Spec, roots)))
                    self.assertTrue(solver.fallback_reason)

            # Clingo can activate an optional edge absent from the native optimum.
            request = Spec("gawk ^readline@8.2")
            with spack.config.CONFIG.override("concretizer:concretization_cache:enable", False):
                (root,) = solver.solve([request]).specs
            self.assertIn("dependency path", solver.fallback_reason)
            self.assertTrue(root.satisfies(request))

            inputs = [Spec("m4 ^libsigsegv@2.14")]
            with patch.object(
                asp.Solver, "solve_in_rounds", return_value=iter(["clingo"])
            ) as retry:
                self.assertEqual(list(solver.solve_in_rounds(inputs)), ["clingo"])
                self.assertIs(retry.call_args.args[0], inputs)
            for path, value in (
                ("concretizer:reuse", True),
                ("packages:libsigsegv:externals", [{"spec": "libsigsegv@2.14", "prefix": "/opt"}]),
            ):
                with spack.config.CONFIG.override(path, value), patch.object(
                    asp.Solver, "solve_with_stats"
                ) as retry:
                    solver = spack.solver.create_solver(context=spack.context.default())
                    self.assertIs(solver.solve_with_stats(inputs), retry.return_value)
                    self.assertIs(retry.call_args.args[0], inputs)

    def test_virtual_root_result_mapping(self):
        from spack.solver.maxsat import _result

        context = spack.context.default()
        compat, zlib, incompatible = [
            spack.externals.external_spec({"spec": spec, "prefix": "/opt/z"}, repo=context.repo)
            for spec in ("zlib-ng@2.3+compat", "zlib@1.3", "zlib-ng@2.3~compat")
        ]
        request = Spec("zlib-api")
        self.assertIsNone(_result([request], {"specs": [incompatible], "cost": []}, context))
        # Both satisfy the request. Result would otherwise silently use the first.
        model = {"specs": [compat, zlib], "cost": []}
        self.assertIsNone(_result([request, Spec("zlib")], model, context))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_partial_default_features(self):
        # Reduced from the 101-root JupyterLab conflict. The Axom default
        # imposes non-default variants on a second, independently requested root.
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            inputs = [Spec("axom+mpi+umpire"), Spec("chai~mpi"), Spec("umpire")]
            (result,) = solver.solve_in_rounds(inputs)
            axom, _, umpire = result.specs
            self.assertTrue(axom.satisfies("+umpire+mpi+openmp"))
            self.assertEqual(axom["umpire"].dag_hash(), umpire.dag_hash())
            self.assertTrue(umpire.satisfies("+mpi+mpi3_shmem+openmp"))
            inputs = [Spec("axom~umpire"), Spec("chai+mpi"), Spec("umpire")]
            (result,) = solver.solve_in_rounds(inputs)
            self.assertTrue(result.specs[0].satisfies("~umpire"))
            self.assertTrue(result.specs[1].satisfies("+mpi"))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_partial_variant_imposers(self):
        with tempfile.TemporaryDirectory() as directory, spack.store.use_store(
            directory
        ), spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", True), spack.config.CONFIG.override(
            "concretizer:duplicates:strategy", "minimal"
        ), spack.config.CONFIG.override("concretizer:concretization_cache:enable", False):
            context = spack.context.default()
            solver = spack.solver.create_solver(context=context)
            # Pinning only the first guard still lets Chai and Umpire exchange
            # a weight-2 charge. The default Chai candidate has no imposing edge.
            with patch.object(encoding, "maxsat", side_effect=AssertionError("search")):
                for axom in ("axom", "axom+mpi+umpire"):
                    inputs = [Spec(axom), Spec("chai"), Spec("umpire")]
                    trial = solver._run_round(inputs, solver._cache(), {})
                    self.assertEqual(trial["status"], "unsupported")
                    self.assertIn("chai when +mpi can impose umpire+mpi", trial["diagnostic"])

            # In the other direction Chai requires the repair. No Axom pin needed.
            inputs = [Spec("axom"), Spec("chai+mpi"), Spec("umpire")]
            (expected,) = asp.Solver(context=context).solve_in_rounds(inputs)
            with patch.object(
                asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
            ):
                (actual,) = solver.solve_in_rounds(inputs)
            self.assertEqual(len(actual.specs), len(inputs))
            self.assert_variant_parity(expected.specs, actual.specs)

            # The provisional proof cannot survive deferral or a reusable donor.
            with patch.object(asp.Solver, "solve_in_rounds", return_value=iter(["clingo"])) as run:
                split = inputs + [Spec("m4+sigsegv"), Spec("m4~sigsegv")]
                self.assertEqual(list(solver.solve_in_rounds(split)), ["clingo"])
                self.assertEqual(run.call_args.args[0], split)
            with patch(
                "spack.solver.reuse._specs_from_store", return_value=[expected.specs[1]]
            ), patch.object(encoding, "maxsat", side_effect=AssertionError("search")):
                solver = spack.solver.create_solver(context=context)
                trial = solver._run_round(inputs, solver._cache(), {})
                self.assertEqual(trial["status"], "unsupported")
                self.assertIn("ambiguous partial variant choice", trial["diagnostic"])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_jupyter_variant_parity(self):
        baseline = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))
        roots = baseline["ROOTS"].copy()
        roots[roots.index("py-jupyterlab")] = "py-jupyterlab@4.6"
        roots.append("py-jsonschema~format-nongpl")

        def solve(solver):
            rounds = list(solver.solve_in_rounds([Spec(root) for root in roots]))
            self.assertEqual([len(r.specs) for r in rounds], [100, 1])
            return {str(a): s for r in rounds for a, s in r.specs_by_input.items()}

        with tempfile.TemporaryDirectory() as directory, spack.store.use_store(
            directory
        ), spack.config.CONFIG.override("concretizer:reuse", True), spack.config.CONFIG.override(
            "concretizer:duplicates:strategy", "minimal"
        ), spack.config.CONFIG.override("concretizer:concretization_cache:enable", False):
            context = spack.context.default()
            with spack.config.CONFIG.override("concretizer:solver", "maxsat"):
                solver = spack.solver.create_solver(context=spack.context.default())
                # The unpinned partial choice is not safe to publish. Check that
                # clingo receives the whole request before any optimization.
                inputs = list(map(Spec, roots))
                with patch.object(
                    encoding, "maxsat", side_effect=AssertionError("search")
                ), patch.object(
                    asp.Solver, "solve_in_rounds", return_value=iter(["clingo"])
                ) as fallback:
                    self.assertEqual(list(solver.solve_in_rounds(inputs)), ["clingo"])
                    self.assertEqual(fallback.call_args.args[0], inputs)

                # Independently check the native path on the same workload with
                # the ambiguous choices constrained, never counting fallback as parity.
                roots[roots.index("axom")] = "axom+mpi+umpire"
                roots[roots.index("chai")] = "chai+mpi"
                expected = solve(asp.Solver(context=context))
                with patch.object(
                    asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
                ):
                    actual = solve(solver)
                self.assertEqual(actual.keys(), expected.keys())
                self.assertEqual(len(actual), len(roots))
                self.assert_variant_parity(list(expected.values()), [actual[k] for k in expected])

    def assert_compiler_parity(self, requests):
        def compiler_edges(roots):
            return [
                (node.name, e.spec.name, e.spec.dag_hash(), e.depflag, e.virtuals)
                for node in spack.traverse.traverse_nodes(roots)
                for e in node.edges_to_dependencies()
                if e.spec.name in ("gcc", "llvm", "compiler-wrapper", "gcc-runtime", "glibc")
            ]

        inputs = list(map(Spec, requests))
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ):
            context = spack.context.default()
            expected = asp.Solver(context=context).solve(inputs).specs
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                actual = spack.solver.create_solver(context=context).solve(inputs).specs
        self.assert_variant_parity(expected, actual)
        self.assertCountEqual(compiler_edges(expected), compiler_edges(actual))
        self.assertEqual([s.dag_hash() for s in expected], [s.dag_hash() for s in actual])
        return actual

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_literal_root_flags(self):
        requests = [
            'm4+sigsegv cflags="-O2 -g -foo-flag foo-val -O2" cppflags=-DNDEBUG %gcc',
            'zlib-ng cflags=-Os ldflags="-Wl,-rpath -Xlinker abc"',
        ]
        inputs = list(map(Spec, requests))
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False):
            context = spack.context.default()
            expected = asp.Solver(context=context).solve(inputs).specs
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                actual = spack.solver.create_solver(context=context).solve(inputs).specs

        def flags(roots):
            return {
                node.dag_hash(): {
                    kind: [(str(f), f.flag_group, f.source, f.propagate) for f in values]
                    for kind, values in node.compiler_flags.items()
                }
                for node in spack.traverse.traverse_nodes(roots)
            }

        self.assertEqual(inputs, list(map(Spec, requests)))
        self.assertEqual([s.dag_hash() for s in actual], [s.dag_hash() for s in expected])
        self.assertEqual(flags(actual), flags(expected))
        self.assert_variant_parity(expected, actual)
        self.assertEqual(actual[0].compiler_flags["cflags"], ["-g", "-foo-flag foo-val", "-O2"])
        self.assertFalse(any(actual[0]["libsigsegv"].compiler_flags.values()))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_literal_flag_retry(self):
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
            solver = spack.solver.create_solver(context=spack.context.default())
            for requests in (
                ["m4 cflags==-g"],
                ["m4 ^libsigsegv cflags=-g"],
                ["m4 %gcc cflags=-g"],
                ["gcc cflags=-g"],
                ["m4 cflags=-O2", "m4 cflags=-Os"],
                ["m4 cflags=-O2 ^libsigsegv@2.14"],
                ["m4 cflags=-O2", "mpi"],
            ):
                with self.subTest(requests=requests), patch.object(
                    asp.Solver, "solve_with_stats"
                ) as fallback:
                    inputs = list(map(Spec, requests))
                    self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                    self.assertIn("compiler flags", solver.fallback_reason)
                    self.assertIs(fallback.call_args.args[0], inputs)
                    self.assertEqual(inputs, list(map(Spec, requests)))

            inputs = [Spec("m4 cflags=-O2")]
            with patch.object(asp.Solver, "solve_in_rounds", return_value=iter(())) as fallback:
                self.assertEqual(list(solver.solve_in_rounds(inputs)), [])
                self.assertIs(fallback.call_args.args[0], inputs)
            external = spack.externals.external_spec(
                {"spec": "m4@1.4.19", "prefix": "/opt/m4"}, repo=spack.repo.PATH
            )
            with patch.object(
                solver.selector, "reusable_specs", return_value=[external]
            ), patch.object(asp.Solver, "solve_with_stats") as fallback:
                self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                self.assertIn("fresh builds", solver.fallback_reason)
                self.assertIs(fallback.call_args.args[0], inputs)

        # A second build slot would otherwise inherit the root's literal flags.
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:duplicates:strategy", "minimal"), patch.object(
            asp.Solver, "solve_with_stats"
        ) as fallback:
            inputs = [Spec("gmake cflags=-O2"), Spec("m4")]
            solver = spack.solver.create_solver(context=spack.context.default())
            self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
            self.assertIn("duplicated build tool", solver.fallback_reason)
            self.assertIs(fallback.call_args.args[0], inputs)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_compiler_unmixing(self):
        externals = live.host_toolchain(spack.context.default())
        clang = [s.version for s in externals.get(live.CLANG, ()) if s.satisfies("cxx")]
        gcc = [s.version for s in externals.get("builtin.gcc", ()) if s.satisfies("fortran")]
        if not clang or not gcc:
            self.skipTest("requires Clang and GNU Fortran")
        with spack.config.CONFIG.override("concretizer:duplicates:strategy", "none"):
            for policy in (False, [], ["diffutils"]):
                with self.subTest(policy=policy), spack.config.CONFIG.override(
                    "concretizer:compiler_mixing", policy
                ):
                    m4, zlib = self.assert_compiler_parity([f"m4 %llvm@={min(clang)}", "zlib-ng"])
                    self.assertEqual(m4["libsigsegv"]["c"].dag_hash(), zlib["c"].dag_hash())
            with spack.config.CONFIG.override("concretizer:compiler_mixing", False):
                (root,) = self.assert_compiler_parity(
                    [f"openblas %c=llvm@={min(clang)} %fortran=gcc@={max(gcc)}"]
                )
                self.assertEqual(root["c"].name, "llvm")
                self.assertEqual(root["fortran"].name, "gcc")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_compiler_policy_guards(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "concretizer:compiler_mixing", ["libsigsegv"]
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            inputs = [Spec("m4")]
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                artifact = solver.solve(inputs).specs[0]
            external = spack.externals.external_spec(
                {"spec": "libsigsegv@2.16", "prefix": spack.paths.prefix}, repo=spack.repo.PATH
            )
            with patch.object(
                encoding, "maxsat", side_effect=AssertionError("search")
            ), patch.object(asp.Solver, "solve_with_stats") as fallback:
                solver.solve_with_stats([Spec("m4 %%gcc")])
                solver.solve_with_stats([artifact])
                for spec in (artifact, external):
                    with patch.object(solver.selector, "reusable_specs", return_value=[spec]):
                        solver.solve_with_stats(inputs)
                        with spack.config.CONFIG.override("concretizer:compiler_mixing", True):
                            solver.solve_with_stats([Spec("m4 %llvm"), Spec("zlib-ng %gcc")])
                self.assertEqual(fallback.call_count, 6)
            with patch.object(asp.Solver, "solve_in_rounds", return_value=iter(())) as fallback:
                self.assertEqual(list(solver.solve_in_rounds(inputs)), [])
                fallback.assert_called_once()

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_unified_mixed_compilers(self):
        externals = live.host_toolchain(spack.context.default())
        gcc = sorted({s.version for s in externals.get("builtin.gcc", ()) if s.satisfies("cxx")})
        clang = [s.version for s in externals.get(live.CLANG, ()) if s.satisfies("cxx")]
        if not gcc or not clang:
            self.skipTest("requires GCC and Clang")
        cases = [
            (True, ["m4 %gcc", "zlib-ng %llvm"]),
            (True, [f"m4 %gcc@={gcc[-1]}", f"zlib-ng %c,cxx=llvm@={min(clang)}"]),
            (["libsigsegv"], [f"m4 %llvm@={max(clang)}", f"libsigsegv %c=gcc@={gcc[0]}"]),
            (["m4"], [f"m4 %gcc@={gcc[len(gcc) // 2]}", f"zlib-ng %llvm@={min(clang)}"]),
            (["zlib-ng"], [f"m4 %llvm@={min(clang)}", f"zlib-ng %gcc@={gcc[-1]}"]),
        ]
        with spack.config.CONFIG.override("concretizer:duplicates:strategy", "minimal"):
            for policy, requests in cases:
                with self.subTest(requests=requests), spack.config.CONFIG.override(
                    "concretizer:compiler_mixing", policy
                ):
                    m4, other = self.assert_compiler_parity(requests)
                    self.assertNotEqual(m4["c"].name, other["c"].name)
                    if policy == ["libsigsegv"]:
                        self.assertEqual(m4["libsigsegv"].dag_hash(), other.dag_hash())
                        self.assertEqual(m4["diffutils"]["c"].name, "gcc")
                    if policy == ["m4"]:
                        self.assertEqual(m4["libsigsegv"]["c"].dag_hash(), other["c"].dag_hash())
                    if policy == ["zlib-ng"]:
                        self.assertEqual(m4["libsigsegv"]["c"].dag_hash(), m4["c"].dag_hash())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_clang_with_implicit_fortran(self):
        externals = live.host_toolchain(spack.context.default())
        clang = externals.get(live.CLANG, ())
        versions = {s.version for s in clang if s.satisfies("cxx")}
        versions.difference_update(s.version for s in clang if s.satisfies("fortran"))
        if not versions or not any(
            s.satisfies("fortran") for s in externals.get("builtin.gcc", ())
        ):
            self.skipTest("requires Clang without Flang and GNU Fortran")
        pin = f"llvm@={min(versions)}"
        config = spack.config.CONFIG
        with config.override("concretizer:duplicates:strategy", "minimal"), config.override(
            "concretizer:compiler_mixing", True
        ):
            blas, zlib = self.assert_compiler_parity([f"openblas+fortran %{pin}", "zlib-ng"])
            self.assertTrue(blas["c"].satisfies(pin))
            self.assertIs(blas["c"], zlib["c"])
            self.assertEqual(blas["fortran"].name, "gcc")
            self.assertEqual(blas["gcc-runtime"].version, blas["fortran"].version)

        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), patch.object(asp.Solver, "solve_with_stats") as fallback:
            solver = spack.solver.create_solver(context=spack.context.default())
            requests = [f"openblas+fortran %fortran={pin}", f"json-fortran %{pin}"]
            if any(s.satisfies("fortran") for s in clang):
                requests.append("openblas+fortran %llvm")
            for request in requests:
                with self.subTest(request=request):
                    inputs = [Spec(request)]
                    solver.solve_with_stats(inputs)
                    self.assertIn("unsupported fortran provider llvm", solver.fallback_reason)
                    self.assertEqual(fallback.call_args.args[0], inputs)
            with patch.object(asp.Solver, "solve_in_rounds", return_value=()) as partial:
                inputs = [Spec(f"openblas+fortran %{pin}")]
                list(solver.solve_in_rounds(inputs))
                self.assertIn("unsupported fortran provider llvm", solver.fallback_reason)
                self.assertEqual(partial.call_args.args[0], inputs)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_shared_compiler_families(self):
        externals = live.host_toolchain(spack.context.default())
        clang = [s.version for s in externals.get(live.CLANG, ()) if s.satisfies("cxx")]
        if not clang or not any(s.satisfies("cxx") for s in externals.get("builtin.gcc", ())):
            self.skipTest("requires GCC and Clang")
        pin = f"llvm@={min(clang)}"
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "concretizer:duplicates:strategy", "minimal"
        ):
            for strategy in ("minimal", "none"):
                with self.subTest(strategy=strategy), config.override(
                    "concretizer:duplicates:strategy", strategy
                ):
                    m4, zlib = self.assert_compiler_parity([f"m4 %{pin}", "zlib-ng"])
                    self.assertIs(m4["c"], zlib["c"])
            with self.subTest(mode="partial"):
                (result,) = self.assert_compiler_round_parity([f"zlib-ng %{pin}", "m4"])
                self.assertIs(result.specs[0]["c"], result.specs[1]["gmake"]["c"])
            with self.subTest(mode="both required"):
                m4, zlib, lib = self.assert_compiler_parity(
                    ["m4 %gcc", f"zlib-ng %{pin}", f"libsigsegv %{pin}"]
                )
                self.assertIs(m4["gmake"]["c"], zlib["c"])
                self.assertIs(m4["libsigsegv"], lib)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_mixed_compiler_guards(self):
        externals = live.host_toolchain(spack.context.default())
        if not externals.get(live.CLANG) or not externals.get("builtin.gcc"):
            self.skipTest("requires GCC and Clang")
        requests = [Spec("m4 %llvm"), Spec("zlib-ng %gcc")]
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False):
            for key, value in (
                ("compiler_mixing", False),
                ("compiler_mixing", []),
                ("compiler_mixing", ["libsigsegv"]),
                ("duplicates:strategy", "none"),
                ("duplicates:max_dupes:cxx", 1),
            ):
                with self.subTest(key=key, value=value), spack.config.CONFIG.override(
                    f"concretizer:{key}", value
                ), patch.object(asp.Solver, "solve_with_stats") as fallback:
                    solver = spack.solver.create_solver(context=spack.context.default())
                    solver.solve_with_stats(requests)
                    fallback.assert_called_once()
                    self.assertEqual(fallback.call_args.args[0], requests)
        gcc = sorted({s.version for s in externals["builtin.gcc"] if s.satisfies("cxx")})
        if len(gcc) > 1:
            # A single compiler slot per family cannot prove a conflict between two pins.
            roots = [f"m4 %gcc@={gcc[0]}", f"zlib-ng %gcc@={gcc[-1]}"]
            self.assertEqual(resolve(roots, duplicates="minimal")["status"], "unsupported")

    def assert_compiler_round_parity(self, requests):
        context = spack.context.default()
        inputs = list(map(Spec, requests))
        expected = list(asp.Solver(context=context).solve_in_rounds(inputs))
        with patch.object(asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")):
            actual = list(spack.solver.create_solver(context=context).solve_in_rounds(inputs))
        self.assertEqual(len(actual), len(expected))
        for left, right in zip(expected, actual):
            self.assertEqual(list(left.specs_by_input), list(right.specs_by_input))
            self.assert_variant_parity(left.specs, right.specs)
            self.assertEqual(
                [s.dag_hash() for s in left.specs], [s.dag_hash() for s in right.specs]
            )
        return actual

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_partial_compilers(self):
        externals = live.host_toolchain(spack.context.default())
        gcc = sorted({s.version for s in externals.get("builtin.gcc", ()) if s.satisfies("cxx")})
        clang = [s.version for s in externals.get(live.CLANG, ()) if s.satisfies("cxx")]
        if len(gcc) < 2:
            self.skipTest("requires two configured GCC versions")
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "concretizer:duplicates:strategy", "minimal"
        ):
            for client in ("zlib-ng %c=gcc", "m4 %gcc"):
                with self.subTest(client=client):
                    rounds = self.assert_compiler_round_parity(
                        [f"{client}@={v}" for v in (gcc[0], gcc[-1])]
                    )
                    first, second = (r.specs[0] for r in rounds)
                    self.assertCountEqual(
                        [first["c"].version, second["c"].version], [gcc[0], gcc[-1]]
                    )
                    if client.startswith("zlib-ng"):
                        self.assertEqual(first["gmake"].dag_hash(), second["gmake"].dag_hash())
            if clang:
                (result,) = self.assert_compiler_round_parity(
                    [f"m4 %gcc@={gcc[-1]}", f"zlib-ng %llvm@={clang[0]}"]
                )
                self.assertEqual(result.specs[0]["c"].name, "gcc")
                self.assertEqual(result.specs[1]["c"].name, "llvm")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_separate_compiler_versions(self):
        externals = live.host_toolchain(spack.context.default())
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "concretizer:duplicates:strategy", "minimal"
        ):
            for key in ("builtin.gcc", live.CLANG):
                with self.subTest(compiler=key):
                    family = "gcc" if key == "builtin.gcc" else "llvm"
                    hosts = externals.get(key, ())
                    versions = [s.version for s in hosts]
                    unique = sorted(
                        s.version
                        for s in hosts
                        if versions.count(s.version) == 1 and s.satisfies("cxx")
                    )
                    if len(unique) < 2:
                        self.skipTest(f"requires two unambiguous {family} releases")
                    older, newer = unique[0], unique[-1]
                    requests = [f"m4 %{family}@={older}", f"zlib-ng %{family}@={newer}"]
                    (partial,) = self.assert_compiler_round_parity(requests)
                    actual = self.assert_compiler_parity(requests)
                    context = spack.context.default()
                    self.assertEqual(
                        [s.dag_hash() for s in actual], [s.dag_hash() for s in partial.specs]
                    )
                    m4, zlib = actual
                    self.assertEqual(m4["c"].version, older)
                    self.assertEqual(zlib["c"].version, newer)
                    self.assertIs(m4["gmake"]["c"], zlib["c"])
                    if family == "gcc":
                        self.assertIs(m4["libsigsegv"]["c"], m4["c"])
                        self.assertIs(m4["gcc-runtime"], zlib["gcc-runtime"])
                        self.assertIs(m4["gcc-runtime"]["gcc"], zlib["c"])
                        (more,) = self.assert_compiler_round_parity([*requests, "libsigsegv"])
                        self.assertIs(more.specs[0]["libsigsegv"], more.specs[2])
                        blocked = [
                            Spec(f"m4@{m4.version}+sigsegv %gcc@={older}"),
                            Spec(f"libsigsegv@{more.specs[2].version} %gcc@={newer}"),
                        ]
                        with patch.object(asp.Solver, "solve_in_rounds", return_value=()) as retry:
                            solver = spack.solver.create_solver(context=context)
                            self.assertEqual(list(solver.solve_in_rounds(blocked)), [])
                            self.assertIs(retry.call_args.args[0], blocked)
                            self.assertIn("partial coverage", solver.fallback_reason)
                    else:
                        self.assertIs(m4["libsigsegv"]["c"], zlib["c"])

                    (reverse,) = self.assert_compiler_round_parity(
                        [f"m4 %{family}@={newer}", f"zlib-ng %{family}@={older}"]
                    )
                    self.assertEqual(reverse.specs[0]["libsigsegv"]["c"].version, newer)
                    inputs = list(map(Spec, requests))
                    for setting in (family, "cxx"):
                        with config.override(
                            f"concretizer:duplicates:max_dupes:{setting}", 1
                        ), patch.object(asp.Solver, "solve_in_rounds", return_value=()) as retry:
                            solver = spack.solver.create_solver(context=context)
                            self.assertEqual(list(solver.solve_in_rounds(inputs)), [])
                            self.assertIs(retry.call_args.args[0], inputs)
                            self.assertIn("compiler slots", solver.fallback_reason)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_partial_compiler_limits(self):
        externals = live.host_toolchain(spack.context.default())
        if not all(
            any(s.satisfies("cxx") for s in externals.get(key, ()))
            for key in ("builtin.gcc", live.CLANG)
        ):
            self.skipTest("requires GCC and Clang")
        config = spack.config.CONFIG
        mixed = ["m4 %gcc", "zlib-ng %llvm"]
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "concretizer:unify", "when_possible"
        ), config.override("concretizer:duplicates:strategy", "minimal"):
            for setting, value, requests in (
                ("max_dupes:c", 1, mixed),
                ("max_dupes:cxx", 1, mixed[::-1]),
                ("strategy", "none", ["m4", "zlib-ng %llvm"]),
            ):
                with self.subTest(setting=setting), config.override(
                    f"concretizer:duplicates:{setting}", value
                ):
                    actual = self.assert_compiler_round_parity(requests)
                    if setting == "strategy":
                        self.assertEqual(len(actual), 1)
                    else:
                        first, second = (r.specs[0] for r in actual)
                        self.assertEqual([first.name, second.name], ["zlib-ng", "m4"])
                        self.assertEqual(first["gmake"].dag_hash(), second["gmake"].dag_hash())
                        self.assertEqual(second["c"].name, "gcc")
                        self.assertEqual(second["gmake"]["c"].name, "llvm")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_competing_compiler_families(self):
        externals = live.host_toolchain(spack.context.default())
        gcc = [s.version for s in externals.get("builtin.gcc", ()) if s.satisfies("cxx")]
        clang = [s.version for s in externals.get(live.CLANG, ()) if s.satisfies("cxx")]
        if not gcc or not clang:
            self.skipTest("requires GCC and Clang")
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ):
            context = spack.context.default()
            for requests in (
                [f"zlib-ng %gcc@={min(gcc)}", f"zlib-ng %llvm@={min(clang)}"],
                [
                    f"m4 %gcc@={max(gcc)}",
                    f"m4 %llvm@={max(clang)}",
                    f"zlib-ng %llvm@={max(clang)}",
                ],
            ):
                with self.subTest(requests=requests):
                    inputs = list(map(Spec, requests))
                    expected = list(asp.Solver(context=context).solve_in_rounds(inputs))
                    with patch.object(
                        asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
                    ):
                        solver = spack.solver.create_solver(context=context)
                        actual = list(solver.solve_in_rounds(inputs))
                    self.assertEqual(len(actual), 2)
                    self.assertEqual(len(expected), len(actual))
                    for left, right in zip(expected, actual):
                        self.assertEqual(list(left.specs_by_input), list(right.specs_by_input))
                        self.assert_variant_parity(left.specs, right.specs)
                        for request, node in right.specs_by_input.items():
                            self.assertTrue(node.satisfies(request))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_package_rules(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "packages:m4:require", "+sigsegv"
        ), spack.config.CONFIG.override("packages:libsigsegv:conflict", ["@2.16:"]):
            expected = reference(["m4"])[0]
            solver = spack.solver.create_solver(context=spack.context.default())
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                root = solver.solve([Spec("m4")]).specs[0]
                self.assertEqual(root.dag_hash(), expected.dag_hash())
                self.assertTrue(root["libsigsegv"].satisfies("@:2.15"))
            with patch.object(asp.Solver, "solve_with_stats") as fallback:
                solver.solve_with_stats([Spec("m4~sigsegv")])
                fallback.assert_called_once()
            with spack.config.CONFIG.override(
                "packages:m4:require", [{"one_of": ["%gcc", "%llvm"]}]
            ), patch.object(asp.Solver, "solve_with_stats") as fallback:
                solver.solve_with_stats([Spec("m4")])
                fallback.assert_called_once()

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_policy_parity(self):
        cases = [
            ("m4", "m4", [{"one_of": ["~sigsegv", "+sigsegv"]}]),
            ("m4", "m4", [{"any_of": ["~sigsegv", "@:"]}]),
            ("m4", "m4", [{"one_of": ["+sigsegv", "@:"]}]),
            ("m4", "all", ["~sigsegv"]),
            ("m4", "libsigsegv", [{"any_of": ["@2.15", "@2.14:"]}]),
            ("hdf5+mpi", "mpi", [{"one_of": ["mpich", "openmpi"]}]),
            ("libpng", "zlib-api", ["zlib"]),
        ]
        for request, package, rules in cases:
            with self.subTest(package=package, rules=rules), spack.config.CONFIG.override(
                "concretizer:solver", "maxsat"
            ), spack.config.CONFIG.override(
                "concretizer:reuse", False
            ), spack.config.CONFIG.override(f"packages:{package}:require", rules):
                expected = reference([request], duplicates="minimal")
                solver = spack.solver.create_solver(context=spack.context.default())
                with patch.object(
                    asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                ):
                    actual = solver.solve([Spec(request)]).specs
                self.assert_variant_parity(expected, actual)
                self.assertEqual(expected[0].dag_hash(), actual[0].dag_hash())

    def check_native_preferences(self, request, settings, *, reuse=False):
        with contextlib.ExitStack() as stack:
            config = spack.config.CONFIG
            stack.enter_context(config.override("concretizer:solver", "maxsat"))
            stack.enter_context(config.override("concretizer:reuse", reuse))
            stack.enter_context(config.override("concretizer:concretization_cache:enable", False))
            for path, value in settings.items():
                stack.enter_context(config.override(f"packages:{path}", value))
            context = spack.context.default()
            expected = asp.Solver(context=context).solve([Spec(request)]).specs
            solver = spack.solver.create_solver(context=context)
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                result, _, stats = solver.solve_with_stats([Spec(request)])
            self.assert_variant_parity(expected, result.specs)
            self.assertEqual(result.specs[0].dag_hash(), expected[0].dag_hash())
            self.assertEqual(list(result.specs_by_input), [Spec(request)])
            return result.specs[0], stats

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_version_preferences(self):
        root, _ = self.check_native_preferences(
            "m4",
            {
                "m4:version": ["1.4.17:1.4.19", "1.4.19:"],
                "libsigsegv:version": ["2.12:2.14", "2.14:"],
            },
        )
        self.assertTrue(root.satisfies("@1.4.19 ^libsigsegv@2.14"))
        root, _ = self.check_native_preferences(
            "m4@1.4.20:",
            {
                "m4:version": ["1.4.19", "1.4.20"],
                "m4:prefer": [{"spec": "~sigsegv", "when": "@1.4.20"}],
            },
        )
        self.assertTrue(root.satisfies("@1.4.20~sigsegv"))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_strong_preferences(self):
        for settings in (
            {"m4:version": ["1.4.20"], "m4:prefer": ["@1.4.19"]},
            {"m4:prefer": [{"spec": "@1.4.19", "when": "+sigsegv"}]},
            {"m4:prefer": ["~sigsegv", "+sigsegv"]},
            {"libsigsegv:prefer": ["@9"]},
        ):
            with self.subTest(settings=settings):
                self.check_native_preferences("m4", settings)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_provider_preferences(self):
        graph = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["graph"]
        config = spack.config.CONFIG
        for request, virtual, provider in (
            ("libpng", "zlib-api", "zlib"),
            ("libpng", "zlib-api", "zlib-ng"),
            ("hdf5+mpi", "mpi", "mpich"),
            ("hdf5", "mpi", "openmpi"),
        ):
            with self.subTest(request=request, provider=provider), config.override(
                "concretizer:reuse", False
            ), config.override("concretizer:unify", True), config.override(
                "concretizer:concretization_cache:enable", False
            ), config.override(f"packages:{virtual}:prefer", [provider]):
                context = spack.context.default()
                with config.override("concretizer:solver", "clingo"):
                    expected = spack.solver.create_solver(context=context).solve([Spec(request)])
                inputs = [Spec(request)]
                with config.override("concretizer:solver", "maxsat"), patch.object(
                    asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                ):
                    solver = spack.solver.create_solver(context=context)
                    actual = solver.solve(inputs)
                self.assertIsNone(solver.fallback_reason)
                root = actual.specs_by_input[inputs[0]]
                self.assertEqual(root[virtual].name, provider)
                self.assertEqual(root.dag_hash(), expected.specs[0].dag_hash())
                self.assertEqual(graph(actual.specs), graph(expected.specs))
                self.assert_variant_parity(expected.specs, actual.specs)
                self.assertEqual(inputs, [Spec(request)])

                # A selector may still offer an environment artifact with reuse disabled.
                if provider == "zlib":
                    offered = solver.selector.reusable_specs
                    with patch.object(
                        solver.selector,
                        "reusable_specs",
                        side_effect=lambda *a, **kw: [*offered(*a, **kw), root],
                    ), patch.object(asp.Solver, "solve_with_stats") as fallback:
                        self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                        self.assertIs(fallback.call_args.args[0], inputs)
                        self.assertIn("reuse", solver.fallback_reason)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_provider_preference_retry(self):
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("packages:zlib-api:prefer", ["zlib"]):
            for roots, path, value in (
                (["libpng", "zlib-ng"], "concretizer:unify", True),
                (["libpng"], "concretizer:unify", False),
                (["libpng"], "concretizer:reuse", True),
                (["m4"], "concretizer:unify", True),
                (["libpng ^zlib-ng"], "concretizer:unify", True),
                (["libpng"], "packages:zlib:prefer", ["@9"]),
                (["libpng"], "packages:zlib-api:require", ["zlib-ng"]),
                (["libpng"], "packages:all:providers:zlib-api", ["zlib", "zlib"]),
                (["libpng"], "packages:zlib:externals", [{"spec": "zlib@1.3", "prefix": "/z"}]),
                (["libpng"], "packages:zlib:buildable", False),
            ):
                with self.subTest(roots=roots, path=path), config.override(
                    path, value
                ), patch.object(asp.Solver, "solve_with_stats") as fallback:
                    solver = spack.solver.create_solver(context=spack.context.default())
                    inputs = list(map(Spec, roots))
                    self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                    fallback.assert_called_once()
                    self.assertIs(fallback.call_args.args[0], inputs)
                    self.assertEqual(inputs, list(map(Spec, roots)))
                    self.assertTrue(solver.fallback_reason)
                    if path == "packages:zlib:buildable":
                        self.assertIn("nonzero virtual preference", solver.fallback_reason)
            inputs = [Spec("libpng")]
            with patch.object(asp.Solver, "solve_in_rounds", return_value=iter([])) as fallback:
                solver = spack.solver.create_solver(context=spack.context.default())
                self.assertEqual(list(solver.solve_in_rounds(inputs)), [])
                self.assertIs(fallback.call_args.args[0], inputs)
            # A preference is not a pin: the unrestricted retry can use zlib-ng.
            with config.override("packages:zlib:buildable", False), config.override(
                "concretizer:concretization_cache:enable", False
            ):
                solver = spack.solver.create_solver(context=spack.context.default())
                (root,) = solver.solve(inputs).specs
                self.assertIn("nonzero virtual preference", solver.fallback_reason)
                self.assertEqual(root["zlib-api"].name, "zlib-ng")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_preference_fallback(self):
        for path, value in (
            ("m4:version", ["999"]),
            ("m4:prefer", ["%gcc"]),
            ("hdf5:prefer", ["+subfiling"]),
            ("mpi:prefer", ["mpich", "openmpi"]),
            ("mpi:prefer", ["mpich@4:"]),
            ("mpi:prefer", [{"spec": "mpich", "when": "@3:"}]),
            ("c:prefer", ["gcc"]),
            ("mpi:variants", "~sigsegv"),
            ("m4:variants", "sigsegv=invalid"),
        ):
            with self.subTest(path=path), spack.config.CONFIG.override(
                "concretizer:solver", "maxsat"
            ), spack.config.CONFIG.override(
                "concretizer:reuse", False
            ), spack.config.CONFIG.override(f"packages:{path}", value), patch.object(
                asp.Solver, "solve_with_stats"
            ) as fallback:
                solver = spack.solver.create_solver(context=spack.context.default())
                inputs = [Spec("hdf5+mpi" if path.startswith("mpi:") else "m4")]
                solver.solve_with_stats(inputs)
                fallback.assert_called_once()
                self.assertIs(fallback.call_args.args[0], inputs)

    def test_native_variant_metadata(self):
        with spack.config.CONFIG.override(
            "packages:hdf5:variants", ["+cxx", "cxxstd=17", "+subfiling"]
        ):
            cache = live.RecipeCache()
            cache.read_package_rules()
            metadata = live.Metadata(["hdf5~cxx"], None, None, cache)
            key = metadata.domain(metadata.roots[0])
            for i, node in enumerate(metadata.domains[key]):
                if node.satisfies("+cxx"):
                    self.assertTrue(node.satisfies("cxxstd=17"))
                else:
                    self.assertNotIn("cxxstd", node.variants)
                    # The recipe's first value still has weight one, not two.
                    self.assertIn(
                        (("cxx", False), 1, False), metadata.recipes.changed_variants[key, i]
                    )
                self.assertEqual(node.satisfies("+subfiling"), node.satisfies("@1.14:+mpi"))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_variant_preferences(self):
        for request, settings in (
            ("m4", {"m4:variants": "~sigsegv"}),
            ("m4+sigsegv", {"all:variants": ["~sigsegv", "libs=static"]}),
            ("m4", {"m4:variants": "~sigsegv", "m4:prefer": ["+sigsegv"]}),
            ("bzip2", {"all:variants": "~shared +pic", "bzip2:variants": ["+debug"]}),
            ("libiconv libs=static", {"libiconv:variants": "libs=shared"}),
            ("libiconv libs:=shared", {"libiconv:variants": "libs=static"}),
            ("libpng", {"libpng:variants": "+stdio build_type=Debug"}),
        ):
            with self.subTest(request=request, settings=settings):
                self.check_native_preferences(request, settings)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_reused_preferences(self):
        artifact = reference(["m4@1.4.19~sigsegv"])[0]
        settings = {"m4:variants": "+sigsegv", "m4:version": ["1.4.20"]}
        with patch("spack.solver.reuse._specs_from_store", return_value=[artifact]):
            root, stats = self.check_native_preferences("m4", settings, reuse=True)
            self.assertEqual(root.dag_hash(), artifact.dag_hash())
            self.assertIn(root.dag_hash(), stats["reused_hashes"])
            settings["m4:prefer"] = ["+sigsegv"]
            root, _ = self.check_native_preferences("m4", settings, reuse=True)
            self.assertTrue(root.satisfies("@1.4.20+sigsegv"))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_reuse_preference_priorities(self):
        static = reference(["libiconv@1.17 libs:=static"])[0]
        shared = reference(["libiconv@1.18 libs:=shared"])[0]
        settings = {"libiconv:variants": "libs=static", "libiconv:version": ["1.18"]}
        with patch("spack.solver.reuse._specs_from_store", return_value=[shared, static]):
            # Releases come first at roots, but variants come first on dependencies.
            for request, expected in (("libiconv", shared), ("m4", static)):
                with self.subTest(request=request):
                    root, stats = self.check_native_preferences(request, settings, reuse=True)
                    (chosen,) = [node for node in root.traverse() if node.name == "libiconv"]
                    self.assertEqual(chosen.dag_hash(), expected.dag_hash())
                    self.assertIn(expected.dag_hash(), stats["reused_hashes"])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_reused_variant_parity(self):
        artifact = reference(["m4~sigsegv"])[0]
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", True), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ), patch("spack.solver.reuse._specs_from_store", return_value=[artifact]):
            context = spack.context.default()
            expected = asp.Solver(context=context).solve([Spec("m4")]).specs
            solver = spack.solver.create_solver(context=context)
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                result, _, stats = solver.solve_with_stats([Spec("m4")])
            self.assertIn(artifact.dag_hash(), stats["reused_hashes"])
            self.assert_variant_parity(expected, result.specs)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_diagnostics(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False):
            solver = spack.solver.create_solver(context=spack.context.default())
            inputs = [Spec("m4")]
            with patch.object(asp.Solver, "solve_with_stats") as fallback:
                solver.solve_with_stats(inputs, out=io.StringIO(), setup_only=True)
                fallback.assert_called_once()
                self.assertIn("ASP", solver.fallback_reason)

            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ), patch.object(
                asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
            ), contextlib.redirect_stdout(io.StringIO()) as output:
                result, timer, stats = solver.solve_with_stats(inputs, timers=True, stats=True)
                self.assertIsNone(solver.fallback_reason)
                self.assertGreater(timer.duration("maxsat"), 0)
                self.assertGreater(stats["ipc_bytes"], 0)
                self.assertGreater(stats["worker_s"]["optimize_s"], 0)
                (partial,) = solver.solve_in_rounds(inputs, stats=True)
                self.assertEqual(result.specs, partial.specs)
                self.assertIn("validate", output.getvalue())
                self.assertEqual(output.getvalue().count("MaxSAT statistics:"), 2)

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_metadata_trace(self):
        config = spack.config.CONFIG
        inputs = [Spec("netcdf-c~shared")]
        with tempfile.TemporaryDirectory() as tmp, config.override(
            "concretizer:solver", "maxsat"
        ), config.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ):
            path = pathlib.Path(tmp) / "trace"
            solver = spack.solver.create_solver(context=spack.context.default())
            expected = solver.solve(inputs).specs
            with contextlib.redirect_stderr(io.StringIO()) as progress, trace.capture(
                str(path), dump_inputs=False, config=config, specs=inputs
            ):
                result, _, stats = solver.solve_with_stats(inputs)
            self.assertEqual(result.specs, expected)
            log = (path / "events.jsonl").read_text()
            self.assertNotIn("netcdf", log + progress.getvalue())
            self.assertEqual(list(path.iterdir()), [path / "events.jsonl"])
            phases = [json.loads(line)["phase"] for line in log.splitlines()]
            self.assertLess(phases.index("maxsat.inventory"), phases.index("maxsat.start"))
            self.assertLess(phases.index("maxsat.expand"), phases.index("maxsat.request"))
            self.assertGreater(stats["restarts"], 0)
            self.assertEqual(phases.count("maxsat.restart"), stats["restarts"])
            self.assertEqual(phases.count("maxsat.prepare-request"), stats["rounds"])
            for i, phase in enumerate(phases):
                if phase == "maxsat.request":
                    self.assertEqual(phases[i - 1], "maxsat.prepare-request")
                elif phase == "maxsat.restart":
                    self.assertEqual(phases[i + 1], "maxsat.expand")
            self.assertEqual(
                phases[-5:],
                [
                    "maxsat.reconstruct",
                    "maxsat.hash",
                    "maxsat.check-graph",
                    "maxsat.validate",
                    "complete",
                ],
            )

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_round_trace_retry(self):
        settings = {
            "unify": "when_possible",
            "solver": "maxsat",
            "reuse": False,
            "concretization_cache": {"enable": False},
        }
        with tempfile.TemporaryDirectory() as tmp, spack.config.CONFIG.override(
            "concretizer", settings
        ):
            env = ev.create_in_dir(tmp, with_view=False)
            env.add("m4~sigsegv")
            env.concretize()
            # MaxSAT can cover the locked root, but must retry both roots on the next failure.
            env.add("fftw+mpi precision:=quad")
            env.write()
            lock = pathlib.Path(env.lock_path)
            previous = lock.read_bytes()
            path = pathlib.Path(tmp) / "trace"
            with ev.Environment(tmp), self.assertRaises(asp.UnsatisfiableSpecError):
                SpackCommand("concretize")("--quiet", "--trace-dir", str(path))
            self.assertEqual(lock.read_bytes(), previous)
            log = (path / "events.jsonl").read_text()
            self.assertNotIn("fftw", log)
            events = [json.loads(line) for line in log.splitlines()]
            phases = [e["phase"] for e in events]
            self.assertLess(phases.index("maxsat.validate"), phases.index("maxsat.retry-clingo"))
            self.assertLess(phases.index("maxsat.retry-clingo"), phases.index("clingo.setup"))
            for phase, key in (("maxsat.expand", "frontier"), ("maxsat.request", "frame")):
                first = [e["session"] for e in events if e["phase"] == phase and e[key] == 1]
                self.assertEqual(first, [1, 2])
            self.assertEqual([e["roots"] for e in events if e["phase"] == "clingo.setup"], [2, 1])
            controls = [e["session"] for e in events if e["phase"] == "clingo.start"]
            self.assertEqual(controls, [3, 4])
            self.assertEqual(phases[-1], "aborted")

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_interrupt_during_expansion(self):
        config = spack.config.CONFIG
        inputs = [Spec("m4+sigsegv")]
        expand = live.Metadata.expand

        def interrupt(metadata, key, index):
            if key == "root":
                return expand(metadata, key, index)
            event = json.loads((path / "events.jsonl").read_text().splitlines()[-1])
            self.assertEqual(event["phase"], "maxsat.expand")
            self.assertEqual(event["frames"], 1)
            frontier = worker / f"frontier-{event['frontier']:06d}.json"
            pending = json.loads(frontier.read_text())
            self.assertEqual(pending[0], [key, index])
            self.assertEqual(len(pending), event["pending"])
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp, config.override(
            "concretizer:solver", "maxsat"
        ), config.override("concretizer:reuse", False), patch.object(
            live.Metadata, "expand", interrupt
        ):
            path = pathlib.Path(tmp) / "trace"
            worker = path / "maxsat-0001"
            solver = spack.solver.create_solver(context=spack.context.default())
            with self.assertRaises(KeyboardInterrupt), contextlib.redirect_stderr(
                io.StringIO()
            ), trace.capture(str(path), dump_inputs=True, config=config, specs=inputs):
                solver.solve(inputs)
            log = (path / "events.jsonl").read_text()
            self.assertNotIn("sigsegv", log)
            self.assertEqual(json.loads(log.splitlines()[-1])["phase"], "interrupted")
            self.assertEqual(list(worker.glob("*.jsonl")), [worker / "000001.jsonl"])
            self.assertTrue(all(not p.stat().st_mode & 0o077 for p in path.rglob("*")))
            self.assertIsNone(trace.active.get())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_deadline_and_interrupt(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:timeout", 1), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            workers = []

            def block(*args, worker, **kwargs):
                workers.append(worker)
                try:
                    worker.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.fail("deadline did not stop the worker")
                raise failure

            for failure in (subprocess.SubprocessError("stopped"), live.Unsupported("late")):
                with patch.object(live, "exchange_snapshots", side_effect=block):
                    with self.assertRaisesRegex(asp.UnsatisfiableSpecError, "taking more than 1"):
                        solver.solve([Spec("m4")])
                self.assertIsNotNone(workers[-1].returncode)

            def interrupt(*args, worker, **kwargs):
                workers.append(worker)
                raise KeyboardInterrupt

            with patch.object(live, "exchange_snapshots", side_effect=interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    solver.solve([Spec("m4")])
            self.assertIsNotNone(workers[-1].returncode)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_proven_conflict(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ), patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
            solver = spack.solver.create_solver(context=spack.context.default())
            for parent in ("netcdf-c+mpi", "h5bench"):
                with self.subTest(parent=parent), self.assertRaises(
                    asp.UnsatisfiableSpecError
                ) as raised:
                    solver.solve([Spec(parent), Spec("m4"), Spec("hdf5~mpi")])
                message = str(raised.exception)
                self.assertIn(parent, message)
                self.assertIn("hdf5~mpi", message)
                self.assertIn("+mpi", message)
                self.assertNotIn("m4", message)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_shared_dependency_conflicts(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ), patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
            solver = spack.solver.create_solver(context=spack.context.default())
            for roots in (
                ["libsplash~mpi", "netcdf-c+mpi"],
                ["netcdf-c+mpi", "libsplash~mpi"],
                ["m4~sigsegv", "m4+sigsegv"],
                ["m4@1.4.17", "m4@1.4.19"],
                ["ncurses abi=5", "ncurses abi=6"],
                ["hdf5+cxx cxxstd=11", "hdf5+cxx cxxstd=17"],
                ["cuda@11.3", "ncurses abi=6"],
            ):
                with self.subTest(roots=roots):
                    with self.assertRaises(asp.UnsatisfiableSpecError) as raised:
                        solver.solve([Spec("gzip"), *map(Spec, roots)])
                    message = str(raised.exception)
                    for root in roots:
                        self.assertIn(f"'{root}' was requested explicitly", message)
                    self.assertNotIn("gzip", message)
                    if "libsplash~mpi" in roots:
                        self.assertIn(
                            "'libsplash~mpi' requires 'hdf5@1.8.6:~mpi' when ~mpi", message
                        )
                        self.assertIn("'netcdf-c+mpi' requires 'hdf5+mpi' when +mpi", message)
                    if "cuda@11.3" in roots:
                        self.assertIn("'cuda@11.3' requires 'ncurses abi=5' when @:11.3", message)

        # An unpinned guard can be turned off. A reused parent can lack the edge.
        roots = ["libsplash~mpi", "netcdf-c+mpi"]
        historical = spack.externals.external_spec(
            {"spec": "netcdf-c@4.9.2+mpi", "prefix": "/opt/netcdf-c"}, repo=spack.repo.PATH
        )
        self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([historical]))
        self.assertIsNone(live.Metadata(roots, None, None, partial=True).proven_root_conflict([]))
        roots[0] = "libsplash"
        self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([]))

    def test_scalar_proof_boundaries(self):
        for roots in (
            ["ncurses abi=5", "ncurses abi:=5"],
            ["ncurses abi=5", "ncurses abi=*"],
            ["ncurses abi=5", "ncurses abi=4"],
            ["ncurses abi=5", "ncurses abi=5,6"],
            ["cuda", "ncurses abi=6"],
            ["hdf5 cxxstd=11", "hdf5 cxxstd=17"],
            ["icu4c cxxstd=11", "icu4c cxxstd=14"],
            ["openblas symbol_suffix=s", "openblas symbol_suffix=t"],
            ["fftw precision=float", "fftw precision=double"],
        ):
            with self.subTest(roots=roots):
                self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([]))

        roots = ["ncurses abi=5", "ncurses abi=6"]
        self.assertIsNone(live.Metadata(roots, None, None, partial=True).proven_root_conflict([]))
        # A previous recipe could have allowed both values at once.
        historical = spack.externals.external_spec(
            {"spec": "ncurses@6.4", "prefix": "/opt/ncurses"}, repo=spack.repo.PATH
        )
        historical.variants.set(
            spack.variant.VariantValue(spack.variant.VariantType.MULTI, "abi", ("5", "6"))
        )
        self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([historical]))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_exact_set_conflicts(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ), patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
            solver = spack.solver.create_solver(context=spack.context.default())
            exact = "fftw precision:=double"
            for other in (
                "fftw precision:=float",
                "fftw precision:=double,float",
                "fftw precision=float",
                "fftw precision=double,float",
                "libemos",
            ):
                for roots in ([exact, other], [other, exact]):
                    with self.subTest(roots=roots), self.assertRaises(
                        asp.UnsatisfiableSpecError
                    ) as raised:
                        solver.solve([Spec("m4"), *map(Spec, roots)])
                    message = str(raised.exception)
                    self.assertIn("extra value float", message)
                    self.assertEqual(
                        "extra value double" in message, other == "fftw precision:=float"
                    )
                    for root in roots:
                        self.assertIn(f"'{root}' was requested explicitly", message)
                    if other == "libemos":
                        self.assertIn("'libemos' requires 'fftw precision=double,float'", message)
                    self.assertNotIn("m4", message)

    def test_exact_set_proof_boundaries(self):
        for left, right in (
            (":=double,float", ":=float,double"),
            (":=double,float", "=double"),
            (":=double", "=*"),
            ("=double", "=float"),
            (":=double", ":=invalid"),
            (":=double", "=float,invalid"),
        ):
            pair = [f"fftw precision{suffix}" for suffix in (left, right)]
            for roots in (pair, pair[::-1]):
                with self.subTest(roots=roots):
                    self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([]))

        for roots in (
            ["petsc amdgpu_target:=gfx701", "petsc amdgpu_target:=gfx801"],
            ["amrex dimensions:=2", "amrex dimensions:=3"],
            ["axom components:=none", "axom components:=all"],
        ):
            with self.subTest(roots=roots):
                self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([]))

        roots = ["fftw precision:=double", "libemos"]
        self.assertIsNone(live.Metadata(roots, None, None, partial=True).proven_root_conflict([]))
        for name in ("libemos", "fftw"):
            old = spack.externals.external_spec(
                {"spec": f"{name}@1", "prefix": "/opt/old"}, repo=spack.repo.PATH
            )
            self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([old]))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_proof_preserves_input_validation(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            encoding, "maxsat_worker", side_effect=AssertionError("search")
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            for roots, error in (
                (["hdf5~mpi", "netcdf-c+mpi", "m4+unknown"], spack.variant.UnknownVariantError),
                (["fftw+mpi precision:=quad", "m4+unknown"], spack.variant.UnknownVariantError),
                (
                    ["pfft", "fftw precision:=quad", "m4+unknown"],
                    spack.variant.UnknownVariantError,
                ),
                (
                    ["fftw precision:=double", "libemos", "fftw precision=invalid"],
                    spack.variant.InvalidVariantValueError,
                ),
            ):
                with self.subTest(roots=roots), self.assertRaises(error):
                    solver.solve(list(map(Spec, roots)))
                self.assertIn("validation", solver.fallback_reason)

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_preserves_version_validation(self):
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), patch.object(
            encoding, "maxsat_worker", side_effect=AssertionError("worker")
        ), patch.object(
            asp.PyclingoDriver, "_run_clingo", side_effect=AssertionError("search")
        ), patch.dict(os.environ):
            solver = spack.solver.create_solver(context=spack.context.default())

            def check(roots, error, reason="version validation"):
                with self.subTest(roots=roots):
                    with self.assertRaises(error) as stock:
                        reference(roots, duplicates="minimal")
                    with self.assertRaises(error) as native:
                        solver.solve(list(map(Spec, roots)))
                    self.assertIs(type(native.exception), type(stock.exception))
                    self.assertEqual(str(native.exception), str(stock.exception))
                    self.assertIn(reason, solver.fallback_reason)

            os.environ.pop("SPACK_CONCRETIZER_REQUIRE_CHECKSUM", None)
            check(["fftw+mpi precision:=quad", "m4@99"], asp.InvalidVersionError)
            check(["m4@99"], asp.InvalidVersionError)
            with config.override("packages:m4:require", ["@99"]):
                check(["m4", "fftw+mpi precision:=quad"], spack.error.ConfigError)
            # Stock also checks possible dependencies and every member of a choice.
            with config.override("packages:libsigsegv:require", [{"any_of": ["@2", "@99"]}]):
                check(["m4~sigsegv"], spack.error.ConfigError)
            with config.override("packages:libsigsegv:version", ["2", "99"]):
                check(["m4~sigsegv"], spack.error.ConfigError, "preference")
            pkg = spack.repo.PATH.get_pkg_class("m4")
            options = (Spec("@1.4.20+unknown"), Spec("@1.4.21"))
            for guard in (Spec(), Spec("~sigsegv")):
                with patch.object(pkg, "requirements", {guard: [(options, "one_of", None)]}):
                    check(["fftw+mpi precision:=quad", "m4+sigsegv"], RuntimeError)
            os.environ["SPACK_CONCRETIZER_REQUIRE_CHECKSUM"] = ""
            check(["hdf5~mpi", "netcdf-c+mpi", "m4@=99"], asp.UnsatisfiableSpecError)
            check(["cmake@master", "fftw+mpi precision:=quad"], asp.InvalidVersionError)
            check(["lwm2@=torus"], asp.UnsatisfiableSpecError)
            check(["lwm2"], asp.InvalidVersionError)
            check(["fftw+mpi precision:=quad", "lwm2"], asp.InvalidVersionError)
            with config.override("packages:cmake:version", ["master"]):
                check(["cmake", "fftw+mpi precision:=quad"], spack.error.ConfigError, "preference")
            with config.override("packages:lwm2:version", ["torus"]):
                check(["lwm2"], spack.error.ConfigError, "preference")
            dep = spack.repo.PATH.get_pkg_class("libsigsegv")
            with patch.dict(dep.versions, {Spec("@=2.16").version: {"revision": "moving"}}):
                check(["m4 ^libsigsegv@=2.16"], asp.UnsatisfiableSpecError)
                check(["m4 ^libsigsegv@2.16"], asp.InvalidVersionError)
                with config.override("packages:libsigsegv:require", ["@2.16"]):
                    check(["m4"], spack.error.ConfigError)

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_checksum_dependencies(self):
        pkg = spack.repo.PATH.get_pkg_class("libsigsegv")
        preferred = spack.package_base.sort_by_pkg_preference(pkg.versions, pkg=pkg)[0]
        with patch.dict(pkg.versions, {preferred: {"revision": "moving"}}), patch.dict(
            os.environ, {"SPACK_CONCRETIZER_REQUIRE_CHECKSUM": ""}
        ):
            root, _ = self.check_native_preferences("m4+sigsegv", {})
            self.assertNotEqual(root["libsigsegv"].version, preferred)
            with patch.object(pkg, "has_code", False):
                root, _ = self.check_native_preferences("m4+sigsegv", {})
                self.assertEqual(root["libsigsegv"].version, preferred)
            del os.environ["SPACK_CONCRETIZER_REQUIRE_CHECKSUM"]
            root, _ = self.check_native_preferences("m4+sigsegv", {})
            self.assertEqual(root["libsigsegv"].version, preferred)

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_version_policy_retry(self):
        config = spack.config.CONFIG
        pkg = spack.repo.PATH.get_pkg_class("m4")
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), patch.dict(
            os.environ
        ):
            os.environ.pop("SPACK_CONCRETIZER_REQUIRE_CHECKSUM", None)

            def check(request, constraint, reason="version validation"):
                expected = reference([request], duplicates="minimal")
                solver = spack.solver.create_solver(context=spack.context.default())
                actual = solver.solve([Spec(request)]).specs
                self.assertIn(reason, solver.fallback_reason)
                self.assert_variant_parity(expected, actual)
                self.assertEqual(expected[0].dag_hash(), actual[0].dag_hash())
                self.assertTrue(actual[0].satisfies(constraint))

            # Stock never parses preferences on an unrelated package.
            with config.override("packages:lwm2:version", ["1?"]):
                check("m4~sigsegv", "~sigsegv", "preference")
            # Only stock can add the first member to the version inventory.
            with config.override(
                "packages:m4:require", [{"one_of": ["@=1.4.22~sigsegv", "@1.4.21+sigsegv"]}]
            ):
                check("m4", "~sigsegv")
            # Recipe order outranks release order. A guard can also be disabled
            # to keep a newer release rather than downgrading with the default.
            options = (Spec("@1.4.20~sigsegv"), Spec("@1.4.21+sigsegv"))
            with patch.object(pkg, "requirements", {Spec(): [(options, "one_of", None)]}):
                check("m4", "~sigsegv")
            dep = spack.repo.PATH.get_pkg_class("libsigsegv")
            options = (Spec("@2.15"), Spec("@2.16"))
            with patch.object(dep, "requirements", {Spec(): [(options, "one_of", None)]}):
                check("m4+sigsegv", "^libsigsegv@2.15")
            os.environ["SPACK_CONCRETIZER_REQUIRE_CHECKSUM"] = ""
            rules = {Spec("+sigsegv"): [((Spec("@1.4.19"),), "one_of", None)]}
            with patch.dict(
                pkg.versions, {Spec("@=1.4.21").version: {"revision": "moving"}}
            ), patch.object(pkg, "requirements", rules):
                check("m4", "~sigsegv")

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_proof_with_available_versions(self):
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ), patch.object(
            encoding, "maxsat_worker", side_effect=AssertionError("search")
        ), patch.dict(os.environ):
            solver = spack.solver.create_solver(context=spack.context.default())
            os.environ.pop("SPACK_CONCRETIZER_REQUIRE_CHECKSUM", None)
            with self.assertRaisesRegex(
                asp.UnsatisfiableSpecError, "conflicting values for 'hdf5'"
            ):
                solver.solve([Spec("hdf5~mpi"), Spec("netcdf-c+mpi"), Spec("m4@=99")])
            os.environ["SPACK_CONCRETIZER_REQUIRE_CHECKSUM"] = ""
            for root in ("m4@1.4", "m4@=1.4.20"):
                with self.subTest(root=root), self.assertRaisesRegex(
                    asp.UnsatisfiableSpecError, "Quad precision is not supported in MPI"
                ):
                    solver.solve([Spec("fftw+mpi precision:=quad"), Spec(root)])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_invalid_variants_before_search(self):
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
            solver = spack.solver.create_solver(context=spack.context.default())
            for root, error in (
                ("hdf5 mpi=neither", spack.variant.InvalidVariantValueError),
                ("hdf5 mpi=yes,no", spack.variant.MultipleValuesInExclusiveVariantError),
                ("fftw precision=invalid", spack.variant.InvalidVariantValueError),
                ("m4+unknown", spack.variant.UnknownVariantError),
            ):
                with self.subTest(root=root):
                    with self.assertRaises(error) as stock:
                        reference([root], duplicates="minimal")
                    with self.assertRaises(error) as native:
                        solver.solve([Spec(root)])
                    self.assertEqual(str(native.exception), str(stock.exception))
            with self.assertRaisesRegex(spack.variant.InvalidVariantValueError, "neither"):
                list(solver.solve_in_rounds([Spec("m4"), Spec("hdf5 mpi=neither")]))

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_wildcard_variants(self):
        self.compare_graph(["m4 sigsegv=*"])
        with patch.object(encoding, "maxsat", side_effect=AssertionError("search")):
            trial = resolve(["hdf5~mpi subfiling=*"])
        self.assertEqual(trial["status"], "unsupported")
        self.assertIn("wildcard on conditional variant subfiling", trial["diagnostic"])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_explicit_recipe_conflict(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ), patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
            solver = spack.solver.create_solver(context=spack.context.default())
            for roots in (
                ["fftw+mpi precision:=quad"],
                ["fftw+mpi precision=quad"],
                ["fftw@=3.3.10+mpi precision:=quad"],
                ["m4", "fftw+mpi precision:=double,quad"],
            ):
                with self.subTest(roots=roots):
                    with self.assertRaises(asp.UnsatisfiableSpecError) as raised:
                        solver.solve(list(map(Spec, roots)))
                    message = str(raised.exception)
                    self.assertIn("fftw: Quad precision is not supported in MPI", message)
                    self.assertIn(f"'{roots[-1]}' was requested explicitly", message)
                    self.assertIn("'fftw' conflicts with 'precision=quad' when '+mpi'", message)
                    self.assertNotIn("m4", message)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_split_recipe_conflict(self):
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ), patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
            solver = spack.solver.create_solver(context=spack.context.default())
            for quad, imposed, extra in (
                ("fftw precision:=quad", "fftw+mpi", ["m4"]),
                ("fftw precision:=quad", "pfft", ["m4"]),
                ("fftw precision:=quad", "fftw@=3.3.10+mpi", []),
                ("fftw@=3.3.10 precision:=quad", "pfft", []),
            ):
                pair = [quad, imposed]
                for roots in (pair, pair[::-1]):
                    with self.subTest(roots=roots):
                        with self.assertRaises(asp.UnsatisfiableSpecError) as raised:
                            solver.solve(list(map(Spec, extra + roots)))
                        message = str(raised.exception)
                        self.assertIn("fftw: Quad precision is not supported in MPI", message)
                        self.assertIn(
                            "'fftw' conflicts with 'precision=quad' when '+mpi'", message
                        )
                        for root in roots:
                            self.assertIn(f"'{root}' was requested explicitly", message)
                        if imposed == "pfft":
                            self.assertIn("'pfft' requires 'fftw+mpi+pfft_patches'", message)
                            self.assertNotIn("'fftw+mpi+pfft_patches' was requested", message)
                        self.assertNotIn("m4", message)

    def test_exact_release_proof_boundaries(self):
        root = "fftw@=3.3.10+mpi precision:=quad"
        split = ["fftw@=3.3.10 precision:=quad", "pfft"]
        config = spack.config.CONFIG
        with config.override("concretizer:reuse", False):
            for roots in (
                ["fftw@3.3.10+mpi precision:=quad"],
                ["fftw@3.3.9:3.3.10+mpi precision:=quad"],
                ["fftw@=3.3.9,=3.3.10+mpi precision:=quad"],
                ["fftw@=99+mpi precision:=quad"],
                ["fftw@=3-3-10+mpi precision:=quad"],
                ["fftw@=2.1.5+mpi precision:=quad"],
                ["fftw@=2.1.5 precision:=quad", "pfft"],
                ["fftw@=3.3.10+mpi precision:=double,float"],
                ["fftw@=3.3.10+mpi precision=quad,invalid"],
                [root + " target=x86_64"],
                [root + " %gcc"],
                [root, "m4@999:"],
                [root, "mpi"],
                [split[0], "pfft target=x86_64"],
                [split[0], "fftw@=3.3.10+mpi"],
            ):
                with self.subTest(roots=roots):
                    self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([]))

            partial = live.Metadata(split, None, None, partial=True)
            self.assertIsNone(partial.proven_root_conflict([]))
            for name in ("fftw", "pfft"):
                metadata = live.Metadata(split, None, None)
                old = spack.externals.external_spec(
                    {"spec": f"{name}@1", "prefix": "/opt/old"}, repo=spack.repo.PATH
                )
                parent = Spec("m4")
                parent.add_dependency_edge(old, depflag=dt.LINK, virtuals=())
                self.assertIsNone(metadata.proven_root_conflict([parent]))
                metadata.cache.nonbuildable.add(name)
                self.assertIsNone(metadata.proven_root_conflict([]))

            for key, value in (
                ("concretizer:reuse", True),
                ("concretizer:unify", "when_possible"),
                ("packages:fftw:require", ["@3.3.11"]),
                ("packages:fftw:version", ["99"]),
            ):
                with self.subTest(key=key), config.override(key, value):
                    cache = live.RecipeCache()
                    cache.read_package_rules()
                    metadata = live.Metadata([root], None, None, cache)
                    self.assertIsNone(metadata.proven_root_conflict([]))

            pkg = spack.repo.PATH.get_pkg_class("fftw")
            metadata = live.Metadata([root], None, None)
            version = Spec(root).versions.concrete
            with patch.dict(pkg.versions, {version: {"branch": "main"}}):
                self.assertIsNone(metadata.proven_root_conflict([]))
            retired = Deprecation(DeprecationReason.RETIRED, DeprecationSeverity.HIGH)
            with patch.dict(pkg.deprecations, {Spec("@3:+mpi"): [retired]}):
                self.assertIsNone(metadata.proven_root_conflict([]))
            rule = {Spec("@3:+mpi"): [(Spec("precision=quad"), "release-specific")]}
            with patch.object(pkg, "conflicts", rule):
                self.assertIsNone(metadata.proven_root_conflict([]))
            definitions = pkg.variant_definitions

            def conditional(name):
                if name == "mpi":
                    return [(Spec("@3:"), definitions(name)[0][1])]
                return definitions(name)

            with patch.object(pkg, "variant_definitions", side_effect=conditional):
                self.assertIsNone(metadata.proven_root_conflict([]))

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_exact_release_preserves_validation(self):
        config = spack.config.CONFIG
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), patch.object(asp.Solver, "solve_with_stats") as retry, patch.object(
            encoding, "maxsat_worker", side_effect=AssertionError("search")
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            for bad in ("m4+unknown", "hdf5 mpi=neither"):
                inputs = [Spec("fftw@=3.3.10+mpi precision:=quad"), Spec(bad)]
                self.assertIs(solver.solve_with_stats(inputs), retry.return_value)
                self.assertIn("root variant validation", solver.fallback_reason)
                self.assertIs(retry.call_args.args[0], inputs)

    def test_split_recipe_proof_boundaries(self):
        quad = "fftw precision:=quad"
        for roots in (
            [quad, "fftw"],
            [quad, "fftw~mpi"],
            [quad, "fftw@3.3.10+mpi"],
            ["fftw+pfft_patches precision:=quad", "pfft"],
            ["fftw precision=*", "pfft"],
            ["fftw precision:=double,float", "pfft"],
        ):
            with self.subTest(roots=roots):
                self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([]))

        roots = [quad, "pfft"]
        self.assertIsNone(live.Metadata(roots, None, None, partial=True).proven_root_conflict([]))
        for name in ("pfft", "fftw"):
            old = spack.externals.external_spec(
                {"spec": f"{name}@1", "prefix": "/opt/old"}, repo=spack.repo.PATH
            )
            self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([old]))
            metadata = live.Metadata(roots, None, None)
            metadata.cache.nonbuildable.add(name)
            self.assertIsNone(metadata.proven_root_conflict([]))

    def test_explicit_recipe_proof_boundaries(self):
        for root in (
            "fftw precision:=quad",
            "fftw~mpi precision:=quad",
            "fftw+mpi precision:=double,float",
            "fftw+mpi precision=*",
            "fftw+mpi precision=quad,invalid",
            "fftw@2.1.5+mpi precision:=quad",
        ):
            with self.subTest(root=root):
                self.assertIsNone(live.Metadata([root], None, None).proven_root_conflict([]))

        roots = ["fftw+mpi precision:=quad"]
        historical = spack.externals.external_spec(
            {"spec": "fftw@3.3.10+mpi precision=quad", "prefix": "/opt/old"}, repo=spack.repo.PATH
        )
        self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([historical]))
        self.assertIsNone(live.Metadata(roots, None, None, partial=True).proven_root_conflict([]))
        metadata = live.Metadata(roots, None, None)
        metadata.cache.nonbuildable.add("fftw")
        self.assertIsNone(metadata.proven_root_conflict([]))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_transitive_conflicts(self):
        lab = Spec("py-jupyterlab@4.6")
        schema = Spec("py-jsonschema~format-nongpl")
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ), patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
            solver = spack.solver.create_solver(context=spack.context.default())
            with self.assertRaises(asp.UnsatisfiableSpecError) as raised:
                solver.solve([lab, schema])
            message = str(raised.exception)
            for edge in ("py-jupyter-server@", "py-jupyter-events@", "+format-nongpl"):
                self.assertIn(edge, message)
            with self.assertRaisesRegex(asp.UnsatisfiableSpecError, "disjoint version"):
                solver.solve([lab, Spec("py-jupyter-events@:0.10")])

        for roots in ([Spec("py-jupyterlab"), schema], [lab, Spec("py-jupyter-events@0.11:")]):
            self.assertIsNone(live.Metadata(roots, None, None).proven_root_conflict([]))
        historical = spack.externals.external_spec(
            {"spec": "py-jupyter-server@2.19", "prefix": "/opt/server"}, repo=spack.repo.PATH
        )
        metadata = live.Metadata([lab, schema], None, None)
        self.assertIsNone(metadata.proven_root_conflict([historical]))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_partial_rounds(self):
        inputs = [Spec("hdf5~mpi"), Spec("netcdf-c+mpi"), Spec("h5bench")]
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            first, second = solver.solve_in_rounds(inputs)
            self.assertEqual(list(first.specs_by_input), inputs[1:])
            self.assertEqual([s for s, _ in first.unsolved_specs], inputs[:1])
            self.assertEqual(list(second.specs_by_input), inputs[:1])
            self.assertFalse(second.unsolved_specs)
            self.assertTrue(first.specs[0]["hdf5"].satisfies("+mpi"))
            self.assertTrue(second.specs[0].satisfies("~mpi"))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_late_round_fallback(self):
        inputs = [Spec("pcre2+jit"), Spec("pcre2~jit")]
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_in_rounds", return_value=iter(["clingo"])
        ) as fallback:
            solver = spack.solver.create_solver(context=spack.context.default())
            run = solver._run_round

            def fail_second(remaining, cache, inventory):
                self.assertEqual(tuple(cache.tests), ("pcre2",))
                if len(remaining) == 1:
                    raise BrokenPipeError("worker stopped")
                return run(remaining, cache, inventory)

            with patch.object(
                solver, "_run_round", side_effect=fail_second
            ) as attempt, contextlib.redirect_stdout(io.StringIO()) as output:
                rounds = solver.solve_in_rounds(inputs, tests=iter(["pcre2"]), stats=True)
                self.assertEqual(list(rounds), ["clingo"])
                self.assertNotIn("MaxSAT statistics:", output.getvalue())
            self.assertIn("worker", solver.fallback_reason)
            self.assertEqual(attempt.call_count, 2)
            self.assertTrue(fallback.call_args.kwargs["stats"])
            self.assertEqual(fallback.call_args.args[0], inputs)
            self.assertEqual(tuple(fallback.call_args.kwargs["tests"]), ("pcre2",))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_avoidable_conflict(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            result = solver.solve([Spec("hdf5~mpi"), Spec("netcdf-c")])
            self.assertTrue(result.specs[1].satisfies("~mpi"))
            # A configured external need not carry the current recipe's link edge.
            entry = {"spec": "netcdf-c@4.9.2+mpi", "prefix": "/opt/netcdf-c"}
            with spack.config.CONFIG.override("packages:netcdf-c:externals", [entry]):
                solver = spack.solver.create_solver(context=spack.context.default())
                result = solver.solve([Spec("hdf5~mpi"), Spec("netcdf-c+mpi")])
                self.assertTrue(result.specs[1].external)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_conflict_uses_clingo_diagnostic(self):
        # The prefix @3.3.10 is a range, not the declared release pin @=3.3.10.
        inputs = [Spec("fftw@3.3.10+mpi"), Spec("fftw precision:=quad")]
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), patch.object(
            encoding, "solve", side_effect=AssertionError("redundant PubGrub replay")
        ), patch.object(asp.Solver, "solve_with_stats") as fallback:
            solver = spack.solver.create_solver(context=spack.context.default())
            with patch.object(solver, "_run", wraps=solver._run) as run:
                self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                run.assert_called_once_with(inputs, tests=False)
            self.assertIn("restricted MaxSAT domains", solver.fallback_reason)
            self.assertEqual(fallback.call_args.args[0], inputs)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_solver_and_environment(self):
        roots = ["zlib-ng", "m4"]
        expected = [s.dag_hash() for s in reference(roots, duplicates="minimal")]
        with contextlib.ExitStack() as stack:
            for key, value in (
                ("solver", "maxsat"),
                ("reuse", False),
                ("duplicates:strategy", "minimal"),
                ("unify", True),
            ):
                stack.enter_context(spack.config.CONFIG.override(f"concretizer:{key}", value))
            stack.enter_context(
                patch.object(
                    asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                )
            )
            solver = spack.solver.create_solver(context=spack.context.default())
            inputs = [Spec(root) for root in roots]
            result, timer, stats = solver.solve_with_stats(inputs)
            self.assertIsNotNone(timer)
            self.assertGreater(stats["rounds"], 0)
            self.assertFalse(result.unsolved_specs)
            self.assertIsNone(result.optimal)
            self.assertEqual([result.specs_by_input[s].dag_hash() for s in inputs], expected)
            self.assertEqual(spack.concretize.concretize_one(inputs[0]).dag_hash(), expected[0])
            self.assertTrue(all(not s.concrete for s in inputs))

            directory = stack.enter_context(tempfile.TemporaryDirectory())
            env = ev.create_in_dir(directory, with_view=False)
            for root in roots:
                env.add(root)
            env.concretize(force=False)
            env.write()
            locked = dict(ev.Environment(directory).concretized_specs())
            self.assertEqual([locked[s].dag_hash() for s in inputs], expected)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_incremental_environment(self):
        # Persist a non-preferred dependency so a fresh solve cannot pass by coincidence.
        root = Spec("m4+sigsegv")
        kept = reference([str(root), "libsigsegv@2.15"])[0]
        with tempfile.TemporaryDirectory() as directory, spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:unify", True), spack.config.CONFIG.override(
            "concretizer:reuse", False
        ), patch.object(asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")):
            env = ev.create_in_dir(directory, with_view=False)
            env.add(root)
            env.add_concrete_spec(root, kept)
            env.write()
            env = ev.Environment(directory)
            env.add("libsigsegv")
            env.concretize(force=False)
            env.write()
            locked = dict(ev.Environment(directory).concretized_specs())
            self.assertEqual(locked[root].dag_hash(), kept.dag_hash())
            self.assertEqual(locked[Spec("libsigsegv")].dag_hash(), kept["libsigsegv"].dag_hash())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_retained_edge_conflict(self):
        config = spack.config.CONFIG
        pin, locked = reference(["hdf5+mpi", "netcdf-c+mpi"], duplicates="minimal")
        before = locked.to_dict()
        serial = Spec("hdf5~mpi")
        with config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:unify", True
        ), config.override("concretizer:reuse", False), config.override(
            "concretizer:duplicates:strategy", "minimal"
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                with patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
                    for roots in ([serial, locked], [locked, serial]):
                        with self.assertRaises(asp.UnsatisfiableSpecError) as raised:
                            solver.solve(roots)
                        message = str(raised.exception)
                        self.assertIn(
                            "'hdf5' is already concrete, and does not satisfy '~mpi'", message
                        )
                        self.assertIn("'hdf5~mpi' was requested explicitly", message)
                        self.assertIn(f"retained root '{locked}'", message)
                        self.assertIn(f"pins 'hdf5+mpi' ({pin})", message)
                repaired = solver.solve([Spec("hdf5+hl+mpi"), locked])
                self.assertEqual(repaired.specs, [pin, locked])
            self.assertEqual(locked.to_dict(), before)

            with patch.object(encoding, "maxsat_worker", side_effect=AssertionError("search")):
                with self.assertRaises(spack.variant.UnknownVariantError):
                    solver.solve([Spec("hdf5~mpi+unknown"), locked])
                with self.assertRaisesRegex(spack.variant.InvalidVariantValueError, "neither"):
                    solver.solve([Spec("hdf5 mpi=neither"), locked])

            # Stop at the normal search boundary; out-of-scope edits must not be proved.
            with patch.object(
                encoding, "maxsat_worker", side_effect=live.Unsupported("normal search")
            ):
                with patch.object(asp.Solver, "solve_with_stats") as retry:
                    for edit in ("hdf5+mpi", "hdf5@99~mpi", "hdf5~mpi %gcc", "hdf5~mpi cflags=-g"):
                        with self.subTest(edit=edit):
                            result = solver.solve_with_stats([Spec(edit), locked])
                            self.assertIs(result, retry.return_value)
                    for flags, virtuals in ((dt.BUILD, ()), (dt.TEST, ()), (dt.LINK, ("mpi",))):
                        historical = locked.copy()
                        (edge,) = historical.edges_to_dependencies("hdf5")
                        edge.depflag, edge.virtuals = flags, virtuals
                        with self.subTest(flags=flags, virtuals=virtuals):
                            result = solver.solve_with_stats([serial, historical])
                            self.assertIs(result, retry.return_value)
                    # Neither the recipe nor an offered artifact can supply a missing edge.
                    with patch.object(solver.selector, "reusable_specs", return_value=[locked]):
                        result = solver.solve_with_stats([serial, locked.copy(deps=False)])
                        self.assertIs(result, retry.return_value)
                    splice = {"target": "hdf5", "replacement": f"/{pin.dag_hash()}"}
                    for key, value in (
                        ("concretizer:splice:explicit", [splice]),
                        ("concretizer:splice:automatic", True),
                        ("concretizer:duplicates:max_dupes:hdf5", 2),
                        ("packages:hdf5:buildable", False),
                        ("packages:hdf5:require", ["+mpi"]),
                    ):
                        with self.subTest(key=key), config.override(key, value):
                            trial = spack.solver.create_solver(context=spack.context.default())
                            result = trial.solve_with_stats([serial, locked])
                            self.assertIs(result, retry.return_value)
                with patch.object(asp.Solver, "solve_in_rounds", return_value=()):
                    self.assertEqual(list(solver.solve_in_rounds([serial, locked])), [])
                    self.assertEqual(solver.fallback_reason, "normal search")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_force_environment(self):
        graph = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["graph"]
        config = spack.config.CONFIG

        def snapshot(env):
            roots = [(str(a), c.dag_hash()) for a, c in env.concretized_specs()]
            return roots, graph(env.concrete_roots())

        def exercise(backend):
            # SpackCommand writes --force into the process-wide command_line scope.
            with tempfile.TemporaryDirectory() as directory, config.override(
                "concretizer:solver", backend
            ), patch.dict(config.scopes["command_line"].sections):
                env = ev.create_in_dir(directory, with_view=False)
                env.add("m4")
                with config.override("packages:m4:variants", "~sigsegv"):
                    env.concretize()
                (pinned,) = env.concrete_roots()
                env.add("libsigsegv")
                env.write()

                command = SpackCommand("concretize")
                states = []
                for force, args in ((False, ()), (True, ("--force",))):
                    # The explicit API argument wins; replay the CLI from the same lock.
                    with ev.Environment(directory) as env, config.override(
                        "concretizer:force", not force
                    ):
                        changed = env.concretize(force=force)
                        names = ["m4", "libsigsegv"] if force else ["libsigsegv"]
                        self.assertEqual([a.name for a, _ in changed], names)
                        app, lib = env.concrete_roots()
                        if force:
                            self.assertTrue(app.satisfies("+sigsegv"))
                            self.assertEqual(app["libsigsegv"].dag_hash(), lib.dag_hash())
                        else:
                            self.assertTrue(app.satisfies("~sigsegv"))
                            self.assertEqual(app.dag_hash(), pinned.dag_hash())
                        states.append(snapshot(env))
                    with ev.Environment(directory):
                        command("-q", *args)
                    self.assertEqual(snapshot(ev.Environment(directory)), states[-1])

                with ev.Environment(directory) as env:
                    env.add("m4+sigsegv")
                    env.add("m4~sigsegv")
                    env.write()
                    lock = pathlib.Path(env.lock_path)
                    before = lock.read_bytes()
                    with self.assertRaisesRegex(asp.UnsatisfiableSpecError, "sigsegv"):
                        command("-q", "--force")
                    self.assertEqual(lock.read_bytes(), before)
                    self.assertEqual(snapshot(env), states[-1])
                    self.assertEqual(snapshot(ev.Environment(directory)), states[-1])
                return states

        with config.override("concretizer:unify", True), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "packages:m4:variants", "+sigsegv"
        ):
            expected = exercise("clingo")
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ), patch.object(encoding, "maxsat_worker", wraps=encoding.maxsat_worker) as worker:
                self.assertEqual(exercise("maxsat"), expected)
                self.assertEqual(worker.call_count, 5)  # Seed, then both API and CLI twice.

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_group_needs(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ):
            (pathlib.Path(directory) / "spack.yaml").write_text(
                "spack:\n"
                "  view: false\n"
                "  concretizer: {solver: maxsat, unify: true, reuse: false}\n"
                "  specs:\n"
                "  - group: libs\n"
                "    specs: [libsigsegv@2.15]\n"
                "  - group: apps\n"
                "    needs: [libs]\n"
                "    specs: [m4+sigsegv]\n"
            )
            with ev.Environment(directory) as env:
                env.concretize()
                _, lib = next(iter(env.concretized_specs_by(group="libs")))
                _, app = next(iter(env.concretized_specs_by(group="apps")))
                self.assertEqual(app["libsigsegv"].dag_hash(), lib.dag_hash())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_reuse_sources(self):
        lib = reference(["libsigsegv@2.15"])[0]
        latest = reference(["libsigsegv"])[0]
        self.assertNotEqual(lib.dag_hash(), latest.dag_hash())
        with spack.config.CONFIG.override("concretizer:solver", "maxsat"), patch(
            "spack.solver.reuse._specs_from_store", return_value=[latest]
        ), patch("spack.solver.reuse._specs_from_mirror", return_value=[lib]), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ):
            for policy, chosen, reused in (
                (True, latest, True),
                ("dependencies", latest, False),
                ({"from": [{"type": "buildcache"}]}, lib, True),
                ({"from": [{"type": "buildcache", "exclude": ["libsigsegv"]}]}, latest, False),
            ):
                with self.subTest(policy=policy), spack.config.CONFIG.override(
                    "concretizer:reuse", policy
                ):
                    solver = spack.solver.create_solver(context=spack.context.default())
                    result, _, stats = solver.solve_with_stats([Spec("libsigsegv")])
                    self.assertEqual(result.specs[0].dag_hash(), chosen.dag_hash())
                    self.assertEqual(chosen.dag_hash() in stats["reused_hashes"], reused)

            with spack.config.CONFIG.override("concretizer:reuse", "dependencies"):
                solver = spack.solver.create_solver(context=spack.context.default())
                result, _, stats = solver.solve_with_stats([Spec("m4+sigsegv")])
                parent = result.specs[0]
                self.assertIn(latest.dag_hash(), stats["reused_hashes"])
                self.assertEqual(parent["libsigsegv"].dag_hash(), latest.dag_hash())
                self.assertIs(parent["glibc"], parent["libsigsegv"]["glibc"])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_reuse_environment_path_filters(self):
        measure = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["measure"]
        config = spack.config.CONFIG
        roots = ["m4", "libsigsegv"]
        with tempfile.TemporaryDirectory() as directory, spack.store.use_store(
            pathlib.Path(directory) / "store"
        ) as store, config.override("concretizer:concretization_cache:enable", False):
            (artifact,) = reference(["m4~sigsegv"], duplicates="minimal")
            env = ev.create_in_dir(pathlib.Path(directory) / "source", with_view=False)
            env.add("m4~sigsegv")
            env.add_concrete_spec(Spec("m4~sigsegv"), artifact)
            env.write(regenerate=False)
            lock = pathlib.Path(env.lock_path).read_bytes()
            source = {"type": "environment", "path": env.path}
            # Both global filters reject m4; the source replaces both, even with an empty list.
            allow = {
                "include": ["libsigsegv"],
                "exclude": ["m4"],
                "from": [dict(source, include=["m4"], exclude=[])],
            }
            deny = {"include": ["m4"], "from": [dict(source, exclude=["m4"])]}
            for policy, reuse in ((allow, True), (deny, False)):
                with self.subTest(policy=policy), config.override("concretizer:reuse", policy):
                    with config.override("concretizer:solver", "clingo"):
                        stock = measure(roots)
                    with config.override("concretizer:solver", "maxsat"), patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        native = measure(roots)
                    self.assertEqual(stock["backend"], "clingo")
                    self.assertEqual(native["backend"], "maxsat")
                    self.assertGreater(native["ipc_bytes"], 0)
                    expected = [artifact.dag_hash()] if reuse else []
                    for result in (stock, native):
                        self.assertEqual(result["status"], "sat", result)
                        self.assertEqual(result["eligible_hashes"], expected)
                        self.assertEqual(result["reused_hashes"], expected)
                    self.assertEqual(native["root_hashes"], stock["root_hashes"])
                    self.assertEqual(native["nodes"], stock["nodes"])
                    nodes = native["nodes"]
                    m4, lib = native["root_hashes"]
                    self.assertEqual([nodes[m4]["package"], nodes[lib]["package"]], roots)
                    self.assertIs(nodes[m4]["variants"]["sigsegv"], not reuse)
                    self.assertEqual(lib in {h for h, _, _ in nodes[m4]["edges"]}, not reuse)
                    if reuse:
                        self.assertEqual(m4, artifact.dag_hash())
                    else:
                        self.assertNotIn(artifact.dag_hash(), nodes)
                    self.assertEqual(pathlib.Path(env.lock_path).read_bytes(), lock)
            self.assertFalse(store.db.query_local())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_external_compiler_filter(self):
        compilers = live.host_toolchain(spack.context.default())["builtin.gcc"]
        versions = sorted({s.version for s in compilers if s.satisfies("cxx")})
        if len(versions) < 2:
            self.skipTest("requires two configured GCC versions")
        source = {"type": "external", "exclude": [f"gcc@={versions[-1]}"]}
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", {"from": [source]}), patch.object(
            asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            result = solver.solve([Spec("zlib-ng")])
            self.assertNotEqual(result.specs[0]["gcc"].version, versions[-1])

    @contextlib.contextmanager
    def non_external_gcc(self):
        config = spack.config.CONFIG
        with tempfile.TemporaryDirectory() as directory, spack.store.use_store(
            directory
        ), config.override("concretizer:solver", "maxsat"), config.override(
            "concretizer:reuse", False
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "packages:gcc:prefer", ["@15"]
        ):
            context = spack.context.default()
            hosts = live.host_toolchain(context)
            if not hosts.get("builtin.gcc") or any(
                s.satisfies("@15") for s in hosts["builtin.gcc"]
            ):
                self.skipTest("requires configured GCC without a competing GCC 15")
            (libc,) = hosts["builtin.glibc"]
            gcc = Spec("gcc@=15.2.0 languages=c,c++")
            spack.externals.complete_variants_and_architecture(gcc, context.repo)
            gcc.add_dependency_edge(libc, depflag=dt.LINK, virtuals=("libc",))
            spack.repo.freeze_provided_virtuals([gcc], repo=context.repo)
            spack.spec.assign_hashes([gcc], repo=context.repo)

            def factory(is_usable, configuration):
                return [spack.spec_filter.SpecFilter(lambda: [gcc], is_usable)]

            yield context, gcc, factory

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_non_external_compiler_inventory(self):
        inputs = [Spec("zlib-ng")]
        with self.non_external_gcc() as (context, gcc, factory):
            for source in (factory, None):
                with self.subTest(installed=source is None):
                    if source is None:
                        context.store.layout.create_install_directory(gcc)
                        context.store.db.add(gcc)
                    solver = spack.solver.create_solver(context=context, specs_factory=source)
                    selected = solver.selector.reusable_specs(inputs)
                    self.assertEqual(gcc in selected, source is not None)
                    stock = asp.Solver(context=context, specs_factory=source)
                    (expected,) = stock.solve(inputs).specs
                    self.assertEqual(expected["c"].dag_hash(), gcc.dag_hash())
                    (actual,) = solver.solve(inputs).specs
                    self.assertEqual(actual.dag_hash(), expected.dag_hash())
                    self.assertIn("non-external compiler", solver.fallback_reason)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_non_external_compiler_rounds(self):
        inputs = [Spec("zlib-ng+shared"), Spec("zlib-ng~shared")]
        with self.non_external_gcc() as (context, gcc, factory), patch.object(
            asp.Solver, "solve_in_rounds", autospec=True, side_effect=asp.Solver.solve_in_rounds
        ) as retry:
            solver = spack.solver.create_solver(context=context, specs_factory=factory)
            rounds = list(solver.solve_in_rounds(inputs, tests=iter(["zlib-ng"])))
            self.assertEqual(retry.call_count, 1)
            self.assertIn("non-external compiler", solver.fallback_reason)
            self.assertIs(retry.call_args.args[1], inputs)
            self.assertEqual(retry.call_args.kwargs["tests"], ("zlib-ng",))
            self.assertEqual(len(rounds), 2)
            self.assertCountEqual([s for r in rounds for s in r.specs_by_input], inputs)
            for result in rounds:
                self.assertEqual(result.specs[0]["c"].dag_hash(), gcc.dag_hash())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_historical_compiler_inventory(self):
        with self.non_external_gcc() as (context, gcc, factory):
            stock = asp.Solver(context=context, specs_factory=factory)
            (locked,) = stock.solve([Spec("zlib-ng+shared")]).specs
            self.assertEqual(locked["c"].dag_hash(), gcc.dag_hash())

            def only_root(is_usable, configuration):
                return [spack.spec_filter.SpecFilter(lambda: [locked], is_usable)]

            inputs = [Spec("zlib-ng+shared"), Spec("zlib-ng~shared")]
            solver = spack.solver.create_solver(context=context, specs_factory=only_root)
            selected = solver.selector.reusable_specs(inputs)
            self.assertIn(locked, selected)
            self.assertNotIn(gcc, selected)
            with patch.object(
                asp.Solver,
                "solve_in_rounds",
                autospec=True,
                side_effect=asp.Solver.solve_in_rounds,
            ) as retry, patch.object(solver, "_run_round", wraps=solver._run_round) as run:
                rounds = list(solver.solve_in_rounds(inputs))
            self.assertEqual(run.call_count, 2)
            self.assertEqual(retry.call_count, 1)
            self.assertIs(retry.call_args.args[1], inputs)
            self.assertIn("non-external compiler", solver.fallback_reason)
            self.assertEqual(run.call_args.args[1].previous_round, [locked])
            self.assertEqual(len(rounds), 2)
            self.assertEqual(rounds[0].specs, [locked])
            self.assertEqual(rounds[1].specs[0]["c"].dag_hash(), gcc.dag_hash())

            # A concrete input offers its build compiler from the first round.
            solver = spack.solver.create_solver(context=context)
            result = solver.solve([locked, Spec("libsigsegv")])
            self.assertIn("non-external compiler", solver.fallback_reason)
            self.assertEqual(result.specs[0], locked)
            self.assertEqual(result.specs[1]["c"].dag_hash(), gcc.dag_hash())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_library_only_llvm_inventory(self):
        with self.non_external_gcc() as (context, gcc, _):
            library = Spec("llvm@=18.1.8~clang~flang")
            spack.externals.complete_variants_and_architecture(library, context.repo)
            spack.repo.freeze_provided_virtuals([library], repo=context.repo)
            spack.spec.assign_hashes([library], repo=context.repo)
            context.store.layout.create_install_directory(library)
            context.store.db.add(library)

            def factory(is_usable, configuration):
                offered = [gcc, library]
                return [spack.spec_filter.SpecFilter(lambda: offered, is_usable, exclude=["gcc"])]

            inputs = [Spec("zlib-ng")]
            solver = spack.solver.create_solver(context=context, specs_factory=factory)
            selected = solver.selector.reusable_specs(inputs)
            self.assertIn(library, selected)
            self.assertNotIn(gcc, selected)
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                (actual,) = solver.solve(inputs).specs
            self.assertTrue(actual["c"].external)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_test_dependencies(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ):
            context = spack.context.default()
            solver = spack.solver.create_solver(context=context)
            inputs = [Spec("grep+pcre"), Spec("nlohmann-json")]
            for tests in (["pcre2", "nlohmann-json"], ["grep"]):
                with self.subTest(tests=tests):
                    expected = asp.Solver(context=context).solve(inputs, tests=tests).specs
                    with patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        actual = solver.solve(inputs, tests=iter(tests)).specs
                    self.assert_variant_parity(expected, actual)
                    self.assertEqual(
                        [s.dag_hash() for s in actual], [s.dag_hash() for s in expected]
                    )
                    pcre, header = actual[0]["pcre2"], actual[1]
                    self.assertEqual(bool(pcre.dependencies(deptype="test")), "pcre2" in tests)
                    (cmake,) = header.edges_to_dependencies(name="cmake")
                    self.assertEqual(
                        cmake.depflag, dt.BUILD | (dt.TEST if header.name in tests else dt.NONE)
                    )

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_test_rounds_and_reuse(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ):
            context = spack.context.default()
            inputs = [Spec("pcre2+jit"), Spec("pcre2~jit")]

            def solve(solver):
                rounds = list(solver.solve_in_rounds(inputs, tests=True))
                self.assertEqual([len(r.specs) for r in rounds], [1, 1])
                by_input = {a: s for r in rounds for a, s in r.specs_by_input.items()}
                return [by_input[s] for s in inputs]

            expected = solve(asp.Solver(context=context))
            with patch.object(
                asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
            ):
                actual = solve(spack.solver.create_solver(context=context))
            self.assert_variant_parity(expected, actual)
            for root in actual:
                (edge,) = root.edges_to_dependencies(name="diffutils")
                self.assertEqual(edge.depflag, dt.TEST)

            artifact = expected[0]
            with spack.config.CONFIG.override("concretizer:reuse", True), patch(
                "spack.solver.reuse._specs_from_store", return_value=list(artifact.traverse())
            ):
                solver = spack.solver.create_solver(context=context)
                reused = asp.Solver(context=context).solve(inputs[:1], tests=True).specs
                with patch.object(
                    asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                ):
                    result, _, stats = solver.solve_with_stats(inputs[:1], tests=True)
                self.assertIn(artifact.dag_hash(), stats["reused_hashes"])
                self.assertIn(artifact["diffutils"].dag_hash(), stats["reused_hashes"])
                self.assert_variant_parity(reused, result.specs)
                with patch.object(asp.Solver, "solve_with_stats") as fallback:
                    solver.solve_with_stats(inputs[:1], tests=False)
                    fallback.assert_called_once()

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_propagation(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ):
            context = spack.context.default()
            solver = spack.solver.create_solver(context=context)
            for requests, tests in (
                (["libpng~~shared", "gzip"], False),
                (["libiconv libs==static", "m4"], False),
                (["pcre2 libs==static"], True),
            ):
                with self.subTest(requests=requests, tests=tests):
                    inputs = list(map(Spec, requests))
                    expected = asp.Solver(context=context).solve(inputs, tests=tests).specs
                    with patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        actual = solver.solve(inputs, tests=tests).specs
                    self.assertEqual(inputs, list(map(Spec, requests)))
                    self.assert_variant_parity(expected, actual)
                    self.assertEqual(
                        [s.dag_hash() for s in actual], [s.dag_hash() for s in expected]
                    )

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_reused_propagation(self):
        # The propagated value reaches libiconv through pcre2's test-only diffutils.
        artifact = reference(["libiconv libs:=static"], duplicates="minimal")[0]
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", True), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ), patch("spack.solver.reuse._specs_from_store", return_value=list(artifact.traverse())):
            context = spack.context.default()
            inputs = [Spec("pcre2 libs==static")]
            expected = asp.Solver(context=context).solve(inputs, tests=True).specs
            solver = spack.solver.create_solver(context=context)
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                result, _, stats = solver.solve_with_stats(inputs, tests=True)
            self.assertIn(artifact.dag_hash(), stats["reused_hashes"])
            self.assert_variant_parity(expected, result.specs)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_partial_propagation(self):
        inputs = [Spec("m4++sigsegv"), Spec("m4~~sigsegv")]

        def solve(solver):
            rounds = list(solver.solve_in_rounds(inputs))
            self.assertEqual([len(r.specs) for r in rounds], [1, 1])
            by_input = {a: s for r in rounds for a, s in r.specs_by_input.items()}
            return [by_input[s] for s in inputs]

        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ):
            context = spack.context.default()
            expected = solve(asp.Solver(context=context))
            with patch.object(
                asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
            ):
                actual = solve(spack.solver.create_solver(context=context))
            self.assert_variant_parity(expected, actual)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_propagation_retries(self):
        with spack.config.CONFIG.override(
            "concretizer:solver", "maxsat"
        ), spack.config.CONFIG.override("concretizer:reuse", False), spack.config.CONFIG.override(
            "concretizer:concretization_cache:enable", False
        ):
            solver = spack.solver.create_solver(context=spack.context.default())
            for requests in (
                ["pcre2++shared"],  # Declared on the source but not active on Linux.
                ["libiconv libs==invalid"],
                ["libiconv libs==shared", "m4 libs==static"],
                ["libpng~~shared", "zlib-ng++shared"],
            ):
                with self.subTest(requests=requests), patch.object(
                    asp.Solver, "solve_with_stats"
                ) as fallback:
                    inputs = list(map(Spec, requests))
                    self.assertIs(solver.solve_with_stats(inputs), fallback.return_value)
                    self.assertEqual(fallback.call_args.args[0], list(map(Spec, requests)))

            # Clingo combines these values in one round, whereas exact propagation
            # alone would incorrectly defer one input and split libiconv.
            inputs = [Spec("m4 libs==static"), Spec("libiconv libs=shared")]
            clingo_rounds = asp.Solver(context=spack.context.default()).solve_in_rounds
            with patch.object(asp.Solver, "solve_in_rounds", wraps=clingo_rounds) as retry:
                (result,) = solver.solve_in_rounds(inputs)
                retry.assert_called_once()
            self.assertEqual(list(result.specs_by_input), inputs)
            self.assertTrue(result.specs[1].satisfies("libs:=shared,static"))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_boolean_propagation(self):
        for root in ("m4++sigsegv", "libpng~~shared"):
            expected = reference([root])[0]
            trial = resolve([root])
            self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
            self.assertEqual(trial["roots"], [expected.dag_hash()])
        for roots in (
            ["m4++sigsegv", "gzip"],
            ["libpng~~shared", "gzip"],
            ["libiconv libs==static"],
            ["libiconv libs==shared,static"],
        ):
            with self.subTest(roots=roots):
                trial = resolve(roots)
                self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
                self.assertEqual(trial["roots"], [s.dag_hash() for s in reference(roots)])
        self.assertEqual(resolve(["libpng~~shared", "zlib-ng++shared"])["status"], "unsat")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_explicit_and_imposed_root_variants(self):
        for roots in (["m4+sigsegv"], ["m4~sigsegv"], ["netcdf-c+mpi", "hdf5"]):
            with self.subTest(roots=roots):
                trial = resolve(roots)
                self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
                self.assertEqual(trial["objective_costs"][1], 0)

    def test_duplicate_consumer_alignment(self):
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))

        def graph(one, two):
            return {
                "root_hashes": ["a", "b"],
                "nodes": {
                    "a": {"package": "a", "edges": [(one, dt.BUILD, [])]},
                    "b": {"package": "b", "edges": [(two, dt.BUILD, [])]},
                    one: {"package": "tool", "edges": []},
                    two: {"package": "tool", "edges": []},
                },
            }

        left = graph("first", "second")
        aligned = paired["align_consumers"](left, graph("z", "x"))
        self.assertEqual(aligned["first"], "z")
        self.assertEqual(aligned["second"], "x")
        self.assertIsNone(paired["align_consumers"](left, graph("shared", "shared")))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_target_first(self):
        host = spack.spec.ArchSpec.default_arch().target
        if host == host.family:
            self.skipTest("requires a specialized host")
        roots = ["m4+sigsegv", f"libsigsegv target={host.family}"]
        trial = resolve(roots, engine="maxsat-target-first")
        self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
        targets = [trial["nodes"][h]["target"] for h in trial["roots"]]
        self.assertEqual(targets, [str(host), str(host.family)])

    def test_quality_tradeoffs(self):
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))
        compare = paired["compare_quality"]

        def result(target, rank, reused):
            node = dict(
                package="m4", version="1.4.19", variants="", external=False, edges=[],
                target=target, target_rank=rank, mismatches=0, runtime=True,
            )
            return dict(
                roots=["m4"], root_hashes=[target], nodes={target: node}, status="sat",
                settings={}, spack="test", recipes="test", python="test", arch="test",
                reused_hashes=[target] if reused else [],
            )

        generic = result("x86_64", 1, False)
        native = result("zen2", 0, False)
        self.assertEqual(compare(generic, native), "superior")
        self.assertEqual(compare(native, generic), "inferior")
        self.assertEqual(compare(native, native), "equivalent")
        self.assertEqual(compare(result("x86_64", 1, True), native), "incomparable")
        generic["nodes"]["x86_64"]["variants"] = "+sigsegv"
        native["nodes"]["zen2"]["variants"] = "~sigsegv"
        self.assertEqual(compare(generic, native), "variant regression: m4")
        self.assertEqual(compare(native, generic), "variant regression: m4")

    def test_transitive_variant_regression(self):
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))

        def graph(key, variants):
            return {
                "status": "sat",
                "root_hashes": ["parent"],
                "reused_hashes": [key],
                "nodes": {
                    "parent": dict(package="app", variants="", edges=[(key, dt.LINK, [])]),
                    key: dict(package="lib", variants=variants, edges=[]),
                },
            }

        for a, b in (("+mpi", "~mpi"), ("libs=shared,static", "libs=shared"), ("", "+debug")):
            self.assertEqual(
                paired["same_dag"](graph("a", a), graph("b", b)), "variant regression: lib"
            )

    def test_distinct_variant_values_with_same_display(self):
        baseline = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))

        def graph(kind, values):
            spec = Spec("m4@=1.4.20 target=x86_64")
            spec.variants.set(spack.variant.VariantValue(kind, "v", values))
            return dict(root_hashes=[spec.dag_hash()], nodes=baseline["graph"]([spec]))

        # Both display as "v=x,y"; a scalar must not compare equal to a set.
        left = graph(spack.variant.VariantType.SINGLE, ("x,y",))
        right = graph(spack.variant.VariantType.MULTI, ("x", "y"))
        self.assertEqual(
            paired["variant_regressions"](left, right), [("m4", {"v": "x,y"}, {"v": ["x", "y"]})]
        )

    def test_factory_agreement_requires_native_evidence(self):
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))
        agreement = paired["agreement"]
        root = dict(
            package="m4",
            version="1.4.20",
            target="zen2",
            external=False,
            edges=[("b", dt.BUILD, ["c"])],
            variants={"sigsegv": True},
        )
        compiler = dict(
            package="gcc", version="14.2.0", target="x86_64", external=True, edges=[], variants={}
        )
        reference = dict(
            status="sat",
            backend="clingo",
            roots=["m4"],
            eligible_hashes=[],
            reused_hashes=[],
            settings={"unify": True},
            spack="test",
            recipes="test",
            python="test",
            arch="test",
            clingo="test",
            root_hashes=["a"],
            nodes={"a": root, "b": compiler},
        )
        candidate = dict(reference, engine="maxsat-factory", backend="maxsat")
        self.assertEqual(agreement("m4", reference, candidate), "same DAG")
        rebuilt = dict(candidate, nodes={"a": root, "b": dict(compiler, external=False)})
        self.assertEqual(agreement("m4", reference, rebuilt), "different graphs")
        for nodes in ({"a": root}, {"a": root, "b": compiler, "c": compiler}):
            incomplete = dict(candidate, nodes=nodes)
            self.assertEqual(agreement("m4", reference, incomplete), "incomplete maxsat evidence")
        for field in ("eligible_hashes", "reused_hashes", "root_hashes"):
            incomplete = candidate.copy()
            del incomplete[field]
            self.assertNotEqual(agreement("m4", reference, incomplete), "same DAG")
        self.assertNotEqual(agreement("m4", candidate, candidate), "same DAG")
        candidate.update(backend="clingo", fallback_reason="worker failure")
        self.assertIn("clingo fallback", agreement("m4", reference, candidate))
        separate = dict(reference, settings={"unify": False}, results=[dict(reference, root="m4")])
        retry = dict(separate, engine="maxsat-factory", results=[dict(candidate, root="m4")])
        self.assertIn("worker failure", agreement("m4", separate, retry))

        reference.update(
            status="unsat",
            roots=["hdf5~mpi", "netcdf-c+mpi"],
            diagnostic="hdf5~mpi requested explicitly; netcdf-c+mpi requested explicitly; "
            "netcdf-c depends on hdf5+mpi",
        )
        candidate = dict(reference, engine="maxsat-factory", backend="maxsat")
        candidate["diagnostic"] = (
            "'hdf5~mpi' was requested explicitly. 'netcdf-c+mpi' was requested explicitly."
        )
        self.assertNotEqual(agreement("serial-hdf5", reference, candidate), "same conflict")
        candidate["diagnostic"] += " 'netcdf-c+mpi' requires 'hdf5+mpi' when +mpi."
        self.assertEqual(agreement("serial-hdf5", reference, candidate), "same conflict")

        reference["roots"] = candidate["roots"] = ["libsplash~mpi", "netcdf-c+mpi"]
        reference["diagnostic"] = (
            "libsplash~mpi requested explicitly; netcdf-c+mpi requested explicitly; "
            "netcdf-c depends on hdf5+mpi; libsplash depends on hdf5@1.8.6:~mpi"
        )
        candidate["diagnostic"] = candidate["diagnostic"].replace("hdf5~mpi", "libsplash~mpi")
        self.assertNotEqual(agreement("shared-hdf5", reference, candidate), "same conflict")
        candidate["diagnostic"] += " 'libsplash~mpi' requires 'hdf5@1.8.6:~mpi' when ~mpi."
        self.assertEqual(agreement("shared-hdf5", reference, candidate), "same conflict")

    def test_factory_fftw_conflict_evidence(self):
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))
        check = paired["same_factory_conflict"]
        for case, roots, reference, missing in (
            (
                "fftw-quad",
                ["fftw+mpi precision:=quad"],
                "fftw: Quad precision is not supported in MPI\n"
                "conflict constraint +mpi\nconflict is triggered when precision=quad\n"
                "fftw+mpi precision:=quad requested explicitly",
                "when '+mpi'",
            ),
            (
                "fftw-exact",
                ["fftw precision:=double", "libemos"],
                "The variant precision in package NodeId(id='0', pkg='fftw') "
                "specified as := has the extra value float",
                "'libemos' requires",
            ),
        ):
            with self.subTest(case=case):
                proof = live.Metadata(roots, None, None).proven_root_conflict([])
                stock = dict(status="unsat", roots=roots, diagnostic=reference)
                native = dict(stock, diagnostic=proof)
                self.assertTrue(check(case, stock, native))
                self.assertFalse(check(case, dict(stock, diagnostic="unrelated"), native))
                incomplete = dict(native, diagnostic=proof.replace(missing, ""))
                self.assertFalse(check(case, stock, incomplete))

    def test_factory_split_fftw_evidence(self):
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))
        roots = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["ROOTS"]
        quad = "fftw precision:=quad"
        roots[roots.index("fftw")] = quad
        roots.append("pfft")
        reference = (
            "fftw: Quad precision is not supported in MPI\n"
            "conflict is triggered when precision=quad\n"
            "fftw precision:=quad requested explicitly\n"
            "conflict constraint +mpi\n"
            "pfft depends on fftw+mpi+pfft_patches\n"
            "pfft requested explicitly"
        )
        stock = dict(
            status="unsat",
            backend="clingo",
            worker_starts=0,
            eligible_hashes=[],
            roots=roots,
            settings={"unify": True},
            diagnostic=reference,
            spack="test",
            recipes="test",
            python="test",
            arch="test",
            clingo="test",
        )
        proof = live.Metadata([quad, "pfft"], None, None).proven_root_conflict([])
        native = dict(stock, engine="maxsat-factory", backend="maxsat", diagnostic=proof)
        check = functools.partial(paired["agreement"], "fftw-split")
        self.assertEqual(check(stock, native), "same conflict")
        for line in reference.splitlines():
            with self.subTest(missing=line):
                incomplete = dict(stock, diagnostic=reference.replace(line, ""))
                self.assertNotEqual(check(incomplete, native), "same conflict")
        for cause in (
            "Quad precision is not supported in MPI",
            "'precision=quad' when '+mpi'",
            "'fftw precision:=quad' was requested explicitly",
            "'pfft' was requested explicitly",
            "'pfft' requires 'fftw+mpi+pfft_patches'",
        ):
            with self.subTest(missing=cause):
                incomplete = dict(native, diagnostic=proof.replace(cause, ""))
                self.assertNotEqual(check(stock, incomplete), "same conflict")
        for change in (
            {"worker_starts": 1},
            {"worker_starts": None},
            {"fallback_reason": "worker failure"},
            {"diagnostic": proof + "\n'fftw+mpi+pfft_patches' was requested explicitly."},
        ):
            with self.subTest(change=change):
                self.assertNotEqual(check(stock, dict(native, **change)), "same conflict")

    def test_factory_split_fftw_control(self):
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))
        check = paired["split_fftw_control"]
        node = dict(version="1", target="zen2", external=False)
        variants = dict(mpi=True, pfft_patches=True, precision=["double", "float"])
        fftw = dict(node, package="fftw", variants=variants, edges=[])
        pfft = dict(node, package="pfft", variants={}, edges=[("f", dt.DEFAULT, [])])
        stock = dict(
            status="sat",
            roots=["fftw precision:=double,float", "pfft"],
            root_hashes=["f", "p"],
            nodes={"f": fftw, "p": pfft},
        )
        native = dict(stock, worker_starts=1, ipc_bytes=100)
        self.assertEqual(check(stock, native), "same DAG")
        self.assertNotEqual(check(stock, dict(native, worker_starts=0)), "same DAG")
        changed = dict(fftw, variants=dict(variants, pfft_patches=False))
        mismatch = dict(native, nodes={"f": changed, "p": pfft})
        self.assertEqual(check(stock, mismatch), "variant regression: fftw")
        # Even two identical graphs are insufficient if neither imposes the FFTW edge.
        pfft["edges"] = []
        self.assertNotEqual(check(stock, native), "same DAG")

    def test_factory_reports_process_failure(self):
        paired = runpy.run_path(str(pathlib.Path(__file__).with_name("paired.py")))
        with patch.object(subprocess, "Popen") as start:
            process = start.return_value.__enter__.return_value
            process.returncode = -11
            process.communicate.return_value = ("", "failed during search")
            crash = paired["trial"]("clingo", "hpc-100", "minimal")
        self.assertEqual(crash["diagnostic"], "failed during search")
        failure = paired["agreement"]("hpc-100", crash, {"status": "sat"})
        self.assertEqual(failure, "clingo process failed: signal 11")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_concretization_cache(self):
        graph = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["graph"]
        config = spack.config.CONFIG
        fetch = asp.ConcretizationCache.fetch
        store = asp.ConcretizationCache.store
        events = []

        def read(cache, problem):
            self.assertEqual(cache.root.parent, pathlib.Path(directory))
            answer, stats = fetch(cache, problem)
            events.append("miss" if answer is None else "hit")
            return answer, stats

        def write(cache, problem, answer, statistics):
            self.assertEqual(cache.root.parent, pathlib.Path(directory))
            events.append("store")
            store(cache, problem, answer, statistics)

        def solve(solver, text, route, *, retry=False):
            request = Spec(text)
            out = io.StringIO() if retry else None
            with patch.object(encoding, "maxsat_worker", wraps=encoding.maxsat_worker) as worker:
                result, timer, stats = solver.solve_with_stats([request], out=out)
            self.assertEqual(worker.called, route == "native")
            if route == "native":
                self.assertEqual(events, [])
                self.assertIsNone(solver.fallback_reason)
                self.assertGreater(stats["ipc_bytes"], 0)
                self.assertGreater(stats["rounds"], 0)
            else:
                self.assertEqual(events, ["miss", "store"] if route == "miss" else ["hit"])
                self.assertEqual("solve" in timer.phases, route == "miss")
                self.assertIn("construct_specs", timer.phases)
                self.assertIn("summary", stats)
                if retry:
                    self.assertEqual(solver.fallback_reason, "ASP program requested")
                    self.assertTrue(out.getvalue())
            events.clear()
            (root,) = result.specs
            self.assertTrue(root.concrete)
            self.assertEqual(request, Spec(text))
            self.assertIs(result.specs_by_input[request], root)
            self.assertIs(root.variants["sigsegv"].value, request.variants["sigsegv"].value)
            return (root.dag_hash(), graph(result.specs)), stats

        on, off = "m4+sigsegv", "m4~sigsegv"
        with tempfile.TemporaryDirectory() as directory, spack.store.use_store(
            pathlib.Path(directory) / "store"
        ), config.override("concretizer:reuse", False), config.override(
            "concretizer:duplicates:strategy", "minimal"
        ), config.override(
            "concretizer:concretization_cache", {"enable": True, "url": directory}
        ), patch.object(asp.ConcretizationCache, "fetch", read), patch.object(
            asp.ConcretizationCache, "store", write
        ):
            context = spack.context.default()
            with config.override("concretizer:solver", "clingo"):
                stock = spack.solver.create_solver(context=context)
                first, stats = solve(stock, on, "miss")
                self.assertEqual(solve(stock, on, "hit"), (first, stats))
            with config.override("concretizer:solver", "maxsat"):
                solver = spack.solver.create_solver(context=context)
                self.assertEqual(solve(solver, on, "native")[0], first)
                changed, _ = solve(solver, off, "native")
                self.assertNotEqual(changed[0], first[0])
                # Request ASP output to retry without changing the stock problem or settings.
                self.assertEqual(solve(solver, on, "hit", retry=True), (first, stats))
                second, other_stats = solve(solver, off, "miss", retry=True)
                self.assertEqual(second, changed)
                self.assertEqual(solve(solver, on, "hit", retry=True), (first, stats))
            with config.override("concretizer:solver", "clingo"):
                stock = spack.solver.create_solver(context=context)
                self.assertEqual(solve(stock, off, "hit"), (second, other_stats))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_factored_targets(self):
        host = spack.spec.ArchSpec.default_arch().target
        if host == host.family:
            self.skipTest("requires a specialized host target")
        root = f"m4+sigsegv target={host.family}"
        trial = resolve([root], engine="maxsat-factored")
        self.assertIn("seed_s", trial)
        self.assertEqual(trial["roots"], [reference([root])[0].dag_hash()])
        conflict = resolve([root, f"m4 target={host}"], engine="maxsat-factored")
        self.assertEqual(conflict["fallback"], "unsat")
        self.assertEqual(conflict["status"], "unsat")
        split = resolve([root, "m4~sigsegv"], engine="maxsat-factored", unify="when_possible")
        self.assertEqual(split["status"], "sat")
        self.assertEqual(split["passes"][0]["fallback"], "partial coverage")
        self.assertEqual(sorted(i for p in split["passes"] for i in p["indices"]), [0, 1])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_shared_target_refinement(self):
        host = spack.spec.ArchSpec.default_arch().target
        if host.name not in ("zen2", "haswell"):
            self.skipTest("requires one of the two x86_64_v3 clients as host")
        roots = ["libpng target=haswell", "libtiff target=zen2"]
        with spack.config.CONFIG.override("concretizer:targets:host_compatible", False):
            expected = reference(roots)
            trial = resolve(roots)
            self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
            self.assertEqual(trial["roots"], [s.dag_hash() for s in expected])
            self.assertGreater(trial["restarts"], 0)
            conflict = resolve(["m4 target=haswell", "m4 target=zen2"])
            self.assertEqual(conflict["status"], "unsat")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_target_domains(self):
        host = spack.spec.ArchSpec.default_arch().target
        if host.family.name != "x86_64":
            self.skipTest("x86_64 target cases")
        other = "haswell" if host.name != "haswell" else "zen"
        config = spack.config.CONFIG
        for path, value, root in (
            ("concretizer:targets:granularity", "generic", "m4+sigsegv"),
            ("packages:all:target", ["x86_64"], "m4+sigsegv"),
            ("concretizer:targets:host_compatible", True, "m4+sigsegv target=x86_64"),
            ("concretizer:targets:host_compatible", True, "m4 target=x86_64:x86_64_v2"),
            ("concretizer:targets:host_compatible", False, f"m4+sigsegv target={other}"),
        ):
            with self.subTest(root=root, path=path), config.override(path, value):
                expected = reference([root])[0]
                trial = resolve([root])
                self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
                self.assertEqual(trial["roots"], [expected.dag_hash()])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_target_reuse(self):
        if spack.spec.ArchSpec.default_arch().target.family.name != "x86_64":
            self.skipTest("x86_64 target cases")
        measure = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["measure"]
        config = spack.config.CONFIG
        roots = ["m4+sigsegv", "libsigsegv"]
        with config.override("concretizer:targets:host_compatible", False), config.override(
            "packages:all:target", ["x86_64", "haswell"]
        ), config.override("concretizer:concretization_cache:enable", False), config.override(
            "concretizer:duplicates:strategy", "minimal"
        ):
            with config.override("concretizer:targets:granularity", "microarchitectures"):
                generic = reference(["libsigsegv@2.15 target=x86_64"], duplicates="minimal")[0]
                micro = reference(["libsigsegv@2.16 target=haswell"], duplicates="minimal")[0]
            offered = sorted([generic.dag_hash(), micro.dag_hash()])

            def factory(is_usable, configuration):
                return [spack.spec_filter.SpecFilter(lambda: [generic, micro], is_usable)]

            # Reuse of the newer library outranks m4's soft target preference, but
            # generic granularity removes that library from the target domain.
            for granularity, chosen in (("generic", generic), ("microarchitectures", micro)):
                with self.subTest(granularity=granularity), config.override(
                    "concretizer:targets:granularity", granularity
                ), config.override("concretizer:reuse", {"from": [{"type": "external"}]}):
                    with config.override("concretizer:solver", "clingo"):
                        expected = measure(roots, factory)
                    with config.override("concretizer:solver", "maxsat"), patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        actual = measure(roots, factory)
                    for trial, backend in ((expected, "clingo"), (actual, "maxsat")):
                        self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
                        self.assertEqual(trial["backend"], backend)
                        self.assertEqual(trial["eligible_hashes"], offered)
                        self.assertEqual(trial["reused_hashes"], [chosen.dag_hash()])
                        app, lib = trial["root_hashes"]
                        self.assertEqual(lib, chosen.dag_hash())
                        self.assertEqual(trial["nodes"][app]["target"], str(chosen.target))
                    self.assertGreater(actual["ipc_bytes"], 0)
                    self.assertEqual(actual["root_hashes"], expected["root_hashes"])
                    self.assertEqual(actual["nodes"], expected["nodes"])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_external_ties_and_modules(self):
        entries = [{"spec": "m4@1.4.19", "prefix": f"/opt/{name}"} for name in ("a", "b")]
        module = {"spec": "m4@1.4.19", "modules": ["m4/1.4.19"]}
        for choices in (entries, entries[::-1], [module]):
            with spack.config.CONFIG.override("packages:m4:externals", choices):
                expected = reference(["m4"])[0]
                self.assertTrue(expected.external)
                self.assertEqual(resolve(["m4"])["roots"], [expected.dag_hash()])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_architecture_only(self):
        with spack.config.CONFIG.override(
            "concretizer:externals:completion", "architecture_only"
        ), spack.config.CONFIG.override("concretizer:reuse", False):
            roots = ["m4+sigsegv"]
            expected = reference(roots, duplicates="minimal")
            with spack.config.CONFIG.override("concretizer:solver", "maxsat"), patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                solver = spack.solver.create_solver(context=spack.context.default())
                actual = solver.solve(list(map(Spec, roots))).specs
            self.assert_variant_parity(expected, actual)
            self.assertEqual(expected[0].dag_hash(), actual[0].dag_hash())
            self.assertNotIn("build_system", actual[0]["glibc"].variants)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_linux_libc_compatibility(self):
        host = spack.spec.ArchSpec.default_arch().os
        older = "earlierlinux"
        entries = [{"spec": f"libsigsegv@2.15 os={older}", "prefix": "/opt/earlier"}]
        roots = ["m4+sigsegv"]
        with spack.config.CONFIG.override(
            "packages:libsigsegv:externals", entries
        ), spack.config.CONFIG.override("concretizer:reuse", False):
            # Linux checks libc compatibility, not the direction of this OS mapping.
            for mapping in ({host: [older]}, {older: [host]}):
                with self.subTest(mapping=mapping), spack.config.CONFIG.override(
                    "concretizer:os_compatible", mapping
                ):
                    expected = reference(roots, duplicates="minimal")[0]
                    self.assertTrue(expected["libsigsegv"].external)
                    self.assertEqual(expected["libsigsegv"].os, older)
                    with spack.config.CONFIG.override(
                        "concretizer:solver", "maxsat"
                    ), patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        solver = spack.solver.create_solver(context=spack.context.default())
                        actual = solver.solve(list(map(Spec, roots))).specs[0]
                    self.assertEqual(actual.dag_hash(), expected.dag_hash())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_explicit_splices(self):
        config = spack.config.CONFIG
        roots = ["m4+sigsegv"]
        with tempfile.TemporaryDirectory() as directory, spack.store.use_store(
            directory
        ) as store, config.override("concretizer:reuse", False):
            replacement = spack.externals.external_spec(
                {"spec": "libsigsegv@2.15", "prefix": "/opt/replacement"}, repo=spack.repo.PATH
            )
            store.db.add(replacement)
            setting = "concretizer:splice:explicit"
            for transitive in (True, False):
                splice = {
                    "target": "libsigsegv",
                    "replacement": f"/{replacement.dag_hash()}",
                    "transitive": transitive,
                }
                with self.subTest(transitive=transitive), config.override(setting, [splice]):
                    expected = reference(roots, duplicates="minimal")[0]
                    with config.override("concretizer:solver", "maxsat"), patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        actual = spack.concretize.concretize_one(roots[0])
                    self.assertTrue(actual.spliced)
                    self.assertEqual(actual["libsigsegv"].dag_hash(), replacement.dag_hash())
                    self.assertEqual(actual.dag_hash(), expected.dag_hash())
                    restored = Spec.from_dict(actual.to_dict())
                    self.assertEqual(
                        restored.build_spec.dag_hash(), expected.build_spec.dag_hash()
                    )

            invalid = {"target": "libsigsegv", "replacement": "libsigsegv@2.15"}
            with config.override(setting, [invalid]), config.override(
                "concretizer:solver", "maxsat"
            ), patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ):
                with self.assertRaisesRegex(asp.InvalidSpliceError, "specified by hash"):
                    spack.concretize.concretize_one(roots[0])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_reuse_spliced_environment(self):
        graph = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["graph"]
        config = spack.config.CONFIG
        build, original = reference(["grep+pcre", "pcre2~jit"], duplicates="minimal")
        (replacement,) = reference(["pcre2+jit"], duplicates="minimal")
        deployed = build.splice(replacement)
        with tempfile.TemporaryDirectory() as directory, config.override(
            "concretizer:concretization_cache:enable", False
        ):
            env = ev.create_in_dir(directory, with_view=False)
            env.add("grep+pcre")
            env.add_concrete_spec(Spec("grep+pcre"), deployed)
            env.write()
            env = ev.Environment(directory)
            (locked,) = env.concrete_roots()
            before = locked.to_dict()
            factory = ReusableSpecsFactory(env=env, group=DEFAULT_USER_SPEC_GROUP)
            context = spack.context.default()
            source = {"type": "environment"}
            parent, child = deployed.dag_hash(), replacement.dag_hash()
            for policy, offered, reuse in (
                ({"from": [source]}, {parent, child}, True),
                ({"roots": False, "from": [source]}, {child}, False),
                # The parent cannot impose a deployment dependency excluded by the selector.
                ({"from": [dict(source, include=["grep"])]}, {parent}, False),
            ):
                with self.subTest(policy=policy), config.override("concretizer:reuse", policy):
                    with config.override("concretizer:solver", "clingo"):
                        stock = spack.solver.create_solver(context=context, specs_factory=factory)
                        (expected,) = stock.solve([Spec("grep")]).specs
                    self.assertEqual(expected.spliced, reuse)
                    self.assertTrue(expected.satisfies("+pcre" if reuse else "~pcre"))
                    inputs = [Spec("grep")]
                    with config.override("concretizer:solver", "maxsat"), patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        solver = spack.solver.create_solver(context=context, specs_factory=factory)
                        selected = solver.selector.reusable_specs(inputs)
                        self.assertEqual(
                            {s.dag_hash() for s in selected if s.name in ("grep", "pcre2")},
                            offered,
                        )
                        result, _, stats = solver.solve_with_stats(inputs)
                    self.assertEqual(inputs, [Spec("grep")])
                    self.assertEqual(locked.to_dict(), before)
                    actual = result.specs_by_input[inputs[0]]
                    self.assertEqual(
                        {parent, child}.intersection(stats["reused_hashes"]),
                        {parent, child} if reuse else set(),
                    )
                    self.assertEqual(graph([actual]), graph([expected]))
                    if reuse:
                        self.assertEqual(actual.dag_hash(), parent)
                        self.assertEqual(graph([actual.build_spec]), graph([build]))
                        self.assertEqual(actual["pcre2"].dag_hash(), child)
                        self.assertEqual(
                            actual.build_spec["pcre2"].dag_hash(), original.dag_hash()
                        )

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_partial_splices(self):
        qa = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))
        config = spack.config.CONFIG
        inputs = [Spec("m4@1.4.20+sigsegv"), Spec("m4@1.4.21+sigsegv")]
        with tempfile.TemporaryDirectory() as directory, spack.store.use_store(
            directory
        ) as store, config.override("concretizer:reuse", False), config.override(
            "concretizer:unify", "when_possible"
        ), config.override("concretizer:concretization_cache:enable", False):
            context = spack.context.default()
            replacement = spack.externals.external_spec(
                {"spec": "libsigsegv@2.15", "prefix": "/opt/replacement"}, repo=context.repo
            )
            store.db.add(replacement)
            for transitive in (True, False):
                splice = {
                    "target": "libsigsegv",
                    "replacement": f"/{replacement.dag_hash()}",
                    "transitive": transitive,
                }
                with self.subTest(transitive=transitive), config.override(
                    "concretizer:splice:explicit", [splice]
                ), config.override("concretizer:solver", "maxsat"):
                    expected = list(asp.Solver(context=context).solve_in_rounds(inputs))
                    solver = spack.solver.create_solver(context=context)
                    with patch.object(
                        asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
                    ), patch.object(solver, "_run_round", wraps=solver._run_round) as run:
                        actual = list(solver.solve_in_rounds(inputs))
                    first, second = (r.specs[0] for r in actual)
                    self.assertTrue(first.spliced)
                    # Intransitive replacement can mark the second root spliced again.
                    # Check the library chosen *before* that replacement.
                    self.assertEqual(
                        second.build_spec["libsigsegv"].dag_hash(), replacement.dag_hash()
                    )
                    self.assertEqual(second["libsigsegv"].dag_hash(), replacement.dag_hash())
                    # Check what the second round admitted, not just what it was offered.
                    inventory = run.call_args.args[2]
                    admitted = {s.dag_hash() for specs in inventory.values() for s in specs}
                    self.assertIn(first.dag_hash(), admitted)
                    self.assertNotIn(first.build_spec.dag_hash(), admitted)
                    self.assertNotIn(first.build_spec["libsigsegv"].dag_hash(), admitted)
                    self.assertEqual(len(expected), len(actual))
                    for ref, result in zip(expected, actual):
                        self.assertEqual(list(ref.specs_by_input), list(result.specs_by_input))
                        self.assertEqual(qa["graph"](ref.specs), qa["graph"](result.specs))
                        self.assertEqual(ref.specs[0].spliced, result.specs[0].spliced)
                        self.assertEqual(
                            qa["graph"]([ref.specs[0].build_spec]),
                            qa["graph"]([result.specs[0].build_spec]),
                        )

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_partial_splice_retry(self):
        config = spack.config.CONFIG
        inputs = [Spec("m4@1.4.20+sigsegv"), Spec("m4@1.4.21+sigsegv")]
        with tempfile.TemporaryDirectory() as directory, spack.store.use_store(
            directory
        ) as store, config.override("concretizer:reuse", False), config.override(
            "concretizer:solver", "maxsat"
        ):
            context = spack.context.default()
            replacement = spack.externals.external_spec(
                {"spec": "libsigsegv@2.15 platform=darwin", "prefix": "/opt/replacement"},
                repo=context.repo,
            )
            store.db.add(replacement)
            splice = {"target": "libsigsegv", "replacement": f"/{replacement.dag_hash()}"}
            with config.override("concretizer:splice:explicit", [splice]), patch.object(
                asp.Solver, "solve_in_rounds", return_value=iter(["clingo"])
            ) as fallback, contextlib.redirect_stdout(io.StringIO()) as output:
                solver = spack.solver.create_solver(context=context)
                self.assertEqual(list(solver.solve_in_rounds(inputs, stats=True)), ["clingo"])
                self.assertIn("previous round outside the target domain", solver.fallback_reason)
                self.assertIs(fallback.call_args.args[0], inputs)
                self.assertNotIn("MaxSAT statistics:", output.getvalue())

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_configured_externals(self):
        config = spack.config.CONFIG
        entries = [{"spec": f"m4@{v}", "prefix": f"/opt/m4-{v}"} for v in ("1.4.18", "1.4.19")]
        with config.override("packages:m4:externals", entries):
            for mode in ("architecture_only", "default_variants"):
                with config.override("concretizer:externals:completion", mode):
                    expected = reference(["m4"])[0]
                    self.assertTrue(expected.external)
                    trial = resolve(["m4"])
                    self.assertEqual(trial["status"], "sat", trial)
                    self.assertEqual(trial["roots"], [expected.dag_hash()])
                    with config.override("concretizer:solver", "maxsat"), config.override(
                        "concretizer:reuse", False
                    ), patch.object(
                        asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                    ):
                        actual = spack.concretize.concretize_one("m4")
                        self.assertEqual(actual.dag_hash(), expected.dag_hash())
            with config.override("packages:m4:buildable", False):
                expected = reference(["m4@1.4.18"])[0]
                self.assertEqual(resolve(["m4@1.4.18"])["roots"], [expected.dag_hash()])
                self.assertEqual(resolve(["m4@1.4.17"])["status"], "unsat")

    def test_release_conditional_build_system(self):
        metadata = live.Metadata(["sz@1.4.12.3"], None, None)
        key = metadata.domain(metadata.roots[0])
        for version, expected in (("1.4.12.3", "autotools"), ("2.1.12.5", "cmake")):
            self.assertEqual(
                {
                    node.variants["build_system"].values
                    for node in metadata.domains[key]
                    if str(node.version) == version
                },
                {(expected,)},
            )

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_build_clients_share_the_larger_group(self):
        self.compare_graph(["py-flask"], duplicates="minimal")

    def test_conditional_variant_choices_remain_independent(self):
        metadata = live.Metadata(["hdf5+cxx~shared~mpi cxxstd=17"], None, None)
        key = metadata.domain(metadata.roots[0])
        for version in ("1.12.2", "1.14.6"):
            choices = set()
            for node in metadata.domains[key]:
                if str(node.version) != version:
                    continue
                variants = node.variants
                mpi = variants["mpi"].value
                self.assertEqual("subfiling" in variants, mpi and version == "1.14.6")
                self.assertEqual("cxxstd" in variants, variants["cxx"].value)
                std = variants["cxxstd"].value if "cxxstd" in variants else None
                choices.add((mpi, variants["shared"].value, std))
            self.assertEqual(
                choices,
                {
                    (mpi, shared, std)
                    for mpi in (False, True)
                    for shared in (False, True)
                    for std in (None, "11", "17")
                },
            )

    def compare_graph(self, roots, *, duplicates="none"):
        trial = resolve(roots, duplicates=duplicates)
        self.assertEqual(trial["status"], "sat", trial)
        expected = reference(roots, duplicates=duplicates)
        self.assertEqual(trial["roots"], [s.dag_hash() for s in expected])
        self.assertEqual(
            {h: node["edges"] for h, node in trial["nodes"].items()},
            {
                s.dag_hash(): sorted(
                    (e.spec.dag_hash(), dt.flag_to_tuple(e.depflag), e.virtuals)
                    for e in s.edges_to_dependencies()
                )
                for root in expected
                for s in root.traverse()
            },
        )
        return trial

    def test_release_leaf(self):
        roots = ["ca-certificates-mozilla"]
        trial = resolve(roots)
        self.assertEqual(trial["status"], "sat", trial)
        self.assertEqual(trial["roots"], [reference(roots)[0].dag_hash()])

    def test_m4_graph(self):
        for root in ("m4+sigsegv", "m4~sigsegv"):
            with self.subTest(root=root):
                trial = self.compare_graph([root])
                self.assertEqual("builtin.libsigsegv" in trial["domains"], root == "m4+sigsegv")

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_independent_roots(self):
        roots = ["m4+sigsegv", "m4~sigsegv", "m4+sigsegv"]
        self.assertEqual(resolve(roots)["status"], "unsat")
        batch = resolve(roots, unify=False)
        self.assertEqual(batch["status"], "sat", batch)
        self.assertEqual([r["root"] for r in batch["results"]], roots)
        for root, result in zip(roots, batch["results"]):
            alone = resolve([root])
            for key in ("roots", "nodes", "objective_costs", "selected"):
                self.assertEqual(result[key], alone[key])

        failed = resolve([roots[0], "libiconv@1.14"], unify=False)
        self.assertEqual(failed["status"], "unsat", failed)
        self.assertEqual(failed["failed_index"], 1)
        self.assertNotIn("results", failed)
        self.assertNotIn("m4", str(failed["reasons"]))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_maximum_coverage_rounds(self):
        roots = ["hdf5~mpi", "netcdf-c+mpi", "h5bench"]
        result = resolve(roots, unify="when_possible", duplicates="minimal")
        self.assertEqual(result["status"], "sat", result)
        first, second = result["passes"]
        self.assertEqual(first["indices"], [1, 2])
        alone = resolve(roots[1:], unify="when_possible", duplicates="minimal")["passes"][0]
        # HDF5 is selected only as a dependency. Its cost must not move to
        # the root priorities merely because the skipped request names it.
        self.assertEqual(first["objective_costs"][1:], alone["objective_costs"][1:])
        self.assertEqual(second["indices"], [0])
        self.assertEqual(result["roots"], second["roots"] + first["roots"])
        self.assertTrue(second["reused_hashes"])
        self.assertLessEqual(set(second["reused_hashes"]), set(first["nodes"]))

        failed = resolve(["m4", "libiconv@1.14"], unify="when_possible")
        self.assertEqual(failed["status"], "unsat", failed)
        self.assertEqual(failed["remaining"], [1])
        self.assertEqual([step["indices"] for step in failed["passes"]], [[0]])
        self.assertNotIn("roots", failed)
        self.assertIn("conflicts(@1.14)", str(failed["reasons"]))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_round_ties(self):
        roots = ["libsigsegv@2.14", "libsigsegv@2.16", "libsigsegv@2.15"]
        result = resolve(roots, unify="when_possible")
        self.assertEqual(result["status"], "sat", result)
        self.assertEqual([p["indices"] for p in result["passes"]], [[1], [2], [0]])
        for step in result["passes"]:
            self.assertEqual(step["roots"], [result["roots"][step["indices"][0]]])
        for variants in (["m4+sigsegv", "m4~sigsegv"], ["m4~sigsegv", "m4+sigsegv"]):
            trial = resolve(variants, unify="when_possible")
            self.assertEqual(trial["passes"][0]["indices"], [variants.index("m4~sigsegv")])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_included_environment_filters_and_pins(self):
        kept = reference(["libsigsegv@2.15"])[0]
        with tempfile.TemporaryDirectory() as directory:
            source = ev.create_in_dir(pathlib.Path(directory) / "source", with_view=False)
            source.add("libsigsegv@2.15")
            source.add_concrete_spec(Spec("libsigsegv@2.15"), kept)
            source.write()
            consumer = pathlib.Path(directory) / "consumer"
            consumer.mkdir()
            (consumer / "spack.yaml").write_text(
                "spack:\n  include: [../source/spack.lock]\n  specs: []\n  view: false\n"
            )
            env = ev.Environment(str(consumer))
            env.include_concrete_envs()
            factory = ReusableSpecsFactory(env=env, group=DEFAULT_USER_SPEC_GROUP)
            policy = {"from": [{"type": "environment", "include": ["libsigsegv"]}]}
            included = resolve(["libsigsegv"], reuse=policy, specs_factory=factory)
            self.assertEqual(included["reused_hashes"], [kept.dag_hash()])
            excluded = {"from": [{"type": "environment", "exclude": ["libsigsegv"]}]}
            fresh = resolve(["libsigsegv"], reuse=excluded, specs_factory=factory)
            self.assertNotIn(kept.dag_hash(), fresh["eligible_hashes"])
            pinned = resolve([kept], reuse=excluded, specs_factory=factory, unify="when_possible")
            self.assertEqual(pinned["roots"], [kept.dag_hash()])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_incremental_environment_rounds(self):
        root = Spec("m4+sigsegv")
        kept = reference([str(root), "libsigsegv@2.15"])[0]
        with tempfile.TemporaryDirectory() as directory, spack.config.CONFIG.override(
            "concretizer:unify", "when_possible"
        ), spack.config.CONFIG.override("concretizer:reuse", False):
            env = ev.create_in_dir(directory, with_view=False)
            env.add(root)
            env.add_concrete_spec(root, kept)
            env.write()
            env = ev.Environment(directory)
            env.add("libsigsegv@2.16")
            planner = ev.EnvironmentConcretizer(env)
            new, retained = planner._partition_user_specs(group=DEFAULT_USER_SPEC_GROUP)
            pairs = planner._user_spec_pairs(new, retained)
            trial = resolve([c or str(a) for a, c in pairs], unify="when_possible")
            self.assertEqual(trial["status"], "sat", trial)
            self.assertEqual(len(trial["passes"]), 2)
            self.assertEqual(trial["roots"][1], kept.dag_hash())
            with spack.config.CONFIG.override("concretizer:solver", "maxsat"), patch.object(
                asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")
            ):
                env.concretize(force=False)
            env.write()
            locked = dict(ev.Environment(directory).concretized_specs())
            self.assertEqual(trial["roots"], [locked[a].dag_hash() for a, _ in pairs])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_local_reuse(self):
        baseline = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))
        root = "m4+sigsegv"
        older = reference([root, "libsigsegv@2.15"])[0]
        newer = reference([root, "libsigsegv@2.16"])[0]
        self.assertEqual(older.version, newer.version)
        self.assertNotEqual(older.dag_hash(), newer.dag_hash())
        retained = resolve([older, root], unify="when_possible")
        self.assertEqual(retained["status"], "sat", retained)
        self.assertEqual(retained["roots"], [older.dag_hash()] * 2)
        self.assertEqual(retained["passes"][0]["indices"], [0, 1])
        inventory = [older, newer, older["libsigsegv"], newer["libsigsegv"]]

        def factory(is_usable, configuration):
            return [spack.spec_filter.SpecFilter(lambda: inventory, is_usable)]

        factored = resolve(
            [f"{root} target={newer.target}"],
            engine="maxsat-factored",
            reuse=True,
            specs_factory=factory,
        )
        self.assertEqual(factored["roots"], [newer.dag_hash()])
        self.assertIn(newer.dag_hash(), factored["reused_hashes"])

        def compare(roots, mode, expected):
            with contextlib.ExitStack() as stack:
                for path, value in (
                    ("reuse", live.local_reuse(mode, factory)),
                    ("duplicates:strategy", "none"),
                    ("concretization_cache:enable", False),
                ):
                    stack.enter_context(spack.config.CONFIG.override(f"concretizer:{path}", value))
                ref = baseline["measure"](roots, factory if mode else None)
                trial = baseline["measure_live"](roots, "maxsat", mode, factory)
            self.assertEqual(ref["status"], "sat", ref)
            self.assertEqual(trial["status"], "sat", trial)
            self.assertEqual(trial.get("eligible_hashes", []), ref["eligible_hashes"])
            self.assertEqual(trial.get("reused_hashes", []), ref["reused_hashes"])
            self.assertEqual(set(ref["reused_hashes"]), {s.dag_hash() for s in expected})
            self.assertEqual(trial["root_hashes"], ref["root_hashes"])
            self.assertEqual(
                {h: n["edges"] for h, n in trial["nodes"].items()},
                {h: n["edges"] for h, n in ref["nodes"].items()},
            )
            return trial

        compare([root], False, [])
        compare([root], "dependencies", [newer["libsigsegv"]])
        compare([root], True, [newer, newer["libsigsegv"]])
        compare([root, "libsigsegv@2.15"], True, [older, older["libsigsegv"]])
        compare([root, "libsigsegv@2.14"], True, [])
        separate = resolve(
            [root, "libsigsegv", root], unify=False, reuse="dependencies", specs_factory=factory
        )
        self.assertEqual(separate["status"], "sat", separate)
        first, library, repeated = separate["results"]
        self.assertEqual(first["reused_hashes"], [newer["libsigsegv"].dag_hash()])
        self.assertEqual(library["eligible_hashes"], [])
        self.assertEqual(library["reused_hashes"], [])
        self.assertEqual(first["reused_hashes"], repeated["reused_hashes"])
        # Retain the old build tool inside M4 without pinning the separate fresh root.
        trial = compare([root, "gmake@4.3"], True, [newer, newer["libsigsegv"]])
        self.assertIn(newer["gmake"].dag_hash(), trial["nodes"])
        self.assertNotEqual(newer["gmake"].dag_hash(), trial["root_hashes"][1])

    def test_parallel_io(self):
        trial = self.compare_graph(["hdf5+mpi", "netcdf-c+mpi"])
        mpi = [
            child
            for root in trial["roots"]
            for child, _, virtuals in trial["nodes"][root]["edges"]
            if "mpi" in virtuals
        ]
        self.assertEqual(len(mpi), 2)
        self.assertEqual(mpi[0], mpi[1])
        self.assertTrue(trial["nodes"][mpi[0]]["spec"].startswith("openmpi@"))

    def test_serial_hdf5_conflict(self):
        roots = ["hdf5~mpi", "netcdf-c+mpi"]
        trial = resolve(roots)
        self.assertEqual(trial["status"], "unsat", trial)
        for i, root in enumerate(roots):
            self.assertIn(f"root {i}: {root}", trial["reasons"])
        self.assertIn("depends_on(hdf5+mpi) when +mpi", str(trial["reasons"]))
        with self.assertRaisesRegex(asp.UnsatisfiableSpecError, "netcdf-c depends on hdf5"):
            reference(roots)

    def test_transitive_jupyter_conflict(self):
        roots = ["py-jupyterlab@4.6", "py-jsonschema~format-nongpl"]
        trial = resolve(roots, duplicates="minimal")
        self.assertEqual(trial["status"], "unsat", trial.get("diagnostic"))
        self.assertEqual(trial["explanation_engine"], "pubgrub")
        self.assertFalse(trial["direct_conflicts"])
        for i, root in enumerate(roots):
            self.assertIn(f"root {i}: {root}", trial["reasons"])
        self.assertTrue(
            any(
                reason.startswith("py-jupyter-events@")
                and "depends_on(py-jsonschema@4.18:+format-nongpl)" in reason
                for reason in trial["reasons"]
            )
        )

    def test_extended_io_sharing(self):
        roots = "hdf5+mpi netcdf-c+mpi netcdf-fortran parallel-netcdf h5bench openpmd-api"
        trial = self.compare_graph(roots.split())
        hdf5, netcdf, fortran, parallel, bench, openpmd = trial["roots"]

        def children(root, virtual=None):
            return {
                child
                for child, _, virtuals in trial["nodes"][root]["edges"]
                if virtual is None or virtual in virtuals
            }

        self.assertIn(netcdf, children(fortran))
        for root in (netcdf, bench, openpmd):
            self.assertIn(hdf5, children(root))
        mpi = children(hdf5, "mpi")
        self.assertEqual(len(mpi), 1)
        for root in (netcdf, parallel, bench, openpmd):
            self.assertEqual(children(root, "mpi"), mpi)
        runtime = children(fortran, "fortran-rt")
        self.assertEqual(len(runtime), 1)
        for root in (fortran, parallel, bench):
            self.assertEqual(children(root, "libgfortran"), runtime)
        release = Spec(trial["nodes"][bench]["spec"])
        recipe = spack.repo.PATH.get_pkg_class("h5bench")
        self.assertTrue(
            any(
                version in release.versions and f"commit={attrs['commit']}" in release
                for version, attrs in recipe.versions.items()
                if attrs.get("commit")
            )
        )

    def test_independent_serial_hdf5_causes(self):
        extra = ["netcdf-fortran", "parallel-netcdf", "h5bench", "openpmd-api"]
        for netcdf, expected in (("netcdf-c+mpi", {1, 4}), ("netcdf-c~mpi", {4})):
            with self.subTest(netcdf=netcdf):
                trial = resolve(["hdf5~mpi", netcdf, *extra])
                self.assertEqual(trial["status"], "unsat", trial)
                causes = trial["direct_conflicts"]
                self.assertEqual({c["root"] for c in causes}, expected)
                conditional = trial["conditional_conflicts"]
                self.assertEqual([c["root"] for c in conditional], [5])
                for cause in causes + conditional:
                    self.assertEqual(cause["against"], 0)
                    self.assertTrue(Spec(cause["requires"]).satisfies("hdf5+mpi"))
        control = resolve(["hdf5~mpi", "netcdf-c~mpi", *extra[:2]])
        self.assertEqual(control["status"], "sat", control)
        for root in ("h5bench", "openpmd-api+hdf5+mpi"):
            with self.subTest(root=root):
                trial = resolve(["hdf5~mpi", root])
                self.assertEqual(trial["status"], "unsat", trial)
                self.assertIn(f"root 1: {root}", trial["reasons"])
                self.assertTrue(
                    any("depends_on(hdf5" in r and "+mpi)" in r for r in trial["reasons"])
                )

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_ambiguous_root_guard_retry(self):
        config = spack.config.CONFIG
        pair = ["hdf5~mpi", "openpmd-api"]
        for strategy, roots in (
            ("minimal", pair),
            ("none", pair),
            ("none", pair + ["hdf5"]),
            ("none", ["hdf5~mpi", "openpmd-api mpi=*"]),
        ):
            inputs = list(map(Spec, roots))
            with self.subTest(strategy=strategy, roots=roots), config.override(
                "concretizer:duplicates:strategy", strategy
            ), config.override("concretizer:solver", "maxsat"), config.override(
                "concretizer:reuse", False
            ), patch.object(encoding, "maxsat", side_effect=AssertionError("search")):
                solver = spack.solver.create_solver(context=spack.context.default())
                with patch.object(asp.Solver, "solve_with_stats") as unified, patch.object(
                    asp.Solver, "solve_in_rounds", return_value=()
                ) as partial:
                    self.assertIs(solver.solve_with_stats(inputs), unified.return_value)
                    self.assertIn("ambiguous root variant guard", solver.fallback_reason)
                    self.assertEqual(list(solver.solve_in_rounds(inputs)), [])
                    self.assertIn("ambiguous root variant guard", solver.fallback_reason)
                for retry in (unified, partial):
                    retry.assert_called_once()
                    self.assertIs(retry.call_args.args[0], inputs)
                self.assertEqual(inputs, list(map(Spec, roots)))
                trial = resolve(roots, duplicates=strategy)
                self.assertEqual(trial["status"], "unsupported")
                self.assertEqual(trial["diagnostic"], solver.fallback_reason)

    def test_openpmd_can_disable_hdf5(self):
        if USE_MAXSAT:
            # Both repairs tie. Require the full stock DAG on the original unpinned
            # request, via the factory retry, not a particular native tie-break.
            roots = ["hdf5~mpi", "openpmd-api"]
            graph = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["graph"]
            config = spack.config.CONFIG
            with config.override("concretizer:solver", "maxsat"), config.override(
                "concretizer:duplicates:strategy", "none"
            ), config.override("concretizer:reuse", False), config.override(
                "concretizer:concretization_cache:enable", False
            ):
                solver = spack.solver.create_solver(context=spack.context.default())
                actual = solver.solve(list(map(Spec, roots))).specs
            self.assertIn("ambiguous root variant guard", solver.fallback_reason)
            expected = reference(roots)
            self.assertEqual([s.dag_hash() for s in actual], [s.dag_hash() for s in expected])
            self.assertEqual(graph(actual), graph(expected))
            self.assertTrue(actual[1].satisfies("~hdf5+mpi"))
            self.assertFalse(actual[1].edges_to_dependencies(name="hdf5"))
            return
        trial = self.compare_graph(["hdf5~mpi", "openpmd-api"])
        openpmd = trial["nodes"][trial["roots"][1]]
        self.assertIn("~hdf5", openpmd["spec"])
        self.assertNotIn(trial["roots"][0], {child for child, _, _ in openpmd["edges"]})

    @unittest.skipUnless(USE_MAXSAT, "requires the MaxSAT worker")
    def test_native_pinned_root_guard(self):
        config = spack.config.CONFIG
        for strategy, pin in (("none", "+mpi"), ("minimal", "+hdf5")):
            roots = ["hdf5~mpi", f"openpmd-api{pin}"]
            with self.subTest(pin=pin), config.override(
                "concretizer:duplicates:strategy", strategy
            ), config.override("concretizer:solver", "maxsat"), config.override(
                "concretizer:reuse", False
            ):
                trial = self.compare_graph(roots, duplicates=strategy)
                solver = spack.solver.create_solver(context=spack.context.default())
                with patch.object(
                    asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
                ):
                    hdf5, openpmd = solver.solve(list(map(Spec, roots))).specs
                self.assertEqual([hdf5.dag_hash(), openpmd.dag_hash()], trial["roots"])
                self.assertTrue(openpmd.satisfies("~hdf5+mpi" if pin == "+mpi" else "+hdf5~mpi"))
                self.assertEqual(bool(openpmd.edges_to_dependencies(name="hdf5")), pin == "+hdf5")

    def test_hdf5_guard_on_netcdf_mpi_edge(self):
        # Without an explicit NetCDF MPI request, only static parallel HDF5 adds this edge.
        for shared in ("+shared", "~shared"):
            with self.subTest(shared=shared):
                trial = resolve([f"hdf5+mpi{shared}", "netcdf-c~mpi", "netcdf-fortran"])
                self.assertEqual(trial["status"], "sat", trial)
                edges = trial["nodes"][trial["roots"][1]]["edges"]
                self.assertEqual(any("mpi" in v for _, _, v in edges), shared == "~shared")
                # The Fortran rule also needs static NetCDF-C, not just static parallel HDF5.
                edges = trial["nodes"][trial["roots"][2]]["edges"]
                self.assertFalse(any("mpi" in v for _, _, v in edges))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_wheel_cycle_after_restart(self):
        initial_cuts = []
        optimize = encoding.maxsat

        def observe(packages, *args, **kwargs):
            if not kwargs["sent"]:
                initial_cuts.append(any(k.startswith("@cycle:") for k in packages))
            return optimize(packages, *args, **kwargs)

        with patch.object(encoding, "maxsat", observe):
            result = resolve(["py-wheel@0.48.0"], duplicates="minimal")
        self.assertEqual(result["status"], "sat", result.get("diagnostic"))
        self.assertFalse(initial_cuts[0])
        self.assertTrue(any(initial_cuts[1:]))

    def test_wheel_bootstrap(self):
        roots = ["py-wheel@0.48.0"]
        result = self.compare_graph(roots, duplicates="minimal")
        versions = {
            n["spec"].split()[0]
            for n in result["nodes"].values()
            if n["spec"].startswith("py-wheel@")
        }
        self.assertEqual(versions, {"py-wheel@0.37.1", "py-wheel@0.48.0"})
        blocked = resolve(roots, duplicates="none")
        self.assertEqual(blocked["status"], "unsat")
        self.assertIn("dependency cycle", str(blocked["reasons"]))

    def test_sibling_package_conflict_requires_an_unpinned_split(self):
        trial = self.compare_graph(["py-cython", "py-setuptools@84.2.1"], duplicates="minimal")
        builds = {}
        for node in trial["nodes"].values():
            for child, _, _ in node["edges"]:
                spec = trial["nodes"][child]["spec"]
                if spec.startswith("py-wheel@"):
                    builds[Spec(node["spec"]).name] = spec.split()[0]
        self.assertEqual(builds["py-cython"], "py-wheel@0.48.0")
        self.assertEqual(builds["py-packaging"], "py-wheel@0.37.1")

    def test_mandatory_build_conflict_respects_deprecation_policy(self):
        for root in ("py-pytest", "py-pillow"):
            trial = resolve(["m4", root], duplicates="none")
            self.assertEqual(trial["status"], "unsat")
            proof = trial["build_conflict"]
            self.assertEqual(proof["root"], 1)
            self.assertIn("0.37.1", proof["excluded"])
            self.assertIn("version_deprecated", proof["deprecated"]["0.45.1"])
            self.assertIn("py-packaging", str(proof["cycles"]))
            self.assertNotIn("m4", trial["diagnostic"])
        with spack.config.CONFIG.override(
            "packages:py-wheel:deprecation:allow", [{"labels": ["version_deprecated"]}]
        ):
            trial = resolve(["py-pytest"], duplicates="none")
            self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
            self.assertTrue(
                any(n["spec"].startswith("py-wheel@0.45.1 ") for n in trial["nodes"].values())
            )

    def test_static_netcdf_can_disable_conflicting_defaults(self):
        trial = resolve(["netcdf-c~shared"])
        self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
        node = Spec(trial["nodes"][trial["roots"][0]]["spec"])
        self.assertTrue(node.satisfies("~shared~blosc~szip~zstd"))

    def test_one_rebuild_repairs_simultaneous_boolean_conflicts(self):
        metadata = live.Metadata(["trilinos~tpetra"], None, None)
        key = metadata.domain(metadata.roots[0])
        index, selected = next(
            (i, spec)
            for i, spec in enumerate(metadata.domains[key])
            if spec.satisfies("@17:~tpetra+amesos2+ifpack2+muelu~shylu")
        )
        with self.assertRaises(live.DomainChanged):
            metadata.expand(key, index)

        rebuilt = metadata.recipes.domain(metadata.packages[key])
        same_release = [s for s in rebuilt if s.version == selected.version]
        self.assertTrue(any(s.satisfies("~tpetra~amesos2~ifpack2~muelu") for s in same_release))
        self.assertTrue(any(s.satisfies("+tpetra+amesos2+ifpack2+muelu") for s in same_release))
        # +shylu is also forbidden by ~tpetra, but was not active on this candidate.
        self.assertFalse(any(s.satisfies("+shylu") for s in same_release))

    def test_conflict_guard_can_change_before_repairing_siblings(self):
        with spack.config.CONFIG.override("packages:netcdf-c:variants", "~shared"):
            cache = live.RecipeCache()
            cache.read_package_rules()
            metadata = live.Metadata(["netcdf-c"], None, None, cache)
            key = metadata.domain(metadata.roots[0])
            index = next(
                i
                for i, s in enumerate(metadata.domains[key])
                if s.satisfies("@4.9:~shared+szip+blosc+zstd")
            )
            with self.assertRaises(live.DomainChanged):
                metadata.expand(key, index)
            # Changing the shared-library guard can resolve all three conflicts.
            rebuilt = metadata.recipes.domain(metadata.packages[key])
            self.assertTrue(any(s.satisfies("@4.9:+shared") for s in rebuilt))
            self.assertTrue(all(s.satisfies("+szip+blosc+zstd") for s in rebuilt))

    def test_mixed_roots_and_unresolved_provenance(self):
        for root in ("netcdf-c@main", "h5bench@develop"):
            with self.subTest(root=root):
                self.assertEqual(resolve([root])["status"], "unsupported")
        serial = resolve(["hdf5@1.12~mpi", "m4+sigsegv"])
        self.assertEqual(serial["status"], "sat", serial)
        self.assertNotIn("virtual:mpi", serial["domains"])
        hdf5 = serial["nodes"][serial["roots"][0]]["spec"]
        self.assertTrue(hdf5.startswith("hdf5@1.12."))
        self.assertNotIn("subfiling", hdf5)

    def test_conditional_consumers_do_not_prove_a_conflict(self):
        trial = resolve(["hdf5~mpi", "py-h5py", "py-netcdf4", "h5bench", "m4"])
        self.assertEqual(trial["status"], "unsat")
        self.assertEqual({c["root"] for c in trial["direct_conflicts"]}, {3})
        self.assertEqual({c["root"] for c in trial["conditional_conflicts"]}, {1, 2})
        self.assertNotIn("m4", str(trial["reasons"]))

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_configured_compiler_families(self):
        externals = live.host_toolchain(spack.context.default())
        if not externals.get(live.CLANG) or not externals.get("builtin.gcc"):
            self.skipTest("requires configured Clang and GCC")
        for family in ("builtin.gcc", live.CLANG):
            for compiler in externals[family]:
                if not compiler.satisfies("cxx"):
                    continue
                roots = [f"zlib-ng %{compiler.name}@={compiler.version}"]
                with self.subTest(roots=roots):
                    trial = resolve(roots)
                    self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
                    self.assertEqual(trial["roots"], [reference(roots)[0].dag_hash()])
                    self.assertEqual(
                        "builtin.gcc-runtime" in trial["selected"], family == "builtin.gcc"
                    )

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_distinct_llvm_compiler_and_library(self):
        externals = live.host_toolchain(spack.context.default())
        if not any(s.satisfies("@18") for s in externals.get(live.CLANG, ())) or not any(
            s.satisfies("cxx") for s in externals.get("builtin.gcc", ())
        ):
            self.skipTest("requires configured Clang 18 and GCC")
        roots = ["zlib-ng %llvm@18", "py-llvmlite"]
        with spack.config.CONFIG.override("concretizer:duplicates:strategy", "minimal"):
            zlib, binding = self.assert_compiler_parity(roots)
            self.assertTrue(zlib["c"].external)
            self.assertEqual(binding["c"].name, "gcc")
            self.assertFalse(binding["libllvm"].external)
            self.assertIs(binding["libllvm"]["c"], zlib["c"])
        with spack.config.CONFIG.override("concretizer:duplicates:max_dupes:llvm", 1):
            limited = resolve(roots, duplicates="minimal")
            self.assertEqual(limited["status"], "unsupported")
            self.assertIn("LLVM as both compiler and library", limited["diagnostic"])

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_clang_with_gnu_fortran(self):
        externals = live.host_toolchain(spack.context.default())
        clang = [s.version for s in externals.get(live.CLANG, ()) if s.satisfies("cxx")]
        gcc = [s.version for s in externals.get("builtin.gcc", ()) if s.satisfies("fortran")]
        if not clang or not gcc:
            self.skipTest("requires configured Clang and GNU Fortran")
        roots = [f"hdf5~mpi+fortran %c,cxx=llvm@={min(clang)} %fortran=gcc@={max(gcc)}"]
        trial = resolve(roots)
        self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
        self.assertEqual(trial["roots"], [reference(roots)[0].dag_hash()])
        nodes = trial["nodes"]
        edges = {
            nodes[child]["package"]: virtuals
            for child, _, virtuals in nodes[trial["roots"][0]]["edges"]
        }
        self.assertEqual(edges["llvm"], ("c", "cxx"))
        self.assertEqual(edges["gcc"], ("fortran",))
        self.assertEqual(set(edges["gcc-runtime"]), {"libgfortran", "fortran-rt"})

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_gcc_version_and_runtime_selection(self):
        externals = live.host_toolchain(spack.context.default())
        host = max(externals["builtin.gcc"], key=lambda s: s.version)
        if host.satisfies("@:12"):
            self.skipTest("requires a host compiler newer than the synthetic GCC 12")
        older = spack.externals.external_spec(
            {
                "spec": "gcc@12.3.0",
                "prefix": host.external_path,
                "extra_attributes": host.extra_attributes,
            },
            repo=spack.repo.PATH,
        )
        externals["builtin.gcc"] = [older, host]

        def solve(roots, **kwargs):
            cache = live.RecipeCache()
            cache.externals.update(externals)
            trial = resolve(roots, cache=cache, **kwargs)
            self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
            return trial["selected"]

        with spack.config.CONFIG.override("packages:gcc:version", []):
            latest = solve(["zlib-ng"])
            self.assertEqual(latest["builtin.gcc"], 1)
            self.assertEqual(latest["builtin.gcc-runtime"], 1)
            pinned = solve(["zlib-ng %c,cxx=gcc@12"])
            self.assertEqual(pinned["builtin.gcc"], 0)
            self.assertEqual(pinned["builtin.gcc-runtime"], 0)
        with spack.config.CONFIG.override("packages:gcc:version", ["12"]):
            self.assertEqual(solve(["zlib-ng"])["builtin.gcc"], 0)

        # A non-default value on a concrete dependency costs more than a worse
        # version. Missing multi-valued defaults, in contrast, cost less.
        for constraint, expected in (("+lto", 0), ("languages=c,c++", 1)):
            with self.subTest(constraint=constraint):
                externals["builtin.gcc"][1] = spack.externals.external_spec(
                    {
                        "spec": f"gcc@{host.version} {constraint}",
                        "prefix": host.external_path,
                        "extra_attributes": host.extra_attributes,
                    },
                    repo=spack.repo.PATH,
                )
                self.assertEqual(solve(["zlib-ng"])["builtin.gcc"], expected)
        externals["builtin.gcc"][1] = host

        installed = reference(["libsigsegv"])[0]

        def factory(is_usable, configuration):
            return [spack.spec_filter.SpecFilter(lambda: [installed], is_usable)]

        binary = solve(["libsigsegv"], reuse=True, specs_factory=factory)
        self.assertNotIn("builtin.gcc-runtime", binary)
        mixed = solve(["libsigsegv", "zlib-ng %gcc@12"], reuse=True, specs_factory=factory)
        self.assertEqual(mixed["builtin.gcc-runtime"], 0)
        self.assertNotEqual(binary["builtin.libsigsegv"], mixed["builtin.libsigsegv"])

    def compiler_variant_cases(self, family, variants):
        hosts = live.host_toolchain(spack.context.default()).get(family)
        if not hosts:
            self.skipTest(f"requires a configured {family} compiler")
        host = max(hosts, key=lambda s: s.version)
        if host.satisfies("gcc@:8"):
            self.skipTest("GCC lto requires GCC 9 or newer")
        # State the provider and variant guards even under architecture_only.
        required = "languages=c,c++ +bootstrap" if host.name == "gcc" else "+clang"
        candidates = [
            {
                "spec": f"{host.name}@{host.version} {required} {flags}",
                "prefix": host.external_path,
                "extra_attributes": host.extra_attributes,
            }
            for flags in variants
        ]
        for mode in ("default_variants", "architecture_only"):
            for entries in (candidates, candidates[::-1]):
                yield host, mode, entries

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_same_version_compiler_variants(self):
        config = spack.config.CONFIG
        for family, toggle in (("builtin.gcc", "lto"), (live.CLANG, "flang")):
            with self.subTest(family=family):
                cases = self.compiler_variant_cases(family, (f"+{toggle}", f"~{toggle}"))
                for host, mode, entries in cases:
                    with self.subTest(mode=mode, first=entries[0]["spec"]), config.override(
                        "concretizer:externals:completion", mode
                    ):
                        settings = {"gcc:externals::": [], "llvm:externals::": []}
                        settings[f"{host.name}:externals::"] = entries
                        root, stats = self.check_native_preferences(
                            f"gmake~guile %{host.name}", settings
                        )
                        compiler = root["c"]
                        self.assertTrue(stats["ipc_bytes"])
                        self.assertTrue(compiler.external)
                        self.assertTrue(
                            compiler.satisfies(f"{host.name}@={host.version} ~{toggle}")
                        )
                        self.assertEqual(
                            "build_system" in compiler.variants, mode == "default_variants"
                        )

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_same_version_compiler_tie_retry(self):
        config = spack.config.CONFIG
        # Each candidate has one non-default Boolean, but not the same one.
        for family, flags in (
            ("builtin.gcc", ("+binutils +lto", "~binutils ~lto")),
            (live.CLANG, ("+lldb +flang", "~lldb ~flang")),
        ):
            with self.subTest(family=family), config.override(
                "concretizer:solver", "maxsat"
            ), config.override("concretizer:reuse", False), config.override(
                "concretizer:concretization_cache:enable", False
            ):
                for host, mode, entries in self.compiler_variant_cases(family, flags):
                    other = "llvm" if host.name == "gcc" else "gcc"
                    with self.subTest(mode=mode, first=entries[0]["spec"]), config.override(
                        "concretizer:externals:completion", mode
                    ), config.override(f"packages:{other}:externals::", []), config.override(
                        f"packages:{host.name}:externals::", entries
                    ), patch.object(asp.Solver, "solve_with_stats") as fallback:
                        solver = spack.solver.create_solver(context=spack.context.default())
                        inputs = [Spec(f"gmake~guile %{host.name}")]
                        result = solver.solve_with_stats(inputs)
                        self.assertIs(result, fallback.return_value)
                        self.assertIs(fallback.call_args.args[0], inputs)
                        self.assertIn("ambiguous same-version compiler", solver.fallback_reason)
                        # A hard pin leaves only one of the two choices eligible.
                        pinned = Spec(f"gmake~guile %{host.name} {flags[0]}")
                        (root,) = solver.solve([pinned]).specs
                        self.assertTrue(root["c"].satisfies(flags[0]))
                        fallback.assert_called_once()

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_native_same_version_compiler_prefixes(self):
        _, mode, (entry,) = next(self.compiler_variant_cases("builtin.gcc", ("~lto",)))
        config = spack.config.CONFIG
        inputs = [Spec("gmake~guile %gcc")]
        with tempfile.TemporaryDirectory() as prefix, config.override(
            "concretizer:solver", "maxsat"
        ), config.override("concretizer:reuse", False), config.override(
            "concretizer:externals:completion", mode
        ), config.override("packages:llvm:externals::", []):
            choices = [entry, dict(entry, prefix=prefix)]
            for entries in (choices, choices[::-1]):
                with self.subTest(first=entries[0]["prefix"]), config.override(
                    "packages:gcc:externals::", entries
                ), patch.object(asp.Solver, "solve_with_stats") as unified, patch.object(
                    asp.Solver, "solve_in_rounds", return_value=()
                ) as partial:
                    solver = spack.solver.create_solver(context=spack.context.default())
                    self.assertIs(solver.solve_with_stats(inputs), unified.return_value)
                    self.assertIn("ambiguous same-version compiler", solver.fallback_reason)
                    self.assertEqual(list(solver.solve_in_rounds(inputs)), [])
                    self.assertIn("ambiguous same-version compiler", solver.fallback_reason)
                    for retry in (unified, partial):
                        retry.assert_called_once()
                        self.assertIs(retry.call_args.args[0], inputs)

    @unittest.skipUnless("--maxsat" in sys.argv, "requires the MaxSAT worker")
    def test_fortran_compiler_capability(self):
        cache = live.RecipeCache()
        cache.externals.update(live.host_toolchain(cache.context))
        compilers = cache.externals["builtin.gcc"]
        if not any(s.satisfies("fortran") for s in compilers):
            self.skipTest("requires a configured GCC with Fortran")
        compilers.sort(key=lambda s: s.satisfies("fortran"))
        roots = ["netcdf-fortran %fortran=gcc"]
        trial = resolve(roots, cache=cache)
        self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
        self.assertTrue(compilers[trial["selected"]["builtin.gcc"]].satisfies("fortran"))
        self.assertEqual(trial["roots"], [reference(roots)[0].dag_hash()])

    def test_direct_gcc_requests(self):
        compiler = reference(["zlib-ng"])[0]["gcc"]
        for constraint in ("%gcc", f"%c=gcc@={compiler.version}"):
            roots = [f"zlib-ng {constraint}"]
            with self.subTest(constraint=constraint):
                trial = resolve(roots)
                self.assertEqual(trial["status"], "sat", trial.get("diagnostic"))
                self.assertEqual(trial["roots"], [reference(roots)[0].dag_hash()])

        missing = resolve(["zlib-ng %gcc@99"])
        self.assertEqual(missing["status"], "unsupported")
        self.assertIn("no configured host compiler", missing["diagnostic"])
        self.assertEqual(resolve(["zlib-ng ^gcc"])["status"], "unsupported")
        self.assertEqual(resolve(["zlib-ng %c=llvm %cxx=gcc"])["status"], "unsupported")
        conflict = resolve(["libiconv@1.14 %gcc@5:"])
        self.assertEqual(conflict["status"], "unsat")
        self.assertIn("conflicts(@1.14) when %gcc@5:", str(conflict["reasons"]))

    def test_compiler_conflict_and_exact_libs(self):
        trial = resolve(["libiconv@1.14 libs:=static", "gcc@5:"])
        self.assertEqual(trial["status"], "unsat", trial)
        self.assertIn("conflicts(@1.14) when %gcc@5:", str(trial["reasons"]))
        self.assertIn("libs:=static", str(trial["reasons"]))

    def test_no_host_compiler_is_not_unsat(self):
        with patch("spack.compilers.config.compilers_for_arch", return_value=[]):
            trial = resolve(["m4"])
        self.assertEqual(trial["status"], "unsupported")
        self.assertIn("GCC", trial["diagnostic"])


if __name__ == "__main__":
    if USE_MAXSAT:
        sys.argv.remove("--maxsat")
        resolve = functools.partial(resolve, engine="maxsat")
    mock = spack.repo.PATH.repo_for_pkg("hdf5").namespace == "builtin_mock"
    unittest.main(defaultTest="MockRecipes" if mock else "BuiltinRecipes")
