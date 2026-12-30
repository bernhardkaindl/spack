# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Solver interface shared by concretization and the solver CLI."""

from typing import IO, TYPE_CHECKING, Dict, Iterator, Optional, Sequence, Tuple

from spack.vendor.typing_extensions import Protocol

if TYPE_CHECKING:
    from spack.concretize import TestsType
    from spack.context import SpackContext
    from spack.solver.result import Result
    from spack.solver.reuse import SpecFiltersFactory
    from spack.spec import Spec
    from spack.util.timer import Timer


class Solver(Protocol):
    def solve(
        self,
        specs: Sequence["Spec"],
        *,
        tests: "TestsType" = False,
        out: Optional[IO[str]] = None,
        timers: bool = False,
        stats: bool = False,
        setup_only: bool = False,
    ) -> "Result": ...

    def solve_with_stats(
        self,
        specs: Sequence["Spec"],
        *,
        tests: "TestsType" = False,
        out: Optional[IO[str]] = None,
        timers: bool = False,
        stats: bool = False,
        setup_only: bool = False,
    ) -> Tuple["Result", Optional["Timer"], Optional[Dict]]: ...

    def solve_in_rounds(
        self,
        specs: Sequence["Spec"],
        *,
        tests: "TestsType" = False,
        out: Optional[IO[str]] = None,
        timers: bool = False,
        stats: bool = False,
    ) -> Iterator["Result"]: ...


def create_solver(
    *, context: "SpackContext", specs_factory: Optional["SpecFiltersFactory"] = None
) -> Solver:
    """Construct the solver for this context without changing compiler configuration."""
    backend = context.config.get("concretizer:solver", "clingo")
    if backend == "maxsat":
        from spack.solver import maxsat

        return maxsat.Solver(context=context, specs_factory=specs_factory)

    if backend == "clingo-incremental":
        from spack.solver import incremental

        return incremental.Solver(context=context, specs_factory=specs_factory)

    from spack.solver import asp

    return asp.Solver(context=context, specs_factory=specs_factory)
