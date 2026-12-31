# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""QA only: run bin/spack -m python share/spack/qa/check_clingo_guarded.py under
external wall and memory limits. Python cannot interrupt a native clause insertion.
"""

import contextlib
import pathlib
import runpy
import time
import unittest
from unittest.mock import patch

import spack.deptypes as dt
import spack.solver
import spack.traverse
from spack.solver import asp, compat, incremental

here = pathlib.Path(__file__).parent
qa = runpy.run_path(str(here / "clingo_incremental.py"))
oracle = runpy.run_path(str(here / "check_clingo_optima.py"))
SuccessfulOptimum = oracle["SuccessfulOptimum"]
Declined = oracle["Declined"]

MAX_OUTPUT = 160_000
MAX_ASP_BYTES = 24 * 1024 * 1024
MAX_BLOCK_S = 2
MAX_REQUEST_S = 35
MAX_SHOTS = 3


class Display:
    """Count the entire output domain at grounding, before Model.symbols allocates lists."""

    def __init__(self):
        self.atoms = 0
        self.unsupported = False

    def output_atom(self, symbol, atom):
        self.atoms += 1

    def output_term(self, symbol, condition):
        self.unsupported = True

    def output_csp(self, symbol, value, condition):
        self.unsupported = True

    def check(self):
        if self.unsupported or not 0 < self.atoms <= MAX_OUTPUT:
            raise Declined(f"unsupported or oversized display: {self.atoms} atoms")


def before(deadline, phase):
    if time.monotonic() >= deadline:
        raise Declined(f"{phase} deadline exceeded")


class GuardedOptimum(SuccessfulOptimum):
    def __init__(self, driver, setup, display, assignments, call, deadline, watch=None):
        super().__init__(driver, setup.context.repo)
        self.display = display
        self.assignments = assignments
        self.call = call
        self.watch = watch
        self.request_end = deadline
        self.deadline = min(
            deadline, time.monotonic() + setup.context.config.get("concretizer:timeout")
        )

    def _on_proven(self, model, on_model):
        start = time.monotonic()
        self.block_end = min(self.deadline, start + MAX_BLOCK_S)
        if self.watch:
            self.watch("block", self.block_end)
        self.display.check()
        before(self.block_end, "block")
        super()._on_proven(model, on_model)
        # Also veto a late return from the native add_clause, even if search exhausted.
        before(self.block_end, "block")
        self.block_s = time.monotonic() - start
        if self.watch:
            self.watch("solve", self.deadline)

    def _checked(self, symbols):
        for i, symbol in enumerate(symbols):
            if i % 1024 == 0:
                before(self.block_end, "block")
            yield symbol
        before(self.block_end, "block")

    def _block_symbols(self, model, present, absent):
        self.shown = len(present) + len(absent)
        if self.shown > self.display.atoms:
            raise Declined("display grew beyond grounded output")
        before(self.block_end, "block")
        positive, negative = super()._block_symbols(model, present, absent)
        before(self.block_end, "block")
        return self._checked(positive), self._checked(negative)

    @contextlib.contextmanager
    def solve(self, *, on_model, async_):
        self.display.check()
        before(self.deadline, "solve")
        if self.watch:
            self.watch("solve", self.deadline)
        # The stock callback stages the full model locally. _run_clingo cannot consume
        # it, construct an Answer or start diagnosis until this context exits normally.
        with super().solve(on_model=on_model, async_=async_) as handle:
            yield handle
        if self.guards != self.assignments or self.statistics["summary"]["call"] != self.call:
            raise Declined("guard assignment or native call mismatch")
        before(self.deadline, "solve")
        if self.watch:
            self.watch("request", self.request_end)


def request(solver, roots, previous_call=-1, *, allow_diagnostic=False):
    """Use the real factory recorder and also preserve the full model and flag metadata."""
    if not 1 <= len(roots) <= 4:
        raise Declined("expected one to four roots")
    models, results = [], []
    solve = solver.solve
    check_errors = asp.ErrorHandler.raise_if_errors

    def capture(specs):
        SuccessfulOptimum.check_inputs(solver, specs)
        result = solve(specs)
        SuccessfulOptimum.check_result(solver, result)
        results.append(result)
        return result

    def observe(handler):
        models.append(handler.model)
        return check_errors(handler)

    with patch.object(solver, "solve", capture), patch.object(
        asp.ErrorHandler, "raise_if_errors", observe
    ):
        (row,) = qa["factory_request"](solver, roots, previous_call)
    if len(models) != 1:
        raise Declined("expected exactly one uncached model")
    row["model"] = sorted(map(str, models[0]))
    outcome = row["outcome"]
    if allow_diagnostic and row["route"] == "fresh" and outcome["status"] == "unsat":
        if results:
            raise Declined("unexpected reconstruction of a diagnostic")
        return row
    if len(results) != 1:
        raise Declined("expected exactly one successful uncached reconstruction")
    result = results[0]
    outcome["warnings"] = result.warnings
    outcome["by_input"] = [
        (str(root), result.specs_by_input[root].to_dict()) for root in result.abstract_specs
    ]
    nodes = result.answers[0][2]
    for key, spec in nodes.items():
        outcome["nodes"][f"{key.pkg}/{key.id}"]["flags"] = spec.compiler_flags.to_dict()
    traversal = list(spack.traverse.traverse_nodes(result.specs))
    outcome["ordered_edges"] = [
        (node.dag_hash(), edge.spec.dag_hash(), int(edge.depflag), edge.virtuals)
        for node in traversal
        for edge in node.edges_to_dependencies()
    ]
    represented = {id(s) for s in nodes.values()}
    outcome["extra_flags"] = [
        (s.dag_hash(), s.compiler_flags.to_dict()) for s in traversal if id(s) not in represented
    ]
    return row


class GuardedSession:
    """One fixed program. Never resume a declined, interrupted or completed stream."""

    def __init__(self, context, *, watch=None):
        self.context = context
        self.watch = watch
        self.state = None
        self.closed = False

    def shot(self, roots):
        if self.closed:
            raise Declined("session closed")
        previous, self.state = self.state, None
        self.closed = True
        deadline = time.monotonic() + MAX_REQUEST_S
        solver = spack.solver.create_solver(context=self.context)
        if type(solver) is not asp.Solver:
            raise Declined("expected the stock factory")
        driver = solver.driver
        load = driver._load_and_ground
        pending = None
        calls = previous[0].calls if previous else 0

        def prepare(setup, text, paths, timer):
            nonlocal pending
            before(deadline, "request")
            if (
                pending is not None
                or len(text) > MAX_ASP_BYTES
                or len(text.encode()) > MAX_ASP_BYTES
            ):
                raise Declined("retry or oversized ASP input")
            with timer.measure("incremental"):
                program, required, enabled = oracle["guarded_input"](
                    qa, solver, setup, text, paths
                )
            before(deadline, "request")
            if previous is None:
                solver.route = "qa-initial"
                display = Display()
                driver.control = compat.default_clingo_control()
                driver.control.register_observer(display)
                guarded = program.guarded()
                if len(guarded.encode()) > MAX_ASP_BYTES:
                    raise Declined("oversized guarded program")
                load(setup, guarded, [], timer)
            else:
                last, display = previous
                if last.program != program or last.requested == required:
                    raise Declined("expected a Boolean edit of the same program")
                solver.route = "reuse"
                driver.control = last.control
            display.check()
            before(deadline, "request")
            native = driver.control
            with timer.measure("assign"):
                assignments = oracle["assign_guards"](native, program, enabled)
            pending = (
                incremental._Session(program, native, calls + 1, frozenset(required)),
                display,
            )
            driver.control = GuardedOptimum(
                driver, setup, display, assignments, calls, deadline, self.watch
            )

        with patch.object(driver, "_load_and_ground", prepare):
            try:
                row = request(solver, roots, calls - 1)
                proof = driver.control
            except (asp.SolverError, asp.UnsatisfiableSpecError) as exc:
                raise Declined("guarded solve failed") from exc
            finally:
                # Break the driver -> proof -> driver cycle, including on cancellation.
                driver.control = None
        if (
            pending is None
            or proof.control is not pending[0].control
            or type(proof.control) is not compat.clingo().Control
        ):
            raise Declined("unexpected guarded control")
        ((cost, symbols),) = proof.optima
        if list(cost) != row["outcome"]["cost"] or sorted(map(str, symbols)) != row["model"]:
            raise Declined("callback did not receive the full proved optimum")
        row.update(
            guards=proof.guards,
            bound=proof.display.atoms,
            shown=proof.shown,
            block=proof.block_size,
            omitted=sorted(map(str, proof.omitted)),
            block_s=proof.block_s,
            tail_s=proof.tail_s,
        )
        before(deadline, "request")
        if calls + 1 < MAX_SHOTS:
            self.state = pending
            self.closed = False
        return row


def compare(stock, guarded):
    """Check the independent oracle, permitting only the certified virtual differences."""
    if len(stock) != len(guarded) or not 2 <= len(stock) <= MAX_SHOTS:
        raise ValueError("expected two or three paired shots")
    for i, (old, new) in enumerate(zip(stock, guarded)):
        if old["call"] != 0 or old["route"] != "fresh" or new["call"] != i:
            raise ValueError("expected independent stock and consecutive guarded solves")
        qa["check"]([old], [new], f"shot {i}")
        ignored = set(new["omitted"])
        if [s for s in old["model"] if s not in ignored] != [
            s for s in new["model"] if s not in ignored
        ]:
            raise ValueError(f"shot {i}: different retained symbols")


class TestGuardedSession(unittest.TestCase):
    def setUp(self):
        if (
            compat.clingo_flavor() is not compat.ClingoFlavor.LEGACY
            or compat.clingo().__version__ != "5.5.0"
        ):
            self.skipTest("requires legacy clingo 5.5.0")
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.ctx = oracle["stock_settings"](stack)
        self.policy = {"one_of": ["~debug", "+debug"]}
        stack.enter_context(self.ctx.config.override("packages:mpileaks:require", [self.policy]))

    def test_guarded_first_then_fresh(self):
        fixed = 'mpich cflags="-g -O1"'
        a = ["mpi@2:", "mpileaks~debug", fixed]
        b = ["mpi@2:", "mpileaks+debug", fixed]
        stream = GuardedSession(self.ctx)
        shots = [stream.shot(roots) for roots in (a, b, a)]
        self.assertIsNone(stream.state)
        with self.assertRaisesRegex(Declined, "closed"):
            stream.shot(b)
        stock = [
            request(spack.solver.create_solver(context=self.ctx), roots) for roots in (a, b, a)
        ]
        compare(stock, shots)
        self.assertEqual([r["route"] for r in shots], ["qa-initial", "reuse", "reuse"])
        self.assertNotEqual(shots[0]["guards"], shots[1]["guards"])
        self.assertEqual(shots[0]["guards"], shots[2]["guards"])
        self.assertEqual(shots[0]["outcome"], shots[2]["outcome"])
        for shot, enabled in zip(shots, (False, True, False)):
            self.assertEqual(shot["block"] + len(shot["omitted"]), shot["shown"])
            self.assertLessEqual(shot["shown"], shot["bound"])
            self.assertLessEqual(shot["bound"], MAX_OUTPUT)
            self.assertLess(shot["block_s"], MAX_BLOCK_S)
            outcome = shot["outcome"]
            app, provider = outcome["nodes"]["mpileaks/0"], outcome["nodes"]["mpich/0"]
            self.assertIs(app["variants"]["debug"], enabled)
            self.assertEqual(outcome["roots"], [provider["hash"], app["hash"], provider["hash"]])
            self.assertIn((provider["hash"], dt.BUILD | dt.LINK, ("mpi",)), app["edges"])
            self.assertEqual([f["value"] for f in provider["flags"]["cflags"]], ["-g", "-O1"])
        provider["flags"]["cflags"][0]["propagate"] = True
        with self.assertRaisesRegex(ValueError, "different nodes"):
            compare(stock, shots)

    def assert_discarded(self, stream, roots, reason):
        with contextlib.ExitStack() as stack:
            for cls, name in (
                (asp.ConcretizationCache, "store"),
                (asp.ConcretizationCache, "fetch"),
                (asp.ErrorHandler, "raise_if_errors"),
                (asp.PyclingoDriver, "_result_from_answer"),
            ):
                stack.enter_context(patch.object(cls, name, side_effect=AssertionError(name)))
            with self.assertRaisesRegex(Declined, reason):
                stream.shot(roots)
        self.assertIsNone(stream.state)
        with self.assertRaisesRegex(Declined, "closed"):
            stream.shot(["mpileaks~debug"])

    def test_discard_ties_and_errors(self):
        for policy, reason in (
            ({"conflict": [{"spec": "+static+shared", "when": "+debug"}]}, "multiple"),
            ({"require": [self.policy, "~debug"]}, "error model"),
        ):
            with self.subTest(reason=reason), self.ctx.config.override(
                "packages:mpileaks::", policy
            ):
                stream = GuardedSession(self.ctx)
                stream.shot(["mpileaks~debug"])
                self.assert_discarded(stream, ["mpileaks+debug"], reason)
        tied = {"require": [{"one_of": ["+shared+static", "@:"]}]}
        with self.ctx.config.override("packages:mpileaks::", tied):
            self.assert_discarded(GuardedSession(self.ctx), ["mpileaks~fortran"], "multiple")

    def test_discard_after_first_proved_model(self):
        original = SuccessfulOptimum._on_proven

        def inject(proof, model, on_model):
            original(proof, model, on_model)
            if fault == "interrupt":
                proof.control.interrupt()
            elif fault == "block":
                proof.block_end = 0
            elif fault == "solve":
                proof.deadline = 0
            else:
                proof.guards[0] = not proof.guards[0]

        for fault, reason in (
            ("interrupt", "incomplete"),
            ("block", "block deadline"),
            ("solve", "solve deadline"),
            ("assignment", "guard assignment"),
        ):
            with self.subTest(fault=fault):
                stream = GuardedSession(self.ctx)
                stream.shot(["mpileaks~debug"])
                with patch.object(SuccessfulOptimum, "_on_proven", inject):
                    self.assert_discarded(stream, ["mpileaks+debug"], reason)

    def test_display_cap_before_solve(self):
        stream = GuardedSession(self.ctx)
        with patch.dict(Display.check.__globals__, MAX_OUTPUT=32), patch.object(
            GuardedOptimum, "solve", side_effect=AssertionError("should not solve")
        ):
            self.assert_discarded(stream, ["mpileaks~debug"], "oversized display")
        control = compat.default_clingo_control()
        display = Display()
        control.register_observer(display)
        control.add("base", [], "a. {b}. #show a/0. #show conditional : b.")
        control.ground([("base", [])])
        with self.assertRaisesRegex(Declined, "unsupported"):
            display.check()

    def test_fixed_program_only(self):
        for edit in ("mpileaks@2.3~debug", "mpileaks@2.2+debug"):
            with self.subTest(edit=edit):
                stream = GuardedSession(self.ctx)
                stream.shot(["mpileaks@2.3~debug"])
                self.assert_discarded(stream, [edit], "Boolean edit")


if __name__ == "__main__":
    unittest.main()
