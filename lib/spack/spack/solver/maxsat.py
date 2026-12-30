# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Opt-in bridge to the source-tree MaxSAT prototype for fresh Linux solves."""

import json
import os
import pathlib
import runpy
import subprocess
from collections import Counter
from typing import IO, TYPE_CHECKING, Dict, Optional, Sequence, Tuple

import spack.context
import spack.paths
import spack.traverse
import spack.version
from spack.solver import asp
from spack.solver.core import NodeId
from spack.solver.result import OptimizationCriteria, OptimizationKind, Result, SpecDict
from spack.spec import ArchSpec, Spec
from spack.util import tty
from spack.util.timer import Timer

if TYPE_CHECKING:
    from spack.concretize import TestsType


_ADAPTER = pathlib.Path(spack.paths.share_path) / "qa" / "pubgrub"
_WORKER = _ADAPTER / "target" / "release" / "spack-pubgrub-poc"


def _result(
    specs: Sequence[Spec], model: Dict, context: spack.context.SpackContext
) -> Optional[Result]:
    """Translate one reconstructed DAG, reserving duplicate ID zero for input roots."""
    roots = model["specs"]
    if len(roots) != len(specs) or any(
        not root.concrete or not root.satisfies(request) for root, request in zip(roots, specs)
    ):
        return None
    answer: SpecDict = {}
    counts: Counter = Counter()
    for node in spack.traverse.traverse_nodes(roots, order="breadth"):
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
    if result.unsolved_specs or result.specs != roots:
        return None
    return result


class Solver(asp.Solver):
    """Keep clingo's selector, diagnostic modes and partial-round semantics."""

    def _unsupported(self, specs: Sequence[Spec]) -> Optional[str]:
        # The prototype reads process globals. Never substitute them for an injected context.
        if any(a is not b for a, b in zip(self.context, spack.context.default())):
            return "non-default context"
        if ArchSpec.default_arch().platform != "linux":
            return "non-Linux host"
        config = self.context.config
        if config.get("concretizer:reuse") is not False:
            return "reuse enabled (use --fresh for MaxSAT)"
        if (
            config.get("concretizer:timeout")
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
            if any(entry.get(k) for k in ("require", "conflict", "variants")):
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
        for node in spack.traverse.traverse_nodes(specs):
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
        if not (_ADAPTER / "live.py").is_file() or not (_ADAPTER / "encoding.py").is_file():
            return "source-tree adapter unavailable"
        if not _WORKER.is_file() or not os.access(_WORKER, os.X_OK):
            return "release worker unavailable"
        return None

    def _run(self, specs: Sequence[Spec]) -> Dict:
        adapter = runpy.run_path(str(_ADAPTER / "live.py"))
        cache = adapter["RecipeCache"]()
        cache.selector = self.selector
        cache.nonbuildable = {
            name
            for name, entry in self.packages_with_externals.items()
            if not entry.get("buildable", True)
        }
        return adapter["solve_round"](
            [s.copy() for s in specs],
            providers=None,
            toolchain=None,
            engine="maxsat",
            duplicates=self.context.config.get("concretizer:duplicates:strategy"),
            reuse=False,
            specs_factory=None,
            cache=cache,
            native=True,
        )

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
                if isinstance(exc, OSError) and not isinstance(exc, BrokenPipeError):
                    if exc.filename != str(_WORKER):
                        raise
                tty.warn(f"MaxSAT worker failed: {exc}; retrying with clingo")
                reason = "worker failure"
            else:
                if model["status"] == "sat":
                    result = _result(specs, model, self.context)
                    if result is not None:
                        timer.stop()
                        tty.debug(
                            f"MaxSAT solved {len(specs)} root(s) in {model['rounds']} rounds"
                        )
                        metrics = {"rounds": model["rounds"], "restarts": model["restarts"]}
                        return result, timer, metrics
                    reason = "reconstructed roots did not match the original inputs"
                else:
                    # Even UNSAT is only relative to the adapter's restricted candidate set.
                    reason = model["diagnostic"]
        tty.debug(f"MaxSAT falling back to clingo: {reason}")
        return super().solve_with_stats(
            specs, out=out, timers=timers, stats=stats, tests=tests, setup_only=setup_only
        )
