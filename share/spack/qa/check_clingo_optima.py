# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""QA only: bin/spack -m python share/spack/qa/check_clingo_optima.py."""

import contextlib
import itertools
import pathlib
import runpy
import time
import unittest
from unittest.mock import patch

import spack.context
import spack.solver
from spack.solver import asp, compat, incremental
from spack.spec import Spec
from spack.util.timer import NullTimer


class Declined(RuntimeError):
    """Do not use this answer or retain this control."""


class ErrorModel(Declined):
    """Only a separate stock solve can diagnose this request."""


class ObservableOptimum:
    """One optN shot on an already grounded Spack control. Not a solver backend."""

    def __init__(self, driver, limit=2):
        self.driver = driver
        self.control = driver.control
        self.limit = limit
        self.optima = []

    def __getattr__(self, name):
        return getattr(self.control, name)

    def _block_symbols(self, model, present, absent):
        if any(compat.symbol_name(s) == "error" for s in present):
            for lit, symbol in self.driver._diagnostic_atoms():
                if not lit:
                    raise RuntimeError(f"unnumbered diagnostic atom: {symbol}")
                (present if model.is_true(lit) else absent).append(symbol)
        return present, absent

    def _on_proven(self, model, on_model):
        start = time.perf_counter()
        # display.lp shows atom signatures, not conditional #show terms.
        present = model.symbols(shown=True, terms=True)
        absent = model.symbols(shown=True, complement=True)
        positive, negative = self._block_symbols(model, present, absent)
        self.optima.append((tuple(model.cost), frozenset(present)))
        if len(self.optima) == 1:
            self.first_proven = start
            self.guards = {
                a.symbol.arguments[0].number: model.is_true(a.literal)
                for a in self.control.symbolic_atoms.by_signature(incremental._GUARD, 1)
            }
            on_model(model)
            # A strict superset is also a different answer. Block both polarities.
            clause = [(s, False) for s in positive] + [(s, True) for s in negative]
            self.block_size = len(clause)
            model.context.add_clause(clause)

    @contextlib.contextmanager
    def solve(self, *, on_model, async_):
        ctl = self.control
        options = ctl.configuration.solve
        if (
            not ctl.enable_enumeration_assumption
            or options.project != "no"
            or options.enum_mode != "auto"
            or self.limit not in (1, 2)
            or self.optima
        ):
            raise Declined("expected a new, unprojected, step-local proof")

        declined = None

        def collect(model):
            nonlocal declined
            if not model.optimality_proven:
                return
            try:
                self._on_proven(model, on_model)
            except Declined as exc:
                # Legacy clingo wraps exceptions escaping the asynchronous callback.
                declined = exc
                return False

        finished = []
        original = options.opt_mode, options.models
        try:
            options.opt_mode, options.models = "optN", self.limit
            with ctl.solve(on_model=collect, on_finish=finished.append, async_=async_) as handle:
                yield handle
        finally:
            options.opt_mode, options.models = original

        if declined is not None:
            raise declined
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


class SuccessfulOptimum(ObservableOptimum):
    """Separate QA question: unique successful reconstruction, not unique raw Answer."""

    def __init__(self, driver, repo, limit=2):
        super().__init__(driver, limit)
        self.repo = repo

    @staticmethod
    def check_inputs(solver, specs):
        if (
            type(solver) is not asp.Solver
            or type(solver.driver) is not asp.PyclingoDriver
            or compat.clingo_flavor() is not compat.ClingoFlavor.LEGACY
            or compat.clingo().__version__ != "5.5.0"
        ):
            raise Declined("expected stock legacy clingo 5.5.0")
        config = solver.context.config
        if (
            not specs
            or solver._extract_concrete_specs(specs)
            or config.get("concretizer:unify") is not True
            or config.get("concretizer:duplicates:strategy") != "minimal"
            or config.get("concretizer:concretization_cache:enable")
            or config.get("concretizer:reuse")
            or config.get("concretizer:splice:automatic")
            or config.get("concretizer:splice:explicit")
            or not config.get("concretizer:error_on_timeout")
            or not 0 < config.get("concretizer:timeout", 0) <= 15
        ):
            raise Declined("expected bounded, unified stock settings without cache or reuse")

    @staticmethod
    def check_result(solver, result):
        if (
            not result.satisfiable
            or len(result.answers) != 1
            or result.unsolved_specs
            or result.repo is not solver.context.repo
        ):
            raise Declined("expected one successful result")
        ((_, _, nodes),) = result.answers
        for root in result.abstract_specs:
            if not result.repo.is_virtual(root.name):
                continue
            providers = [s for s in nodes.values() if result.repo.get(s).provides(root.name)]
            if (
                len(providers) != 1
                or providers[0] is not result.specs_by_input[root]
                or not providers[0].satisfies(root)
            ):
                raise Declined("ambiguous or unsatisfied virtual root")

    @classmethod
    def from_stock(cls, solver, specs):
        cls.check_inputs(solver, specs)
        driver = solver.driver
        with patch.object(
            driver, "_result_from_answer", wraps=driver._result_from_answer
        ) as build:
            try:
                result = solver.solve(specs)
            except (asp.SolverError, asp.UnsatisfiableSpecError) as exc:
                raise Declined("stock solve failed") from exc
        cls.check_result(solver, result)
        if type(driver.control) is not compat.clingo().Control or build.call_count != 1:
            raise Declined("expected a successful stock result")
        ((cost, _, _),) = result.answers
        summary = driver.control.statistics["summary"]
        if (
            summary["call"] != 0
            or not summary["exhausted"]
            or summary["signal"]
            or not summary["models"]["optimal"]
            or list(summary["costs"]) != cost
            or not cost
            or cost[0]
        ):
            raise Declined("incomplete or unsuccessful stock optimization")
        proof = cls(driver, result.repo)
        proof.stock = result
        proof.answer, _, proof.setup, _ = build.call_args[0]
        return proof

    def _block_symbols(self, model, present, absent):
        if not model.cost:
            raise Declined("missing objective")
        if model.cost[0] or any(s.name == "error" for s in present):
            raise ErrorModel("cannot project an error model")
        if any(s.name not in ("attr", "opt_priority") or not s.positive for s in present):
            raise Declined("unexpected display symbol")
        if self.optima:
            return present, absent

        c = compat.clingo()
        shown = frozenset(present)
        marker = c.String("virtual_node")
        virtuals = {
            s.arguments[1] for s in shown if s.match("attr", 2) and s.arguments[0] == marker
        }
        if not virtuals:
            raise Declined("no active virtual nodes")
        for node in virtuals:
            if (
                not node.match("node", 2)
                or not node.positive
                or node.arguments[0].type != c.SymbolType.Number
                or node.arguments[0].number < 0
                or node.arguments[1].type != c.SymbolType.String
            ):
                raise Declined("malformed virtual node")
            pkg = node.arguments[1]
            declaration = self.control.symbolic_atoms[c.Function("virtual", [pkg])]
            if (
                declaration is None
                or not declaration.is_fact
                or not self.repo.is_virtual(pkg.string)
                or c.Function("attr", [c.String("node"), node]) in shown
            ):
                raise Declined(f"unverified virtual node {node}")

        # Keep the marker itself, so an answer with different active nodes always differs.
        # Use the exact node (including duplicate ID) on both sides of the signed block.
        names = (c.String("version"), c.String("node_version_satisfies"))
        self.omitted = set()
        for symbol in itertools.chain(present, absent):
            if not symbol.match("attr", 3) or not symbol.positive:
                continue
            name, node, value = symbol.arguments
            if name in names and node in virtuals and value.type == c.SymbolType.String:
                self.omitted.add(symbol)
        return (
            [s for s in present if s not in self.omitted],
            [s for s in absent if s not in self.omitted],
        )


def check_success(solver, specs):
    """Check one stock selection against a second search on its unchanged control."""
    proof = SuccessfulOptimum.from_stock(solver, specs)
    stock, answer = proof.stock, proof.answer
    shown = []

    def collect(model):
        shown.extend(model.symbols(shown=True, terms=True))

    with proof.solve(on_model=collect, async_=True) as handle:
        if not handle.wait(15):
            handle.cancel()
            raise Declined("success proof timed out")
        handle.get()

    def attrs(symbols):
        return [(name, tuple(args)) for name, *args in asp.extract_args(symbols, "attr")]

    # Hold search metadata fixed. Replay the complete witness, not the projected block.
    ((cost, symbols),) = proof.optima
    candidate = asp.Answer(
        list(cost), attrs(shown), asp.extract_args(shown, "opt_priority"), answer.nmodels
    )
    ignored = set(attrs(proof.omitted))
    if (
        proof.statistics["summary"]["call"] != 1
        or symbols != frozenset(shown)
        or candidate.cost != answer.cost
        or candidate.opt_priority != answer.opt_priority
        or [a for a in candidate.attrs if a not in ignored]
        != [a for a in answer.attrs if a not in ignored]
    ):
        raise Declined("proof disagrees with the ordered stock answer")

    def concrete(result):
        return (
            [result.specs_by_input[root].dag_hash() for root in result.abstract_specs],
            {key: spec.to_dict() for key, spec in result.answers[0][2].items()},
        )

    expected = concrete(stock)
    replay = proof.driver._result_from_answer(
        candidate, stock.abstract_specs, proof.setup, NullTimer()
    )
    for _, _, nodes in replay.answers:
        asp.post_process_concretization_result(nodes, context=solver.context)
    if replay != stock or replay.unsolved_specs or concrete(replay) != expected:
        raise Declined("proof disagrees with the successful concrete result")
    return stock, proof


def stock_settings(stack):
    ctx = spack.context.default()
    for key, value in (
        ("solver", "clingo"),
        ("concretization_cache:enable", False),
        ("reuse", False),
        ("unify", True),
        ("duplicates:strategy", "minimal"),
        ("timeout", 15),
        ("error_on_timeout", True),
    ):
        stack.enter_context(ctx.config.override(f"concretizer:{key}", value))
    return ctx


def guarded_input(qa, solver, setup, text, paths):
    # Require a production *decline*. Never ground a production fallback in the probe.
    check = incremental._Driver(solver._conc_cache, None)
    with patch.object(
        asp.PyclingoDriver, "_load_and_ground", side_effect=Declined("expected one_of exclusion")
    ):
        reason = check._prepare(setup, text, paths, NullTimer())
    if reason != "multi-member one_of requirement":
        raise Declined(f"expected the one_of exclusion, got {reason or check.route}")
    facts, required, forbidden = incremental._edit_facts(setup)
    lines = text.split("\n")
    if not required.issubset(lines) or forbidden.intersection(lines):
        raise Declined("missing or conflicting literal facts")
    fixed = "\n".join(x for x in qa["statements"](text) if x not in facts)
    program = incremental._Program(fixed, asp._make_cache_key("", paths), tuple(sorted(facts)))
    return program, required, facts.intersection(lines)


def assign_guards(native, program, enabled):
    assignments = {}
    for i, fact in enumerate(program.facts):
        symbol = compat.clingo().Function(incremental._GUARD, [compat.clingo().Number(i)])
        atom = native.symbolic_atoms[symbol]
        if atom is None or not atom.is_external:
            raise Declined(f"lost external {symbol}")
        assignments[i] = fact in enabled
        native.assign_external(symbol, assignments[i])
    return assignments


def aba(first, edit, *, guarded):
    """Three uncached QA requests. The caller supplies a two-member requirement policy."""
    if (
        compat.clingo_flavor() is not compat.ClingoFlavor.LEGACY
        or compat.clingo().__version__ != "5.5.0"
    ):
        raise Declined("requires legacy clingo 5.5.0")
    qa = runpy.run_path(str(pathlib.Path(__file__).with_name("clingo_incremental.py")))
    native = previous = requested = None
    assignments = {}
    models = []
    check_errors = asp.ErrorHandler.raise_if_errors

    def observe(handler):
        models.append(handler.model)
        return check_errors(handler)

    def prepare(setup, text, paths, timer):
        nonlocal native, previous, requested, assignments
        with timer.measure("incremental"):
            program, required, enabled = guarded_input(qa, solver, setup, text, paths)

        if native is None:
            solver.route = "qa-initial"
            load(setup, program.guarded(), [], timer)
            native, previous = driver.control, program
        elif program != previous or requested == required:
            raise Declined("expected a Boolean edit of the same program")
        else:
            solver.route = "reuse"
            driver.control = native
        requested = required
        with timer.measure("assign"):
            assignments = assign_guards(native, program, enabled)
        driver.control = ObservableOptimum(driver)

    with contextlib.ExitStack() as stack:
        solver = spack.solver.create_solver(context=stock_settings(stack))
        if type(solver) is not asp.Solver:
            raise Declined("expected the stock solver")
        driver = solver.driver
        load = driver._load_and_ground
        if guarded:
            stack.enter_context(patch.object(driver, "_load_and_ground", prepare))
        stack.enter_context(patch.object(asp.ErrorHandler, "raise_if_errors", observe))
        rows = []
        for i, root in enumerate((first, edit, first)):
            (row,) = qa["factory_request"](solver, [root], i - 1)
            (model,) = models
            models.clear()
            out = row["outcome"]
            out["model"] = sorted(map(str, model))
            if guarded:
                proof = driver.control
                if proof.guards != assignments or proof.control is not native:
                    raise Declined("model does not match the assigned guards or control")
                if proof.optima != [(tuple(out["cost"]), frozenset(model))]:
                    raise Declined("stock callback did not see the proved optimum")
                row.update(guards=proof.guards, block=proof.block_size, tail_s=proof.tail_s)
            rows.append(row)
        return rows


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
        with contextlib.ExitStack() as stack:
            ctx = stock_settings(stack)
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

    def test_successful_virtual_versions(self):
        conditional = {"conflict": [{"spec": "+static+shared", "when": "+debug"}]}
        with contextlib.ExitStack() as stack:
            ctx = stock_settings(stack)
            stack.enter_context(ctx.config.override("packages:mpileaks", conditional))
            for roots, expected in (
                (["mpileaks~debug"], ["mpileaks"]),
                (["mpi"], ["mpich"]),
                (["mpi@2:", "mpileaks~debug", "mpich"], ["mpich", "mpileaks", "mpich"]),
                (['mpileaks~debug cflags="-g -O1"'], ["mpileaks"]),
            ):
                with self.subTest(roots=roots):
                    solver = spack.solver.create_solver(context=ctx)
                    stock, proof = check_success(solver, [Spec(s) for s in roots])
                    self.assertEqual([s.name for s in stock.specs], expected)
                    # The strict oracle on the very same control must still see the tie.
                    strict = ObservableOptimum(solver.driver)
                    with self.assertRaisesRegex(Declined, "multiple"):
                        self.search(strict)
                    self.assertEqual(strict.statistics["summary"]["call"], 2)
                    (_, first), (_, second) = strict.optima
                    self.assertTrue(first ^ second)
                    self.assertLessEqual(first ^ second, proof.omitted)
                    self.assertEqual({c for c, _ in strict.optima}, {proof.optima[0][0]})

    def test_success_rejects_variant_and_provider_ties(self):
        conditional = {"conflict": [{"spec": "+static+shared", "when": "+debug"}]}
        always = {"require": [{"one_of": ["+shared+static", "@:"]}]}
        with contextlib.ExitStack() as stack:
            ctx = stock_settings(stack)
            for roots, key, policy in (
                (["mpileaks+debug"], "packages:mpileaks", conditional),
                (["mpileaks~fortran"], "packages:mpileaks", always),
                (["mpileaks~debug", "mpich", "mpich2"], "packages:all:providers:mpi::", []),
            ):
                with self.subTest(roots=roots), ctx.config.override(key, policy):
                    solver = spack.solver.create_solver(context=ctx)
                    proof = SuccessfulOptimum.from_stock(solver, [Spec(s) for s in roots])
                    with self.assertRaisesRegex(Declined, "multiple"):
                        self.search(proof)
                    self.assertEqual({c for c, _ in proof.optima}, {tuple(proof.answer.cost)})
                    (_, first), (_, second) = proof.optima
                    changes = asp.extract_args((first ^ second) - proof.omitted, "attr")
                    if len(roots) == 1:
                        variants = {v for name, _, v, *_ in changes if name == "variant_value"}
                        self.assertEqual(variants, {"shared", "static"})
                    else:
                        providers = {
                            p.pkg
                            for name, _, p, *v in changes
                            if name == "virtual_on_edge" and v == ["mpi"]
                        }
                        self.assertEqual(providers, {"mpich", "mpich2"})

    def test_unsupported_stock_results(self):
        with contextlib.ExitStack() as stack:
            ctx = stock_settings(stack)
            solver = spack.solver.create_solver(context=ctx)
            with ctx.config.override("concretizer:unify", "when_possible"):
                with self.assertRaisesRegex(Declined, "unified"):
                    check_success(solver, [Spec("mpi")])
                self.assertIsNone(solver.driver.control)
            with self.assertRaisesRegex(Declined, "ambiguous"):
                check_success(solver, [Spec("mpi"), Spec("mpich"), Spec("mpich2")])
            self.assertEqual(solver.driver.control.statistics["summary"]["call"], 0)
            with ctx.config.override("packages:mpileaks:require", ["~debug"]):
                with self.assertRaisesRegex(Declined, "stock solve failed") as error:
                    check_success(solver, [Spec("mpileaks+debug")])
                self.assertIsInstance(error.exception.__cause__, asp.UnsatisfiableSpecError)
                self.assertEqual(solver.driver.control.statistics["summary"]["call"], 0)

    def test_signed_virtual_block(self):
        repo = spack.context.default().repo
        base = (
            'virtual("mpi"). attr("virtual_node",node(0,"mpi")). '
            'attr("depends_on",node(0,"mpileaks"),node(0,"mpich"),"link"). '
            '{attr("version",node(0,"mpi"),"3")}. '
            'attr("node_version_satisfies",node(0,"mpi"),"2:") :- '
            'attr("version",node(0,"mpi"),"3"). '
            "#show attr/2. #show attr/3. #show attr/4. #minimize{0@1}. "
        )
        for atom in (
            'attr("version",node(0,"mpich"),"3")',
            'attr("node_version_satisfies",node(0,"mpich"),"3:")',
            'attr("version",node(1,"mpi"),"3")',
            'attr("hash",node(0,"mpich"),"key")',
            'attr("virtual_on_edge",node(0,"mpileaks"),node(0,"mpich"),"mpi")',
            'attr("node_flag",node(0,"mpileaks"),node_flag("cflags","-g","-g","literal"))',
        ):
            with self.subTest(atom=atom):
                proof = SuccessfulOptimum(self.ground(base + f"{{{atom}}}."), repo)
                with self.assertRaisesRegex(Declined, "multiple"):
                    self.search(proof)
                (_, first), (_, second) = proof.optima
                self.assertEqual(
                    (first ^ second) - proof.omitted, {compat.clingo().parse_term(atom)}
                )

        for extra, reason in (
            ('error(0,"problem"). #show error/2.', "error model"),
            ('attr("node",node(0,"mpi")).', "unverified"),
            ('virtual("mpich"). attr("virtual_node",node(0,"mpich")).', "unverified"),
            ('attr("virtual_node",-node(1,"mpi")).', "malformed"),
            (":-.", "incomplete"),
        ):
            with self.subTest(extra=extra), self.assertRaisesRegex(Declined, reason):
                self.search(SuccessfulOptimum(self.ground(base + extra), repo))
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt):
                proof = SuccessfulOptimum(self.ground(base), repo, limit=2 if interrupt else 1)
                with self.assertRaisesRegex(Declined, "incomplete"):
                    self.search(proof, interrupt=interrupt)
                self.assertEqual(len(proof.optima), 1)

    def test_guarded_conflict_and_restore(self):
        policy = [{"one_of": ["+shared", "~shared"]}, "~optimize"]
        with spack.context.default().config.override("packages:zlib:require", policy):
            stock = aba("zlib~optimize", "zlib+optimize", guarded=False)
            shots = aba("zlib~optimize", "zlib+optimize", guarded=True)
        self.assertEqual([r["call"] for r in shots], [0, 1, 2])
        self.assertEqual([r["outcome"] for r in stock], [r["outcome"] for r in shots])
        self.assertEqual(shots[0]["outcome"], shots[2]["outcome"])
        self.assertNotEqual(shots[0]["guards"], shots[1]["guards"])
        self.assertEqual(shots[0]["guards"], shots[2]["guards"])
        self.assertIn("required because", shots[1]["outcome"]["diagnostic"])


if __name__ == "__main__":
    unittest.main()
