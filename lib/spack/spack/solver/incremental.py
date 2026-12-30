# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Opt-in, solver-local reuse of a grounded Spack program on legacy clingo 5.5.0."""

import os
from typing import (
    TYPE_CHECKING,
    Any,
    Dict,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)

from spack.solver import asp, compat
from spack.solver.core import fn
from spack.solver.result import Answer, Result
from spack.solver.reuse import SpecFiltersFactory
from spack.spec import Spec
from spack.util import tty
from spack.util.timer import Timer
from spack.variant import VariantType

if TYPE_CHECKING:
    from spack.context import SpackContext


MAX_SHOTS = 8
MAX_FACTS = 80
_GUARD = "spack_incremental_guard"


def _edit_facts(setup: asp.SpackSolverSetup) -> Set[str]:
    """Predeclare both polarities of simple ``pkg+flag`` / ``pkg~flag`` literals."""
    facts: Set[str] = set()
    for spec, condition, effect in setup.literal_ids:
        if spec.concrete or len(spec.variants) != 1:
            continue
        variant = next(iter(spec.variants.values()))
        pkg, name = spec.name, variant.name
        if (
            variant.type != VariantType.BOOL
            or str(spec) != f"{pkg}{variant}"
            or setup.clauses.is_virtual(pkg)
        ):
            continue
        definitions = setup.clauses.pkg_class(pkg).variant_definitions(name)
        if not definitions or any(
            d.variant_type != VariantType.BOOL or id(d) not in setup.variant_ids_by_def_id
            for _, d in definitions
        ):
            continue
        for value in (True, False):
            literal = f"{pkg}{'+' if value else '~'}{name}"
            reason = f"{literal} requested explicitly"
            facts.add(f"{fn.condition_reason(condition, reason)}.")
            facts.add(f"{fn.pkg_fact(pkg, fn.effect_msg(literal))}.")
            for attr in ("variant_set", "variant_default_value_from_cli"):
                facts.add(f"{fn.imposed_constraint(effect, attr, pkg, name, value)}.")
            for _, definition in definitions:
                vid = setup.variant_ids_by_def_id[id(definition)]
                facts.add(f"{fn.pkg_fact(pkg, fn.variant_possible_value(vid, value))}.")
    return facts


class _Program(NamedTuple):
    fixed: str
    rules: str
    facts: Tuple[str, ...]

    def guarded(self) -> str:
        parts = [self.fixed]
        for index, fact in enumerate(self.facts):
            guard = f"{_GUARD}({index})"
            parts.extend([f"#external {guard}.", f"{fact[:-1]} :- {guard}."])
        # Ground the very same snapshot of the control files that we compare next time.
        parts.append(self.rules)
        return "\n".join(parts)


class _Session(NamedTuple):
    program: _Program
    control: Any
    calls: int


class _Cache(asp.ConcretizationCache):
    """Isolate experimental answers and publish only after successful reconstruction."""

    def __init__(self, stock: asp.ConcretizationCache):
        super().__init__(str(stock.root.parent / "clingo-incremental"), stock.entry_limit)
        self.pending: Optional[Tuple[str, Answer, Dict]] = None

    def store(self, problem: str, answer: Answer, statistics: Any) -> None:
        if statistics["summary"]["exhausted"]:
            self.pending = (problem, answer, statistics)

    def publish(self) -> None:
        if self.pending is not None:
            super().store(*self.pending)


class _Driver(asp.PyclingoDriver):
    def __init__(self, cache: asp.ConcretizationCache, previous: Optional[_Session]):
        super().__init__(conc_cache=cache)
        self.previous = previous
        self.session: Optional[_Session] = None
        self.route = "setup"
        self.fallback_reason: Optional[str] = None

    def _load_and_ground(
        self,
        setup: asp.SpackSolverSetup,
        problem_str: str,
        control_file_paths: List[str],
        timer: Timer,
    ) -> None:
        reason = self._prepare(setup, problem_str, control_file_paths, timer)
        if reason is not None:
            self.route, self.fallback_reason = "fresh", reason
            self.previous = None
            self.control = None
            super()._load_and_ground(setup, problem_str, control_file_paths, timer)

    def _prepare(
        self,
        setup: asp.SpackSolverSetup,
        problem_str: str,
        control_file_paths: List[str],
        timer: Timer,
    ) -> Optional[str]:
        """Return the reason to use ordinary clingo, or prepare all guards for this shot."""
        if not setup.concretize_everything:
            return "when_possible"
        if "SPACK_SOLVER_RANDOMIZATION" in os.environ:
            return "randomized input"
        config = setup.context.config
        if config.get("concretizer:timeout", 0) and not config.get(
            "concretizer:error_on_timeout", True
        ):
            return "partial optimization allowed"

        with timer.measure("incremental"):
            facts = _edit_facts(setup)
            if not facts or len(facts) > MAX_FACTS:
                return "no bounded Boolean edit domain"
            rules = asp._make_cache_key("", control_file_paths)
            if any(t in text for text in (problem_str, rules) for t in (_GUARD, "#include")):
                return "reserved predicate or included rules"
            # A recipe may also emit a literal's effect_msg. Presence, not the
            # difference in multiplicity, determines whether to enable the fact.
            enabled: Set[str] = set()
            fixed = []
            for line in problem_str.split("\n"):
                if line in facts:
                    enabled.add(line)
                elif not line.startswith("% Spec: "):
                    fixed.append(line)
            program = _Program("\n".join(fixed), rules, tuple(sorted(facts)))

        if self.previous is None:
            self.route = "initial"
            super()._load_and_ground(setup, program.guarded(), [], timer)
            calls = 0
        else:
            if self.previous.program != program:
                return "fixed ASP, edit domain or rules changed"
            self.route = "reuse"
            self.control, calls = self.previous.control, self.previous.calls

        with timer.measure("assign"):
            module = compat.clingo()
            for index, fact in enumerate(program.facts):
                symbol = module.Function(_GUARD, [module.Number(index)])
                atom = self.control.symbolic_atoms[symbol]
                # assign_external silently ignores atoms that are no longer external.
                if atom is None or not atom.is_external:
                    return "missing external guard"
                self.control.assign_external(symbol, fact in enabled)
        self.session = _Session(program, self.control, calls + 1)
        return None

    def completed(self) -> Optional[_Session]:
        """Only fully optimized calls can advance or retain a control."""
        if self.session is None:
            return None
        summary = self.control.statistics["summary"]
        if (
            summary["call"] != self.session.calls - 1
            or not summary["exhausted"]
            or not summary["models"]["optimal"]
            or summary["signal"]
        ):
            raise asp.InternalConcretizerError("Incomplete incremental clingo optimization")
        return self.session if self.session.calls < MAX_SHOTS else None


class Solver:
    """A serial edit session. Only the grounded program survives between requests."""

    def __init__(
        self, *, context: "SpackContext", specs_factory: Optional[SpecFiltersFactory] = None
    ):
        self.context = context
        self._specs_factory = specs_factory
        self._session: Optional[_Session] = None
        self.route = "idle"
        self.fallback_reason: Optional[str] = None

    def _new_solver(self) -> asp.Solver:
        # Re-evaluate externals, compiler configuration and reuse sources on every request.
        self.route, self.fallback_reason = "setup", None
        return asp.Solver(context=self.context, specs_factory=self._specs_factory)

    def _report(self, options: Dict) -> None:
        report = tty.msg if options.get("timers") or options.get("stats") else tty.debug
        reason = f" ({self.fallback_reason})" if self.fallback_reason else ""
        report(f"clingo-incremental: {self.route}{reason}")

    def solve(self, specs: Sequence[Spec], **kwargs) -> Result:
        return self.solve_with_stats(specs, **kwargs)[0]

    def solve_with_stats(
        self, specs: Sequence[Spec], **kwargs
    ) -> Tuple[Result, Optional[Timer], Optional[Dict]]:
        # Check out the only control. An exception (including cancellation) leaves
        # nothing to reuse unless the normal diagnostic solve completed.
        previous, self._session = self._session, None
        solver = self._new_solver()
        if kwargs.get("setup_only"):
            return solver.solve_with_stats(specs, **kwargs)
        if (
            compat.clingo_flavor() is not compat.ClingoFlavor.LEGACY
            or getattr(compat.clingo(), "__version__", None) != "5.5.0"
        ):
            self.route, self.fallback_reason = "fresh", "requires legacy clingo 5.5.0"
            try:
                result = solver.solve_with_stats(specs, **kwargs)
                if solver.driver.control is None:
                    self.route = "cache"
                return result
            finally:
                self._report(kwargs)

        cache = _Cache(solver._conc_cache)
        driver = _Driver(cache, previous)
        del previous
        solver.driver = driver
        try:
            result = solver.solve_with_stats(specs, **kwargs)
            if driver.control is None:
                driver.route = "cache"
                self._session = driver.previous
            else:
                session = driver.completed()
                cache.publish()
                self._session = session
            return result
        except asp.UnsatisfiableSpecError as error:
            if error.printed:
                self._session = driver.completed()
            raise
        finally:
            self.route, self.fallback_reason = driver.route, driver.fallback_reason
            self._report(kwargs)

    def solve_in_rounds(self, specs: Sequence[Spec], **kwargs) -> Iterator[Result]:
        self._session = None
        solver = self._new_solver()
        self.route, self.fallback_reason = "fresh", "when_possible"
        for result in solver.solve_in_rounds(specs, **kwargs):
            self.route = "cache" if solver.driver.control is None else "fresh"
            self._report(kwargs)
            yield result
            solver.driver.control = None
