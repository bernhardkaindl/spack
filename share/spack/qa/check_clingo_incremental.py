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
import unittest
from unittest.mock import patch

qa = runpy.run_path(str(pathlib.Path(__file__).with_name("clingo_incremental.py")))


class TestEdits(unittest.TestCase):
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
