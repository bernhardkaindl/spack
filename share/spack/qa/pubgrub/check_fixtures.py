# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Check the release-built PubGrub experiment against exhaustive finite-domain search."""

import itertools
import json
import pathlib
import subprocess
import unittest

BINARY = pathlib.Path(__file__).parent / "target" / "release" / "spack-pubgrub-poc"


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
        result = json.loads(
            subprocess.check_output([BINARY], input=json.dumps({"packages": packages}), text=True)
        )
        valid = list(solutions(packages))
        if valid:
            self.assertEqual(result["status"], "sat")
            self.assertIn(result["selected"], valid)
        else:
            self.assertEqual(result["status"], "unsat")
        return result

    def test_conflict_and_backtrack(self):
        packages = {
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
