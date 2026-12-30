# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Run with `bin/spack -E python share/spack/qa/pubgrub/check_install.py` on Linux/GCC.

Requires cached builtin recipes, configured GCC, clingo 5.5.0 and the release MaxSAT worker.
"""

import os
import runpy
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import spack.compilers.config
import spack.config
import spack.context
import spack.environment as ev
import spack.installer_dispatch
import spack.modules
import spack.repo
import spack.solver.asp as asp
import spack.solver.compat as compat
import spack.store
from spack.active_environment import active_environment
from spack.main import SpackCommand
from spack.spec import Spec

graph = runpy.run_path(str(Path(__file__).with_name("baseline.py")))["graph"]


class InstallParity(unittest.TestCase):
    def test_locked_fake_install_and_reuse(self):
        with ExitStack() as stack:
            directory = stack.enter_context(tempfile.TemporaryDirectory(dir=Path.cwd()))
            base = Path(directory)
            config = spack.config.CONFIG
            settings = {
                "bootstrap": {"sources:": []},
                "config": {
                    "locations": {"cache:": [str(base / "cache")]},
                    "misc_cache": str(base / "misc"),
                    "build_stage:": [str(base / "stage")],
                    "installer": "new",
                },
                "mirrors:": {},
                "upstreams:": {},
                "concretizer": {
                    "unify": True,
                    "reuse": False,
                    "duplicates": {"strategy": "minimal"},
                    "concretization_cache": {"enable": False},
                },
            }
            scope = spack.config.InternalConfigScope("install-qa", settings)
            stack.enter_context(config.override(scope))
            stack.enter_context(spack.modules.disable_modules())
            stack.enter_context(patch.dict(os.environ, TMPDIR=directory))
            stack.enter_context(patch.object(tempfile, "tempdir", directory))
            self.assertIsNone(active_environment())
            self.assertFalse(config.get("bootstrap:sources"))
            for repo in spack.repo.RepoDescriptors.from_config(config).values():
                if isinstance(repo, spack.repo.RemoteRepoDescriptor):
                    self.assertTrue(repo.fetched(), "requires cached repositories")
            with spack.store.use_store(base / "preflight"):
                self.assertEqual(compat.clingo().__version__, "5.5.0")
                self.assertTrue(
                    spack.compilers.config.all_compilers(
                        config, repo=spack.repo.PATH, init_config=False
                    ),
                    "requires configured compilers",
                )

            # Keep cached recipes available to installer children after redirecting data.
            builtin = spack.repo.PATH.get_repo("builtin")
            private = spack.config.InternalConfigScope(
                "install-files",
                {
                    "repos:": {"builtin": builtin.root},
                    "bootstrap": {"enable": False},
                    "config": {
                        "locations": {
                            "state:": [str(base / "state")],
                            "data:": [str(base / "data")],
                        }
                    },
                },
            )
            stack.enter_context(config.override(private))
            self.assertEqual(config.get("repos"), {"builtin": builtin.root})
            # `install` creates a reports directory even without a reporter.
            self.assertIn(base, Path(spack.config.reports_path()).resolve().parents)
            expected = self.exercise(base, "clingo")
            with patch.object(
                asp.Solver, "solve_with_stats", side_effect=AssertionError("fallback")
            ), patch.object(asp.Solver, "solve_in_rounds", side_effect=AssertionError("fallback")):
                self.assertEqual(self.exercise(base, "maxsat"), expected)

    def exercise(self, base, backend):
        tree = base / backend
        path = str(base / f"{backend}-env")
        request = "m4+sigsegv ^libsigsegv@2.14"
        with spack.config.CONFIG.override("concretizer:solver", backend):
            with spack.store.use_store(tree) as store:
                self.assertEqual(Path(store.root).resolve(), tree)
                self.assertFalse(store.db.query_local())
                with ev.create_in_dir(path, with_view=False) as env:
                    env.add(request)
                    env.write()
                    SpackCommand("concretize")("-q")

                with ev.Environment(path) as locked:
                    (root,) = locked.concrete_roots()
                    self.assertTrue(root.satisfies(request))
                    self.assertFalse(root.external)
                    self.assertFalse(root["libsigsegv"].external)
                    expected = graph([root])
                    self.install(store, root, expected, repeat=False)

            # Reopen the DB rather than testing in-memory objects from the installer.
            with spack.store.use_store(tree) as store:
                found = SpackCommand("find")("--format", "{hash}")
                self.assertCountEqual(found.split(), expected)
                self.assertEqual({s.dag_hash() for s in store.db.query_local()}, set(expected))
                (installed,) = store.db.query_local(explicit=True)
                self.assertEqual(installed.dag_hash(), root.dag_hash())
                self.assertEqual(graph([installed]), expected)
                for node in installed.traverse():
                    if not node.external:
                        store.layout.ensure_installed(node)
                with ev.Environment(path):
                    self.install(store, installed, expected, repeat=True)

                # Outside the environment, only the store can supply the old libsigsegv.
                with spack.config.CONFIG.override("concretizer:reuse", True):
                    solver = spack.solver.create_solver(context=spack.context.default())
                    result, _, stats = solver.solve_with_stats([Spec("m4+sigsegv")])
                    self.assertEqual(graph(result.specs), expected)
                    if backend == "maxsat":
                        self.assertIn(installed.dag_hash(), stats["reused_hashes"])
                        self.assertIn(installed["libsigsegv"].dag_hash(), stats["reused_hashes"])
            return expected

    def install(self, store, root, expected, *, repeat):
        create = spack.installer_dispatch.create_installer

        def checked_plan(*args, **kwargs):
            installer = create(*args, **kwargs)
            self.assertTrue(installer.fake)
            self.assertIs(installer.store, store)
            plan = installer.build_graph
            self.assertEqual(plan.roots, {root.dag_hash()})
            if repeat:
                self.assertIn(root.dag_hash(), plan.pruned)
                self.assertFalse(plan.nodes)
            else:
                self.assertEqual(set(plan.nodes), set(expected))
                self.assertEqual(
                    plan.parent_to_child,
                    {h: {edge[0] for edge in node["edges"]} for h, node in expected.items()},
                )
                self.assertEqual(graph(installer.roots), expected)
                for node in plan.nodes.values():
                    self.assertTrue(node.concrete)
                    if not node.external:
                        self.assertIn(Path(store.root), Path(node.prefix).resolve().parents)
            return installer

        with patch.object(
            spack.installer_dispatch, "create_installer", side_effect=checked_plan
        ) as planner, patch.object(
            spack.solver, "create_solver", side_effect=AssertionError("unexpected solve")
        ):
            SpackCommand("install")("--only-concrete", "--fake", "--no-cache")
            planner.assert_called_once()


if __name__ == "__main__":
    unittest.main()
