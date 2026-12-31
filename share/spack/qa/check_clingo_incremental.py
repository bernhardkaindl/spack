# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Run with bin/spack -m python share/spack/qa/check_clingo_incremental.py."""

import contextlib
import io
import json
import pathlib
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

import spack.config
import spack.context
import spack.solver
from spack.solver import asp, trace
from spack.spec import Spec

qa = runpy.run_path(str(pathlib.Path(__file__).with_name("clingo_incremental.py")))
replay = runpy.run_path(str(pathlib.Path(__file__).with_name("replay_clingo.py")))


class TestEdits(unittest.TestCase):
    def test_recorded_edits_replay(self):
        if qa["runtime"]()["version"] != "5.5.0" or qa["runtime"]()["api"] != "LEGACY":
            self.skipTest("the production edit session requires legacy clingo 5.5.0")
        config = spack.config.CONFIG
        roots = [Spec(s) for s in ("hdf5+mpi", "hdf5~mpi", "hdf5+mpi")]
        with tempfile.TemporaryDirectory() as tmp, config.override(
            "concretizer:solver", "clingo-incremental"
        ), config.override("concretizer:concretization_cache:enable", False):
            solver = spack.solver.create_solver(context=spack.context.default())
            directory = pathlib.Path(tmp) / "trace"
            with trace.capture(str(directory), dump_inputs=True, config=config, specs=roots):
                costs = [min(solver.solve([s]).answers)[0] for s in roots]
            program = directory / "clingo-0001"
            shots = list(replay["replay"](program))
            self.assertEqual([s["call"] for s in shots], [0, 1, 2])
            self.assertNotEqual(costs[0], costs[1])
            self.assertEqual([s["costs"] for s in shots], costs)
            (program / "guards-00.json").write_text("[]")
            with self.assertRaisesRegex(ValueError, "incomplete guard"):
                list(replay["replay"](program))

    def test_recorded_diagnosis_replay(self):
        if qa["runtime"]()["version"] != "5.5.0" or qa["runtime"]()["api"] != "LEGACY":
            self.skipTest("diagnostic replay tested with legacy clingo 5.5.0")
        displayed = []

        class Observed(asp.ErrorHandler):
            def error_messages(self, error_args):
                if self.full_model is not None:
                    displayed.extend(self.full_model)
                return super().error_messages(error_args)

        config = spack.config.CONFIG
        roots = [Spec("fftw~mpi"), Spec("quantum-espresso+invino")]
        with tempfile.TemporaryDirectory() as tmp, config.override(
            "concretizer:concretization_cache:enable", False
        ), patch.object(asp, "ErrorHandler", Observed):
            solver = asp.Solver(context=spack.context.default())
            directory = pathlib.Path(tmp) / "trace"
            with self.assertRaisesRegex(
                asp.UnsatisfiableSpecError, "depends on fftw"
            ), trace.capture(str(directory), dump_inputs=True, config=config, specs=roots):
                solver.solve(roots)
            program = directory / "clingo-0001"
            (shot,) = replay["replay"](program)
            self.assertEqual(shot["costs"], solver.driver.control.statistics["summary"]["costs"])
            self.assertTrue(displayed)
            self.assertEqual(replay["replay_diagnosis"](program / "diagnosis-01.jsonl"), displayed)

    def test_independent_factory_runs(self):
        if qa["runtime"]()["version"] != "5.5.0" or qa["runtime"]()["api"] != "LEGACY":
            self.skipTest("the production edit session requires legacy clingo 5.5.0")

        def run(backend, *options):
            argv = [
                "clingo_incremental.py",
                "--expect",
                "5.5.0",
                "--factory",
                backend,
                *options,
                "fftw+mpi",
                "quantum-espresso+invino",
                "--edit",
                "fftw~mpi",
            ]
            output = io.StringIO()
            with patch.object(sys, "argv", argv), contextlib.redirect_stdout(output):
                qa["main"]()
            return json.loads(output.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "fresh.json"
            stock = run("clingo")
            path.write_text(json.dumps(stock))
            selected = run("clingo-incremental", "--reference", str(path))
        self.assertFalse(stock["shots"])
        self.assertFalse(selected["fresh"])
        shots = [row[0] for row in selected["shots"]]
        self.assertEqual([r["route"] for r in shots], ["initial", "reuse", "reuse"])
        self.assertEqual([r["call"] for r in shots], [0, 1, 2])
        self.assertEqual([r["outcome"]["status"] for r in shots], ["sat", "unsat", "sat"])
        self.assertEqual(shots[0]["outcome"], shots[2]["outcome"])

    def test_independent_edits_and_restoration(self):
        argv = [
            "clingo_incremental.py",
            "--expect",
            qa["runtime"]()["version"],
            "fftw+mpi",
            "quantum-espresso+invino",
            "--edit",
            "fftw~mpi",
            "quantum-espresso~invino",
            "--edit",
            "fftw~mpi",
        ]
        output = io.StringIO()
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(output):
            qa["main"]()
        report = json.loads(output.getvalue())
        shots = [step[0]["outcome"] for step in report["shots"]]
        self.assertIs(shots[0]["nodes"]["fftw/0"]["variants"]["mpi"], True)
        self.assertIs(shots[1]["nodes"]["fftw/0"]["variants"]["mpi"], False)
        self.assertEqual(shots[2]["status"], "unsat")
        self.assertIn("quantum-espresso depends on fftw+mpi", shots[2]["diagnostic"])
        self.assertEqual(shots[3], shots[0])

        # Even equal hashes, objectives and statuses must not hide a changed variant.
        shots[0]["nodes"]["fftw/0"]["variants"]["mpi"] = False
        with self.assertRaisesRegex(ValueError, "different nodes"):
            qa["check"](report["fresh"][0], report["shots"][0], "mutated")

    def test_reject_changed_base_and_unseen_values(self):
        a = 'imposed_constraint(1,"variant_set","a","shared","True").'
        b = a.replace("True", "False")
        with self.assertRaisesRegex(ValueError, "new ground program"):
            qa["EditControl"](a, b + "\nnew_rule :- a.")
        control = qa["EditControl"](a, b)
        with self.assertRaisesRegex(ValueError, "outside the edit domain"):
            control.prepare(a.replace("shared", "static"), [])

    def test_cause_parents_matter(self):
        tree = qa["diagnostic_tree"]
        a = "  required because a"
        b = "  required because b"
        c = "    required because c"
        self.assertEqual(tree(f"1. conflict\n{a}\n{c}\n{b}"), tree(f"1. conflict\n{b}\n{a}\n{c}"))
        self.assertNotEqual(
            tree(f"1. conflict\n{a}\n{c}\n{b}"), tree(f"1. conflict\n{a}\n{b}\n{c}")
        )


if __name__ == "__main__":
    unittest.main()
