# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Opt-in, solver-local reuse of a grounded Spack program on legacy clingo 5.5.0."""

import itertools
import json
import os
from collections import defaultdict
from typing import (
    TYPE_CHECKING,
    Any,
    Dict,
    FrozenSet,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)

import spack.version as vn
from spack.solver import asp, compat, trace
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


def _edit_facts(setup: asp.SpackSolverSetup) -> Tuple[Set[str], Set[str], Set[str]]:
    """Return guardable facts and the facts required and forbidden by this request."""
    facts: Set[str] = set()
    required: Set[str] = set()
    forbidden: Set[str] = set()
    for spec, condition, effect in setup.literal_ids:
        if spec.concrete or not spec.name or len(spec.variants) not in (1, 2):
            continue
        pkg = spec.name
        versioned = spec.versions != vn.any_version
        if versioned:
            version = spec.versions.concrete_range_as_version
            if not isinstance(version, vn.StandardVersion) or version.isdevelop():
                continue
        prefix = spec.format("{name}{@versions}")
        if (
            any(v.type != VariantType.BOOL for v in spec.variants.values())
            or str(spec) != f"{prefix}{spec.variants}"
            or setup.clauses.is_virtual(pkg)
        ):
            continue
        pkg_class = setup.clauses.pkg_class(pkg)
        names = sorted(spec.variants)
        definitions = {name: pkg_class.variant_definitions(name) for name in names}
        if not all(definitions.values()) or any(
            d.variant_type != VariantType.BOOL or id(d) not in setup.variant_ids_by_def_id
            for variants in definitions.values()
            for _, d in variants
        ):
            continue
        if versioned:
            # Keep the actual constraint fixed, including the distinction between @x and @=x.
            constraint = fn.imposed_constraint(
                effect, "node_version_satisfies", pkg, spec.versions
            )
            required.add(f"{constraint}.")

        # Reasons and messages describe the entire literal in canonical variant order.
        requested = tuple(spec.variants[name].value for name in names)
        for values in itertools.product((True, False), repeat=len(names)):
            suffix = "".join(f"{'+' if v else '~'}{name}" for name, v in zip(names, values))
            literal = prefix + suffix
            text = f"{literal} requested explicitly"
            reason = f"{fn.condition_reason(condition, text)}."
            message = f"{fn.pkg_fact(pkg, fn.effect_msg(literal))}."
            facts.update((reason, message))
            if values == requested:
                required.update((reason, message))
            else:
                # A recipe may independently supply any effect message or possible value.
                forbidden.add(reason)

        # Constraints are shared by every combination with the same value of this flag.
        for name, variants in definitions.items():
            for value in (True, False):
                constraints = {
                    f"{fn.imposed_constraint(effect, attr, pkg, name, value)}."
                    for attr in ("variant_set", "variant_default_value_from_cli")
                }
                possible = set()
                for _, definition in variants:
                    vid = setup.variant_ids_by_def_id[id(definition)]
                    possible.add(f"{fn.pkg_fact(pkg, fn.variant_possible_value(vid, value))}.")
                facts.update(constraints, possible)
                if value == spec.variants[name].value:
                    required.update(constraints, possible)
                else:
                    forbidden.update(constraints)
    return facts, required, forbidden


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
    requested: FrozenSet[str]


class _Cache(asp.ConcretizationCache):
    """Isolate experimental answers and publish only after successful reconstruction."""

    def __init__(self, stock: asp.ConcretizationCache):
        # Cache lookup precedes _prepare; older entries can contain a guarded one_of choice.
        super().__init__(str(stock.root.parent / "clingo-incremental-v2"), stock.entry_limit)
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
            trace.event("incremental.fresh")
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
            facts, required, forbidden = _edit_facts(setup)
            if not facts or len(facts) > MAX_FACTS:
                return "no bounded Boolean edit domain"
            rules = asp._make_cache_key("", control_file_paths)
            if any(t in text for text in (problem_str, rules) for t in (_GUARD, "#include")):
                return "reserved predicate or included rules"
            module = compat.clingo()
            members: Dict[Tuple[str, int], int] = defaultdict(int)
            one_of = set()
            enabled: Set[str] = set()
            fixed = []
            for line in problem_str.split("\n"):
                if line.startswith(("requirement_group_member(", "requirement_policy(")):
                    fact = module.parse_term(line[:-1])
                    if fact.name == "requirement_group_member":
                        _, pkg, group = fact.arguments
                        members[pkg.string, group.number] += 1
                    else:
                        pkg, group, policy = fact.arguments
                        if policy.string == "one_of":
                            one_of.add((pkg.string, group.number))
                if line in facts:
                    enabled.add(line)
                elif not line.startswith("% Spec: "):
                    fixed.append(line)
            # Configured conflicts are one_of(spec, @:). Guards can change which tied
            # variant wins even on the first shot, not just when reusing the control.
            if any(members[key] > 1 for key in one_of):
                return "multi-member one_of requirement"
            if required.difference(enabled, fixed) or forbidden.intersection(enabled):
                return "missing or conflicting Boolean literal facts"
            program = _Program("\n".join(fixed), rules, tuple(sorted(facts)))

        if self.previous is None:
            self.route = "initial"
            super()._load_and_ground(setup, program.guarded(), [], timer)
            calls = 0
        else:
            if self.previous.program != program:
                return "fixed ASP, edit domain or rules changed"
            if self.previous.requested == required:
                return "unchanged Boolean request"
            self.route = "reuse"
            self.control, calls = self.previous.control, self.previous.calls

        trace.event(f"incremental.{self.route}", call=calls, guards=len(program.facts))
        with timer.measure("assign"):
            for index, fact in enumerate(program.facts):
                symbol = module.Function(_GUARD, [module.Number(index)])
                atom = self.control.symbolic_atoms[symbol]
                # assign_external silently ignores atoms that are no longer external.
                if atom is None or not atom.is_external:
                    return "missing external guard"
                self.control.assign_external(symbol, fact in enabled)
        recorder = trace.active.get()
        if recorder is not None and recorder.dump_inputs:
            values = [fact in enabled for fact in program.facts]
            recorder.save(f"guards-{calls:02d}.json", json.dumps(values).encode())
        self.session = _Session(program, self.control, calls + 1, frozenset(required))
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
