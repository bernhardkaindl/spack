# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Opt-in MaxSAT concretizer for Linux with clingo fallback."""

import os
import pprint
import subprocess
import sys
from collections import Counter
from typing import IO, TYPE_CHECKING, Dict, Generator, List, Optional, Sequence, Tuple

import spack.context
import spack.hash_lookup
import spack.traverse
import spack.version
from spack.solver import asp, trace
from spack.solver.core import NodeId
from spack.solver.result import OptimizationCriteria, OptimizationKind, Result, SpecDict
from spack.spec import ArchSpec, Spec, constrains_only_name_and_versions
from spack.util import tty
from spack.util.lang import elide_list
from spack.util.timer import Timer

from . import encoding

if TYPE_CHECKING:
    from spack.concretize import TestsType

    from . import adapter


def _result(
    specs: Sequence[Spec], model: Dict, context: spack.context.SpackContext
) -> Optional[Result]:
    """Translate one reconstructed DAG, reserving duplicate ID zero for input roots."""
    trace.event("maxsat.validate")
    roots = model["specs"]
    solved = model.get("solved", range(len(specs)))
    if (
        not roots
        or len(roots) != len(solved)
        or any(
            not root.concrete
            or not root.satisfies(request)
            or (request.concrete and root.dag_hash() != request.dag_hash())
            for root, request in zip(roots, (specs[i] for i in solved))
        )
    ):
        return None
    # Fresh and reused closures may carry distinct copies of the same runtime.
    unifier = asp.ConcreteSpecsByHash()
    for root in roots:
        unifier.add(root)
    roots = [unifier[root.dag_hash()] for root in roots]
    asp._ensure_no_deprecated(roots, store=context.store)
    answer: SpecDict = {}
    counts: Counter = Counter()
    for node in spack.traverse.traverse_nodes(roots, order="breadth", key=Spec.dag_hash):
        if not node.concrete:
            return None
        answer[NodeId(str(counts[node.name]), node.name)] = node
        counts[node.name] += 1

    # Result maps a virtual input to the first package advertising that capability.
    # Don't let traversal order pick a different provider or hide an ambiguous DAG.
    for name in {s.name for s in specs if context.repo.is_virtual(s.name)}:
        if sum(context.repo.get(node).provides(name) for node in answer.values()) != 1:
            return None

    result = Result(specs, repo=context.repo)
    result.satisfiable = True
    # Leave optimality unknown: the explored domains need not cover all preferences.
    result.nmodels = 1
    costs = list(model["cost"])
    explicit = context.config.get("concretizer:splice:explicit")
    if explicit:
        answer = asp.execute_explicit_splices(answer, context=context)
    result.answers.append((costs, 0, answer))
    result.criteria = [
        OptimizationCriteria(len(costs) - i, cost, f"level {i}", "MaxSAT", OptimizationKind.OTHER)
        for i, cost in enumerate(costs)
    ]
    chosen = set(solved)
    skipped = [s for i, s in enumerate(specs) if i not in chosen]
    if [s for s, _ in result.unsolved_specs] != skipped or len(result.specs) != len(roots):
        return None
    if any(
        actual != root and not (explicit and actual.spliced and actual.build_spec == root)
        for actual, root in zip(result.specs, roots)
    ):
        return None
    return result


def _worker_failure(exc: Exception) -> None:
    if isinstance(exc, OSError) and not isinstance(exc, BrokenPipeError):
        if exc.filename != str(encoding.BINARY):
            raise exc
    tty.warn(f"MaxSAT worker failed: {exc}; retrying with clingo")


def _metrics(model: Dict) -> Dict:
    return {
        key: model[key]
        for key in ("rounds", "restarts", "reused_hashes", "ipc_bytes", "expansion_s", "worker_s")
    }


def _report(timer: Timer, metrics: Dict, *, timers: bool, stats: bool) -> None:
    if timers:
        timer.write_tty(out=sys.stdout)
        print()
    if stats:
        print("MaxSAT statistics:")
        pprint.pprint(metrics)


def _test_selector(tests: "TestsType") -> "TestsType":
    """Keep one-shot selectors available for every round and any clingo retry."""
    return tests if isinstance(tests, (bool, str)) else tuple(tests)


class Solver(asp.Solver):
    """Use Spack's selector and result contract for unified and partial solves."""

    #: Reason the most recent request went to clingo, including failed solves.
    fallback_reason: Optional[str] = None

    def _fallback(self, reason: str, *, diagnostics: bool) -> None:
        self.fallback_reason = reason
        trace.event("maxsat.retry-clingo")
        report = tty.msg if diagnostics else tty.debug
        report(f"MaxSAT falling back to clingo: {reason}")

    def _native_inputs(
        self, specs: Sequence[Spec], *, asp_requested: bool
    ) -> Tuple[Sequence[Spec], Optional[str]]:
        if asp_requested:
            return specs, "ASP program requested"
        # Match ASP's concrete result keys, but keep the original inputs for a retry.
        if any(s.abstract_hash for s in specs):
            specs = [
                spack.hash_lookup.lookup_hash(s, context=self.context)
                if s.abstract_hash and not s.edges_to_dependencies()
                else s
                for s in specs
            ]
        return specs, self._unsupported(specs)

    def _unsupported(self, specs: Sequence[Spec]) -> Optional[str]:
        repos = self.context.repo.repos
        if not repos or any(repo.namespace != "builtin" for repo in repos):
            return "non-builtin repository"
        if sys.version_info < (3, 9):
            return "MaxSAT requires Python 3.9 or newer for graphlib"
        if ArchSpec.default_arch().platform != "linux":
            return "non-Linux host"
        config = self.context.config
        if config.get("concretizer:timeout") and not config.get(
            "concretizer:error_on_timeout", True
        ):
            return "concretizer:error_on_timeout: false requires a validated incumbent"
        if config.get("concretizer:duplicates:strategy") not in ("none", "minimal"):
            return "unsupported concretizer:duplicates:strategy"
        if config.get("concretizer:splice:automatic"):
            return "unsupported concretizer:splice:automatic"
        if config.get("develop"):
            return "develop packages"
        for name, entry in config.get("packages", {}).items():
            if (
                entry.get("variants")
                and name != "all"
                and (
                    name in ("gcc", "llvm", "glibc", "gcc-runtime")
                    or not self.context.repo.exists(name)
                    or self.context.repo.is_virtual_safe(name)
                    or self.context.repo.get_pkg_class(name).name != name
                )
            ):
                return f"package policy for {name}"
            if entry.get("buildable") is False and (
                name == "all" or self.context.repo.is_virtual_safe(name)
            ):
                return f"build prohibition for {name}"
            if name in ("gcc", "llvm") and any(
                e.get("dependencies") or e.get("extra_attributes", {}).get("flags")
                for e in entry.get("externals", ())
            ):
                return f"compiler flags or dependency provenance for {name}"
        if not specs or any(not s.name for s in specs):
            return "missing root name"
        virtuals = [s for s in specs if self.context.repo.is_virtual(s.name)]
        if virtuals:
            from . import adapter

            if config.get("concretizer:splice:explicit") or any(
                s.concrete or s.edges_to_dependencies() or s.architecture for s in specs
            ):
                return "virtual root with pinned, dependent, targeted or spliced inputs"
            for root in virtuals:
                if (
                    root.name not in adapter.VIRTUAL_ROOT_PROVIDERS
                    or not constrains_only_name_and_versions(root)
                ):
                    return f"unsupported virtual root: {root}"
        for node in spack.traverse.traverse_nodes([s for s in specs if not s.concrete]):
            if not node.name or (
                not self.context.repo.exists(node.fullname) and node not in virtuals
            ):
                return f"unknown or unnamed package: {node}"
            if node.concrete or node.abstract_hash:
                return f"concrete dependency or hash constraint: {node.name}"
            if node.compiler_flags and (
                virtuals
                or not any(node is root for root in specs)
                or node.name in ("gcc", "llvm", "gcc-runtime", "glibc", "compiler-wrapper")
                or sum(s.name == node.name for s in specs) != 1
                or any(f.propagate for flags in node.compiler_flags.values() for f in flags)
            ):
                return f"compiler flags: {node.name}"
            if any(str(e.when) for e in node.edges_to_dependencies()):
                return f"conditional input edge: {node.name}"
            if any(isinstance(v, spack.version.GitVersion) for v in node.versions):
                return f"Git version: {node.name}"
        if not encoding.BINARY.is_file() or not os.access(encoding.BINARY, os.X_OK):
            return "release worker unavailable"
        return None

    def _cache(self, tests: "TestsType" = False) -> "adapter.RecipeCache":
        from . import adapter

        cache = adapter.RecipeCache(context=self.context, tests=tests)
        # Use exactly the selector constructed for this solver, including the
        # environment's filters, mirror indexes and dependency-only policy.
        cache.selector = self.selector
        cache.nonbuildable = {
            name
            for name, entry in self.packages_with_externals.items()
            if not entry.get("buildable", True)
        }
        return cache

    def _run(self, specs: Sequence[Spec], tests: "TestsType" = False) -> Dict:
        return self._run_round(specs, self._cache(tests), None)

    def _run_round(
        self,
        specs: Sequence[Spec],
        cache: "adapter.RecipeCache",
        inventory: Optional[Dict[str, List[Spec]]],
    ) -> Dict:
        from . import adapter

        config = self.context.config
        timeout = config.get("concretizer:timeout", 0)
        trace.event("maxsat.setup", roots=len(specs))
        try:
            return adapter.solve_round(
                [s.copy() for s in specs],
                providers=None,
                toolchain=None,
                engine="maxsat",
                duplicates=config.get("concretizer:duplicates:strategy"),
                reuse=config.get("concretizer:reuse"),
                specs_factory=None,
                cache=cache,
                inventory=inventory,
                native=True,
                timeout=timeout,
            )
        except encoding.SearchTimeout as exc:
            trace.event("maxsat.timeout")
            requests = ", ".join(elide_list([str(s) for s in specs], 4))
            raise asp.UnsatisfiableSpecError(
                f"Spack is taking more than {timeout} seconds to solve for {requests}, "
                "stopping concretization"
            ) from exc

    def solve_in_rounds(
        self,
        specs: Sequence[Spec],
        out: Optional[IO[str]] = None,
        timers: bool = False,
        stats: bool = False,
        tests: "TestsType" = False,
    ) -> Generator[Result, None, None]:
        self.fallback_reason = None
        if not specs:
            return
        tests = _test_selector(tests)
        requests, reason = self._native_inputs(specs, asp_requested=out is not None)
        if not reason:
            remaining = list(requests)
            inventory: Dict[str, List[Spec]] = {}
            cache = self._cache(tests)
            rounds = []
            while remaining:
                timer = Timer()
                try:
                    with timer.measure("maxsat"):
                        model = self._run_round(remaining, cache, inventory)
                except (subprocess.SubprocessError, OSError) as exc:
                    _worker_failure(exc)
                    reason = "worker failure"
                    break
                if model["status"] != "sat":
                    reason = model["diagnostic"]
                    break
                with timer.measure("validate"):
                    result = _result(remaining, model, self.context)
                timer.stop()
                if result is None:
                    reason = "partial result did not match the selected inputs"
                    break
                # Only the validated deployment, not its pre-splice build, is reusable.
                cache.previous_round = result.specs
                rounds.append((result, timer, _metrics(model)))
                remaining = [s for s, _ in result.unsolved_specs]
            else:
                # Never expose a partial plan if a later round needs a full clingo retry.
                tty.debug(f"MaxSAT solved {len(specs)} root(s) in {len(rounds)} partial rounds")
                for result, timer, metrics in rounds:
                    _report(timer, metrics, timers=timers, stats=stats)
                    yield result
                return
        self._fallback(reason, diagnostics=timers or stats)
        yield from super().solve_in_rounds(specs, out=out, timers=timers, stats=stats, tests=tests)

    def solve_with_stats(
        self,
        specs: Sequence[Spec],
        out: Optional[IO[str]] = None,
        timers: bool = False,
        stats: bool = False,
        tests: "TestsType" = False,
        setup_only: bool = False,
    ) -> Tuple[Result, Optional[Timer], Optional[Dict]]:
        self.fallback_reason = None
        tests = _test_selector(tests)
        requests, reason = self._native_inputs(specs, asp_requested=out is not None or setup_only)
        if not reason:
            timer = Timer()
            try:
                with timer.measure("maxsat"):
                    model = self._run(requests, tests=tests)
            except (subprocess.SubprocessError, OSError) as exc:
                _worker_failure(exc)
                reason = "worker failure"
            else:
                if model["status"] == "proven_conflict":
                    trace.event("maxsat.proven-conflict")
                    tty.debug("MaxSAT proved a root link/run conflict without search")
                    raise asp.UnsatisfiableSpecError(model["diagnostic"])
                if model["status"] == "sat":
                    with timer.measure("validate"):
                        result = _result(requests, model, self.context)
                    if result is not None and not result.unsolved_specs:
                        timer.stop()
                        tty.debug(
                            f"MaxSAT solved {len(specs)} root(s) in {model['rounds']} rounds"
                        )
                        metrics = _metrics(model)
                        _report(timer, metrics, timers=timers, stats=stats)
                        return result, timer, metrics
                    reason = "reconstructed roots did not match the original inputs"
                else:
                    # Even UNSAT is only relative to the adapter's restricted candidate set.
                    reason = model["diagnostic"]
        self._fallback(reason, diagnostics=timers or stats)
        return super().solve_with_stats(
            specs, out=out, timers=timers, stats=stats, tests=tests, setup_only=setup_only
        )
