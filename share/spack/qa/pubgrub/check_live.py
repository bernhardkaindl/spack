# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Run with `spack -m python` for mock parity, `spack python` for builtin Linux/GCC parity."""

import contextlib
import pathlib
import runpy
import unittest
from unittest.mock import patch

import spack.concretize
import spack.config
import spack.context
import spack.deptypes as dt
import spack.repo
import spack.solver.asp as asp
from spack.spec import Spec

resolve = runpy.run_path(str(pathlib.Path(__file__).with_name("live.py")))["resolve"]


def reference(roots, provider=None):
    with contextlib.ExitStack() as stack:
        for path, value in (
            ("concretizer:reuse", False),
            ("concretizer:concretization_cache:enable", False),
            ("concretizer:duplicates:strategy", "none"),
        ):
            stack.enter_context(spack.config.CONFIG.override(path, value))
        if provider:
            stack.enter_context(spack.config.CONFIG.override("packages:mpi:require", [provider]))
        spack.concretize.ensure_compilers_in_configuration()
        solver = asp.Solver(context=spack.context.default())
        return solver.solve([Spec(root) for root in roots]).specs


class MockRecipes(unittest.TestCase):
    def compare(self, roots, provider="multi-provider-mpi", toolchain=None):
        trial = resolve(roots, [provider], toolchain)
        self.assertEqual(trial["status"], "sat", trial)
        expected = reference(roots, provider)
        self.assertEqual(trial["roots"], [s.dag_hash() for s in expected])
        self.assertEqual(
            set(trial["nodes"]), {s.dag_hash() for r in expected for s in r.traverse()}
        )
        return trial

    def test_inactive_mpi_and_version_preferences(self):
        result = self.compare(["hdf5~mpi", "python", "zlib"])
        self.assertNotIn("virtual:mpi", result["domains"])
        self.assertNotIn("builtin_mock.multi-provider-mpi", result["domains"])
        self.assertFalse(result["reasons"])

    def test_local_conflict_retries_or_explains(self):
        self.compare(["unsat-provider"])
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

    def test_out_of_scope_is_not_unsat(self):
        for root in ("multivalue-variant", "hdf5 ^mpich2", "fftw+mpi"):
            with self.subTest(root=root):
                self.assertEqual(resolve([root])["status"], "unsupported")


class BuiltinRecipes(unittest.TestCase):
    def test_release_leaf(self):
        roots = ["ca-certificates-mozilla"]
        trial = resolve(roots)
        self.assertEqual(trial["status"], "sat", trial)
        self.assertEqual(trial["roots"], [reference(roots)[0].dag_hash()])

    def test_m4_graph(self):
        for root in ("m4+sigsegv", "m4~sigsegv"):
            with self.subTest(root=root):
                trial = resolve([root])
                self.assertEqual(trial["status"], "sat", trial)
                self.assertEqual("builtin.libsigsegv" in trial["domains"], root == "m4+sigsegv")
                expected = reference([root])[0]
                self.assertEqual(trial["roots"], [expected.dag_hash()])
                self.assertEqual(
                    {h: node["edges"] for h, node in trial["nodes"].items()},
                    {
                        s.dag_hash(): sorted(
                            (e.spec.dag_hash(), dt.flag_to_tuple(e.depflag), e.virtuals)
                            for e in s.edges_to_dependencies()
                        )
                        for s in expected.traverse()
                    },
                )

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
    mock = spack.repo.PATH.repo_for_pkg("hdf5").namespace == "builtin_mock"
    unittest.main(defaultTest="MockRecipes" if mock else "BuiltinRecipes")
