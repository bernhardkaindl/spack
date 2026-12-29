# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Run with `spack -m python` for mock parity, `spack python` for builtin Linux/GCC parity."""

import contextlib
import functools
import pathlib
import runpy
import sys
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

    def test_out_of_scope_is_not_unsat(self):
        for root in ("multivalue-variant", "hdf5 ^mpich2", "fftw+mpi"):
            with self.subTest(root=root):
                self.assertEqual(resolve([root])["status"], "unsupported")


class BuiltinRecipes(unittest.TestCase):
    def compare_graph(self, roots):
        trial = resolve(roots)
        self.assertEqual(trial["status"], "sat", trial)
        expected = reference(roots)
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

    def test_openpmd_can_disable_hdf5(self):
        trial = self.compare_graph(["hdf5~mpi", "openpmd-api"])
        openpmd = trial["nodes"][trial["roots"][1]]
        self.assertIn("~hdf5", openpmd["spec"])
        self.assertNotIn(trial["roots"][0], {child for child, _, _ in openpmd["edges"]})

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

    def test_io_profile_limits(self):
        for root in (
            "hdf5@1.12",
            "hdf5+java",
            "netcdf-c@main",
            "netcdf-c~shared",
            "h5bench@develop",
        ):
            with self.subTest(root=root):
                self.assertEqual(resolve([root])["status"], "unsupported")
        serial = resolve(["hdf5~mpi"])
        self.assertEqual(serial["status"], "sat", serial)
        self.assertNotIn("virtual:mpi", serial["domains"])
        self.assertNotIn("subfiling", serial["nodes"][serial["roots"][0]]["spec"])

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
    if "--maxsat" in sys.argv:
        sys.argv.remove("--maxsat")
        resolve = functools.partial(resolve, engine="maxsat")
    mock = spack.repo.PATH.repo_for_pkg("hdf5").namespace == "builtin_mock"
    unittest.main(defaultTest="MockRecipes" if mock else "BuiltinRecipes")
