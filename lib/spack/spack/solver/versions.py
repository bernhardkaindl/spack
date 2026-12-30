# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import enum
from bisect import bisect_left
from typing import Iterable, Iterator, Sequence, Tuple

import spack.version as vn


class Provenance(enum.IntEnum):
    """Enumeration of the possible provenances of a version."""

    # A spec literal
    SPEC = enum.auto()
    # A dev spec literal
    DEV_SPEC = enum.auto()
    # The 'packages' section of the configuration
    PACKAGES_YAML = enum.auto()
    # A git version in the 'packages' section of the configuration
    PACKAGES_YAML_GIT_VERSION = enum.auto()
    # A package requirement
    PACKAGE_REQUIREMENT = enum.auto()
    # A 'package.py' file
    PACKAGE_PY = enum.auto()
    # An installed spec
    INSTALLED = enum.auto()
    # lower provenance for installed git refs so concretizer prefers StandardVersion installs
    INSTALLED_GIT_VERSION = enum.auto()
    # Synthetic versions for virtual packages
    VIRTUAL_CONSTRAINT = enum.auto()
    # A runtime injected from another package (e.g. a compiler)
    RUNTIME = enum.auto()

    def __str__(self):
        return f"{self._name_.lower()}"


def version_ranges(
    candidates: Sequence[vn.ConcreteVersion], constraints: Iterable[vn.VersionType]
) -> Iterator[Tuple[vn.VersionType, int, int]]:
    """Yield constraints and their inclusive index ranges in sorted, unique candidates."""
    standard = all(isinstance(v, vn.StandardVersion) for v in candidates)
    for versions in constraints:
        # Most constraints are a single range or exact version. Locate its boundaries once
        # instead of testing every candidate against the same constraint.
        if standard and isinstance(versions, vn.VersionList) and len(versions) == 1:
            constraint = versions[0]
            if isinstance(constraint, vn.ClosedOpenRange):
                start = bisect_left(candidates, constraint.lo)
                stop = bisect_left(candidates, constraint.hi, start)
                if start < stop:
                    yield versions, start, stop - 1
                continue
            if isinstance(constraint, vn.StandardVersion):
                idx = bisect_left(candidates, constraint)
                if idx < len(candidates) and candidates[idx] == constraint:
                    yield versions, idx, idx
                continue

        # Git refs need not match in storage order. Disjoint constraints can also match
        # adjacent candidates, which must still form one contiguous range.
        first = None
        for idx, candidate in enumerate(candidates):
            if candidate.satisfies(versions):
                if first is None:
                    first = idx
            elif first is not None:
                yield versions, first, idx - 1
                first = None
        if first is not None:
            yield versions, first, len(candidates) - 1
