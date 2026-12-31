# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""QA only: bin/spack -m python share/spack/qa/check_clingo_optima.py."""

import contextlib
import time
import unittest

import spack.context
import spack.solver
from spack.solver import asp, compat
from spack.spec import Spec


class Declined(RuntimeError):
    """Do not use this answer or retain this control."""


class ObservableOptimum:
    """One optN shot on an already grounded Spack control. Not a solver backend."""

    def __init__(self, driver, limit=2):
        self.driver = driver
        self.control = driver.control
        self.limit = limit
        self.optima = []

    def __getattr__(self, name):
        return getattr(self.control, name)

    @contextlib.contextmanager
    def solve(self, *, on_model, async_):
        ctl = self.control
        options = ctl.configuration.solve
        if (
            not ctl.enable_enumeration_assumption
            or options.project != "no"
            or self.limit not in (1, 2)
            or self.optima
        ):
            raise Declined("expected a new, unprojected, step-local proof")

        def collect(model):
            if not model.optimality_proven:
                return
            start = time.perf_counter()
            # display.lp shows atom signatures, not conditional #show terms.
            present = model.symbols(shown=True, terms=True)
            absent = model.symbols(shown=True, complement=True)
            if any(compat.symbol_name(s) == "error" for s in present):
                for lit, symbol in self.driver._diagnostic_atoms():
                    (present if model.is_true(lit) else absent).append(symbol)
            self.optima.append((tuple(model.cost), frozenset(present)))
            if len(self.optima) == 1:
                self.first_proven = start
                on_model(model)
                # A strict superset is also a different answer. Block both polarities.
                clause = [(s, False) for s in present] + [(s, True) for s in absent]
                self.block_size = len(clause)
                model.context.add_clause(clause)

        finished = []
        original = options.opt_mode, options.models
        try:
            options.opt_mode, options.models = "optN", self.limit
            with ctl.solve(on_model=collect, on_finish=finished.append, async_=async_) as handle:
                yield handle
        finally:
            options.opt_mode, options.models = original

        (result,) = finished
        summary = ctl.statistics["summary"]
        if len(self.optima) > 1:
            raise Declined("multiple optimal answers")
        if (
            not result.satisfiable
            or not result.exhausted
            or result.interrupted
            or summary["signal"]
            or not summary["exhausted"]
            or summary["models"]["optimal"] != 1
            or len(self.optima) != 1
            or self.optima[0][0] != tuple(summary["costs"])
        ):
            raise Declined("incomplete proof")
        self.tail_s = time.perf_counter() - self.first_proven


class TestObservableOptimum(unittest.TestCase):
    def setUp(self):
        if (
            compat.clingo_flavor() is not compat.ClingoFlavor.LEGACY
            or compat.clingo().__version__ != "5.5.0"
        ):
            self.skipTest("requires legacy clingo 5.5.0")

    def ground(self, program):
        driver = asp.PyclingoDriver()
        driver.control = compat.default_clingo_control()
        driver.control.add("base", [], program)
        driver.control.ground([("base", [])])
        return driver

    def search(self, proof, *, interrupt=False):
        def observe(model):
            if interrupt:
                proof.control.interrupt()

        with proof.solve(on_model=observe, async_=True) as handle:
            if not handle.wait(10):
                handle.cancel()
                self.fail("QA proof timed out")
            handle.get()

    def test_external_edits(self):
        for atom, show in (
            ('attr("hash",node(0,"dep"),"key")', "#show attr/3."),
            ('attr("depends_on",node(0,"p"),node(0,"dep"),"link")', "#show attr/4."),
            ('opt_priority(1,0,"low",0,"test")', "#show opt_priority/5."),
            ("condition_holds(1,root)", 'error(1,"problem"). #show error/2.'),
        ):
            with self.subTest(atom=atom):
                driver = self.ground(
                    "#external edit. {hidden(1..7)}. #minimize{0@2;1@1:edit}."
                    f" {{{atom}}} :- edit. {show}"
                )
                edit = compat.clingo().Function("edit")
                for i, enabled in enumerate((False, True, False)):
                    self.assertTrue(driver.control.symbolic_atoms[edit].is_external)
                    driver.control.assign_external(edit, enabled)
                    proof = ObservableOptimum(driver)
                    if enabled:
                        with self.assertRaisesRegex(Declined, "multiple"):
                            self.search(proof)
                        (_, first), (_, second) = proof.optima
                        self.assertEqual(first ^ second, {compat.clingo().parse_term(atom)})
                    else:
                        self.search(proof)
                        self.assertEqual(len(proof.optima), 1)
                    self.assertEqual({cost for cost, _ in proof.optima}, {(0, int(enabled))})
                    self.assertEqual(driver.control.statistics["summary"]["call"], i)

    def test_incomplete_after_one_proven_model(self):
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt):
                driver = self.ground(
                    '{hidden(1..7)}. #minimize{0@1}. attr("node",p). #show attr/2.'
                )
                proof = ObservableOptimum(driver, limit=2 if interrupt else 1)
                with self.assertRaisesRegex(Declined, "incomplete"):
                    self.search(proof, interrupt=interrupt)
                self.assertEqual(len(proof.optima), 1)
                self.assertEqual(bool(driver.control.statistics["summary"]["signal"]), interrupt)

    def test_mpileaks(self):
        conditional = {"conflict": [{"spec": "+static+shared", "when": "+debug"}]}
        always = {"require": [{"one_of": ["+shared+static", "@:"]}]}
        ctx = spack.context.default()
        with contextlib.ExitStack() as stack:
            for key, value in (
                ("solver", "clingo"),
                ("concretization_cache:enable", False),
                ("reuse", False),
                ("timeout", 10),
                ("error_on_timeout", True),
            ):
                stack.enter_context(ctx.config.override(f"concretizer:{key}", value))
            for root, policy, tied in (
                ("mpileaks+debug", conditional, True),
                ("mpileaks~fortran", always, True),
                ("mpileaks+debug ^mpi@=3", conditional, True),
                ("mpileaks~fortran ^mpi@=3", always, True),
                ("mpileaks~debug ^mpi@=3", conditional, False),
            ):
                with self.subTest(root=root), ctx.config.override("packages:mpileaks", policy):
                    stock = spack.solver.create_solver(context=ctx)
                    self.assertIs(type(stock), asp.Solver)
                    expected = stock.solve([Spec(root)])
                    proof = ObservableOptimum(stock.driver)
                    if tied:
                        with self.assertRaisesRegex(Declined, "multiple"):
                            self.search(proof)
                    else:
                        self.search(proof)
                    self.assertEqual(proof.statistics["summary"]["call"], 1)
                    self.assertEqual(len(proof.optima), 2 if tied else 1)
                    self.assertEqual(
                        {cost for cost, _ in proof.optima}, {tuple(min(expected.answers)[0])}
                    )
                    if not tied:
                        self.assertEqual(expected.specs[0].variants["shared"].value, True)
                        self.assertEqual(expected.specs[0].variants["static"].value, True)
                    else:
                        self.assertNotEqual(proof.optima[0][1], proof.optima[1][1])
                    # An unpinned virtual MPI version may differ before a variant does.
                    if "^mpi" not in root:
                        continue
                    pairs = set()
                    for _, symbols in proof.optima:
                        variants = {
                            args[1]: args[2]
                            for name, *args in asp.extract_args(symbols, "attr")
                            if name == "variant_value" and args[0].pkg == "mpileaks"
                        }
                        pairs.add((variants["shared"], variants["static"]))
                    want = {("True", "False"), ("False", "True")} if tied else {("True", "True")}
                    self.assertEqual(pairs, want)


if __name__ == "__main__":
    unittest.main()
