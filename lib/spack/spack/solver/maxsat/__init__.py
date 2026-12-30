# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Opt-in MaxSAT concretizer for Linux with clingo fallback."""

import json
import os
import subprocess
import sys
from collections import Counter
from typing import IO, TYPE_CHECKING, Dict, Generator, List, Optional, Sequence, Tuple

import spack.context
import spack.traverse
import spack.version
from spack.solver import asp
from spack.solver.core import NodeId
from spack.solver.result import OptimizationCriteria, OptimizationKind, Result, SpecDict
from spack.spec import ArchSpec, Spec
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

    result = Result(specs, repo=context.repo)
    result.satisfiable = True
    # Leave optimality unknown: the explored domains need not cover all preferences.
    result.nmodels = 1
    costs = list(model["cost"])
    result.answers.append((costs, 0, answer))
    result.criteria = [
        OptimizationCriteria(len(costs) - i, cost, f"level {i}", "MaxSAT", OptimizationKind.OTHER)
        for i, cost in enumerate(costs)
    ]
    chosen = set(solved)
    skipped = [s for i, s in enumerate(specs) if i not in chosen]
    if [s for s, _ in result.unsolved_specs] != skipped or result.specs != roots:
        return None
    return result


def _worker_failure(exc: Exception) -> None:
    if isinstance(exc, OSError) and not isinstance(exc, BrokenPipeError):
        if exc.filename != str(encoding.BINARY):
            raise exc
    tty.warn(f"MaxSAT worker failed: {exc}; retrying with clingo")


class Solver(asp.Solver):
    """Use Spack's selector and result contract for unified and partial solves."""

    def _unsupported(self, specs: Sequence[Spec]) -> Optional[str]:
        # The prototype reads process globals. Never substitute them for an injected context.
        if any(a is not b for a, b in zip(self.context, spack.context.default())):
            return "non-default context"
        if sys.version_info < (3, 9):
            return "MaxSAT requires Python 3.9 or newer for graphlib"
        if ArchSpec.default_arch().platform != "linux":
            return "non-Linux host"
        config = self.context.config
        if (
            (
                config.get("concretizer:timeout")
                and not config.get("concretizer:error_on_timeout", True)
            )
            or config.get("concretizer:duplicates:strategy") not in ("none", "minimal")
            or config.get("concretizer:splice:automatic")
            or config.get("concretizer:splice:explicit")
            or not config.get("concretizer:compiler_mixing", True)
            or config.get("concretizer:os_compatible")
            or config.get("concretizer:externals:completion") != "default_variants"
            or config.get("develop")
        ):
            return "unsupported concretizer policy"
        if any(repo.namespace != "builtin" for repo in self.context.repo.repos):
            return "non-builtin repository"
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
        if not specs or any(not s.name or self.context.repo.is_virtual(s.name) for s in specs):
            return "missing or virtual root"
        for node in spack.traverse.traverse_nodes([s for s in specs if not s.concrete]):
            if (
                not node.name
                or not self.context.repo.exists(node.fullname)
                or node.concrete
                or node.abstract_hash
                or node.compiler_flags
                or node.propagated_variants
                or any(str(e.when) for e in node.edges_to_dependencies())
                or any(isinstance(v, spack.version.GitVersion) for v in node.versions)
            ):
                return f"unsupported input {node}"
        if not encoding.BINARY.is_file() or not os.access(encoding.BINARY, os.X_OK):
            return "release worker unavailable"
        return None

    def _cache(self) -> "adapter.RecipeCache":
        from . import adapter

        cache = adapter.RecipeCache()
        # Use exactly the selector constructed for this solver, including the
        # environment's filters, mirror indexes and dependency-only policy.
        cache.selector = self.selector
        cache.nonbuildable = {
            name
            for name, entry in self.packages_with_externals.items()
            if not entry.get("buildable", True)
        }
        return cache

    def _run(self, specs: Sequence[Spec]) -> Dict:
        return self._run_round(specs, self._cache(), None)

    def _run_round(
        self,
        specs: Sequence[Spec],
        cache: "adapter.RecipeCache",
        inventory: Optional[Dict[str, List[Spec]]],
    ) -> Dict:
        from . import adapter

        config = self.context.config
        timeout = config.get("concretizer:timeout", 0)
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
        if not specs:
            return
        reason = (
            "tests or ASP diagnostics requested"
            if tests or out is not None or timers or stats
            else self._unsupported(specs)
        )
        if not reason:
            remaining = list(specs)
            inventory: Dict[str, List[Spec]] = {}
            cache = self._cache()
            rounds = []
            while remaining:
                try:
                    model = self._run_round(remaining, cache, inventory)
                except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
                    _worker_failure(exc)
                    reason = "worker failure"
                    break
                if model["status"] != "sat":
                    reason = model["diagnostic"]
                    break
                result = _result(remaining, model, self.context)
                if result is None:
                    reason = "partial result did not match the selected inputs"
                    break
                rounds.append(result)
                remaining = [s for s, _ in result.unsolved_specs]
            else:
                # Never expose a partial plan if a later round needs a full clingo retry.
                tty.debug(f"MaxSAT solved {len(specs)} root(s) in {len(rounds)} partial rounds")
                yield from rounds
                return
        tty.debug(f"MaxSAT falling back to clingo for partial rounds: {reason}")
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
        reason = (
            "tests or ASP diagnostics requested"
            if tests or out is not None or timers or stats or setup_only
            else self._unsupported(specs)
        )
        if not reason:
            timer = Timer()
            try:
                model = self._run(specs)
            except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
                _worker_failure(exc)
                reason = "worker failure"
            else:
                if model["status"] == "proven_conflict":
                    tty.debug("MaxSAT proved a root link/run conflict without search")
                    raise asp.UnsatisfiableSpecError(model["diagnostic"])
                if model["status"] == "sat":
                    result = _result(specs, model, self.context)
                    if result is not None and not result.unsolved_specs:
                        timer.stop()
                        tty.debug(
                            f"MaxSAT solved {len(specs)} root(s) in {model['rounds']} rounds"
                        )
                        metrics = {
                            key: model[key] for key in ("rounds", "restarts", "reused_hashes")
                        }
                        return result, timer, metrics
                    reason = "reconstructed roots did not match the original inputs"
                else:
                    # Even UNSAT is only relative to the adapter's restricted candidate set.
                    reason = model["diagnostic"]
        tty.debug(f"MaxSAT falling back to clingo: {reason}")
        return super().solve_with_stats(
            specs, out=out, timers=timers, stats=stats, tests=tests, setup_only=setup_only
        )
