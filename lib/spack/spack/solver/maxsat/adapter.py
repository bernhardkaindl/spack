# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Resolve bounded Spack recipe and reuse domains with the native worker."""

import contextlib
import copy
import itertools
import json
import os
import subprocess
import time
from collections import deque
from typing import Dict, List, NamedTuple, Set, Tuple

import graphlib

import spack.vendor.archspec.cpu

import spack.compilers.config
import spack.compilers.libraries as libraries
import spack.context
import spack.deprecation
import spack.deptypes as dt
import spack.error
import spack.externals
import spack.package_base
import spack.package_prefs
import spack.platforms
import spack.repo
import spack.spec
import spack.traverse
import spack.variant
import spack.version
from spack.enums import PropagationPolicy
from spack.solver import trace
from spack.solver.runtimes import COMPILER_WRAPPER_LANGUAGES
from spack.spec import Spec

from . import encoding

MPI = "virtual:mpi"
LANGUAGES = ("c", "cxx")
CLANG = "builtin.llvm:compiler"
BUILTIN_PROVIDERS = {"c": "gcc", "cxx": "gcc", "libc": "glibc", "iconv": "libiconv"}
VIRTUAL_ROOT_PROVIDERS = {"zlib-api": ("zlib-ng", "zlib"), "mpi": ("openmpi", "mpich")}
LIMIT = 4096
NON_BUILD = dt.LINK | dt.RUN | dt.TEST


def local_reuse(reuse, factory):
    if isinstance(reuse, dict) and "from" in reuse:
        return reuse
    if reuse is False:
        return False
    if reuse is not True and reuse != "dependencies":
        raise ValueError(f"unknown local reuse mode: {reuse}")
    return {"roots": reuse is True, "from": [] if factory else [{"type": "local"}]}


class Unsupported(Exception):
    """The prototype cannot represent this problem, not evidence of a conflict."""


class Rule(NamedTuple):
    spec: Spec
    flags: dt.DepFlag
    origin: str
    guards: tuple = ()


def propagated_values(pkg, name, values, node=None):
    if not pkg.has_variant(name):
        return ()
    definitions = pkg.variant_definitions(name)
    when, definition = definitions[0]
    if (
        len(definitions) != 1
        or when.edges_to_dependencies()
        or definition.sticky
        or definition.group_validator
        or not definition.values
        or not all(isinstance(v, (bool, str)) for v in definition.values)
    ):
        raise Unsupported(f"{pkg.name}: unsupported propagation for {name}")
    if node is not None and not node.satisfies(when, deps=False):
        return ()
    accepted = tuple(v for v in values if v in definition.values)
    if not definition.multi and len(accepted) > 1:
        raise Unsupported(f"{pkg.name}: multiple propagated values for {name}")
    return accepted


def accepts_propagation(pkg, node, scope):
    for name, values in scope.items():
        accepted = propagated_values(pkg, name, values, node)
        if accepted and (
            name not in node.variants or set(node.variants[name].values) != set(accepted)
        ):
            return False
    return True


def local(spec):
    if (
        spec.edges_to_dependencies()
        or spec.propagated_variants
        or spec.compiler_flags
        or spec.abstract_hash
        or any(isinstance(v, spack.version.GitVersion) for v in spec.versions)
    ):
        raise Unsupported(f"not a node-local constraint: {spec}")
    return spec


def fresh_node(pkg, version, target=None):
    spec = Spec(pkg.fullname)
    spec.versions = spack.version.VersionList([version])
    spec.architecture = spack.spec.ArchSpec.default_arch()
    if target is not None:
        spec.architecture.target = target
    for flag in spack.spec.FlagMap.valid_compiler_flags():
        spec.compiler_flags[flag] = []
    return spec


def literal_flags(root):
    """Use the same literal groups and last-occurrence ordering as clingo."""
    from spack.solver.asp import reorder_flags
    from spack.solver.core import min_dupe_node

    node = Spec(root.name)
    for kind, flags in root.compiler_flags.items():
        group = " ".join(flags)
        for flag in flags:
            node.compiler_flags.add_flag(kind, flag, False, group, "literal")
    reorder_flags({min_dupe_node(pkg=root.name): node})
    return node.compiler_flags


def candidates(pkg, versions=None):
    # Both grouped Fortran capabilities bind to the same runtime key.
    grouped = pkg.provided_together and pkg.fullname != "builtin.gcc-runtime"
    if pkg.requirements or pkg.extendees or pkg.splice_specs or grouped:
        raise Unsupported(f"{pkg.fullname}: requirements, extensions, splices or grouped provides")
    if versions is None:
        versions = spack.package_base.sort_by_pkg_preference(pkg.versions, pkg=pkg)
    if not versions or any(v.isdevelop() or pkg.needs_commit(v) for v in versions):
        raise Unsupported(f"{pkg.fullname}: expected declared release versions")
    count = len(versions)
    if count > LIMIT:
        raise Unsupported(f"{pkg.fullname}: {count} versions exceed budget {LIMIT}")
    axes = []
    for name in pkg.variant_names():
        definitions = pkg.variant_definitions(name)
        when, variant = definitions[0]
        if (
            len(definitions) != 1
            or str(when)
            or variant.sticky
            or variant.group_validator
            or not variant.values
            or not all(isinstance(v, (bool, str)) for v in variant.values)
            or (variant.multi and (name != "libs" or set(variant.values) != {"shared", "static"}))
            or not set(variant.make_default().values).issubset(variant.values)
        ):
            raise Unsupported(f"{pkg.fullname}: unsupported variant {name}")
        count *= len(variant.values) + int(variant.multi)
        if count > LIMIT:
            raise Unsupported(f"{pkg.fullname}: at least {count} candidates exceed budget {LIMIT}")
        choices = [variant.make_variant(v) for v in variant.values]
        if variant.multi:
            choices.append(variant.make_variant(*variant.values))
        default = variant.make_default().values
        for choice in choices:
            choice.concrete = True
        axes.append(sorted(choices, key=lambda v: v.values != default))
    for condition in pkg.provided:
        local(condition)
    domain = []
    for version in versions:
        for values in itertools.product(*axes):
            spec = fresh_node(pkg, version)
            for value in values:
                spec.variants.set(value.copy())
            domain.append(spec)
    return domain


def label(spec):
    return spec.format("{name}{@version}{variants}")


def active_conflicts(pkg, spec, compiled, recipes=None):
    """Reduce a conflict to a local rejection or an exclusion on the shared compiler."""
    for when, conflicts in pkg.conflicts.items():
        for constraint, message in conflicts:
            if recipes and any(
                not compiled
                or edge.spec.name not in ("gcc", "llvm")
                or pred != Spec(f"%{edge.spec}")
                for pred in (when, constraint)
                for edge in pred.edges_to_dependencies()
            ):
                continue
            compiler = None
            for predicate in (when, constraint):
                edges = predicate.edges_to_dependencies()
                if edges:
                    dep = edges[0].spec
                    if (
                        not compiled
                        or compiler is not None
                        or dep.name not in ("gcc", "llvm", "nvhpc")
                        or predicate != Spec(f"%{dep}")
                    ):
                        raise Unsupported(f"{pkg.fullname}: non-local conflict {predicate}")
                    compiler = local(dep)
                elif predicate.name and predicate.name != spec.name:
                    if recipes:
                        break
                    raise Unsupported(f"{pkg.fullname}: non-local conflict {predicate}")
                elif not spec.satisfies(local(predicate)):
                    break
            else:
                reason = f"{label(spec)} conflicts({constraint}) when {str(when) or 'always'}"
                yield compiler, message or reason, when, constraint


def fixed_c_edges(template):
    if template is None:
        return []
    expected = {
        "gcc": (dt.BUILD, ("c",)),
        "compiler-wrapper": (dt.BUILD, ()),
        "gcc-runtime": (dt.LINK, ()),
        "glibc": (dt.LINK, ("libc",)),
    }
    edges = template.edges_to_dependencies()
    if (
        not template.concrete
        or template.fullname != "builtin_mock.mpich2"
        or template.architecture != spack.spec.ArchSpec.default_arch()
        or len(edges) != len(expected)
        or {e.spec.name: (e.depflag, e.virtuals) for e in edges} != expected
        or not template["gcc"].satisfies("c")
        or not template["gcc"].external
        or not template["glibc"].external
        or template["gcc"].version != template["gcc-runtime"].version
    ):
        raise Unsupported("expected a host mock mpich2 snapshot with external GCC and glibc")
    return template.copy().edges_to_dependencies()


def preferred_versions(name, versions, preferences):
    """Expand each packages.yaml range newest first, then keep the recipe order."""
    ordered = []
    for preference in preferences:
        try:
            constraint = spack.version.ver(preference)
        except (ValueError, spack.version.VersionError) as exc:
            # Only stock knows whether the package is possible for this request.
            raise Unsupported(f"{name}: invalid version preference {preference}") from exc
        if isinstance(constraint, spack.version.GitVersion):
            raise Unsupported(f"{name}: Git version preference {preference}")
        matches = sorted((v for v in versions if v.satisfies(constraint)), reverse=True)
        if not matches:
            # Clingo may know additional reusable versions, or diagnose a config error.
            raise Unsupported(f"{name}: no known release matches preference {preference}")
        ordered.extend(matches)
    return tuple(dict.fromkeys([*ordered, *versions]))


def guard_recipe_versions(pkg, when, requirements, *, active):
    """Hard rejection cannot model member order or a change of guard to keep a release."""
    options = (option for group, _, _ in requirements for option in group)
    if active:
        constraints = spack.traverse.traverse_nodes([when, *options])
    elif when.architecture or when.edges_to_dependencies():
        return
    else:
        # ASP emits local options even under inactive guards. A malformed member
        # must not be hidden by a proof or by selecting a different variant.
        constraints = (s for s in options if not s.edges_to_dependencies())
    if any(s.versions != spack.version.any_version for s in constraints):
        raise Unsupported(f"{pkg.name}: version validation for recipe requirement")


def compiler_families(edges, languages=LANGUAGES):
    return {
        edge.spec.name
        for edge in edges
        if not edge.virtuals or set(languages).intersection(edge.virtuals)
    }


class GccRuntime:
    """Recognize the GCC recipe's runtime and link/run propagation rules."""

    def __init__(self, compiler, repo):
        self.version = compiler.version
        self.languages = set()
        self.fortran = {}
        self.runtime = None
        self.guard = f"%[deptypes=build] gcc@={self.version}"
        repo.get_pkg_class(compiler.fullname).runtime_constraints(spec=compiler, pkg=self)
        if self.runtime is None or self.languages != set(LANGUAGES):
            raise Unsupported(f"incomplete GCC runtime declarations for {compiler}")

    def __call__(self, package):
        self.package = package
        return self

    def depends_on(self, dependency, *, when, type, description):
        for language in (*LANGUAGES, "fortran"):
            if when != f"%[deptypes=build virtuals={language}] gcc@={self.version}":
                continue
            if language == "fortran" and self.package == "*" and type == "link":
                spec = Spec(dependency)
                self.fortran[spec.name] = spec
                return
            if (
                self.package == "*"
                and type == "link"
                and dependency == f"gcc-runtime@{self.version}:"
            ):
                self.languages.add(language)
                return
        raise Unsupported(f"unmodeled GCC runtime dependency: {description}")

    def requires(self, impose, *, when):
        if self.package != "gcc-runtime" or when != self.guard or impose != f"@={self.version}":
            raise Unsupported(f"unmodeled GCC runtime requirement: {impose} when {when}")
        self.runtime = Spec(f"{self.package}{impose}")

    def propagate(self, constraint, *, when):
        if self.package != "*" or when != self.guard or constraint != f"gcc@:{self.version}":
            raise Unsupported(f"unmodeled GCC propagation: {constraint} when {when}")


def host_toolchain(context: spack.context.SpackContext, *, externals=None):
    repo = context.repo
    arch = spack.spec.ArchSpec.default_arch()
    if arch.platform != "linux":
        raise Unsupported("expected a Linux host with external GCC and glibc")
    cache = libraries.FileCompilerCache(context.misc_cache)
    compilers: Dict[str, Dict[str, Spec]] = {"builtin.gcc": {}, "builtin.llvm": {}}
    libcs = {}
    if externals is None:
        candidates = spack.compilers.config.compilers_for_arch(
            arch, config=context.config, repo=repo
        )
    else:
        # The selector has already applied source filters and the configured
        # completion mode. Re-parsing would fill in intentionally absent variants.
        query = Spec(f"platform={arch.platform} target=:{arch.target}")
        candidates = [
            s
            for s in externals
            if s.fullname in compilers
            and s.extra_attributes.get("compilers")
            and s.satisfies(query)
        ]
    for compiler in candidates:
        if (
            compiler.fullname not in compilers
            or not compiler.external
            or not compiler.satisfies("c")
            or compiler.edges_to_dependencies()
            or compiler.extra_attributes.get("flags")
        ):
            continue
        detector = libraries.CompilerPropertyDetector(compiler, repo=repo, cache=cache)
        if detector.compiler_verbose_output() is None:
            continue
        libc = detector.default_libc()
        if not libc or libc.name != "glibc" or not libc.external_path:
            continue
        if externals is None:
            external = spack.externals.external_spec(
                {"spec": str(libc), "prefix": libc.external_path}, repo=repo
            )
            libcs[external.dag_hash()] = external
        else:
            matches = [
                s
                for s in externals
                if s.name == libc.name
                and s.external_path == libc.external_path
                and s.satisfies(libc)
            ]
            if not matches:
                raise Unsupported("host libc excluded by reuse policy")
            libcs.update((s.dag_hash(), s) for s in matches)
        compilers[compiler.fullname][compiler.dag_hash()] = compiler
    if (
        not any(compilers.values())
        or any(len(v) > LIMIT for v in compilers.values())
        or len(libcs) != 1
    ):
        raise Unsupported("expected configured host GCC or LLVM externals targeting one glibc")
    result = {
        CLANG if k == "builtin.llvm" else k: list(v.values()) for k, v in compilers.items() if v
    }
    result["builtin.glibc"] = list(libcs.values())
    return result


class DomainChanged(Exception):
    """A newly requested variant needs new IDs and a fresh search."""


class RecipeCache:
    """Shared state for one request with fixed config, repo and providers."""

    def __init__(self, *, context=None, tests=False):
        self.context = spack.context.default() if context is None else context
        self.tests = tests
        self.require_checksum = "SPACK_CONCRETIZER_REQUIRE_CHECKSUM" in os.environ
        self.versions = {}
        self.version_preferences = {}
        self.variant_preferences = set()
        self.externals = {}
        self.selector = None
        self.previous_round: List[Spec] = []
        self.nonbuildable = set()
        self.package_rules = {}
        self.default_rules = None
        self.virtual_providers = {}
        self.virtual_preferences = {}
        self.compiler_targets = {}
        self.version_filter = {}
        self.target_first = False

    def deptypes(self, package):
        """Select test dependencies by the declaring package, not by the child."""
        if self.tests is True or (self.tests and package in self.tests):
            return dt.ALL
        return dt.ALL & ~dt.TEST

    def declared_versions(self, pkg):
        """Filter fresh declarations only, not installed versions or host compilers."""
        if not self.require_checksum or not pkg.has_code:
            return pkg.versions
        from spack.solver.asp import _is_checksummed_version

        return (v for v, _ in filter(_is_checksummed_version, pkg.versions.items()))

    def validate_version(self, pkg, spec):
        if not any(v.satisfies(spec.versions) for v in self.declared_versions(pkg)):
            # ASP may know other sources. Never infer an input error from a restricted domain.
            raise Unsupported(f"{pkg.name}: version validation for {spec}")

    def read_package_rules(self):
        from spack.solver.requirements import RequirementParser

        context = self.context
        entries = {}
        for name, entry in context.config.get("packages", {}).items():
            if entry.get("variants"):
                self.variant_preferences.add(name)
            if entry.get("version"):
                if (
                    name in ("glibc", "gcc-runtime")
                    or not context.repo.exists(name)
                    or context.repo.is_virtual_safe(name)
                    or context.repo.get_pkg_class(name).name != name
                ):
                    raise Unsupported(f"unsupported version policy for {name}")
                self.version_preferences[name] = entry["version"]
            if entry.get("require") or entry.get("conflict") or entry.get("prefer"):
                # The default iconv preference is already the sole modeled provider.
                if (
                    name == "iconv"
                    and entry.get("prefer") == ["libiconv"]
                    and not entry.get("require")
                    and not entry.get("conflict")
                    and context.config.get("packages:all:providers:iconv", [])[:1] == ["libiconv"]
                ):
                    continue
                entries[name] = entry
        if not entries:
            return
        parser = RequirementParser(configuration=context.config, repo=context.repo)
        if "all" in entries:
            self.default_rules = parser
        for name, entry in entries.items():
            if name == "all":
                continue
            if context.repo.is_virtual_safe(name):
                runtime = (*LANGUAGES, "fortran", "libc", "fortran-rt", "libgfortran")
                if name in runtime or entry.get("conflict"):
                    raise Unsupported(f"unsupported virtual policy for {name}")
                if entry.get("prefer"):
                    options = entry["prefer"]
                    pool = VIRTUAL_ROOT_PROVIDERS.get(name, ())
                    configured = context.config.get(f"packages:all:providers:{name}", [])
                    preferences = [Spec(p) for p in configured]
                    eligible = context.repo.providers_for(name)
                    if (
                        len(entries) != 1
                        or entry.get("require")
                        or len(options) != 1
                        or options[0] not in pool
                        or len(preferences) != len(pool)
                        or {p.name for p in preferences} != set(pool)
                        or any(not any(s.satisfies(p) for s in eligible) for p in preferences)
                        or self.version_preferences
                        or self.variant_preferences
                    ):
                        raise Unsupported(f"unsupported virtual preference for {name}")
                    # Keep the unrestricted second member of prefer's any_of implicit:
                    # every other provider pays one at the requirement level.
                    self.virtual_preferences[name] = options[0]
                    continue
                rules = parser.rules_from_virtual(name)
                eligible = {s.name for s in context.repo.providers_for(name)}
                if (
                    len(rules) != 1
                    or str(rules[0].condition)
                    or any(
                        spec.name not in eligible or spec != Spec(spec.name)
                        for spec in rules[0].requirements
                    )
                ):
                    raise Unsupported(f"expected an unconditional list of {name} providers")
                providers = [s.name for s in rules[0].requirements]
                if not providers or len(set(providers)) != len(providers):
                    raise Unsupported(f"empty or repeated {name} provider")
                if name != "mpi" and len(providers) != 1:
                    raise Unsupported(f"multiple providers for {name}")
                self.virtual_providers[name] = providers
                continue
            if not context.repo.exists(name) or context.repo.get_pkg_class(name).name != name:
                raise Unsupported(f"unknown or qualified package policy for {name}")
            self.load_rules(parser, context.repo.get_pkg_class(name))

    def load_rules(self, parser, pkg):
        from spack.solver.requirements import RequirementKind, RequirementOrigin

        rules = (
            parser.rules_from_require(pkg)
            + parser.rules_from_prefer(pkg)
            + parser.rules_from_conflict(pkg)
        )
        self.package_rules[pkg.name] = []
        for rule in rules:
            predicates = (rule.condition, *rule.requirements)
            if rule.kind == RequirementKind.DEFAULT and any(
                not pkg.has_variant(name) for spec in predicates for name in spec.variants
            ):
                continue
            for spec in predicates:
                if local(spec).name or spec.architecture:
                    raise Unsupported(f"non-local package policy for {pkg.name}: {spec}")
                for variant, value in spec.variants.items():
                    if (
                        not pkg.has_variant(variant)
                        or value.values not in ((True,), (False,))
                        or any(
                            definition.variant_type != spack.variant.VariantType.BOOL
                            or (
                                rule.origin == RequirementOrigin.PREFER_YAML
                                and (when.variants or when.edges_to_dependencies())
                            )
                            for when, definition in pkg.variant_definitions(variant)
                        )
                    ):
                        raise Unsupported(f"unsupported package policy for {pkg.name}: {spec}")
            if (
                rule.kind == RequirementKind.PACKAGE
                and rule.origin == RequirementOrigin.REQUIRE_YAML
            ):
                # ASP checks every member, even of an inactive group. An undeclared exact
                # member can introduce a new version and change the first matching choice.
                for option in rule.requirements:
                    if option.versions != spack.version.any_version:
                        self.validate_version(pkg, option)
            self.package_rules[pkg.name].append(rule)

    def policy_cost(self, spec):
        """Clingo charges the first matching member of each active group."""
        cost = 0
        for rule in self.package_rules.get(spec.name, ()):
            if spec.satisfies(rule.condition):
                matches = [i for i, s in enumerate(rule.requirements) if spec.satisfies(s)]
                if not matches or (rule.policy == "one_of" and len(matches) != 1):
                    return None
                cost += matches[0]
        return cost


class _RecipeMatches:
    def __init__(self):
        self.requests: Dict[Spec, Set[int]] = {}
        self.guards: Dict[tuple, Dict[int, bool]] = {}


class RecipeDomains:
    """Declared versions and demand-driven variant choices, shared across refinements."""

    def __init__(self, roots, providers, cache):
        from spack.solver.input_analysis import NoStaticAnalysis

        config = cache.context.config
        repo = cache.context.repo
        analysis = NoStaticAnalysis(configuration=config, repo=repo)
        targets = analysis.candidate_targets()
        if not targets:
            raise Unsupported("no configured target candidates")
        if not config.get("concretizer:targets:host_compatible"):
            for root in roots:
                if not root.architecture or not root.architecture.target_concrete:
                    continue
                requested = spack.vendor.archspec.cpu.TARGETS.get(str(root.target))
                if not requested or requested.family != targets[0].family or requested in targets:
                    continue
                targets.append(requested)
                targets.extend(t for t in requested.ancestors if t not in targets)
        preference = spack.package_prefs.target_sort_key(config)
        targets.sort(key=lambda t: preference(Spec(f"target={t}")))
        self.target_rank = {t: i for i, t in enumerate(targets)}
        # Materialize only the preferred target and alternatives demanded by inputs.
        self.targets = targets[:1]
        self.full_targets = False
        self.sparse = False
        self.requested_targets = {}
        for root in roots:
            if not root.architecture or not root.architecture.target:
                continue
            constraint = Spec(f"target={root.architecture.target}")
            matches = [t for t in targets if Spec(f"target={t}").satisfies(constraint)]
            if not matches:
                raise Unsupported(f"outside configured target domain: {root}")
            if matches[0] not in self.targets:
                self.targets.append(matches[0])
            self.requested_targets.setdefault(root.name, set()).add(matches[0])
        self.repo = repo
        self.config = config
        self.deptypes = cache.deptypes
        self.roots = roots
        self.root_flags: Dict[str, spack.spec.FlagMap] = {}
        self.by_name: Dict[str, list] = {}
        for root in roots:
            self.by_name.setdefault(root.name, []).append(root)
        self.providers = providers
        self.guards = {}
        self.axes: Dict[str, Dict[str, list]] = {}
        self.cached = {}
        self.preferred = {}
        self.definitions = {}
        self.releases = cache.versions
        self.declared_versions = cache.declared_versions
        self.version_preferences = cache.version_preferences
        self.variant_preferences = cache.variant_preferences
        self.defaults = {}
        self.version_filter = cache.version_filter
        self.package_rules = cache.package_rules
        self.family_choices = {}
        self.shared_families: Tuple[str, ...] = ()
        self.compiler_slots: Dict[str, List[int]] = {}
        self.families = {}
        self.unmixed_family = None
        self.checked_roots = False
        self.costs = {}
        # A restart can activate another definition of the same name. Keep only
        # the immutable recipe values, not preferences or candidate penalties.
        self._price_defaults: Dict[spack.variant.Variant, spack.variant.ValueType] = {}
        self.changed_variants = {}
        self.optional_guards = {}
        self.imposer_guards = {}
        self.ambiguous_guard = ""
        self.matches_cache = {}
        self.rules_cache = {}
        self.cross_conflicts = {}
        self.checked_builds = False
        self.policy = spack.deprecation.Policy.from_config(config, repo=repo)

    def expand_targets(self):
        self.targets = list(self.target_rank)
        self.full_targets = True
        self.cached.clear()
        self.matches_cache.clear()
        self.rules_cache.clear()
        raise DomainChanged

    def permanent_deprecations(self, pkg):
        for when, entries in pkg.deprecations.items():
            if when.edges_to_dependencies():
                continue
            for entry in entries:
                refused = self.policy.refused(pkg.name, entry)
                if refused is not None and not spack.deprecation.can_be_fixed(refused.labels):
                    yield when, refused.labels

    def release_bounds(self, request):
        """Overapproximate the request without assuming any optional variant defaults."""
        if request.name in self.providers or not self.repo.exists(request.fullname):
            return None
        pkg = self.repo.get_pkg_class(request.fullname)
        if pkg.fullname in ("builtin.gcc", "builtin.glibc") or not pkg.versions:
            return None
        possible = Spec(pkg.fullname)
        if pkg.has_variant("build_system"):
            definitions = pkg.variant_definitions("build_system")
            if len(definitions) == 1:
                when, variant = definitions[0]
                if not str(when) and variant.values and len(variant.values) == 1:
                    possible.variants.set(variant.make_default())
        rejected = {}
        allowed = []
        deprecations = list(self.permanent_deprecations(pkg))
        for version in self.declared_versions(pkg):
            if version not in request.versions:
                continue
            possible.versions = spack.version.VersionList([version])
            for when, labels in deprecations:
                if possible.satisfies(when):
                    rejected[str(version)] = list(labels)
            if str(version) not in rejected:
                allowed.append(version)
        possible.versions = spack.version.VersionList(allowed)
        return pkg, possible, allowed, rejected

    def forced_return(self, pkg, release):
        """A necessary dependency that always requires this package closes a one-slot cycle."""
        for when, deps in pkg.dependencies.items():
            if not release.satisfies(when):
                continue
            for dep in deps.values():
                if not dep.depflag & self.deptypes(pkg.name):
                    continue
                bounds = self.release_bounds(dep.spec)
                if not bounds or not bounds[2]:
                    continue
                child, possible, _, _ = bounds
                for guard, children in child.dependencies.items():
                    back = children.get(pkg.name)
                    if (
                        back
                        and back.depflag & self.deptypes(child.name)
                        and possible.satisfies(guard)
                    ):
                        return f"{release} -> {dep.spec} -> {back.spec}"
        return None

    def exhausted_sibling(self, sibling, constraint):
        target = self.release_bounds(sibling)
        if not target:
            return None
        child, release, candidates, deprecated = target
        excluded, cycles = [], []
        for version in candidates:
            release.versions = spack.version.VersionList([version])
            if release.satisfies(constraint):
                excluded.append(str(version))
                continue
            cycle = self.forced_return(child, release)
            if not cycle:
                return None
            cycles.append(cycle)
        return {
            "sibling": str(sibling),
            "conflict": str(constraint),
            "excluded": excluded,
            "deprecated": deprecated,
            "cycles": cycles,
        }

    def sibling_exclusions(self, builds):
        for tool in builds:
            if tool.name in self.providers or not self.repo.exists(tool.fullname):
                continue
            source = self.repo.get_pkg_class(tool.fullname)
            if source.fullname in ("builtin.gcc", "builtin.glibc"):
                continue
            for when, conflicts in source.conflicts.items():
                if not tool.satisfies(when):
                    continue
                for constraint, _ in conflicts:
                    for sibling in builds:
                        if sibling.name == constraint.name and sibling.name != tool.name:
                            yield tool, when, sibling, constraint

    def build_conflict(self):
        """Propagate mandatory sibling exclusions before optimizing individual releases."""
        if self.checked_builds:
            return None
        self.checked_builds = True
        for i, root in enumerate(self.roots):
            bounds = self.release_bounds(root)
            if not bounds or not bounds[2]:
                continue
            pkg, possible, versions, _ = bounds
            builds = [
                dep.spec
                for when, deps in pkg.dependencies.items()
                if possible.satisfies(when)
                for dep in deps.values()
                if dep.depflag & dt.BUILD
            ]
            if len(builds) < 2:
                continue
            for tool, when, sibling, constraint in self.sibling_exclusions(builds):
                proof = self.exhausted_sibling(sibling, constraint)
                if proof:
                    return {
                        "root": i,
                        "releases": [str(v) for v in versions],
                        "tool": str(tool),
                        "when": str(when),
                        **proof,
                    }
        return None

    def variant_defaults(self, pkg):
        """Resolve CLI > packages.yaml > recipe, without changing recipe metadata."""
        if pkg.name in self.defaults:
            return self.defaults[pkg.name]
        defaults = {}
        if pkg.name in self.variant_preferences or "all" in self.variant_preferences:
            preferred = spack.package_prefs.preferred_variants(
                pkg.name, configuration=self.config, repo=self.repo
            )
            if not preferred and pkg.name in self.variant_preferences:
                raise Unsupported(f"{pkg.name}: no applicable package variant defaults")
            for name, value in preferred.items():
                try:
                    definitions = spack.variant.prevalidate_variant_value(pkg, value)
                except (spack.variant.InvalidVariantValueError, KeyError, ValueError) as exc:
                    if pkg.name in self.variant_preferences:
                        raise Unsupported(
                            f"{pkg.name}: invalid variant preference {value}"
                        ) from exc
                    # A value under "all" need not be valid for every package.
                    continue
                if not value.values:
                    continue
                if len(definitions) != len(pkg.variant_definitions(name)) or any(
                    v.sticky for v in definitions
                ):
                    raise Unsupported(f"{pkg.name}: ambiguous variant preference {value}")
                defaults[name] = value.values

        # A literal `libs=static` replaces the entire default set. `libs:=static`
        # instead pins an exact value and still pays for unused default values.
        explicit = {}
        for root in self.by_name.get(pkg.name, ()):
            for name, value in root.variants.items():
                if value.concrete or not value.values or not pkg.has_variant(name):
                    continue
                if not all(v.multi for _, v in pkg.variant_definitions(name)):
                    continue
                if name in explicit and explicit[name] != value.values:
                    raise Unsupported(f"{pkg.name}: competing literal defaults for {name}")
                explicit[name] = value.values
        defaults.update(explicit)
        self.defaults[pkg.name] = defaults
        return defaults

    def default_value(self, pkg, definition):
        preferred = self.variant_defaults(pkg).get(definition.name)
        return definition.make_variant(*preferred) if preferred else definition.make_default()

    def request(self, pkg, request):
        key = pkg.fullname
        axes = self.axes.setdefault(key, {})
        changed = False
        for name, value in request.variants.items():
            if not pkg.has_variant(name):
                raise Unsupported(f"{key}: unknown variant {name}")
            definitions = pkg.variant_definitions(name)
            defaults = [self.default_value(pkg, v) for _, v in definitions]
            if all(default.satisfies(value) for default in defaults):
                continue
            values = axes.setdefault(name, [])
            if value.values not in values:
                values.append(value.values)
                changed = True
            if not value.concrete and name in self.variant_defaults(pkg):
                for (_, definition), default in zip(definitions, defaults):
                    if not definition.multi:
                        continue
                    # An imposed value is free and can coexist with preferred values.
                    combined = tuple(sorted(set(default.values).union(value.values)))
                    if "none" in combined or combined in values:
                        continue
                    if definition.group_validator:
                        raise Unsupported(f"{key}: constrained multi-value preference {name}")
                    values.append(combined)
                    changed = True
        if changed and key in self.cached:
            del self.cached[key]
            self.matches_cache.pop(key, None)
            self.rules_cache.pop(key, None)
            raise DomainChanged(key)

    def alternatives(self, pkg, predicate):
        for name, value in predicate.variants.items():
            if len(value.values) == 1 and isinstance(value.values[0], bool):
                self.request(pkg, Spec(("~" if value.values[0] else "+") + name))

    @staticmethod
    def local_conflicts(pkg, spec, peer=None):
        # Each side must be implied in full by one request, without merging variant sets.
        pairs = ((spec, spec),) if peer is None else ((spec, peer), (peer, spec))
        return [
            (trigger, constraint, message)
            for trigger, conflicts in pkg.conflicts.items()
            for constraint, message in conflicts
            if not trigger.edges_to_dependencies()
            and not constraint.edges_to_dependencies()
            and any(a.satisfies(trigger) and b.satisfies(constraint) for a, b in pairs)
        ]

    @staticmethod
    def _unpinned(request, name):
        # A wildcard such as mpi=* names the variant but fixes no value.
        return name not in request.variants or not request.variants[name].values

    def multiple_guard_repairs(self, pkg, when, required):
        """Can either of two unpinned Booleans disable a conflicting root edge?"""
        if not required.variants or len(when.variants) < 2:
            return False
        # Check every request, not just the preferred candidate of the last one.
        if all(root.intersects(required) for root in self.by_name[required.name]):
            return False
        free = [
            name
            for name, value in when.variants.items()
            if value.values in ((True,), (False,))
            and all(self._unpinned(request, name) for request in self.by_name[pkg.name])
        ]
        return len(free) > 1

    def competing_variant_edge(self, domains, roots, pkg, when, required, *, partial):
        """Check for a conflicting default and a possible transfer of its repair cost."""
        target, preferred = roots[required.name]
        imposed = preferred.copy()
        imposed.variants.update(required.variants)
        conflicts = self.local_conflicts(target, imposed)
        if not conflicts or not partial:
            return bool(conflicts)

        optional = any(
            self._unpinned(root, name) for root in self.by_name[pkg.name] for name in when.variants
        )
        repairs = {
            (name, not value.values[0])
            for trigger, constraint, _ in conflicts
            for predicate in (trigger, constraint)
            for name, value in predicate.variants.items()
            if name not in required.variants and value.values in ((True,), (False,))
        }
        mandatory = None
        trigger, constraint, _ = conflicts[0]
        reason = (
            f"{pkg.name} when {when} imposes {required}; "
            f"{target.name} conflicts({constraint}) when {trigger}"
        )
        for peer, _ in roots.values():
            for guard, deps in peer.dependencies.items():
                edge = deps.get(required.name)
                if not edge or not edge.depflag & self.deptypes(peer.name) & NON_BUILD:
                    continue
                if not any(
                    name in edge.spec.variants and edge.spec.variants[name].values == (value,)
                    for name, value in repairs
                ):
                    continue
                requests = self.by_name[peer.name]
                if not any(root.intersects(guard) for root in requests):
                    continue
                if not all(root.satisfies(guard) for root in requests):
                    # Even a pinned primary guard can tie with an unselected
                    # peer guard that would waive the child's non-default cost.
                    optional = True
                    reason += f"; {peer.name} when {guard} can impose {edge.spec}"
                    continue
                # A required non-build edge can settle a single Boolean repair.
                # Historical parents need not carry today's recipe edge.
                if (
                    len(edge.spec.variants) != 1
                    or guard.edges_to_dependencies()
                    or not imposed.versions.satisfies(edge.spec.versions)
                    or any(s.concrete for p in (pkg, peer, target) for s in domains[p.fullname])
                ):
                    continue
                repaired = imposed.copy()
                repaired.variants.update(edge.spec.variants)
                if not self.local_conflicts(target, repaired):
                    (value,) = edge.spec.variants.values()
                    mandatory = (peer.fullname, target.fullname, (value.name, value.values[0]))
        if optional:
            if not mandatory:
                raise Unsupported(f"ambiguous partial variant choice: {reason}")
            self.imposer_guards[mandatory] = reason
        return True

    def competing_edges(self, packages, domains, *, partial):
        """Two default roots can require incompatible ranges of a third package."""
        if self.checked_roots:
            return
        incoming: Dict[str, list] = {}
        alternatives = []
        preferred_roots = {}
        for root in self.roots:
            if self.repo.is_virtual_safe(root.fullname):
                continue
            key = self.repo.get_pkg_class(root.fullname).fullname
            if key in self.cached:
                preferred = next((s for s in domains[key] if s.satisfies(root)), None)
                if preferred is not None:
                    preferred_roots[root.name] = (packages[key], preferred)
        for pkg, preferred in preferred_roots.values():
            for when, deps in pkg.dependencies.items():
                if when.edges_to_dependencies() or not preferred.satisfies(when):
                    continue
                for dep in deps.values():
                    if dep.depflag & self.deptypes(pkg.name) & NON_BUILD:
                        incoming.setdefault(dep.spec.name, []).append((pkg, when, dep.spec))
                        target = preferred_roots.get(dep.spec.name)
                        if target and self.multiple_guard_repairs(pkg, when, dep.spec):
                            self.ambiguous_guard = (
                                f"ambiguous root variant guard: {pkg.name} when {when} "
                                f"imposes {dep.spec}"
                            )
                        if target and not target[1].versions.satisfies(dep.spec.versions):
                            alternatives.append((pkg, when))
                        elif target and dep.spec.variants and not target[1].satisfies(dep.spec):
                            # A guarded dependency may force extra non-default variants
                            # on another root, changing coverage or reuse preferences.
                            if self.competing_variant_edge(
                                domains, preferred_roots, pkg, when, dep.spec, partial=partial
                            ):
                                self.optional_guards.setdefault(pkg.fullname, set()).add(when)
                                alternatives.append((pkg, when))
        for entries in incoming.values():
            for (p, w, a), (q, v, b) in itertools.combinations(entries, 2):
                if p != q and not a.intersects(b):
                    alternatives.extend(((p, w), (q, v)))
        changed = False
        for pkg, predicate in alternatives:
            try:
                self.alternatives(pkg, predicate)
            except DomainChanged:
                changed = True
        if changed:
            raise DomainChanged
        self.checked_roots = True

    def versions(self, pkg):
        if pkg.fullname not in self.releases:
            versions = spack.package_base.sort_by_pkg_preference(
                self.declared_versions(pkg), pkg=pkg
            )
            versions = preferred_versions(
                pkg.name, versions, self.version_preferences.get(pkg.name, ())
            )
            if not versions:
                raise Unsupported(f"{pkg.fullname}: version validation found no eligible releases")
            self.releases[pkg.fullname] = versions
        return self.releases[pkg.fullname]

    @staticmethod
    def variant_costs(spec, active, preferred=None, *, default_cache=None):
        for name, definition in active.items():
            if name not in spec.variants:
                continue
            values = spec.variants[name].values
            recipe_defaults = default_cache.get(definition) if default_cache is not None else None
            if recipe_defaults is None:
                recipe_defaults = definition.make_default().values
                if default_cache is not None:
                    default_cache[definition] = recipe_defaults
            defaults = preferred.get(name, recipe_defaults) if preferred else recipe_defaults
            if values == defaults:
                continue
            if definition.multi:
                for value in defaults:
                    if value not in values:
                        yield (name, value), 1, True
            # packages.yaml changes which values are free, not the recipe's penalty order.
            order = list(recipe_defaults)
            if not definition.values_defined_by_validator():
                order.extend(v for v in definition.values or () if v not in recipe_defaults)
            for value in values:
                if value not in defaults:
                    weight = order.index(value) + 1 if value in order else 100
                    yield (name, value), weight, False

    def variant_changes(self, spec, active, *, fresh=False):
        default_cache = self._price_defaults if fresh else None
        preferred = self.defaults.get(spec.name)
        changes = tuple(self.variant_costs(spec, active, preferred, default_cache=default_cache))
        rules = self.package_rules.get(spec.name)
        if not changes or not rules:
            return changes
        # A satisfied member imposes its values, but the group's guard does not.
        imposed = {
            (name, value)
            for rule in rules
            if spec.satisfies(rule.condition)
            for option in rule.requirements
            if spec.satisfies(option)
            for name, variant in option.variants.items()
            for value in variant.values
        }
        return tuple(change for change in changes if change[0] not in imposed)

    def compiler_versions(self, pkg, compilers):
        # Distro compilers can have releases absent from the source recipe.
        # Don't add those releases to the buildable domain of e.g. libllvm.
        versions = spack.package_base.sort_by_pkg_preference(
            itertools.chain(self.declared_versions(pkg), (s.version for s in compilers)), pkg=pkg
        )
        return preferred_versions(
            pkg.name, versions, self.config.get(f"packages:{pkg.name}:version", [])
        )

    def candidate_cost(self, pkg, spec, *, versions=None):
        if versions is None:
            versions = self.versions(pkg)
        if pkg.name in self.version_preferences and spec.version not in versions:
            raise Unsupported(f"{pkg.name}: preferred release order includes undeclared versions")
        rank = versions.index(spec.version) if spec.version in versions else len(versions)
        # Historical build tools may activate definitions absent from the fresh domain.
        active = {}
        for when, definitions in pkg.variant_items():
            if spec.satisfies(when):
                active.update(definitions)
        return rank, self.variant_changes(spec, active)

    def condition(self, when):
        # Direct build-tool conditions are rechecked against the selected graph.
        for edge in when.edges_to_dependencies():
            if not edge.direct or edge.virtuals:
                raise Unsupported(f"conditional variants when {when}")
            if edge.spec.name not in self.preferred:
                pkg = self.repo.get_pkg_class(edge.spec.name)
                self.preferred[pkg.name] = fresh_node(pkg, self.versions(pkg)[0], self.targets[0])
            if not self.preferred[edge.spec.name].satisfies(edge.spec):
                return False
        return True

    def variants(self, pkg, node, choices):
        # Re-evaluate conditions after assigning defaults, with later definitions winning.
        for _ in range(len(pkg.variants) + 2):
            values = {}
            active = {}
            for when, definitions in self.definitions[pkg.fullname]:
                if not node.satisfies(when, deps=False):
                    continue
                for name, variant, default in definitions:
                    active[name] = variant
                    values[name] = (
                        variant.make_variant(*choices[name]) if name in choices else default
                    )
            if len(node.variants) == len(values) and all(
                name in node.variants and node.variants[name].values == value.values
                for name, value in values.items()
            ):
                return dict(node.variants), active
            node.variants.clear()
            for value in values.values():
                concrete = value.copy()
                concrete.concrete = True
                node.variants.set(concrete)
        raise Unsupported(f"{pkg.fullname}: variant defaults did not stabilize")

    def domain(self, pkg):
        key = pkg.fullname
        if key in self.cached:
            return self.cached[key]
        if pkg.splice_specs:
            raise Unsupported(f"{key}: splices")
        self.cross_conflicts[key] = [
            (when, constraint)
            for when, conflicts in pkg.conflicts.items()
            for constraint, _ in conflicts
            if constraint.name and constraint.name != pkg.name
        ]
        for groups in pkg.provided_together.values():
            for group in groups:
                if len({self.providers.get(v) for v in group}) != 1:
                    raise Unsupported(f"{key}: inconsistent grouped providers for {group}")
        axes = self.axes.setdefault(key, {})
        for root in self.by_name.get(pkg.name, ()):
            self.request(pkg, root)
        for rule in self.package_rules.get(pkg.name, ()):
            self.alternatives(pkg, rule.condition)
            for option in rule.requirements:
                self.request(pkg, option)
                if rule.policy == "one_of" and len(rule.requirements) > 1:
                    self.alternatives(pkg, option)
        # Keep alternatives that disable an otherwise conflicting root requirement.
        mask = self.deptypes(pkg.name)
        for when, deps in pkg.dependencies.items():
            # Avoiding a dependency can save a high-priority preference penalty.
            if any(
                dep.depflag & mask and self.package_rules.get(name) for name, dep in deps.items()
            ):
                self.alternatives(pkg, when)
            for name in sorted(deps.keys() & self.by_name.keys()):
                if deps[name].depflag & mask and any(
                    not root.intersects(deps[name].spec) for root in self.by_name[name]
                ):
                    self.alternatives(pkg, when)
        versions = self.versions(pkg)
        possible = {
            name
            for deps in pkg.dependencies.values()
            for name, dep in deps.items()
            if dep.depflag & mask
        }
        if possible.intersection((*LANGUAGES, "fortran")):
            possible.update(("compiler-wrapper", "gcc-runtime", "libc"))
        possible.update({self.providers[n] for n in possible if n in self.providers})
        families = self.family_choices.get(key, (None,))
        if self.shared_families and possible.intersection(LANGUAGES):
            families = self.shared_families
        if key not in self.definitions:
            self.definitions[key] = [
                (when, [(name, v, self.default_value(pkg, v)) for name, v in variants.items()])
                for when, variants in pkg.variant_items()
                if all(
                    not e.direct or e.spec.name in possible for e in when.edges_to_dependencies()
                )
                and self.condition(when)
            ]
        conditional = sorted(
            {
                name
                for _, definitions in self.definitions[key]
                for name, variant, _ in definitions
                if any(isinstance(v, spack.variant.ConditionalValue) for v in variant.values or ())
            }
        )
        impossible = {
            when
            for when in pkg.dependencies
            if any(e.direct and e.spec.name not in possible for e in when.edges_to_dependencies())
        }
        guarded = []
        for when, deps in pkg.dependencies.items():
            edges = when.edges_to_dependencies()
            if not edges or when in impossible or any(e.virtuals for e in edges):
                continue
            if any(d.depflag & mask for d in deps.values()):
                guarded.append((when, tuple((e.spec, e.direct) for e in edges)))
        combinations = 1
        for options in axes.values():
            combinations *= 1 + len(options)
        if combinations * len(versions) > LIMIT:
            raise Unsupported(f"{key}: variant and version budget exceeded")
        # Only choices mentioned by a definition's guard can affect the fixed point.
        controlling = {name for when, _ in self.definitions[key] for name in when.variants}
        domain: List[Spec] = []
        costs = []
        budget = LIMIT * min(2, len(self.targets))
        permitted = self.version_filter.get(key)
        targets = self.targets
        if self.sparse and not self.full_targets:
            requested = self.requested_targets.get(pkg.name, ())
            targets = [t for t in targets if t == self.targets[0] or t in requested]
        for (rank, version), target in itertools.product(enumerate(versions), targets):
            if permitted and version not in permitted:
                continue
            seen: set = set()
            templates = {}
            pending = deque(
                {k: v for k, v in zip(axes, values) if v is not None}
                for values in itertools.product(*([None, *options] for options in axes.values()))
            )
            while pending:
                choices = pending.popleft()
                node = fresh_node(pkg, version, target)
                if key in self.root_flags:
                    node.compiler_flags = self.root_flags[key].copy()
                controls = tuple((k, v) for k, v in choices.items() if k in controlling)
                if controls not in templates:
                    templates[controls] = self.variants(pkg, node, dict(controls))
                template, active = templates[controls]
                # Candidate values are read-only until reconstruction copies the selected spec.
                node.variants.update(template)
                for name, choice in choices.items():
                    if name not in controlling and name in active:
                        value = active[name].make_variant(*choice)
                        value.concrete = True
                        node.variants.set(value)
                signature = tuple((k, v.values) for k, v in node.variants.items())
                if signature in seen:
                    continue
                if not seen:
                    defaults = dict(signature)
                seen.add(signature)
                invalid = next(
                    (
                        n
                        for n in conditional
                        if n in active and not self.valid_values(node, active[n])
                    ),
                    None,
                )
                if invalid:
                    # Expand fallback values only where the recipe default cannot be used.
                    if invalid not in choices:
                        options = active[invalid].possible_values(when=node)
                        if len(pending) + len(seen) + len(options) > LIMIT:
                            raise Unsupported(f"{key}: conditional value budget exceeded")
                        pending.extend({**choices, invalid: (v,)} for v in options)
                    continue
                changes = self.variant_changes(node, active, fresh=True)
                groups = {}
                for when, predicate in guarded:
                    if node.satisfies(when, deps=False):
                        # Repeated predicates on the same edges share a truth value.
                        groups.setdefault(predicate, []).append(when)
                if len(domain) + len(families) * 2 ** len(groups) > budget:
                    raise Unsupported(f"{key}: dependency guard budget exceeded")
                for family, *bits in itertools.product(families, *((False, True),) * len(groups)):
                    if family:
                        self.families[key, len(domain)] = family
                    guards = {w: bit for group, bit in zip(groups.values(), bits) for w in group}
                    guards.update(dict.fromkeys(impossible, False))
                    self.guards[key, len(domain)] = guards
                    domain.append(node)
                    self.changed_variants[key, len(costs)] = changes
                    costs.append((rank, sum(defaults.get(k) != v for k, v in signature)))
        self.costs[key] = costs
        self.cached[key] = domain
        self.matches_cache[key] = _RecipeMatches()
        return domain

    @staticmethod
    def valid_values(node, variant):
        values = node.variants[variant.name].values
        for value in variant.values or ():
            if not isinstance(value, spack.variant.ConditionalValue) or value.value not in values:
                continue
            if value.when is not None and value.when.edges_to_dependencies():
                raise Unsupported(f"{node.name}: dependency-guarded value for {variant.name}")
            if not set(values).issubset(variant.possible_values(when=node)):
                if variant.multi:
                    raise Unsupported(f"{node.name}: conditional multi-value {variant.name}")
                return False
        return True

    def active(self, node, when, guards):
        if not node.satisfies(when, deps=False):
            return False
        edges = when.edges_to_dependencies()
        if not edges:
            return True
        if when in guards:
            return guards[when]
        if len(edges) == 1 and len(edges[0].virtuals) == 1:
            edge = edges[0]
            virtual = edge.virtuals[0]
            if virtual in self.providers and str(edge.spec) == edge.spec.name:
                return self.providers[virtual] == edge.spec.name
        raise Unsupported(f"{node.name}: dependency guard {when}")

    def restrict(self, rules, guards):
        if not guards:
            return
        for when, truth in guards.items():
            names = {e.spec.name for e in when.edges_to_dependencies()}
            anchors = {
                self.providers.get(r.spec.name, r.spec.name): i
                for i, r in enumerate(rules)
                if r.spec.name in names or self.providers.get(r.spec.name) in names
            }
            if not anchors:
                # A transitive predicate may have no direct anchor. Check its
                # guessed value on the reconstructed DAG, never infer an edge.
                continue
            if len(anchors) != 1:
                raise Unsupported(f"expected one required anchor for {when}")
            i = next(iter(anchors.values()))
            rules[i] = rules[i]._replace(guards=(*rules[i].guards, (when, truth)))

    def exclude_conflicts(self, pkg, node, rules):
        """Filter an already required child; a conflict must never introduce an edge."""
        required = {r.spec.name for r in rules}
        exclusions = {}
        for when, conflicts in pkg.conflicts.items():
            if when.edges_to_dependencies() or not node.satisfies(when):
                continue
            for constraint, _ in conflicts:
                if constraint.name and constraint.name != node.name:
                    continue
                edges = constraint.edges_to_dependencies()
                if len(edges) != 1 or edges[0].spec.name not in required or edges[0].virtuals:
                    continue
                if node.satisfies(constraint, deps=False):
                    dependency = edges[0].spec
                    if self.propagated.keys() & dependency.variants.keys():
                        self.alternatives(self.repo.get_pkg_class(dependency.name), dependency)
                    exclusions[constraint] = False
        self.restrict(rules, exclusions)

    def matches(self, child, index, guards):
        for when, truth in guards:
            holds = True
            for edge in when.edges_to_dependencies():
                if self.providers.get(edge.spec.name, edge.spec.name) == child.name:
                    holds = holds and child.satisfies(edge.spec)
                elif child.concrete:
                    holds = holds and child.satisfies(Spec(f"^{edge.spec}"))
                else:
                    # A required child can carry a predicate on its own dependency.
                    inherited = self.guards.get((child.fullname, index), {})
                    predicate = Spec(f"^{edge.spec}")
                    if predicate not in inherited:
                        raise Unsupported(f"unmodeled transitive guard {when}")
                    holds = holds and inherited[predicate]
            if holds != truth:
                return False
        return True

    def filter_guards(self, key, domain, ids, guards):
        # Only direct tests of this exact fresh recipe domain. Proxies and
        # inventory have different IDs; provided virtuals may be frozen later.
        if (
            not ids
            or domain is not self.cached.get(key)
            or any(
                edge.spec.name != domain[0].name or edge.spec.edges_to_dependencies()
                for when, _ in guards
                for edge in when.edges_to_dependencies()
            )
        ):
            return {i for i in ids if self.matches(domain[i], i, guards)}

        # Target and sibling restrictions can leave a different subset on each edge.
        checks = self.matches_cache[key].guards.setdefault(guards, {})
        allowed = set()
        for i in ids:
            if i not in checks:
                checks[i] = self.matches(domain[i], i, guards)
            if checks[i]:
                allowed.add(i)
        return allowed

    def validate(self, pkg, node):
        # Recheck non-local assumptions on the complete graph, not on an abstract parent.
        active = {}
        for when, variants in pkg.variant_items():
            if node.satisfies(when):
                active.update(variants)
        if set(active) != set(node.variants) - {"patches", "commit"}:
            raise Unsupported(f"{node.name}: inconsistent conditional variants")
        for name, variant in active.items():
            variant.validate_or_raise(node.variants[name], pkg.name)
            if not self.valid_values(node, variant):
                raise Unsupported(f"{node.name}: invalid conditional value for {name}")
        for when, conflicts in pkg.conflicts.items():
            if node.satisfies(when):
                for constraint, message in conflicts:
                    if constraint.name and constraint.name != node.name:
                        continue  # Checked between members of the same unification set.
                    if node.satisfies(constraint):
                        raise Unsupported(
                            message or f"{node.name}: conflicts({constraint}) when {when}"
                        )
        for when, requirements in pkg.requirements.items():
            if not node.satisfies(when):
                continue
            if when.edges_to_dependencies():
                guard_recipe_versions(pkg, when, requirements, active=True)
            for options, policy, message in requirements:
                count = sum(node.satisfies(option) for option in options)
                if not count or (policy == "one_of" and count != 1):
                    raise Unsupported(
                        message or f"{node.name}: unmet {policy} {options} when {when}"
                    )
        for extendee, when in pkg.extendees.values():
            if node.satisfies(when) and not any(
                e.spec.satisfies(extendee) for e in node.edges_to_dependencies()
            ):
                raise Unsupported(f"{node.name}: missing extendee {extendee}")


class Metadata:
    def __init__(self, roots, providers, toolchain, cache=None, *, partial=False):
        self.cache = cache or RecipeCache()
        self.repo = self.cache.context.repo
        self.roots = [Spec(text) for text in roots]
        self.compiler_requests = {}
        self.dependency_requests: Dict[str, List[Spec]] = {}
        self.original_roots = list(self.roots)
        for i, root in enumerate(self.roots):
            edges = root.edges_to_dependencies()
            if not edges or self.repo.repos[0].namespace != "builtin":
                continue
            if all(not edge.direct for edge in edges):
                if partial or not root.name or self.repo.is_virtual_safe(root.name):
                    raise Unsupported(f"expected a unified nonvirtual root: {root}")
                for edge in edges:
                    self.request_dependency(root, edge)
                self.roots[i] = root.copy(deps=False)
                continue
            for edge in edges:
                if (
                    not edge.direct
                    or edge.propagation != PropagationPolicy.NONE
                    or edge.spec.name not in ("gcc", "llvm")
                    or edge.depflag not in (dt.NONE, dt.BUILD)
                    or not set(edge.virtuals).issubset((*LANGUAGES, "fortran"))
                    or (len(edges) > 1 and not edge.virtuals)
                    or self.repo.is_virtual(root.name)
                ):
                    raise Unsupported(f"unsupported dependency constraint: {root}")
                local(edge.spec)
            key = self.repo.get_pkg_class(root.fullname).fullname
            self.compiler_requests.setdefault(key, []).extend(edges)
            self.roots[i] = root.copy(deps=False)
        self.scopes = [
            {n: v.values for n, v in root.propagated_variants.items()} for root in self.roots
        ]
        if self.dependency_requests and (self.compiler_requests or any(self.scopes)):
            raise Unsupported("dependency constraints with compiler requests or propagation")
        self.propagated = {}
        self.scoped = False
        if any(s.propagated_variants for s in self.roots):
            if self.repo.repos[0].namespace != "builtin":
                raise Unsupported("propagation requires builtin recipes")
            self.scoped = any(scope != self.scopes[0] for scope in self.scopes)
            if not self.scoped:
                self.propagated = self.scopes[0]
            for root in self.roots:
                if not root.propagated_variants:
                    continue
                if self.repo.is_virtual_safe(root.fullname):
                    raise Unsupported(f"propagation from virtual root: {root}")
                pkg = self.repo.get_pkg_class(root.fullname)
                for name, value in root.propagated_variants.items():
                    if (
                        not value.values
                        or ("none" in value.values and len(value.values) > 1)
                        or name in spack.variant.RESERVED_NAMES
                        or name in root.variants
                    ):
                        raise Unsupported(f"{root.name}: unsupported propagation for {name}")
                    # Clingo also imposes the value locally if the source declares
                    # the variant, even when its definition is conditional.
                    if pkg.has_variant(name):
                        if propagated_values(pkg, name, value.values) != value.values:
                            raise Unsupported(f"{root.name}: invalid propagated {name}")
                        root.variants.set(value.copy())
            for root in self.roots + self.original_roots:
                root.propagated_variants.clear()
        root_flags = {}
        config = self.cache.context.config
        for i, root in enumerate(self.roots):
            if root.compiler_flags:
                if (
                    self.cache.selector is None
                    or partial
                    or self.dependency_requests
                    or self.cache.virtual_preferences
                    or any(self.scopes)
                    or config.get("concretizer:splice:explicit")
                ):
                    raise Unsupported("compiler flags require fresh, unspliced unified roots")
                key = self.repo.get_pkg_class(root.fullname).fullname
                root_flags[key] = literal_flags(root)
                # Match the original input again after reconstructing the flagged candidate.
                root = self.roots[i] = root.copy(deps=False)
                root.compiler_flags.clear()
            local(root)
        self.recipes = None
        self.virtuals = dict(BUILTIN_PROVIDERS)
        self.limits = {}
        self.routes = {}
        self.choices = {}
        self.route_costs = {}
        self.slots = {}
        self.cuts = {}
        self.cycle_paths: List[List[str]] = []
        self.edges = {}
        self.imposed = {}
        self.root_conflicts = None
        self.root_proof = []
        self.partial = partial
        self.root_pins: Dict[int, str] = {}
        self.build_proof = None
        self.compiler_exceptions = None
        self.requires_fresh_builds = bool(root_flags)
        if self.repo.repos[0].namespace == "builtin":
            mixing = config.get("concretizer:compiler_mixing", True)
            if mixing is not True:
                if partial:
                    raise Unsupported("compiler unmixing in partial rounds")
                if mixing is False:
                    mixing = []
                if not isinstance(mixing, list) or not all(isinstance(p, str) for p in mixing):
                    raise Unsupported("expected package names in compiler_mixing")
                self.compiler_exceptions = set(mixing)
                self.requires_fresh_builds = True
            defaults = config.get("packages:all:providers", {})
            self.virtuals.update(
                {name: Spec(values[0]).name for name, values in defaults.items() if values}
            )
            self.virtuals.update(
                {name: choices[0] for name, choices in self.cache.virtual_providers.items()}
            )
            self.virtuals.update(self.cache.virtual_preferences)
            requested = {
                key: compiler_families(edges) for key, edges in self.compiler_requests.items()
            }
            families = set().union(*requested.values())
            if len(families) > 1 and not partial:
                if any(len(choices) > 1 for choices in requested.values()):
                    raise Unsupported("multiple C/C++ compiler families on a single package")
                self.requires_fresh_builds = True
            # Prefer a family common to all clients, including clients that
            # could defer one of two competing requests to the next round.
            if self.compiler_exceptions is not None and len(families) == 1:
                self.virtuals.update(dict.fromkeys(LANGUAGES, next(iter(families))))
            elif requested and all(r.edges_to_dependencies() for r in self.original_roots):
                common = set.intersection(*requested.values())
                if len(common) == 1:
                    self.virtuals.update(dict.fromkeys(LANGUAGES, next(iter(common))))
            default_mpi = self.virtuals.pop("mpi", "openmpi")
            if providers is None:
                providers = self.cache.virtual_providers.get("mpi", [default_mpi])
            if not providers:
                raise Unsupported("no MPI provider pool configured")
            self.recipes = RecipeDomains(
                self.roots, {**self.virtuals, "mpi": providers[0]}, self.cache
            )
            self.recipes.root_flags = root_flags
            for key, requests in self.dependency_requests.items():
                pkg = self.repo.get_pkg_class(key)
                for request in requests:
                    self.recipes.request(pkg, request)
                    for name, variant in request.variants.items():
                        self.imposed[key, (name, variant.values[0])] = {("root", 0)}
            if partial:
                self.recipes.family_choices = {
                    key: sorted(choices) for key, choices in requested.items() if len(choices) > 1
                }
            for key, edges in self.compiler_requests.items():
                pkg = self.repo.get_pkg_class(key)
                required = {language for edge in edges for language in edge.virtuals}
                for when, deps in pkg.dependencies.items():
                    if required.intersection(deps) and not when.edges_to_dependencies():
                        self.recipes.request(pkg, when)
            self.recipes.propagated = {}
            for scope in self.scopes:
                for name, values in scope.items():
                    previous = self.recipes.propagated.setdefault(name, values)
                    # Independent exact tests cannot express a union of values
                    # where two multi-valued sources share a dependency.
                    if previous != values and not (
                        isinstance(previous[0], bool) and isinstance(values[0], bool)
                    ):
                        raise Unsupported(f"combining propagated values for {name}")
        self.providers = list(
            dict.fromkeys(providers if providers is not None else ["multi-provider-mpi"])
        )
        self.c_edges = fixed_c_edges(toolchain)
        self.externals = self.cache.externals
        self.inventory: Dict[str, List[Spec]] = {}
        self.compiler_prices: Dict[Tuple[str, int], int] = {}
        self.runtime_bounds = {}
        self.reuse_pins = {}
        self.reused = {}
        self.packages = {}
        self.domains = {}
        self.domain_keys = {}
        self.new_domains = {}
        self.proxies: Dict[str, List[Tuple[str, int]]] = {}
        self._proxy_matches = {}
        self.rules = {}
        self.origins = {}
        self.rejected = {}
        self.compiler_conflicts = {}
        self.requests = []
        self.stream_edges = {}
        self.prefer = {}
        self.incomplete = set()
        self.rounds = 0
        self.worker_s = {"dumps_s": 0.0, "encode_s": 0.0, "optimize_s": 0.0}
        self.levels: List[dict] = []
        self.expansion_s = 0.0
        self.ipc_bytes = 0

    def request_dependency(self, root, edge):
        """Collect unconditional ^ constraints on a single shared recipe slot."""
        request = local(edge.spec)
        if (
            edge.depflag
            or edge.virtuals
            or str(edge.when)
            or not request.name
            or request.name == root.name
            or request.namespace
            or request.architecture
            or request.concrete
            or self.repo.is_virtual_safe(request.name)
        ):
            raise Unsupported(f"unsupported dependency constraint: {root}")
        pkg = self.repo.get_pkg_class(request.name)
        if (
            pkg.namespace != "builtin"
            or pkg.provided
            or {"build-tools", "compiler", "runtime"}.intersection(getattr(pkg, "tags", ()))
        ):
            raise Unsupported(f"provider, toolchain or duplicate dependency: {request}")
        self.cache.validate_version(pkg, request)
        for name, value in request.variants.items():
            definitions = pkg.variant_definitions(name) if pkg.has_variant(name) else ()
            if (
                value.values not in ((True,), (False,))
                or len(definitions) != 1
                or str(definitions[0][0])
                or definitions[0][1].variant_type != spack.variant.VariantType.BOOL
            ):
                raise Unsupported(f"unsupported dependency variant: {request}")
        self.dependency_requests.setdefault(pkg.fullname, []).append(request)

    def native_virtual_roots(self):
        """Keep the virtual constraints; the chosen provider is not an equivalent input."""
        requests: Dict[str, Spec] = {}
        for root in self.roots:
            if root.name not in VIRTUAL_ROOT_PROVIDERS or not self.repo.is_virtual(root.name):
                continue
            request = requests.setdefault(root.name, Spec(root.name))
            request.versions.intersect(root.versions)
            if not request.versions:
                raise Unsupported(f"disjoint virtual root versions for {root.name}")
        if not requests:
            return requests

        packages = self.cache.context.config.get("packages", {})
        if (
            self.cache.package_rules
            or self.cache.default_rules
            or self.cache.virtual_preferences
            or any(
                name not in requests or len(pool) != 1
                for name, pool in self.cache.virtual_providers.items()
            )
        ):
            raise Unsupported("package policy can change the virtual root provider")
        for name, entry in packages.items():
            # A redundant preference on a dependency (e.g. iconv) is harmless.
            if (
                entry.get("version")
                or entry.get("target")
                or (
                    entry.get("prefer")
                    and (name in requests or entry["prefer"] != [self.recipes.providers.get(name)])
                )
            ):
                raise Unsupported(f"package preference for {name} with a virtual root")
        for name in requests:
            provider = self.recipes.providers.get(name)
            eligible = self.repo.providers_for(name)
            names = {s.name for s in eligible}
            if provider not in VIRTUAL_ROOT_PROVIDERS[name] or provider not in names:
                raise Unsupported(f"unsupported provider for virtual root {name}")
            if name not in self.cache.virtual_providers:
                configured = packages.get("all", {}).get("providers", {}).get(name, [])
                preferences = [Spec(p) for p in configured]
                if (
                    not preferences
                    or len({p.name for p in preferences}) != len(preferences)
                    or any(not any(s.satisfies(p) for s in eligible) for p in preferences)
                ):
                    raise Unsupported(f"unsupported provider preferences for {name}")
            if any(s.name != provider and s.name in names for s in self.roots):
                raise Unsupported(f"ambiguous explicit provider for virtual root {name}")
        return requests

    def check_virtual_selection(self, requests, selected):
        if self.partial and any(selected[f"@input:{i}"] for i in range(len(self.roots))):
            raise Unsupported("partial coverage with a virtual root")
        # A provider can satisfy disjoint version ranges independently. Spack needs
        # one virtual version shared by the roots and the selected consumers.
        for key, index in selected.items():
            if key == "root":
                continue
            for rule in self.rules.get((key, index), ()):
                if rule.spec.name in requests:
                    requests[rule.spec.name].versions.intersect(rule.spec.versions)
        for name, request in requests.items():
            key = self.domain_keys[self.recipes.providers[name]]
            index = selected[key]
            if not request.versions or not self.domains[key][index].satisfies(request):
                raise Unsupported(f"incompatible virtual root constraints for {name}")
        # Root versions and variants outrank provider order. Another provider
        # might avoid a change to any root, not just the provider itself.
        if requests.keys() - self.cache.virtual_providers.keys():
            for child in self.edges["root", 0]:
                slot = self.root_slot(child)
                costs = self.recipes.costs.get(slot)
                if not costs or costs[selected[slot]] != (0, 0):
                    if self.cache.virtual_preferences:
                        raise Unsupported("non-default root with a virtual preference")
                    raise Unsupported("non-default selection with a virtual root")

    def check_provider_preference(self, selected, roots):
        """Only a zero-penalty witness rules out all omitted providers."""
        ((virtual, preferred),) = self.cache.virtual_preferences.items()
        proxy = f"virtual:{virtual}"
        if proxy not in selected or self.domains[proxy][selected[proxy]].name != preferred:
            raise Unsupported(f"no preferred {virtual} provider in the selected graph")
        if not any(
            virtual in edge.virtuals and edge.depflag & (dt.LINK | dt.RUN)
            for edge in roots[0].edges_to_dependencies()
        ):
            raise Unsupported(f"expected a direct dependency on {virtual}")
        eligible = {s.name for s in self.repo.providers_for(virtual)}
        for node in roots[0].traverse():
            if node.name in eligible and node.name != preferred:
                raise Unsupported(f"ambiguous provider for {virtual}")
            # Recipe requirement penalties share the preference priority.
            pkg = self.repo.get_pkg_class(node.fullname)
            if any(node.satisfies(when) for when in pkg.requirements):
                raise Unsupported(f"competing recipe requirement on {node.name}")
        self.check_virtual_selection({virtual: Spec(virtual)}, selected)

    def root_slot(self, key):
        """MPI uses a proxy; charge root prices to its unique real provider."""
        if key == MPI and len(self.providers) == 1:
            return self.domain_keys[self.providers[0]]
        return key

    def compiler_for(self, key, language, index, *, rules=None):
        # C and C++ are provided together. Fortran may use a separate family.
        family = self.recipes.families.get((self.slots.get(key, key), index))
        if language in LANGUAGES and family:
            return family
        group = LANGUAGES if language in LANGUAGES else ("fortran",)
        requests = self.compiler_requests.get(key, ())
        families = compiler_families(requests, group)
        if len(families) > 1:
            raise Unsupported(f"{key}: conflicting compiler families for {group}")
        default = self.virtuals.get(language)
        if language in LANGUAGES and self.recipes.unmixed_family:
            default = self.recipes.unmixed_family
        family = next(iter(families), default)
        if (
            language == "fortran"
            and family == "llvm"
            and len(requests) == 1
            and not requests[0].virtuals
            and not self.partial
            and not self.root_pins
            and not self.inventory
        ):
            # A direct %llvm request need not supply every language. Only leave
            # Fortran to the site default if C/C++ can carry the entire pin.
            active = self.rules[key, index] if rules is None else rules
            matches = [s for s in self.externals.get(CLANG, ()) if s.satisfies(requests[0].spec)]
            if (
                matches
                and not any(s.satisfies("fortran") for s in matches)
                and any(r.spec.name in LANGUAGES for r in active)
            ):
                family = default
        if family not in ("gcc", "llvm") or (language == "fortran" and family != "gcc"):
            raise Unsupported(f"{key}: unsupported {language} provider {family}")
        return family

    def dependency_domain(self, parent, index, request):
        if self.recipes and parent != "root" and request.name in (*LANGUAGES, "fortran"):
            family = self.compiler_for(parent, request.name, index)
            key = self.domain(Spec(family), compiler=True)
            if not any(s.satisfies(request.name) for s in self.domains[key]):
                raise Unsupported(f"no configured {family} provides {request.name}")
            return key
        return self.domain(request)

    def supported_compilers(self, key, target):
        cache_key = (key, target)
        if cache_key not in self.cache.compiler_targets:
            supported = set()
            for i, compiler in enumerate(self.externals[key]):
                try:
                    family = "clang" if compiler.name == "llvm" else "gcc"
                    target.optimization_flags(family, compiler.version.dotted_numeric_string)
                except (spack.vendor.archspec.cpu.UnsupportedMicroarchitecture, ValueError):
                    continue
                supported.add(i)
            self.cache.compiler_targets[cache_key] = supported
        return self.cache.compiler_targets[cache_key]

    def configure_compiler_slots(self):
        """Reserve two compiler slots only when both installations are mandatory."""
        if len(self.compiler_requests) < 2:
            return
        for family, key in (("gcc", "builtin.gcc"), ("llvm", CLANG)):
            pins = [
                edge.spec
                for edges in self.compiler_requests.values()
                for edge in edges
                if edge.spec.name == family
            ]
            if len(pins) < 2:
                continue
            domain = self.externals.get(key, ())
            matches = [{i for i, s in enumerate(domain) if s.satisfies(pin)} for pin in pins]
            if set.intersection(*matches):
                continue
            required = set.union(*matches)
            if (
                len(required) != 2
                or len(pins) != len(self.compiler_requests)
                or any(len(edges) != 1 for edges in self.compiler_requests.values())
                or any(len(group) != 1 for group in matches)
                or any(self.virtuals[lang] != family for lang in LANGUAGES)
                or self.compiler_exceptions is not None
                or self.inventory
                or self.root_pins
                or self.cache.package_rules
                or self.cache.default_rules
                or family in self.cache.version_preferences
                or any(root.name in ("gcc", "llvm", "gcc-runtime") for root in self.roots)
            ):
                raise Unsupported(f"ambiguous or non-fresh {family} compiler slots")
            if self.max_dupes(family) < 2:
                raise Unsupported(f"not enough compiler slots for {family}")
            slots = sorted(required, key=lambda i: domain[i].version, reverse=True)
            if domain[slots[0]].version == domain[slots[1]].version:
                raise Unsupported(f"same-version {family} compiler slots")
            order = self.recipes.compiler_versions(self.repo.get_pkg_class(family), domain)
            if order.index(domain[slots[0]].version) > order.index(domain[slots[1]].version):
                raise Unsupported(f"non-monotone {family} compiler preferences")
            self.recipes.compiler_slots[key] = slots

    def index_reuse(self, factory):
        from spack.externals_config import external_config_with_implicit_externals
        from spack.solver.reuse import ReusableSpecsSelector

        if not self.recipes:
            raise Unsupported("local reuse requires builtin recipes")
        context = self.cache.context
        if self.cache.selector is None:
            packages = external_config_with_implicit_externals(context)
            self.cache.nonbuildable = {
                name for name, entry in packages.items() if not entry.get("buildable", True)
            }
            self.cache.selector = ReusableSpecsSelector(
                context=context, packages_with_externals=packages, factory=factory
            )
        selector = self.cache.selector
        self.add_inventory(selector.reusable_specs(self.roots, policy=self.recipes.policy))

    def check_compiler_inventory(self, specs, *, include_store):
        """Do not silently narrow ASP's compiler choices to host externals."""
        names = set(spack.compilers.config.supported_compilers(repo=self.repo))
        if include_store:
            # ASP adds installed compilers independently of the selector, even
            # with reuse disabled. Scan the store once, not once per compiler.
            installed = self.cache.context.store.db.query(
                predicate_fn=lambda record: record.spec.name in names, sort=False
            )
            specs = itertools.chain(specs, installed)
        for spec in specs:
            # A compiler-tagged package can be just a library (llvm~clang~flang).
            if (
                spec.name in names
                and not spec.external
                and any(v.name in COMPILER_WRAPPER_LANGUAGES for v in spec.provided_virtuals)
            ):
                raise Unsupported(f"non-external compiler: {spec}")

    def add_inventory(self, specs, *, from_round=False):
        seen = {s.dag_hash() for group in self.inventory.values() for s in group}
        arch = spack.spec.ArchSpec.default_arch()
        # On Linux clingo uses libc_compatibility.lp instead of os_compatibility.lp.
        # impose_reuse checks the required libc's name, prefix and version.
        check_os = not spack.platforms.using_libc_compatibility()
        for spec in specs:
            if not spec.concrete:
                raise ValueError("reuse requires concrete specs")
            # Even reuse:false admits externals and environment-provided artifacts.
            if self.requires_fresh_builds and (
                not spec.external
                or spec.fullname not in ("builtin.gcc", "builtin.llvm", "builtin.glibc")
                or (spec.name != "glibc" and not spec.satisfies("c"))
                or spec.edges_to_dependencies()
                or any(spec.compiler_flags.values())
                or spec.extra_attributes.get("flags")
            ):
                raise Unsupported("compiler policy requires fresh builds and bare host externals")
            if spec.dag_hash() in seen:
                continue
            seen.add(spec.dag_hash())
            # Configured Clang belongs to the compiler slot, not the libllvm domain.
            if spec.fullname in ("builtin.gcc", "builtin.glibc", "builtin.gcc-runtime") or (
                spec.fullname == "builtin.llvm" and spec.external and spec.satisfies("c")
            ):
                continue
            if (
                spec.architecture.platform != arch.platform
                or (check_os and spec.architecture.os != arch.os)
                or spec.architecture.target not in self.recipes.target_rank
            ):
                if from_round:
                    raise Unsupported(f"previous round outside the target domain: {spec}")
                continue
            # A selected splice is reusable as deployed. impose_reuse pins its actual
            # dependencies; build_spec is provenance, not another reuse candidate.
            self.inventory.setdefault(spec.fullname, []).append(spec)

    def reusable_candidates(self, key):
        # Like the local selector, do not select the injected compiler wrapper
        # independently, even when a previous round offered its whole closure.
        return () if key == "builtin.compiler-wrapper" else self.inventory.get(key, ())

    def domain(self, request, *, compiler=False):
        local(request)
        if not request.name:
            raise Unsupported(f"unnamed request: {request}")
        # Version ranges filter the resulting domain, not the provider lookup.
        clang = compiler and request.name == "llvm"
        simple = not (clang or request.namespace or request.variants or request.architecture)
        if simple and request.name in self.domain_keys:
            return self.domain_keys[request.name]
        if request.name == "mpi" or request.name in self.cache.virtual_preferences:
            virtual = request.name
            proxy = f"virtual:{virtual}"
            if request.variants or request.architecture or request.namespace:
                raise Unsupported(f"only virtual version constraints are supported: {request}")
            if proxy not in self.domains:
                eligible = {s.name for s in self.repo.providers_for(virtual)}
                providers = (
                    VIRTUAL_ROOT_PROVIDERS[virtual]
                    if virtual in self.cache.virtual_preferences
                    else self.providers
                )
                if not providers:
                    raise Unsupported(f"no {virtual} provider pool configured")
                choices = self.proxies[proxy] = []
                for name in providers:
                    if name not in eligible:
                        raise Unsupported(f"{name} is not a {virtual} provider")
                    key = self.domain(Spec(name))
                    for i, candidate in enumerate(self.domains[key]):
                        spack.repo.freeze_provided_virtuals([candidate], repo=self.repo)
                        if candidate.satisfies(virtual):
                            choices.append((key, i))
                            if len(choices) > LIMIT:
                                raise Unsupported(
                                    f"{virtual} provider domain exceeds candidate budget"
                                )
                self.domains[proxy] = [self.domains[k][i] for k, i in choices]
                self.new_domains[proxy] = list(range(len(choices)))
            return proxy
        if request.name in self.virtuals:
            provider = self.virtuals[request.name]
            if (
                self.repo.repo_for_pkg(provider).namespace != "builtin"
                or request.variants
                or request.architecture
                or request.namespace
            ):
                raise Unsupported(f"unmodeled virtual: {request}")
            key = self.domain(Spec(provider))
            spack.repo.freeze_provided_virtuals(self.domains[key], repo=self.repo)
            if not any(s.satisfies(request.name) for s in self.domains[key]):
                raise Unsupported(f"no configured {provider} provides {request.name}")
            self.domain_keys[request.name] = key
            return key
        if any(e.spec.name == request.name for e in self.c_edges):
            raise Unsupported(f"cannot constrain fixed toolchain separately: {request}")
        if self.repo.is_virtual_safe(request.fullname):
            raise Unsupported(f"unmodeled virtual: {request}")
        pkg = self.repo.get_pkg_class(request.fullname)
        # An external Clang and an independently built libllvm can coexist.
        key = CLANG if clang else pkg.fullname
        if self.recipes and request.variants:
            self.recipes.request(pkg, request)
        if key not in self.domains:
            self.packages[key] = pkg
            if self.cache.default_rules and pkg.name not in self.cache.package_rules:
                self.cache.load_rules(self.cache.default_rules, pkg)
            if (
                key in ("builtin.gcc", CLANG, "builtin.glibc", "builtin.gcc-runtime")
                and not self.externals
            ):
                self.externals.update(host_toolchain(self.cache.context))
            if key in ("builtin.gcc", CLANG) and key not in self.externals:
                raise Unsupported(f"no configured host compiler for {key}")
            if key == "builtin.gcc-runtime" and "builtin.gcc" not in self.externals:
                raise Unsupported("GCC runtime requires configured GCC")
            if key in self.externals:
                self.domains[key] = self.externals[key]
            elif key == "builtin.gcc-runtime":
                runtimes = {
                    c.version: GccRuntime(c, self.repo) for c in self.externals["builtin.gcc"]
                }
                versions = list(runtimes)
                if self.recipes and "builtin.gcc" in self.recipes.compiler_slots:
                    # The runtime must satisfy both lower bounds and use an active GCC.
                    newest = self.recipes.compiler_slots["builtin.gcc"][0]
                    versions = [self.externals["builtin.gcc"][newest].version]
                self.domains[key] = candidates(pkg, versions)
                if self.recipes:
                    variants = []
                    # One runtime may serve clients built for incomparable targets.
                    targets = self.recipes.targets
                    if len(targets) > 1:
                        targets = [
                            t
                            for t in self.recipes.target_rank
                            if any(t == p or t in p.ancestors for p in self.recipes.targets)
                        ]
                    for node, target in itertools.product(self.domains[key], targets):
                        runtime = node.copy()
                        runtime.architecture.target = target
                        variants.append(runtime)
                    self.domains[key] = variants
                if self.recipes:
                    spack.repo.freeze_provided_virtuals(self.domains[key], repo=self.repo)
                    for runtime in self.domains[key]:
                        required = runtimes[runtime.version].fortran
                        if set(required) != {
                            "gcc-runtime",
                            "fortran-rt",
                            "libgfortran",
                        } or not all(runtime.satisfies(s) for s in required.values()):
                            raise Unsupported(f"unmodeled GCC Fortran ABI for {runtime}")
            elif self.recipes:
                for scope in self.scopes if self.scoped else (self.propagated,):
                    for name, values in scope.items():
                        accepted = propagated_values(pkg, name, values)
                        if accepted:
                            options = self.recipes.axes.setdefault(key, {}).setdefault(name, [])
                            if accepted not in options:
                                options.append(accepted)
                self.domains[key] = self.recipes.domain(pkg)
                if self.reusable_candidates(key):
                    # Keep cached recipe IDs stable, including after a domain restart.
                    self.domains[key] = self.domains[key] + self.inventory[key]
                    if len(self.domains[key]) > LIMIT * min(2, len(self.recipes.targets)):
                        raise Unsupported(f"{key}: reuse exceeds candidate budget")
            else:
                self.domains[key] = candidates(pkg)
            self.new_domains[key] = list(range(len(self.domains[key])))
        for name, value in request.variants.items():
            if not pkg.has_variant(name):
                raise Unsupported(f"{key}: unknown variant {name}")
            definitions = pkg.variant_definitions(name)
            if value.values:
                definitions[0][1].validate_or_raise(value, pkg.name)
            elif not any(when == spack.spec.EMPTY_SPEC for when, _ in definitions):
                # Spec.satisfies requires presence, but ASP emits no clause for '*'.
                raise Unsupported(f"{key}: wildcard on conditional variant {name}")
        if simple:
            self.domain_keys[request.name] = key
        return key

    def reject_deprecated(self, key):
        """One rejected release can expose a whole run of unavailable candidates."""
        assert self.recipes is not None
        pkg = self.packages[key]
        for when, _ in self.recipes.permanent_deprecations(pkg):
            for i, candidate in enumerate(self.domains[key]):
                if not candidate.concrete and candidate.satisfies(when):
                    self.rejected[key, i] = f"{label(candidate)} deprecated when {when}"

    def _reject_impossible_guards(self, key: str, index: int, child: str) -> None:
        """Reject sibling guesses that no version of a required child can satisfy."""
        assert self.recipes is not None
        if self.partial or key not in self.recipes.cached or child not in self.recipes.cached:
            return
        pkg = self.packages[child]
        if pkg.provided or pkg.name in self.recipes.providers.values():
            return
        name = pkg.name
        tests = {}
        for when in self.recipes.guards[key, index]:
            edges = when.edges_to_dependencies()
            if len(edges) != 1:
                continue
            edge = edges[0]
            if (
                edge.spec.name == name
                and not edge.virtuals
                and not edge.depflag
                and edge.when == spack.spec.EMPTY_SPEC
                and edge.propagation == PropagationPolicy.NONE
                and not edge.spec.propagated_variants
                and spack.spec.constrains_only_name_and_versions(edge.spec)
            ):
                tests[when] = edge.spec.versions
        if len(tests) < 2:
            return

        node = self.domains[key][index]
        # Transitive tests alone need not have a common witness. Only intersect
        # requirements independent of these guesses, never a selected child's version.
        bounds = None
        for when, deps in self.packages[key].dependencies.items():
            dep = deps.get(name)
            if not dep or not dep.depflag & (dt.LINK | dt.RUN) or when.edges_to_dependencies():
                continue
            if node.satisfies(when):
                versions = dep.spec.versions
                bounds = versions if bounds is None else bounds.intersection(versions)
        if bounds is None:
            return
        reason = f"{label(node)}: incompatible version guards on {name}"
        # Only guard and compiler choices for the same fresh node share its identity.
        for i, sibling in enumerate(self.recipes.cached[key]):
            if sibling is not node or (key, i) in self.rejected:
                continue
            guesses = self.recipes.guards[key, i]
            possible = bounds
            for when, versions in tests.items():
                if guesses[when]:
                    possible = possible.intersection(versions)
            if not possible or any(
                not guesses[w] and possible.satisfies(v) for w, v in tests.items()
            ):
                self.rejected[key, i] = reason

    def _collect_conflict_repairs(self, pkg, spec, when):
        """Collect independent Boolean conflicts under the same active guard."""
        for other, _ in pkg.conflicts[when]:
            if len(other.variants) != 1:
                continue
            (value,) = other.variants.values()
            if (
                value.type == spack.variant.VariantType.BOOL
                and self._plain_variant(pkg, value)
                and other == Spec(str(value))
                and spec.satisfies(other)
            ):
                self.recipes.alternatives(pkg, other)

    def active_rules(self, key, index):
        if key == "root":
            rules = [Rule(s, dt.NONE, f"root {i}: {s}") for i, s in enumerate(self.roots)]
            if self.partial:
                return rules
            if self.recipes and not self.inventory and len(rules) > 1:
                if self.root_conflicts is None:
                    self.root_conflicts = self.direct_root_conflicts()
                forced, _ = self.root_conflicts
                if forced:
                    # These two constraints already refute the entire request, irrespective
                    # of choices for the remaining roots. Retain the recipe origin in the proof.
                    cause = forced[0]
                    i = cause["root"]
                    origin = f"{self.roots[i]} depends_on({cause['requires']})"
                    if cause["when"]:
                        origin += f" when {cause['when']}"
                    self.root_proof = [rules[cause["against"]].origin, rules[i].origin, origin]
                    self.rejected[key, index] = "; ".join(self.root_proof)
                    return []
            if self.recipes and not self.limits and not self.inventory:
                proof = self.recipes.build_conflict()
                if proof:
                    self.build_proof = proof
                    i = proof["root"]
                    self.root_proof = [
                        rules[i].origin,
                        f"permitted releases {proof['releases']} build with "
                        f"{proof['tool']} and {proof['sibling']}",
                        f"{proof['tool']} conflicts({proof['conflict']}) when {proof['when']}",
                        f"{proof['sibling']} deprecated releases: {list(proof['deprecated'])}",
                        *(f"dependency cycle: {cycle}" for cycle in proof["cycles"]),
                    ]
                    self.rejected[key, index] = "; ".join(self.root_proof)
                    return []
            return rules
        pkg = self.packages[key]
        spec = self.domains[key][index]
        if key in self.externals:
            return []
        for when, entries in pkg.deprecations.items():
            if not spec.satisfies(local(when)):
                continue
            if not self.recipes:
                raise Unsupported(f"{key}: deprecation policy for {when}")
            for entry in entries:
                refused = self.recipes.policy.refused(pkg.name, entry)
                if refused is not None:
                    if spack.deprecation.can_be_fixed(refused.labels):
                        raise Unsupported(f"{key}: patch-dependent deprecation for {when}")
                    self.reject_deprecated(key)
                    return []
        if self.recipes:
            for when, requirements in pkg.requirements.items():
                active = not when.edges_to_dependencies() and spec.satisfies(when)
                guard_recipe_versions(pkg, when, requirements, active=active)
                if not active:
                    continue
                for options, policy, message in requirements:
                    if any(s.edges_to_dependencies() or s.name for s in options):
                        continue
                    count = sum(spec.satisfies(s) for s in options)
                    if not count or (policy == "one_of" and count != 1):
                        for option in options:
                            self.recipes.request(pkg, option)
                        self.rejected[key, index] = message or f"{label(spec)} requires {options}"
                        return []
        rules = []
        parent = label(spec)
        guards = self.recipes.guards.get((pkg.fullname, index), {}) if self.recipes else {}
        mask = self.cache.deptypes(pkg.name)
        for when, deps in pkg.dependencies.items():
            if not any(d.depflag & mask for d in deps.values()):
                continue
            active = (
                self.recipes.active(spec, when, guards)
                if self.recipes
                else spec.satisfies(local(when))
            )
            if not active:
                continue
            for dep in deps.values():
                flags = dep.depflag & mask
                if flags:
                    origin = f"{parent} depends_on({dep.spec})"
                    if str(when):
                        origin += f" when {when}"
                    rules.append(Rule(dep.spec, flags, origin))
        if self.recipes:
            self.recipes.restrict(rules, guards)
            self.recipes.exclude_conflicts(pkg, spec, rules)
        languages = [r for r in rules if r.spec.name in (*LANGUAGES, "fortran")]
        compiled = bool(languages) and key.startswith("builtin.")
        for compiler, reason, when, constraint in active_conflicts(
            pkg, spec, compiled, self.recipes
        ):
            if self.recipes:
                # Changing the guard itself can avoid every conflict in the group.
                self.recipes.alternatives(pkg, when)
                try:
                    self.recipes.alternatives(pkg, constraint)
                except DomainChanged:
                    # The domain is already invalidated. Learn the other repairs
                    # before rebuilding it, without selecting any of them.
                    if compiler is None and not self.partial and len(pkg.conflicts[when]) > 1:
                        self._collect_conflict_repairs(pkg, spec, when)
                    raise
            if compiler is None:
                # Only this node-local predicate, not a compiler exclusion, generalizes.
                if self.recipes:
                    for i, candidate in enumerate(self.domains[key]):
                        if (
                            not candidate.concrete
                            and candidate.satisfies(when)
                            and candidate.satisfies(constraint)
                        ):
                            self.rejected[key, i] = (
                                f"{label(candidate)} conflicts({constraint}) "
                                f"when {str(when) or 'always'}"
                            )
                self.rejected[key, index] = reason
                return []
            self.compiler_conflicts.setdefault((key, index), []).append((compiler, reason))
        if compiled:
            if any(r.flags != dt.BUILD for r in languages):
                raise Unsupported(f"{key}: expected build-only compiler dependencies")
            if self.recipes.compiler_slots and any(r.spec.name == "fortran" for r in languages):
                raise Unsupported("multiple compiler releases with Fortran")
            compilers = {
                r.spec.name: self.compiler_for(key, r.spec.name, index, rules=languages)
                for r in languages
            }
            if "c" in compilers and "cxx" in compilers and compilers["c"] != compilers["cxx"]:
                raise Unsupported(f"{key}: C and C++ must use the same compiler")
            families = set(compilers.values())
            origin = f"{parent} built with {', '.join(sorted(families))}"
            rules.extend(
                [
                    Rule(Spec("compiler-wrapper"), dt.BUILD, f"{origin} needs compiler-wrapper"),
                    Rule(Spec("libc"), dt.LINK, f"{origin} links the detected libc"),
                ]
            )
            if "gcc" in families:
                rules.append(Rule(Spec("gcc-runtime"), dt.LINK, f"{origin} links gcc-runtime"))
            if self.recipes and any(r.spec.name == "fortran" for r in languages):
                for capability in ("fortran-rt", "libgfortran"):
                    rules.append(Rule(Spec(capability), dt.LINK, f"{origin} links {capability}"))
        if key == "builtin.gcc-runtime":
            rules.append(
                Rule(
                    Spec(f"gcc@={spec.version}"), dt.BUILD, f"{label(spec)} requires matching GCC"
                )
            )
        return rules

    def max_dupes(self, name):
        return self.limits.get(name, self.limits.get("default", 1))

    def route_builds(self, key, index, requires, flags):
        # Merge all constraints from this parent before letting it choose a slot.
        for child, allowed in list(requires.items()):
            if child in self.proxies or flags[child] != dt.BUILD:
                continue
            compilers = self.recipes.compiler_slots.get(child) if self.recipes else None
            if child in self.externals and not compilers:
                continue
            pkg = self.packages[child]
            if not {"build-tools", "compiler"}.intersection(getattr(pkg, "tags", ())):
                continue
            limit = len(compilers) if compilers else self.max_dupes(pkg.name)
            if limit == 1:
                continue
            if self.recipes and child in self.recipes.root_flags:
                raise Unsupported(f"compiler flags on a duplicated build tool: {child}")
            if not 1 <= limit <= LIMIT or len(self.domains[child]) * limit > LIMIT:
                raise Unsupported(f"{child}: duplicate budget exceeded")
            route = f"@route:{key}:{index}:{child}"
            self.routes[key, index, child] = route
            origins = self.origins[key, index, child]
            self.origins[key, index, route] = origins
            # Distinguish the preferred release from fallback releases on each
            # build edge, without multiplying every slot by the whole domain.
            domain = self.domains[child]
            preferred = domain[min(allowed)].version
            first = {i for i in allowed if domain[i].version == preferred}
            choices: List[int] = []
            for number in range(limit):
                slot = f"{child}#{number}" if number else child
                if slot not in self.domains:
                    self.slots[slot] = child
                    self.domains[slot] = self.domains[child]
                    self.packages[slot] = pkg
                    self.new_domains[slot] = list(range(len(self.domains[child])))
                    if compilers:
                        self.externals = {**self.externals, slot: domain}
                # A mandatory compiler hash is charged once. On otherwise free
                # edges prefer the newer release, not the first configured one.
                groups = (
                    (allowed & {compilers[number]},) if compilers else (first, allowed - first)
                )
                for penalty, group in enumerate(groups):
                    if group:
                        choice = len(choices)
                        choices.append(choice)
                        self.choices[route, choice] = (slot, group)
                        self.route_costs[route, choice] = (
                            (number, 0) if compilers else (penalty, number)
                        )
                        self.origins[route, choice, slot] = origins
            self.new_domains[route] = choices
            del requires[child]
            requires[route] = set(choices)

    def impose_reuse(self, key, index, requires, flags):
        from spack.solver.clauses import libc_is_compatible

        spec = self.domains[key][index]
        # Concrete edges are historical facts: pin every non-build dependency
        # rather than applying the current request's test selector to the artifact.
        for edge in spec.edges_to_dependencies(depflag=NON_BUILD):
            dep = edge.spec
            if dep.fullname == "builtin.gcc-runtime":
                # A historical runtime constrains a fresh one only in the same
                # unification set. It does not require a fresh runtime by itself.
                self.runtime_bounds[key, index] = dep.version
                continue
            child = self.domain(Spec(dep.name))
            if child != dep.fullname:
                raise Unsupported(f"installed dependency resolves to another package: {dep}")
            domain = self.domains[child]
            origin = f"{spec} requires {dep}"
            if "libc" in edge.virtuals:
                allowed = {i for i, s in enumerate(domain) if libc_is_compatible(s, dep)}
            else:
                digest = dep.dag_hash()
                allowed = {
                    i for i, s in enumerate(domain) if s.concrete and s.dag_hash() == digest
                }
            if not allowed:
                self.rejected[key, index] = f"unavailable installed dependency: {origin}"
                return
            requires.setdefault(child, allowed).intersection_update(allowed)
            self.reuse_pins[key, index, child] = requires[child]
            flags[child] = flags.get(child, dt.NONE) | (edge.depflag & NON_BUILD)
            self.origins.setdefault((key, index, child), []).append(origin)
        for edge in spec.edges_to_dependencies(depflag=dt.BUILD):
            if edge.depflag != dt.BUILD or not {"c", "cxx", "fortran"}.intersection(edge.virtuals):
                continue
            # Charge once per historical compiler hash, never pin a build-only edge.
            if edge.spec.fullname not in ("builtin.gcc", "builtin.llvm"):
                raise Unsupported(f"unmodeled build compiler: {edge.spec}")
            compiler = self.domain(Spec(edge.spec.name), compiler=True)
            digest = edge.spec.dag_hash()
            proxy = f"@compiler:{digest}"
            if (proxy, 2) not in self.compiler_prices:
                matches = {
                    i for i, s in enumerate(self.domains[compiler]) if s.dag_hash() == digest
                }
                self.new_domains[proxy] = [0, 1, 2]
                self.compiler_prices[proxy, 2] = 1
                self.choices[proxy, 0] = ("@building", {0})
                self.choices[proxy, 1] = (compiler, matches)
            requires[proxy] = {0, 1, 2}
        self.edges[key, index] = flags

    def expand(self, key, index):
        self.new_domains = {}
        self.requests.append((key, index))
        requires = {}
        flags: Dict[str, dt.DepFlag] = {}
        if (
            self.propagated
            and key in self.packages
            and not self.accepts(key, index, self.propagated)
        ):
            self.rejected[key, index] = f"{key}: incompatible propagated variant"
        elif key in self.packages and self.cache.policy_cost(self.domains[key][index]) is None:
            self.rejected[key, index] = f"{key}: violates package configuration"
        elif (key, index) in self.choices:
            slot, allowed_ids = self.choices[key, index]
            requires[slot] = allowed_ids
        elif key in self.proxies:
            real, candidate = self.proxies[key][index]
            requires[real] = {candidate}
        elif (
            key in self.packages
            and self.packages[key].name in self.cache.nonbuildable
            and not self.domains[key][index].concrete
        ):
            self.rejected[key, index] = f"{key}: buildable: false"
        elif key != "root" and key not in self.externals and self.domains[key][index].concrete:
            self.impose_reuse(key, index, requires, flags)
        else:
            cache = {}
            if self.recipes and key in self.recipes.cached:
                cache = self.recipes.rules_cache.setdefault(key, {})
            if index in cache:
                rules, conflicts = cache[index]
                self.compiler_conflicts[key, index] = conflicts
            else:
                rules = self.active_rules(key, index)
                if (key, index) not in self.rejected:
                    cache[index] = (rules, self.compiler_conflicts.get((key, index), ()))
            self.rules[key, index] = rules
            compiler_requests = self.compiler_requests.get(key, ())
            if self.partial and not (self.recipes and self.recipes.compiler_slots):
                compiler_requests = ()
            if compiler_requests:
                languages = {r.spec.name for r in rules if r.spec.name in (*LANGUAGES, "fortran")}
                if not languages or any(
                    not languages.issuperset(edge.virtuals) for edge in compiler_requests
                ):
                    self.rejected[key, index] = f"{key}: requested compiler language not active"
                    rules = []
            for position, rule in enumerate(rules):
                if self.recipes and self.recipes.propagated:
                    # Explicit assignments can extend or override a propagated
                    # value set. Exact scope checks could split a viable round.
                    for name in rule.spec.variants.keys() & self.recipes.propagated.keys():
                        if key == "root" and name in self.scopes[position]:
                            continue
                        if not isinstance(self.recipes.propagated[name][0], bool):
                            raise Unsupported(f"{rule.spec.name}: explicit and propagated {name}")
                if rule.spec.name == "c" and self.c_edges:
                    if (
                        str(rule.spec) != "c"
                        or rule.flags != dt.BUILD
                        or not key.startswith("builtin_mock.")
                    ):
                        raise Unsupported(rule.origin)
                    continue
                if (rule.spec.name == "fortran" and not self.recipes) or (
                    rule.spec.name in LANGUAGES
                    and key != "root"
                    and not key.startswith("builtin.")
                ):
                    raise Unsupported(f"no fixed toolchain for {rule.origin}")
                if self.recipes and self.recipes.sparse and rule.flags & NON_BUILD:
                    parent = self.domains[key][index].architecture.target
                    if parent != self.recipes.targets[0] and not self.recipes.full_targets:
                        names = (
                            self.providers
                            if rule.spec.name == "mpi"
                            else [self.virtuals.get(rule.spec.name, rule.spec.name)]
                        )
                        for name in names:
                            targets = self.recipes.requested_targets.setdefault(name, set())
                            if parent in targets or parent not in self.recipes.targets:
                                continue
                            targets.add(parent)
                            real = self.repo.get_pkg_class(name).fullname
                            if real in self.recipes.cached:
                                del self.recipes.cached[real]
                                self.recipes.matches_cache.pop(real, None)
                                self.recipes.rules_cache.pop(real, None)
                                raise DomainChanged(real)
                child = self.dependency_domain(key, index, rule.spec)
                if child == key:
                    raise Unsupported(f"self dependency: {rule.origin}")
                flags[child] = flags.get(child, dt.NONE) | rule.flags
                self.origins.setdefault((key, index, child), []).append(rule.origin)
                domain = self.domains[child]
                matching = {}
                if self.recipes and child in self.recipes.cached:
                    matching = self.recipes.matches_cache[child].requests
                elif self.recipes and child in self.proxies:
                    # A provider can gain candidates on restart, renumbering the proxy.
                    # Share its matches only within this Metadata instance.
                    matching = self._proxy_matches.setdefault(child, {})
                if rule.spec not in matching:
                    allowed = {i for i, s in enumerate(domain) if s.satisfies(rule.spec)}
                    # Narrow only real edges. Neither a new root nor a synthetic direct
                    # edge is evidence of reachability from the requesting input.
                    for request in self.dependency_requests.get(child, ()):
                        allowed = {i for i in allowed if domain[i].satisfies(request)}
                    matching[rule.spec] = allowed
                allowed = matching[rule.spec]
                if key == "root" and child in self.compiler_requests:
                    families = compiler_families(
                        self.original_roots[position].edges_to_dependencies()
                    )
                    allowed = {
                        i
                        for i in allowed
                        if (
                            domain[i].satisfies(self.original_roots[position])
                            if domain[i].concrete
                            else not families
                            or (child, i) not in self.recipes.families
                            or families == {self.recipes.families[child, i]}
                        )
                    }
                if self.recipes and rule.flags & NON_BUILD:
                    parent = self.domains[key][index].architecture.target
                    compatible = [parent, *parent.ancestors]
                    # A fresh build can hide a better reuse decision: widen if no
                    # materialized consumer target can use a matching artifact.
                    if child in self.inventory and not self.recipes.full_targets:
                        if any(
                            domain[i].concrete
                            and not any(domain[i].target <= t for t in self.recipes.targets)
                            for i in allowed
                        ):
                            self.recipes.expand_targets()
                    allowed = {i for i in allowed if domain[i].architecture.target in compatible}
                if self.recipes and key == "root" and not allowed:
                    raise Unsupported(f"outside declared domain: {rule.spec}")
                if key == "root" and position in self.root_pins:
                    allowed = {
                        i
                        for i in allowed
                        if domain[i].concrete and domain[i].dag_hash() == self.root_pins[position]
                    }
                    if not allowed:
                        raise Unsupported(f"unavailable concrete input: {rule.spec}")
                if self.partial and key == "root":
                    proxy = f"@input:{position}"
                    self.new_domains[proxy] = [0, 1]
                    self.choices[proxy, 0] = (child, allowed)
                    self.origins[proxy, 0, child] = [rule.origin]
                    self.origins[key, index, proxy] = [rule.origin]
                    requires[proxy] = {0, 1}
                    continue
                requires[child] = (
                    requires[child] & allowed if child in requires else allowed.copy()
                )
                if rule.guards:
                    assert self.recipes is not None
                    requires[child] = self.recipes.filter_guards(
                        child, domain, requires[child], rule.guards
                    )
                if compiler_requests and rule.spec.name in (*LANGUAGES, "fortran"):
                    for edge in compiler_requests:
                        if edge.spec.name != domain[0].name:
                            continue
                        matches = {i for i, s in enumerate(domain) if s.satisfies(edge.spec)}
                        if not matches:
                            raise Unsupported(f"no configured host compiler matches {edge.spec}")
                        requires[child] &= matches
                        self.origins[key, index, child].append(f"{key} requires %{edge.spec}")
                if child in ("builtin.gcc", CLANG) and rule.spec.name in (*LANGUAGES, "fortran"):
                    if self.recipes and key != "root":
                        target = self.domains[key][index].architecture.target
                        requires[child] &= self.supported_compilers(child, target)
                    for constraint, reason in self.compiler_conflicts.get((key, index), ()):
                        excluded = {i for i in requires[child] if domain[i].satisfies(constraint)}
                        if excluded:
                            requires[child] -= excluded
                            self.origins[key, index, child].append(reason)
                if not requires[child]:
                    # A custom unavailability leaf has no child key. Retain only its causes.
                    for request in self.dependency_requests.get(child, ()):
                        self.origins[key, index, child].append(f"input ^{request}")
                    self.rejected[key, index] = "; ".join(self.origins[key, index, child])
                    if rule.guards:
                        self._reject_impossible_guards(key, index, child)
                    break
            if CLANG in flags and "builtin.llvm" in flags:
                self.rejected[key, index] = f"{key}: cannot split direct LLVM dependencies"
            if (
                key == "root"
                and self.recipes
                and len(rules) > 1
                and (key, index) not in self.rejected
            ):
                self.recipes.competing_edges(self.packages, self.domains, partial=self.partial)
            if (key, index) not in self.rejected:
                self.edges[key, index] = flags
                if self.limits and key != "root":
                    self.route_builds(key, index, requires, flags)
                for position, rule in enumerate(rules):
                    if not rule.spec.variants or not self.recipes:
                        continue
                    child = self.dependency_domain(key, index, rule.spec)
                    route = self.routes.get((key, index, child))
                    if route:
                        sources = [
                            (self.choices[route, i][0], route, i) for i in sorted(requires[route])
                        ]
                    elif self.partial and key == "root":
                        sources = [(child, f"@input:{position}", 0)]
                    else:
                        sources = [(child, key, index)]
                    for slot, source, choice in sources:
                        for name, variant in rule.spec.variants.items():
                            for value in variant.values:
                                source_key = (slot, (name, value))
                                self.imposed.setdefault(source_key, set()).add((source, choice))
        return {
            "domains": self.new_domains,
            "requires": [(k, sorted(ids)) for k, ids in requires.items()],
            "unavailable": self.rejected.get((key, index)),
        }

    def accepts(self, key, index, scope):
        return accepts_propagation(self.packages[key], self.domains[key][index], scope)

    def explain(self, causes):
        origins = []
        for key, index, child in causes:
            if key.startswith("@scope:") or (child and child.startswith("@scope:")):
                origins.append(f"propagated variant constraint: {key} -> {child}")
            elif child in self.cuts:
                origins.append(self.cuts[child])
            elif key in self.proxies:
                provider = self.domains[key][index]
                virtual = key.partition(":")[2]
                capability = next(v for v in provider.provided_virtuals if v.name == virtual)
                origins.append(f"{label(provider)} provides {capability}")
            elif (key, index) in self.rejected:
                origins.append(self.rejected[key, index])
            else:
                origins.extend(self.origins[key, index, child])
        return list(dict.fromkeys(origins))

    def conflicting_root_edges(self):
        """Find incompatible requests in the root link/run unification set."""
        by_name: Dict[str, list] = {}
        for j, other in enumerate(self.roots):
            by_name.setdefault(other.name, []).append((j, other))
        for i, root in enumerate(self.roots):
            if root.name in self.virtuals or self.repo.is_virtual_safe(root.fullname):
                continue
            pkg = self.repo.get_pkg_class(root.fullname)
            if pkg.fullname in ("builtin.gcc", "builtin.glibc"):
                continue
            for when, deps in pkg.dependencies.items():
                if when.edges_to_dependencies() or not root.intersects(when):
                    continue
                for name in sorted(deps.keys() & by_name.keys()):
                    dep = deps[name]
                    if not dep.depflag & (dt.LINK | dt.RUN):
                        continue
                    for j, other in by_name[name]:
                        if i == j or other.intersects(dep.spec):
                            continue
                        yield i, j, when, dep.spec

    def proven_root_conflict(self, reusable):
        """Use only explicit requests and mandatory edges, never a preferred candidate."""
        if (
            self.partial
            or self.requires_fresh_builds
            or self.root_pins
            or self.compiler_requests
            or self.dependency_requests
            or any(self.scopes)
            or (len(self.roots) == 1 and len(self.roots[0].variants) < 2)
            or self.cache.context.config.get("concretizer:splice:explicit")
        ):
            return None
        # Historical recipes need not have today's edges or variant cardinality.
        historical: Dict[str, List[Spec]] = {}
        for spec in spack.traverse.traverse_nodes(reusable):
            historical.setdefault(spec.name, []).append(spec)
        return self._mandatory_conflict(historical)

    def validate_input_versions(self, roots):
        """Check the original abstract inputs and policy before a proof or worker startup."""
        # ASP checks possible packages, including dependencies absent from the chosen graph.
        for name in self.cache.version_preferences:
            self.recipes.versions(self.repo.get_pkg_class(name))
        for spec in spack.traverse.traverse_nodes([r for r in roots if not r.concrete]):
            if self.repo.is_virtual_safe(spec.fullname):
                if self.cache.require_checksum and spec.versions.concrete is not None:
                    raise Unsupported(f"virtual version validation: {spec}")
                continue
            pkg = self.repo.get_pkg_class(spec.fullname)
            for when, requirements in pkg.requirements.items():
                guard_recipe_versions(pkg, when, requirements, active=spec.satisfies(when))
            # ASP admits ad hoc exact versions by default, but not prefixes or ranges.
            if self.cache.require_checksum or spec.versions.concrete is None:
                self.cache.validate_version(pkg, spec)

    def validate_root_variants(self, root):
        """Leave input errors to clingo before a proof or candidate coercion can mask them."""
        if root.concrete or not root.variants:
            return
        try:
            Spec.ensure_valid_variants(root, repo=self.repo)
            pkg = self.repo.get_pkg_class(root.fullname)
            for value in root.variants.values():
                if value.values:
                    spack.variant.prevalidate_variant_value(pkg, value, root, strict=True)
        except (spack.error.SpecError, ValueError) as exc:
            raise Unsupported(f"root variant validation: {exc}") from exc

    def _mandatory_conflict(self, historical):
        special = {"gcc", "llvm", "gcc-runtime", "glibc"}
        pending = deque((root, ()) for root in self.roots)
        incoming: Dict[str, list] = {}
        seen = set()
        # This budget limits proof discovery only. Exhaustion resumes normal search.
        while pending and len(seen) < 512:
            parent, path = pending.popleft()
            if parent in seen or parent.name in special:
                continue
            seen.add(parent)
            if not self.repo.exists(parent.fullname) or self.repo.is_virtual_safe(parent.fullname):
                continue

            # Roots and their mandatory link/run closures share a single slot per
            # real package. Keep both paths: neither endpoint need itself be a root.
            fresh = parent.name not in historical
            if parent.variants or parent.versions != spack.version.any_version:
                requirements = incoming.setdefault(parent.name, [])
                for other, previous in requirements:
                    reason = self.root_mismatch(other, parent, fresh=fresh)
                    if reason:
                        if any(
                            s.satisfies(other) and s.satisfies(parent)
                            for s in historical.get(parent.name, ())
                        ):
                            continue
                        lines = [f"Cannot unify '{other}' and '{parent}': {reason}."]
                    elif fresh and not previous and other.variants and parent.variants:
                        # Breadth-first order puts explicit requests before mandatory edges.
                        pkg = self.repo.get_pkg_class(parent.fullname)
                        conflict = self._explicit_variant_conflict(pkg, other, parent, path)
                        if not conflict:
                            continue
                        lines = [conflict]
                    else:
                        continue
                    for endpoint, chain in ((other, previous), (parent, path)):
                        root = chain[0][0] if chain else endpoint
                        lines.append(f"  '{root}' was requested explicitly.")
                        for source, guard, target in chain:
                            condition = f" when {guard}" if str(guard) else ""
                            lines.append(f"  '{source}' requires '{target}'{condition}.")
                    return "\n".join(lines)
                requirements.append((parent, path))

            if not fresh or parent.name in self.cache.nonbuildable or len(path) == 3:
                continue
            pkg = self.repo.get_pkg_class(parent.fullname)
            if not path and len(parent.variants) >= 2:
                conflict = self._explicit_variant_conflict(pkg, parent)
                if conflict:
                    return conflict
            if len(self.roots) == 1:
                continue
            for when, deps in pkg.dependencies.items():
                if when.edges_to_dependencies() or not parent.satisfies(when):
                    continue
                for dep in deps.values():
                    required = dep.spec
                    if dep.depflag & (dt.LINK | dt.RUN) and required not in seen:
                        pending.append((required, (*path, (parent, when, required))))
        return None

    def _plain_release_build(self, pkg, pin, path):
        """Accept an exact declared archive release, not an inferred candidate or range."""
        from spack.solver.asp import _is_checksummed_version

        cache = self.cache
        config = cache.context.config
        version = pin.versions.concrete
        if (
            not isinstance(version, spack.version.StandardVersion)
            or version.isdevelop()
            or version.is_prerelease()
            or pkg.namespace != "builtin"
            or version not in pkg.versions
            or pkg.needs_commit(version)
            or pkg.requirements
            or pkg.splice_specs
            or self.max_dupes(pkg.name) != 1
            or config.get("concretizer:unify") is not True
            or config.get("concretizer:reuse") is not False
            or cache.tests
            or cache.package_rules
            or cache.default_rules
            or cache.virtual_providers
            or cache.virtual_preferences
            or cache.version_preferences
            or cache.variant_preferences
            or any(entry.get("target") for entry in config.get("packages", {}).values())
            or any(version.satisfies(when.versions) for when in pkg.deprecations)
        ):
            return False
        if path:
            # Only a second, bare root with a direct unconditional edge. The pin must
            # come from the user, not from a recipe or another node on the path.
            source, guard, edge = path[0]
            parent = self.repo.get_pkg_class(source.fullname)
            if (
                len(path) != 1
                or source.name == pkg.name
                or source.external
                or source != Spec(source.name)
                or guard != spack.spec.EMPTY_SPEC
                or edge.versions != spack.version.any_version
                or parent.deprecations
                or not any(map(_is_checksummed_version, parent.versions.items()))
            ):
                return False
        # StandardVersion equality also accepts alternate separators and leading zeroes.
        return any(
            str(v) == str(version)
            and not info.get("deprecated")
            and _is_checksummed_version((v, info))
            for v, info in pkg.versions.items()
        )

    def _explicit_variant_conflict(self, pkg, root, peer=None, path=()):
        """Check one root, optionally with a second constraint on the same fresh build."""
        requests = (root,) if peer is None else (root, peer)
        if peer is not None and root.variants.keys() & peer.variants.keys():
            return None
        if root.name in self.cache.nonbuildable or any(
            spec.fullname != root.fullname
            or spec.architecture
            or spec.concrete
            or spec.external
            or spec.edges_to_dependencies()
            or spec.propagated_variants
            or spec.compiler_flags
            or spec.abstract_hash
            for spec in requests
        ):
            return None
        pins = [s for s in requests if s.versions != spack.version.any_version]
        if pins and (
            len(pins) != 1
            or len(self.roots) != len(requests)
            or any(s.namespace for s in requests)
            or not self._plain_release_build(pkg, pins[0], path)
        ):
            return None
        conflicts = RecipeDomains.local_conflicts(pkg, root, peer)
        # A pin can also activate a separate release-specific conflict on its own.
        if pins and (
            len(conflicts) != 1
            or (peer is not None and RecipeDomains.local_conflicts(pkg, pins[0]))
        ):
            return None
        for when, constraint, message in conflicts:
            if not message or not when.variants or not constraint.variants:
                continue
            if pins and any(
                s.name or s.versions != spack.version.any_version for s in (when, constraint)
            ):
                continue
            if all(
                self._plain_variant(pkg, value)
                for spec in (*requests, when, constraint)
                for value in spec.variants.values()
            ):
                cause = f"  '{pkg.name}' conflicts with '{constraint}' when '{when}'."
                if peer is not None:
                    return f"{message}\n{cause}"
                return f"{message}\n  '{root}' was requested explicitly.\n{cause}"
        return None

    @staticmethod
    def _plain_variant(pkg, value):
        """A nonempty literal with one unconditional, enumerable definition."""
        name = value.name
        if not value.values or name in spack.variant.RESERVED_NAMES or not pkg.has_variant(name):
            return False
        definitions = pkg.variant_definitions(name)
        if len(definitions) != 1:
            return False
        guard, variant = definitions[0]
        if (
            guard != spack.spec.EMPTY_SPEC
            or variant.sticky
            or value.type != variant.variant_type
            or not variant.values
            or not all(isinstance(v, (bool, str)) for v in variant.values)
            or (
                variant.group_validator
                and not (
                    isinstance(variant.values, spack.variant.DisjointSetsOfValues)
                    and len(variant.values.sets) == 1
                )
            )
        ):
            return False
        try:
            variant.validate_or_raise(value, pkg.name)
        except spack.error.SpecError:
            return False  # Invalid values belong to normal input validation, not a proof.
        return True

    def root_mismatch(self, child, required, *, fresh):
        if not child.versions.intersects(required.versions):
            return f"disjoint version constraints for '{child.name}'"
        for name, value in required.variants.items():
            other = child.variants.get(name)
            if other is None or other.values == value.values:
                continue
            pkg = self.repo.get_pkg_class(child.fullname)
            if (
                fresh
                and value.type == spack.variant.VariantType.MULTI
                and not other.intersects(value)
                and self._plain_variant(pkg, other)
                and self._plain_variant(pkg, value)
            ):
                return "; ".join(
                    f"'{exact}' excludes the extra value {extra}"
                    for exact, imposed in ((other, value), (value, other))
                    if exact.concrete
                    for extra in imposed.values
                    if extra not in exact
                )
            if len(other.values) != 1 or len(value.values) != 1:
                continue
            if not pkg.has_variant(name):
                continue
            definitions = pkg.variant_definitions(name)
            if len(definitions) != 1:
                continue
            guard, variant = definitions[0]
            # Abstract variant values can intersect even for an exclusive recipe variant.
            if (
                not variant.multi
                and not variant.group_validator
                and not guard.edges_to_dependencies()
                and (required.satisfies(guard) or child.satisfies(guard))
                and other.values[0] in (variant.possible_values(when=child) or ())
                and value.values[0] in (variant.possible_values(when=required) or ())
            ):
                return f"conflicting values for '{child.name}' variant '{name}'"
        return None

    def direct_root_conflicts(self):
        """Separate forced root conflicts from rules avoidable by changing a default."""
        forced: List[dict] = []
        conditional: List[dict] = []
        assert self.recipes is not None
        preferred = {}
        for i, j, when, required in self.conflicting_root_edges():
            root = self.roots[i]
            if root.satisfies(when):
                conflicts = forced
            else:
                if i not in preferred:
                    pkg = self.repo.get_pkg_class(root.fullname)
                    preferred[i] = next(
                        (s for s in self.recipes.domain(pkg) if s.satisfies(root)), None
                    )
                if preferred[i] is None or not preferred[i].satisfies(when):
                    continue
                conflicts = conditional
            conflicts.append(
                {"root": i, "against": j, "requires": str(required), "when": str(when)}
            )
        return forced, conditional

    def unmix_clients(self, clients, selected):
        """Refine the default only if the root unification set needs a different family."""
        active = {}
        pinned = set()
        for slot, _ in clients.values():
            if self.packages[slot].name in self.compiler_exceptions:
                continue
            index = selected[slot]
            for rule in self.rules[slot, index]:
                language = rule.spec.name
                if language not in LANGUAGES:
                    continue
                family = self.compiler_for(slot, language, index)
                active.setdefault(language, set()).add(family)
                pinned.update(compiler_families(self.compiler_requests.get(slot, ())))
        if all(len(families) == 1 for families in active.values()):
            return
        if len(pinned) != 1 or self.recipes.unmixed_family:
            raise Unsupported("conflicting compiler families with compiler mixing disabled")
        # Re-expand runtime edges and compiler conflicts once with the required default.
        self.recipes.unmixed_family = pinned.pop()
        self.recipes.rules_cache.clear()
        raise DomainChanged

    def validate_compilers(self, roots, nodes):
        """Check virtual slot limits globally, but unmix only the root unification set."""
        if not self.compiler_requests and self.compiler_exceptions is None:
            return
        restricted = set()
        if self.compiler_exceptions is not None:
            restricted = {
                node.dag_hash()
                for node in spack.traverse.traverse_nodes(roots, deptype=NON_BUILD)
                if node.name not in self.compiler_exceptions
            }
        providers, compilers = {}, {}
        for key, node in nodes.items():
            # Historical build-only edges are provenance, not active virtual clients.
            if key in self.reused:
                continue
            for edge in node.edges_to_dependencies(depflag=dt.BUILD):
                for language in edge.virtuals:
                    if language not in COMPILER_WRAPPER_LANGUAGES:
                        continue
                    digest = edge.spec.dag_hash()
                    used = providers.setdefault(language, set())
                    used.add(digest)
                    if len(used) > self.max_dupes(language):
                        raise Unsupported(f"not enough virtual compiler slots for {language}")
                    if (
                        node.dag_hash() in restricted
                        and compilers.setdefault(language, digest) != digest
                    ):
                        raise Unsupported(f"compiler mixing is disabled for {language}")

    def gcc_bound_problem(self, selected):
        """A GCC client bounds its link/run descendants' GCC, not build-only tools."""
        pending = []
        routes = {}
        for (parent, index, child), route in self.routes.items():
            if child != "builtin.gcc" or selected.get(parent) != index:
                continue
            slot, _ = self.choices[route, selected[route]]
            if slot == child:
                routes[parent] = route
            else:
                pending.append((parent, (route,)))
        # Only two versions are active. Follow the older clients' selected
        # paths and cut any path ending at a newer client, except the runtime.
        seen = set()
        while pending:
            parent, path = pending.pop()
            if parent in seen or parent == "builtin.gcc-runtime":
                continue
            seen.add(parent)
            if parent in routes:
                keys = {k: [selected[k]] for k in path + (routes[parent],)}
                return f"{parent}: newer GCC than a link/run dependent", keys
            for child, flags in self.edges.get((parent, selected[parent]), {}).items():
                if not flags & (dt.LINK | dt.RUN):
                    continue
                source = path + (parent,)
                if child in self.proxies:
                    source += (child,)
                    child, _ = self.proxies[child][selected[child]]
                pending.append((child, source))
        return None

    def reconstruct(self, selected):
        if (
            CLANG in selected
            and "builtin.llvm" in selected
            and (
                self.requires_fresh_builds
                or self.max_dupes("llvm") < 2
                or CLANG in self.recipes.compiler_slots
            )
        ):
            raise Unsupported("compiler mixing policy with LLVM as both compiler and library")
        nodes: Dict[str, Spec] = {}
        visiting, reasons = set(), []
        if self.inventory:
            from spack.solver.asp import ConcreteSpecsByHash

            stored = ConcreteSpecsByHash()
            for key, index in selected.items():
                if key not in self.packages or key in self.externals:
                    continue
                spec = self.domains[key][index]
                if not spec.concrete:
                    continue
                if not self.cache.deptypes(spec.name) & dt.TEST and spec.edges_to_dependencies(
                    depflag=dt.TEST
                ):
                    # Without tests clingo may omit the old test closure from its
                    # possible graph entirely. Never silently publish it anyway.
                    raise Unsupported(f"{spec.name}: unrequested historical test dependencies")
                for child in self.edges[key, index]:
                    if selected[child] not in self.reuse_pins[key, index, child]:
                        raise RuntimeError(f"installed dependency changed: {spec} -> {child}")
                stored.add(spec)
                nodes[key] = stored[spec.dag_hash()]
                self.reused[key] = spec.dag_hash()
                reasons.append(f"reuse {spec}")

        def visit(request, parent="root"):
            key = self.dependency_domain(parent, selected[parent], request)
            route = self.routes.get((parent, selected[parent], key))
            if route:
                key, allowed = self.choices[route, selected[route]]
                if selected[key] not in allowed:
                    raise RuntimeError(f"incorrect slot assignment for {request}")
            if key in self.proxies:
                key, index = self.proxies[key][selected[key]]
                if selected[key] != index:
                    raise RuntimeError("provider selection disagrees with virtual")
            if key in visiting:
                raise Unsupported(f"cycle through {key}")
            if key in nodes:
                return nodes[key]
            visiting.add(key)
            index = selected[key]
            node = self.domains[key][index].copy()
            pkg = self.packages[key]
            if key not in self.externals and pkg.needs_commit(node.version):
                commit = pkg.versions[node.version].get("commit") or ""
                if not spack.version.is_git_commit_sha(commit):
                    raise Unsupported(f"{label(node)}: unresolved Git provenance")
                pkg._resolve_git_provenance(node)
            nodes[key] = node
            for rule in self.rules[key, index]:
                if rule.spec.name == "c" and self.c_edges:
                    for edge in self.c_edges:
                        node.add_dependency_edge(
                            edge.spec, depflag=edge.depflag, virtuals=edge.virtuals, direct=True
                        )
                    reasons.append(f"{rule.origin} via fixed GCC closure")
                    continue
                child = visit(rule.spec, key)
                virtuals = (rule.spec.name,) if rule.spec.name != child.name else ()
                node.add_dependency_edge(child, depflag=rule.flags, virtuals=virtuals, direct=True)
                reasons.append(f"{rule.origin} -> {label(child)}")
            visiting.remove(key)
            return node

        requests = [
            s for i, s in enumerate(self.roots) if not self.partial or selected[f"@input:{i}"] == 0
        ]
        roots = [visit(s) for s in requests]
        if self.cache.package_rules or self.cache.virtual_providers or self.cache.default_rules:
            for node in spack.traverse.traverse_nodes(roots):
                if self.cache.default_rules and node.name not in self.cache.package_rules:
                    self.cache.load_rules(
                        self.cache.default_rules, self.repo.get_pkg_class(node.name)
                    )
                if self.cache.policy_cost(node) is None:
                    raise Unsupported(f"reconstructed {node} violates package configuration")
                for edge in node.edges_to_dependencies():
                    for virtual in edge.virtuals:
                        permitted = self.cache.virtual_providers.get(virtual)
                        if permitted and edge.spec.name not in permitted:
                            raise Unsupported(f"reused {edge.spec} violates {virtual} policy")
        spack.repo.freeze_provided_virtuals(roots, repo=self.repo)
        for root in roots:
            spack.spec._inject_patches_variant(root, repo=self.repo)
        trace.event("maxsat.hash", slots=len(nodes))
        spack.spec.assign_hashes(roots, repo=self.repo)
        trace.event("maxsat.check-graph")
        self.validate_compilers(roots, nodes)
        scopes = [
            scope
            for i, scope in enumerate(self.scopes)
            if not self.partial or selected[f"@input:{i}"] == 0
        ]
        imposed = {}
        for root, scope in zip(roots, scopes):
            if not scope:
                continue
            # Opposing Boolean sources can be split across partial rounds, but
            # clingo also checks sources meeting at nodes without the variant.
            if any(imposed.setdefault(n, v) != v for n, v in scope.items()):
                raise Unsupported("opposing propagation sources in the same round")
            for node in root.traverse():
                try:
                    pkg = self.repo.get_pkg_class(node.fullname)
                except spack.repo.UnknownEntityError as exc:
                    raise Unsupported(f"unknown propagation target: {node.fullname}") from exc
                if not accepts_propagation(pkg, node, scope):
                    raise Unsupported(f"{node.name}: propagation mismatch from {root.name}")
        for root, abstract in zip(roots, requests if self.partial else self.original_roots):
            if not root.satisfies(abstract):
                if self.dependency_requests and abstract.edges_to_dependencies():
                    # Spec.satisfies checks a direct edge or a link/run-only path from
                    # this input. The relaxed optimum need not have such a path.
                    raise Unsupported(f"no matching dependency path for {abstract}")
                raise RuntimeError(f"incorrect root: {root} does not satisfy {abstract}")
        for key, node in nodes.items():
            if key in self.reused:
                continue
            if self.recipes and key not in self.externals:
                self.recipes.validate(self.packages[key], node)
                guards = self.recipes.guards.get((node.fullname, selected[key]), {})
                mask = self.cache.deptypes(node.name)
                for when, deps in self.packages[key].dependencies.items():
                    if not any(d.depflag & mask for d in deps.values()):
                        continue
                    if when.edges_to_dependencies() and node.satisfies(
                        when
                    ) != self.recipes.active(node, when, guards):
                        raise Unsupported(f"{key}: inconsistent dependency guard {when}")
            for rule in self.rules[key, selected[key]]:
                if not any(
                    edge.spec.satisfies(rule.spec) and edge.depflag & rule.flags == rule.flags
                    for edge in node.edges_to_dependencies()
                ):
                    raise RuntimeError(f"missing dependency: {rule.origin}")
        problem = unification_problem(self, selected, nodes)
        if problem:
            raise Unsupported(problem[0])
        return roots, reasons


def exchange(metadata):
    with subprocess.Popen(
        [encoding.BINARY, "--live"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as proc:
        assert proc.stdout is not None and proc.stdin is not None
        try:
            for number, line in enumerate(proc.stdout, 1):
                metadata.ipc_bytes += len(line.encode())
                message = json.loads(line)
                if message.get("protocol") != 1:
                    raise RuntimeError("unsupported provider protocol")
                if "status" in message:
                    if proc.wait() != 0:
                        raise RuntimeError("provider failed after verdict")
                    return message
                if message.get("request") != number:
                    raise RuntimeError("out of sequence metadata request")
                start = time.perf_counter()
                try:
                    reply = metadata.expand(*message["expand"])
                finally:
                    metadata.expansion_s += time.perf_counter() - start
                for key, ids in reply["domains"].items():
                    if key in metadata.prefer:
                        ids.sort(key=lambda i: i != metadata.prefer[key])
                metadata.stream_edges[tuple(message["expand"])] = [k for k, _ in reply["requires"]]
                payload = json.dumps(dict(reply, protocol=1, request=number))
                metadata.ipc_bytes += len(payload.encode()) + 1
                print(payload, file=proc.stdin, flush=True)
            raise RuntimeError("provider exited without a verdict")
        finally:
            if proc.poll() is None:
                proc.terminate()


def stream_preferences(metadata, selected):
    """Try one alternate ordering, not a proof of optimality like MaxSAT."""
    graph = {k: metadata.stream_edges[k, i] for k, i in selected.items()}
    order = graphlib.TopologicalSorter(graph).static_order()
    parents: Dict[str, int] = {}
    for children in graph.values():
        for child in children:
            parents[child] = parents.get(child, 0) + 1
    prefer = {}
    score = [0, 0, 0, 0]
    private: Dict[str, int] = {}
    for key in order:
        private[key] = sum(private[c] for c in graph[key] if parents[c] == 1)
        if not metadata.recipes or key not in metadata.recipes.costs:
            continue
        index = selected[key]
        costs = metadata.recipes.costs[key]
        rank, changes = costs[index]
        private[key] += rank
        root = key in graph["root"]
        level = 0 if root else 2
        score[level] += rank
        score[level + 1] += changes
        if root and changes:
            # Equal local penalties can impose different costs on shared dependencies.
            for i, cost in enumerate(costs):
                if (
                    cost == costs[index]
                    and metadata.domains[key][i] != metadata.domains[key][index]
                ):
                    prefer[key] = i
                    break
        elif not root:
            # An older release can avoid a private build subtree with costly pins.
            saving = sum(
                private[child]
                for child, flags in metadata.edges[key, index].items()
                if flags == dt.BUILD and parents[child] == 1
            )
            for i, (other, _) in enumerate(costs):
                if rank < other < rank + saving:
                    prefer[key] = i
                    break
    return score, prefer


def cut_cycle(metadata, packages, selected):
    # Alternatives can form a cycle even though no valid installation may do so.
    graph: graphlib.TopologicalSorter[str] = graphlib.TopologicalSorter()
    for key, index in selected.items():
        for child, _ in packages[key][index].get("requires", ()):
            graph.add(child, key)
    try:
        graph.prepare()
        return False
    except graphlib.CycleError as exc:
        return add_cycle_cut(metadata, packages, exc.args[1])


def add_cycle_cut(metadata, packages, cycle):
    """Cut a path only if every edge is present in the current domains."""
    sources = []
    for parent, child in zip(cycle, cycle[1:]):
        candidates = [
            candidate
            for candidate in packages.get(parent, ())
            if any(name == child for name, _ in candidate.get("requires", ()))
        ]
        if not candidates:
            return False
        sources.append(candidates)

    # One edge must be absent. Each active edge rules out its own position
    # as the witness; this also works in the PubGrub explanation replay.
    if cycle not in metadata.cycle_paths:
        metadata.cycle_paths.append(cycle)
    cut = f"@cycle:{len(metadata.cuts)}"
    metadata.cuts[cut] = "dependency cycle: " + " -> ".join(cycle)
    positions = range(len(sources))
    packages[cut] = [{"id": i, "requires": []} for i in positions]
    for i, candidates in enumerate(sources):
        allowed = [j for j in positions if j != i]
        for candidate in candidates:
            candidate["requires"].append((cut, allowed))
    return True


def unification_problem(metadata, selected, nodes=None):
    """Check root and sibling build sets, including their link/run/test closures."""
    if metadata.recipes and metadata.recipes.compiler_slots:
        if metadata.partial and any(
            selected[f"@input:{i}"] for i in range(len(metadata.original_roots))
        ):
            raise Unsupported("partial coverage cannot reserve both compiler slots")
        if "builtin.gcc" in metadata.recipes.compiler_slots:
            problem = metadata.gcc_bound_problem(selected)
            if problem:
                return problem
    elif metadata.partial and metadata.compiler_requests:
        for i, request in enumerate(metadata.original_roots):
            proxy = f"@input:{i}"
            if selected[proxy]:
                continue
            key, _ = metadata.choices[proxy, 0]
            index = selected[key]
            if metadata.domains[key][index].concrete:
                # The input proxy already checked the artifact's historical compiler.
                continue
            for edge in request.edges_to_dependencies():
                languages = {
                    rule.spec.name
                    for rule in metadata.rules[key, index]
                    if rule.spec.name in (*LANGUAGES, "fortran")
                    and metadata.compiler_for(key, rule.spec.name, index) == edge.spec.name
                }
                if not languages or not languages.issuperset(edge.virtuals):
                    return f"{request}: inactive compiler language", {proxy: [0], key: [index]}
                compiler = CLANG if edge.spec.name == "llvm" else "builtin.gcc"
                domain = metadata.domains[compiler]
                if not domain[selected[compiler]].satisfies(edge.spec):
                    # A deferred input must not constrain another root or a reused build.
                    return f"{request}: incompatible compiler", {
                        proxy: [0],
                        key: [j for j, s in enumerate(metadata.domains[key]) if not s.concrete],
                        compiler: [j for j, s in enumerate(domain) if not s.satisfies(edge.spec)],
                    }
    build_sets: Dict[int, Dict[str, Tuple[str, Tuple[str, ...]]]] = {}
    for parent, value in selected.items():
        edges = metadata.edges.get((parent, value), {})
        group = f"@build-set:{parent}:{value}"
        prefix = (group,) if group in selected else ()
        pending: List[Tuple[str, str, Tuple[str, ...]]] = [
            (parent, child, prefix)
            for child, flags in edges.items()
            if parent == "root" or flags & dt.BUILD
        ]
        if parent == "root" and metadata.partial:
            pending = [
                (key, metadata.choices[key, 0][0], ())
                for key, choice in selected.items()
                if key.startswith("@input:") and choice == 0
            ]
        if not pending:
            continue
        seen = build_sets.setdefault(selected[group], {}) if group in selected else {}
        while pending:
            source, child, path = pending.pop()
            index = selected[source]
            path += (source,)
            if child in metadata.proxies:
                path += (child,)
                child, _ = metadata.proxies[child][selected[child]]
            route = metadata.routes.get((source, index, child))
            if route:
                path += (route,)
                slot, _ = metadata.choices[route, selected[route]]
            else:
                slot = child
            if child == CLANG:
                child = "builtin.llvm"
            if child in seen:
                other, previous = seen[child]
                if other == slot:
                    continue
                return (
                    f"{parent}: incompatible {child} slots in one build environment",
                    {key: [selected[key]] for key in previous + path},
                )
            seen[child] = (slot, path)
            children = metadata.edges.get((slot, selected[slot]), {})
            pending.extend(
                (slot, name, path) for name, flag in children.items() if flag & NON_BUILD
            )
        if not metadata.recipes:
            continue
        if metadata.runtime_bounds and "builtin.gcc-runtime" in seen:
            runtime, previous = seen["builtin.gcc-runtime"]
            domain = metadata.domains[runtime]
            for slot, path in seen.values():
                bound = metadata.runtime_bounds.get((slot, selected[slot]))
                if bound is not None and domain[selected[runtime]].version < bound:
                    if (
                        metadata.partial
                        and metadata.compiler_requests
                        and CLANG in metadata.externals
                        and not metadata.recipes.shared_families
                    ):
                        # A fresh sibling can use Clang and avoid introducing a
                        # GCC runtime into this build set. Rebuild candidate IDs.
                        metadata.recipes.shared_families = ("gcc", "llvm")
                        metadata.recipes.cached.clear()
                        metadata.recipes.matches_cache.clear()
                        metadata.recipes.rules_cache.clear()
                        raise DomainChanged
                    keys = {k: [selected[k]] for k in previous + path + (slot,)}
                    keys[runtime] = [i for i, s in enumerate(domain) if s.version < bound]
                    return f"{parent}: reused {slot} requires gcc-runtime@{bound}:", keys
        if parent == "root" and metadata.compiler_exceptions is not None and nodes is None:
            metadata.unmix_clients(seen, selected)
        for child, (slot, path) in seen.items():
            if metadata.domains[slot][selected[slot]].concrete:
                continue
            for when, constraint in metadata.recipes.cross_conflicts.get(child, ()):
                target = f"{metadata.packages[child].namespace}.{constraint.name}"
                if target not in seen:
                    continue
                other, previous = seen[target]
                participants = ((slot, when), (other, constraint))
                if not all(
                    (nodes[k] if nodes else metadata.domains[k][selected[k]]).satisfies(pred)
                    for k, pred in participants
                ):
                    continue
                keys = {key: [selected[key]] for key in previous + path}
                for k, pred in participants:
                    if k not in keys:
                        keys[k] = [
                            i for i, s in enumerate(metadata.domains[k]) if s.satisfies(pred)
                        ]
                return f"{parent}: {child} conflicts({constraint}) when {when}", keys
    return None


def cut_unification(metadata, packages, selected):
    problem = unification_problem(metadata, selected)
    if not problem:
        return False
    message, keys = problem
    cut = f"@unify:{len(metadata.cuts)}"
    metadata.cuts[cut] = message
    packages[cut] = [{"id": i, "requires": []} for i in range(len(keys))]
    for i, (key, indices) in enumerate(keys.items()):
        allowed = [j for j in range(len(keys)) if j != i]
        for index in indices:
            candidate = packages[key][index]
            if "requires" not in candidate:
                candidate["requires"] = []
                metadata.incomplete.add((key, index))
            candidate["requires"].append((cut, allowed))
    return True


def propagate_scopes(metadata, packages, offsets):
    """Mirror selected paths, not every syntactically reachable recipe edge."""
    domains = [
        key
        for key in packages
        if key in metadata.domains or key.startswith(("@route:", "@target:"))
    ]
    for position, scope in enumerate(metadata.scopes):
        if not scope:
            continue
        prefix = f"@scope:{position}:"
        if prefix not in offsets:
            source = f"@input:{position}" if metadata.partial else "root"
            child = metadata.domain(metadata.roots[position])
            allowed = list(range(len(packages[child])))
            packages[source][0]["requires"].append((prefix + child, allowed))
            offsets[prefix] = []
        for key in domains:
            shadow = prefix + key
            if shadow in packages:
                continue
            offsets[shadow] = [0] * len(packages[key])
            packages[shadow] = []
            for i in range(len(packages[key])):
                valid = key not in metadata.packages or metadata.accepts(key, i, scope)
                packages[shadow].append({"id": i, "requires": [(key, [i] if valid else [])]})
                if valid and key in metadata.packages:
                    for name, values in scope.items():
                        for value in values:
                            sources = metadata.imposed.setdefault((key, (name, value)), set())
                            sources.add((shadow, i))
        for key in domains:
            shadow = prefix + key
            for i, candidate in enumerate(packages[key]):
                edges = candidate.get("requires", ())
                for child, allowed in edges[offsets[shadow][i] :]:
                    if prefix + child in packages:
                        packages[shadow][i]["requires"].append((prefix + child, allowed))
                offsets[shadow][i] = len(edges)


def reachable_discounts(metadata, unseen, groups):
    """Overapproximate reachable directives, merging duplicate slots by recipe name."""
    targets = [(metadata.packages[child].name, variant) for _, _, child, variant, _ in groups]
    all_targets = set(targets)
    reachable = {}
    paths = {}
    direct = {}
    for key, pkg in metadata.packages.items():
        reachable.setdefault(pkg.name, set())
        if key in metadata.externals:
            continue
        mask = metadata.cache.deptypes(pkg.name)
        for i, node in enumerate(metadata.domains[key]):
            edges = {"gcc"} if pkg.name == "gcc-runtime" else set()
            discounts = set()
            for when, deps in pkg.dependencies.items():
                if not node.satisfies(when, deps=False):
                    continue
                for dep in deps.values():
                    if not dep.depflag & mask:
                        continue
                    child = dep.spec.name
                    if child == "mpi":
                        edges.update(metadata.providers)
                    else:
                        edges.add(metadata.virtuals.get(child, child))
                    if child in (*LANGUAGES, "fortran"):
                        edges.update(
                            ("compiler-wrapper", "gcc-runtime", metadata.virtuals["libc"])
                        )
                    if child == "fortran":
                        for capability in ("fortran-rt", "libgfortran"):
                            edges.add(metadata.virtuals.get(capability, capability))
                    for name, variant in dep.spec.variants.items():
                        discounts.update((child, (name, v)) for v in variant.values)
            direct[key, i] = discounts, edges
            reachable[pkg.name].update(discounts & all_targets)
            paths.setdefault(pkg.name, set()).update(edges)

    # Unknown domains can introduce arbitrary new paths. Iterate to a fixed
    # point because the union of alternative recipes need not be acyclic.
    changed = True
    while changed:
        changed = False
        for parent, edges in paths.items():
            before = len(reachable[parent])
            for child in edges:
                reachable[parent].update(reachable.get(child, all_targets))
            changed |= before != len(reachable[parent])
    sources = {}
    for candidate in unseen:
        if candidate not in direct:
            possible = all_targets
        else:
            possible, edges = direct[candidate]
            for child in edges:
                possible.update(reachable.get(child, all_targets))
        for target in possible & all_targets:
            sources.setdefault(target, []).append(candidate)
    return [sources.get(target, []) for target in targets]


def hidden_imposers(
    encoding, packages, prices, roles, variants, cost, incomplete, metadata=None, groups=None
):
    """Bound the benefit of any as-yet unseen directives in the current domains."""
    unseen = [
        (key, i)
        for key, domain in packages.items()
        for i, candidate in enumerate(domain)
        if "requires" not in candidate or (key, i) in incomplete
    ]
    if not unseen or not any(cost[level] for level, *_ in variants):
        return []
    discounts = (
        reachable_discounts(metadata, unseen, groups)
        if metadata is not None and not metadata.scoped
        else [unseen] * len(variants)
    )
    if not any(discounts):
        return []
    if sum(map(len, discounts)) > 1_000_000:
        raise Unsupported("variant verification exceeds the small-graph budget")
    optimistic = [
        (level, name, ids, sources + extra, weight)
        for (level, name, ids, sources, weight), extra in zip(variants, discounts)
    ]
    bound = encoding.maxsat(
        packages, prices, price_roles=roles, variant_prices=optimistic, lazy_cycle_checks=True
    )
    if bound["status"] != "optimal" or bound["cost"] > cost:
        raise RuntimeError("invalid optimistic variant bound")
    if bound["cost"] == cost:
        return []
    pending = [(k, i) for k, i in unseen if bound["selected"].get(k) == i]
    if not pending:
        raise RuntimeError("variant bound improved without an unexplored selection")
    return pending


def share_compiler_slots(
    metadata, packages, key, index, requires, objectives, preferences, edge_costs
):
    """Price active providers once per language, then group compatible build clients."""
    families = metadata.recipes.shared_families
    active = {}
    for rule in metadata.rules.get((key, index), ()):
        language = rule.spec.name
        if language not in LANGUAGES:
            continue
        slot = f"@language:{language}"
        if slot not in packages:
            choices = packages[slot] = [{"id": i, "requires": []} for i in range(len(families))]
            for i, family in enumerate(families):
                if family != metadata.virtuals[language]:
                    preferences[slot, i] = 1
            if metadata.max_dupes(language) > 1:
                choices.append({"id": len(families), "requires": []})
                objectives[-3][slot, len(families)] = 1
                preferences[slot, len(families)] = 1
        family = metadata.compiler_for(key, language, index)
        active[language] = family
        allowed = [families.index(family)]
        if metadata.max_dupes(language) > 1:
            allowed.append(len(families))
        requires.append((slot, allowed))
        metadata.origins[key, index, slot] = [f"{rule.origin} via {family}"]

    if not metadata.limits:
        return
    children = metadata.edges.get((key, index), {})
    if key == CLANG or (key == "builtin.llvm" and CLANG not in children):
        # An external Clang building LLVM itself is a self-build requirement,
        # not an extra package in concretize.lp's duplicate objective.
        roles = "@llvm-roles"
        if roles not in packages:
            packages[roles] = [{"id": i, "requires": []} for i in range(3)]
            objectives[-3][roles, 2] = 1
        requires.append((roles, [int(key == CLANG), 2]))
        metadata.origins[key, index, roles] = [f"{key}: LLVM compiler and library roles"]

    if not any(flags & dt.BUILD for flags in children.values()):
        return
    # Like build_set_id in concretize.lp, charge once per parent, not per
    # language or duplicated tool. Other collisions are cut in unification_problem.
    group = f"@build-set:{key}:{index}"
    sets: List[dict] = []
    nondefault = any(family != metadata.virtuals[lang] for lang, family in active.items())
    for number in range(4):
        members = []
        for language, family in active.items():
            slot = f"@language:{number}:{language}"
            if slot not in packages:
                packages[slot] = [{"id": i, "requires": []} for i in range(len(families))]
            members.append((slot, [families.index(family)]))
            metadata.origins[group, number, slot] = [f"{key}: {language} via {family}"]
        sets.append({"id": number, "requires": members})
        if number:
            objectives[-2][group, number] = number
        if nondefault:
            edge_costs[group, number] = 1
    packages[group] = sets
    requires.append((group, list(range(len(sets)))))
    metadata.origins[key, index, group] = [f"{key}: shared build environment"]


def guard_compiler_ties(metadata, packages, selected, variant_prices):
    """An equal-cost host compiler need not be the one clingo would select."""
    for key in ("builtin.gcc", CLANG):
        if key not in selected:
            continue
        domain = metadata.domains[key]
        choice = selected[key]
        compiler = domain[choice]
        peers = {
            i
            for i, spec in enumerate(domain)
            if spec.version == compiler.version and spec.dag_hash() != compiler.dag_hash()
        }
        if not peers:
            continue
        # Respect hard pins and the language requirements of the selected clients.
        for parent, index in selected.items():
            for child, allowed in packages[parent][index]["requires"]:
                if child == key:
                    peers.intersection_update(allowed)
        if not peers:
            continue
        # Use the worker's actual charges, keeping missing defaults on a separate level.
        costs: List[Dict[int, int]] = [{} for _ in domain]
        for level, name, ids, sources, weight in variant_prices:
            if name != key or any(selected.get(k) == i for k, i in sources):
                continue
            for i in ids:
                costs[i][level] = costs[i].get(level, 0) + weight
        policy_cost = metadata.cache.policy_cost
        if any(
            costs[i] == costs[choice] and policy_cost(domain[i]) == policy_cost(compiler)
            for i in peers
        ):
            raise Unsupported(f"{key}: ambiguous same-version compiler installations")


def exchange_snapshots(metadata, *, engine, encoding, worker, explain):
    """Optimize a lower bound, then reveal the selected candidates' missing edges."""
    packages: Dict[str, List[dict]] = {"root": [{"id": 0}]}
    objectives: List[Dict[Tuple[str, int], int]] = [
        dict() for _ in range(4 if metadata.recipes else 1)
    ]
    root_slots = set()
    price_roles = {}
    variant_groups = {}
    source_count = 0
    scope_offsets = {}
    inputs_by_key: Dict[str, Dict[str, Spec]] = {}
    builds: Dict[Tuple[str, int], int] = {}
    price_builds = (
        metadata.partial
        or metadata.inventory
        or metadata.cache.package_rules
        or metadata.cache.virtual_preferences
        or metadata.cache.default_rules
    )
    family_costs: Dict[Tuple[str, int], int] = {}
    compiler_edges: Dict[Tuple[str, int], int] = {}
    shared = metadata.recipes and metadata.recipes.shared_families
    if metadata.inventory:
        packages["@building"] = [{"id": i, "requires": []} for i in (0, 1)]
    installed: List[Dict[Tuple[str, int], int]] = [{}, {}, {}, {}]
    missing_defaults = (
        {id(group[level]): {} for group in (objectives, installed) for level in (1, 3)}
        if metadata.recipes
        else {}
    )
    if metadata.limits:
        objectives.extend(({}, {}, {}))
    guard_ties: Dict[Tuple[str, int], int] = {}
    requirement_costs: Dict[Tuple[str, int], int] = {}
    external_ties: Dict[Tuple[str, int], int] = {}
    target_costs: Dict[Tuple[str, int], int] = {}
    runtime_costs: Dict[Tuple[str, int], int] = {}
    built_mismatches: Dict[Tuple[str, int], int] = {}
    reused_mismatches: Dict[Tuple[str, int], int] = {}
    has_externals = any(s.external for group in metadata.inventory.values() for s in group)
    price_targets = metadata.recipes and (metadata.inventory or len(metadata.recipes.targets) > 1)
    skipped = {}
    if metadata.partial:
        # A witness prevents a zero-progress optimum when every remaining input fails.
        packages["@progress"] = []
        for i in range(len(metadata.roots)):
            proxy = f"@input:{i}"
            skipped[proxy, 1] = 1
            packages["@progress"].append({"id": i, "requires": [(proxy, [0])]})
            metadata.origins["@progress", i, proxy] = [f"solve input {i}"]
        metadata.origins["root", 0, "@progress"] = ["at least one input must be solved"]
    pending = [("root", 0)]
    # A restart can interrupt expansion before even the first snapshot.
    pending_cycles = metadata.cycle_paths.copy()
    rounds: List[dict] = []
    sent: Dict[str, List[int]] = {}
    recorder = trace.active.get() if worker is not None else None
    while True:
        changed = False
        if recorder is not None and pending:
            recorder.maxsat_frontier(pending)
        for key, index in pending:
            start = time.perf_counter()
            try:
                reply = metadata.expand(key, index)
            except DomainChanged:
                # Collect other new requests in this frontier before restarting.
                changed = True
                continue
            finally:
                metadata.expansion_s += time.perf_counter() - start
            if key == "root":
                # Equal-price repairs can impose different dependency variants for free.
                if engine != "pubgrub" and metadata.recipes and metadata.recipes.ambiguous_guard:
                    raise Unsupported(metadata.recipes.ambiguous_guard)
                if metadata.partial:
                    for (proxy, _), request in zip(skipped, metadata.roots):
                        target, _ = metadata.choices[proxy, 0]
                        inputs_by_key.setdefault(metadata.root_slot(target), {})[proxy] = request
                else:
                    root_slots = {metadata.root_slot(k) for k, _ in reply["requires"]}
            for child, ids in reply["domains"].items():
                packages[child] = [{"id": i} for i in ids]
                if metadata.recipes:
                    # After a restart, replay previously learned rules on unchanged
                    # domains in this frontier, not in another sequence of solves.
                    cached = metadata.recipes.rules_cache.get(child, {})
                    pending.extend((child, i) for i in cached)
                # All proxy edges are known. Revealing them together avoids a
                # zero-cost trial for each otherwise unexpanded provider or slot.
                if child in metadata.proxies:
                    virtual = child.partition(":")[2]
                    preferred = metadata.cache.virtual_preferences.get(virtual)
                    for entry, (provider, candidate) in zip(
                        packages[child], metadata.proxies[child]
                    ):
                        entry["requires"] = [(provider, [candidate])]
                        name = metadata.packages[provider].name
                        if preferred and name != preferred:
                            requirement_costs[child, entry["id"]] = 1
                        elif virtual in metadata.cache.virtual_providers:
                            rank = metadata.providers.index(name)
                            if rank:
                                requirement_costs[child, entry["id"]] = rank
                elif child.startswith(("@compiler:", "@input:")):
                    for entry in packages[child]:
                        choice = metadata.choices.get((child, entry["id"]))
                        entry["requires"] = [(choice[0], sorted(choice[1]))] if choice else []
                elif child.startswith("@route:"):
                    for entry in packages[child]:
                        slot, allowed = metadata.choices[child, entry["id"]]
                        entry["requires"] = [(slot, sorted(allowed))]
                        penalty, number = metadata.route_costs[child, entry["id"]]
                        # Prefer grouping build clients before breaking ties by release.
                        if number and not shared:
                            objectives[-2][child, entry["id"]] = number
                        if penalty:
                            objectives[-1][child, entry["id"]] = penalty
                else:
                    pkg = metadata.packages[child]
                    recipe_key = pkg.fullname
                    if price_targets and child not in metadata.externals:
                        for i, candidate in enumerate(metadata.domains[child]):
                            weight = metadata.recipes.target_rank[candidate.architecture.target]
                            if weight:
                                runtime = child == "builtin.gcc-runtime"
                                costs_by_target = runtime_costs if runtime else target_costs
                                costs_by_target[child, i] = weight
                    compiler = metadata.slots.get(child, child) in ("builtin.gcc", CLANG)
                    if metadata.recipes and (compiler or recipe_key in metadata.recipes.costs):
                        inputs = inputs_by_key.get(child, {})
                        if inputs:
                            root_key, dep_key = f"@root:{child}", f"@dep:{child}"
                            price_roles[child] = (root_key, dep_key, list(inputs))
                            levels = [(0, root_key), (2, dep_key)]
                        else:
                            levels = [(0 if child in root_slots else 2, child)]
                        versions = None
                        if compiler:
                            metadata.recipes.variant_defaults(pkg)
                            versions = metadata.recipes.compiler_versions(
                                pkg, metadata.domains[child]
                            )
                            costs = ()
                        else:
                            costs = metadata.recipes.costs[recipe_key]
                        if has_externals and not compiler:
                            externals = sorted(
                                (s.dag_hash(), i)
                                for i, s in enumerate(metadata.domains[child])
                                if s.external
                            )
                            for rank, (_, i) in enumerate(externals):
                                if rank:
                                    external_ties[child, i] = rank
                        for i, candidate in enumerate(metadata.domains[child]):
                            family = metadata.recipes.families.get((child, i))
                            if not shared and family and family != metadata.virtuals["c"]:
                                family_costs[child, i] = 1
                            fresh = i < len(costs)
                            penalties = objectives if fresh else installed
                            if fresh:
                                rank = costs[i][0]
                                changes = metadata.recipes.changed_variants[recipe_key, i]
                            else:
                                rank, changes = metadata.recipes.candidate_cost(
                                    pkg, candidate, versions=versions
                                )
                            for level, name in levels:
                                if rank:
                                    penalties[level][name, i] = rank
                                for variant, weight, missing in changes:
                                    if variant[1] in metadata.propagated.get(variant[0], ()):
                                        continue
                                    priority = penalties[level + 1]
                                    if missing:
                                        priority = missing_defaults[id(priority)]
                                    group = (id(priority), name, child, variant, weight)
                                    variant_groups.setdefault(group, []).append(i)
                            if not fresh:
                                continue
                            n = sum(metadata.recipes.guards[recipe_key, i].values())
                            # Preserve default dependency guards on ties, including
                            # in partial rounds where the choice can be reused later.
                            for guard in metadata.recipes.optional_guards.get(recipe_key, ()):
                                n += not candidate.satisfies(guard)
                            if n:
                                guard_ties[child, i] = n
                        if price_builds:
                            builds.update({(child, i): 1 for i in range(len(costs))})
                    elif child != "builtin.gcc-runtime":
                        # The runtime's matching compiler already carries its version cost.
                        objectives[0].update({(child, i): i for i in ids if i})
                    if child in metadata.slots:
                        objectives[-3].update({(child, i): 1 for i in ids})
                if child in metadata.packages and metadata.cache.package_rules:
                    for i, spec in enumerate(metadata.domains[child]):
                        cost = metadata.cache.policy_cost(spec)
                        if cost:
                            requirement_costs[child, i] = cost
            requires = reply["requires"]
            if price_targets and key in metadata.packages and reply["unavailable"] is None:
                parent = metadata.domains[key][index].architecture.target
                for position, (child, allowed) in enumerate(requires):
                    flags = metadata.edges[key, index].get(child, dt.NONE)
                    if not flags & NON_BUILD or child in ("builtin.gcc-runtime", "builtin.glibc"):
                        continue
                    groups = [[], [], []]
                    for i in allowed:
                        node = metadata.domains[child][i]
                        mismatch = node.architecture.target != parent
                        groups[1 + int(node.concrete) if mismatch else 0].append(i)
                    if not groups[1] and not groups[2]:
                        continue
                    # Only the selected parent pays, once per link/run child.
                    proxy = f"@target:{key}:{index}:{child}"
                    entries = []
                    for group, ids in enumerate(groups):
                        if not ids:
                            continue
                        choice = len(entries)
                        entries.append({"id": choice, "requires": [(child, ids)]})
                        if group:
                            penalties = built_mismatches if group == 1 else reused_mismatches
                            penalties[proxy, choice] = 1
                    packages[proxy] = entries
                    origins = metadata.origins[key, index, child]
                    metadata.origins[key, index, proxy] = origins
                    for entry in entries:
                        metadata.origins[proxy, entry["id"], child] = origins
                    requires[position] = (proxy, list(range(len(entries))))
            if shared and key != "root" and reply["unavailable"] is None:
                share_compiler_slots(
                    metadata,
                    packages,
                    key,
                    index,
                    requires,
                    objectives,
                    family_costs,
                    compiler_edges,
                )
            if key == "root" and metadata.partial:
                requires.append(("@progress", list(range(len(metadata.roots)))))
            if metadata.inventory and (key, index) in builds:
                requires.append(("@building", [1]))
            if reply["unavailable"] is not None:
                packages.setdefault("@rejected", [])
                requires = [("@rejected", [])]
                for name, i in metadata.rejected:
                    if name == key and i != index and "requires" not in packages[key][i]:
                        packages[key][i]["requires"] = requires.copy()
            packages[key][index].setdefault("requires", []).extend(requires)
            metadata.incomplete.discard((key, index))

        if changed:
            raise DomainChanged
        if recorder is not None:
            recorder.event(
                "maxsat.prepare-request",
                expanded=len(metadata.requests),
                domains=len(metadata.domains),
            )
        if metadata.scoped:
            propagate_scopes(metadata, packages, scope_offsets)
        if pending and pending_cycles:
            # A missing edge can appear later. Keep checking every selection
            # even after rebuilding a cut: new candidates can add the same edge.
            waiting = []
            for cycle in pending_cycles:
                if not add_cycle_cut(metadata, packages, cycle):
                    waiting.append(cycle)
            pending_cycles = waiting
        if engine == "pubgrub":
            result = encoding.solve(packages, measure=True, lazy_cycle_checks=True)
        else:
            prices = objectives
            if price_builds and not metadata.inventory:
                prices = [*objectives[:4], builds, *objectives[4:]]
            if metadata.inventory:
                prices = [
                    *objectives[:4],
                    builds,
                    *objectives[4:],
                    *installed[:2],
                    metadata.compiler_prices,
                    *installed[2:],
                ]
            elif metadata.recipes:
                # Even a fresh solve can use concrete host compilers. Keep the
                # levels stable before the first compiler domain is discovered.
                prices = [*prices, *installed]
            if metadata.recipes and metadata.recipes.family_choices and not shared:
                prices = [*prices[:2], family_costs, *prices[2:]]
            if (
                metadata.cache.package_rules
                or metadata.cache.virtual_providers
                or metadata.cache.virtual_preferences
                or metadata.cache.default_rules
            ):
                prices = [requirement_costs, *prices]
            if metadata.partial:
                prices = [skipped, *prices]
            if price_targets:
                order = [built_mismatches, target_costs]
                if metadata.cache.target_first:
                    order.reverse()
                prices = [*prices, *order, reused_mismatches, runtime_costs]
            if has_externals:
                prices = [*prices, external_ties]
            if shared:
                prices = [*prices, compiler_edges]
            if metadata.recipes:
                # Keep levels stable across frames, including empty missing-default levels.
                expanded = []
                for price in prices:
                    if price is objectives[2] or price is installed[2]:
                        continue
                    expanded.append(price)
                    # Only roots rank releases before non-default variants. For
                    # dependencies, release weight falls between the variant levels.
                    if price is objectives[3]:
                        expanded.append(objectives[2])
                    elif price is installed[3]:
                        expanded.append(installed[2])
                    if id(price) in missing_defaults:
                        expanded.append(missing_defaults[id(price)])
                    if shared and price is installed[1]:
                        expanded.append(family_costs)
                prices = expanded
            priorities = {id(price): i for i, price in enumerate(prices)}
            variant_prices = [
                (
                    priorities[level],
                    name,
                    ids,
                    sorted(metadata.imposed.get((child, variant), ())),
                    weight,
                )
                for (level, name, child, variant, weight), ids in variant_groups.items()
            ]
            result = encoding.maxsat(
                packages,
                [*prices, guard_ties] if metadata.recipes else prices,
                worker=worker,
                price_roles=price_roles,
                variant_prices=variant_prices,
                lazy_cycle_checks=True,
                sent=sent if worker else None,
            )
            if (
                metadata.cache.virtual_preferences
                and result["status"] == "optimal"
                and result["cost"][priorities[id(requirement_costs)]]
            ):
                raise Unsupported("nonzero virtual preference penalty in the bounded domain")
            for field in metadata.worker_s:
                metadata.worker_s[field] += result[field]
            for i, level in enumerate(result["levels"]):
                if len(metadata.levels) == i:
                    metadata.levels.append({"seconds": 0.0, "calls": 0, "retained": 0})
                for field in metadata.levels[i]:
                    metadata.levels[i][field] += level[field]
        metadata.ipc_bytes += result["request_bytes"] + result["response_bytes"]
        metadata.rounds += 1
        # Newly revealed imposing edges can remove an earlier variant charge.
        count = sum(map(len, metadata.imposed.values()))
        if (
            rounds
            and result["status"] == "optimal"
            and count == source_count
            and result["cost"] < rounds[-1]["cost"]
        ):
            raise RuntimeError("relaxed optimum decreased after adding dependencies")
        source_count = count
        rounds.append(
            {
                "expanded": len(pending),
                "cost": result.get("cost"),
                "sat_calls": result.get("sat_calls"),
                "optimize_s": result.get("optimize_s"),
                "peak_rss_kib": result["peak_rss_kib"],
            }
        )
        recipes = metadata.recipes
        if (
            recipes
            and not recipes.full_targets
            and any(r.architecture and r.architecture.target for r in metadata.roots)
            and (
                result["status"] == "unsat"
                or (metadata.partial and any(result["selected"][proxy] for proxy, _ in skipped))
            )
        ):
            recipes.expand_targets()
        if result["status"] == "unsat":
            if not explain:
                # The factory needs clingo's full-domain verdict and diagnostic.
                raise Unsupported("no solution in the restricted MaxSAT domains")
            # Independently verify the relaxed contradiction and recover
            # rule origins using PubGrub's existing derivation reporter.
            proof = result
            if engine != "pubgrub":
                replay = time.perf_counter()
                proof = encoding.solve(packages, measure=True, lazy_cycle_checks=True)
                metadata.worker_s["replay_s"] = time.perf_counter() - replay
                if proof["status"] != "unsat":
                    raise RuntimeError("PubGrub did not confirm the MaxSAT conflict")
                metadata.ipc_bytes += proof["request_bytes"] + proof["response_bytes"]
            return {
                "status": "unsat",
                "diagnostic": proof["diagnostic"],
                "causes": proof["causes"],
                "expanded": metadata.requests,
                "rounds": rounds,
                "explanation_engine": "pubgrub",
            }
        selected = result["selected"]
        if cut_cycle(metadata, packages, selected):
            pending = []
            continue
        pending = [
            (key, index)
            for key, index in selected.items()
            if "requires" not in packages[key][index] or (key, index) in metadata.incomplete
        ]
        if not pending and not cut_unification(metadata, packages, selected):
            if recipes and recipes.imposer_guards:
                # Do not infer a discount from a possibly deferred request.
                # Check the actual selected edge, coverage and fresh root charge.
                deferred = any(selected[proxy] for proxy, _ in skipped)
                root_charge = result["cost"][priorities[id(objectives[1])]]
                for (parent, child, variant), reason in recipes.imposer_guards.items():
                    sources = metadata.imposed.get((child, variant), ())
                    if deferred or root_charge or (parent, selected.get(parent)) not in sources:
                        raise Unsupported(f"unproven partial variant choice: {reason}")
            if engine == "maxsat-verify" and metadata.recipes:
                pending = hidden_imposers(
                    encoding,
                    packages,
                    [*prices, guard_ties],
                    price_roles,
                    variant_prices,
                    result["cost"],
                    metadata.incomplete,
                    metadata,
                    variant_groups,
                )
                if pending:
                    continue
            if recipes and engine != "pubgrub":
                guard_compiler_ties(metadata, packages, selected, variant_prices)
            break
    return {
        "status": "sat",
        "selected": selected,
        "expanded": metadata.requests,
        "rounds": rounds,
        "rank_cost": sum(result["cost"]) if engine != "pubgrub" else None,
        "objective_costs": result.get("cost"),
    }


def independent_results(indexed):
    results = {}
    for index, result in indexed:
        if result["status"] != "sat":
            return dict(result, failed_index=index)
        results[index] = result
    return {"status": "sat", "results": [results[i] for i in range(len(results))]}


def resolve(
    roots,
    providers=None,
    toolchain=None,
    *,
    engine="pubgrub",
    duplicates="none",
    reuse=False,
    specs_factory=None,
    cache=None,
    unify=True,
):
    start = time.perf_counter()
    if unify == "when_possible":
        if engine not in ("maxsat", "maxsat-cold", "maxsat-factored", "maxsat-verify"):
            return {"status": "unsupported", "diagnostic": "when_possible requires MaxSAT"}
        remaining = list(range(len(roots)))
        cache = RecipeCache()
        inventory = {}
        passes = []
        hashes = {}
        while remaining:
            result = solve_round(
                [roots[i] for i in remaining],
                providers,
                toolchain,
                engine,
                duplicates,
                reuse if not passes else False,
                specs_factory,
                cache,
                inventory,
            )
            if result["status"] != "sat":
                return dict(
                    result, passes=passes, remaining=remaining, wall_s=time.perf_counter() - start
                )
            indices = [remaining[i] for i in result.pop("solved")]
            if not indices:
                raise RuntimeError("round solved no inputs")
            hashes.update(zip(indices, result["roots"]))
            passes.append(dict(result, indices=indices))
            remaining = [i for i in remaining if i not in hashes]
        return dict(
            status="sat",
            passes=passes,
            roots=[hashes[i] for i in range(len(roots))],
            wall_s=time.perf_counter() - start,
        )
    if not unify:
        cache = cache or RecipeCache()

        def independent(root):
            result = resolve(
                [root],
                providers,
                toolchain,
                engine=engine,
                duplicates=duplicates,
                reuse=reuse,
                specs_factory=specs_factory,
                cache=cache,
            )
            result["root"] = str(Spec(root))
            return result

        batch = independent_results((i, independent(root)) for i, root in enumerate(roots))
        batch["wall_s"] = time.perf_counter() - start
        return batch
    return solve_round(
        roots, providers, toolchain, engine, duplicates, reuse, specs_factory, cache
    )


def _locked_root_conflict(metadata, roots):
    """Compare one Boolean edit with a direct hash imposed by a concrete input literal."""
    cache = metadata.cache
    config = cache.context.config
    if (
        metadata.partial
        or len(roots) != 2
        or len(metadata.root_pins) != 1
        or config.get("concretizer:unify") is not True
        or config.get("concretizer:splice:explicit")
        or config.get("concretizer:splice:automatic")
        or cache.tests
        or cache.package_rules
        or cache.default_rules
        or cache.virtual_providers
        or cache.version_preferences
        or cache.variant_preferences
    ):
        return None

    (i,) = metadata.root_pins
    parent, request = roots[i], roots[1 - i]
    edges = parent.edges_to_dependencies(request.name)
    if len(edges) != 1 or not request.variants:
        return None
    edge = edges[0]
    if (
        not edge.depflag & (dt.LINK | dt.RUN)
        or edge.virtuals
        or edge.when != spack.spec.EMPTY_SPEC
        or edge.propagation != PropagationPolicy.NONE
    ):
        return None

    repo = metadata.repo
    pin = edge.spec
    name, wanted = next(iter(request.variants.items()))
    actual = pin.variants.get(name)
    if (
        len(request.variants) != 1
        or wanted.type != spack.variant.VariantType.BOOL
        or actual is None
        or actual.type != spack.variant.VariantType.BOOL
        or actual.values == wanted.values
        or request.external
        or not metadata._plain_variant(repo.get_pkg_class(request.fullname), wanted)
        # Compare the original request, before Metadata strips compiler and other constraints.
        or request != Spec(f"{request.name}{wanted}")
    ):
        return None

    # Let stock validate the entire input, including old nodes not used in the proof.
    policy = metadata.recipes.policy
    if policy.disallowed(request) or cache.nonbuildable.intersection((parent.name, pin.name)):
        raise Unsupported("package policy on a locked edit")
    for nodes in parent.index().values():
        node = nodes[0]
        if (
            len(nodes) != 1
            or not node.concrete
            or node.spliced
            or node.namespace != "builtin"
            or any(node.compiler_flags.values())
            or not repo.exists(node.name)
            or repo.is_virtual(node.name)
            or policy.disallowed(node)
        ):
            raise Unsupported(f"unverified retained dependency: {node.name}")
    for node in (parent, pin):
        endpoint = repo.get_pkg_class(node.fullname)
        if (
            node.external
            or node.name in ("gcc", "llvm", "gcc-runtime", "glibc", "compiler-wrapper")
            or metadata.max_dupes(node.name) != 1
            or node.provided_virtuals
            or endpoint.provided
            or {"compiler", "runtime", "build-tools"}.intersection(getattr(endpoint, "tags", ()))
        ):
            return None
    inputs = ", ".join(f"`{s}`" for s in roots)
    types = "/".join(dt.flag_to_tuple(edge.depflag))
    return (
        f"failed to concretize {inputs} for the following reasons:\n"
        f"       1. '{request.name}' is already concrete, and does not satisfy '{wanted}'\n"
        f"          '{request}' was requested explicitly, but retained root '{parent}'\n"
        f"          pins '{pin.name}{actual}' ({pin}) on its {types} edge"
    )


def solve_round(
    roots,
    providers,
    toolchain,
    engine,
    duplicates,
    reuse,
    specs_factory,
    cache,
    inventory=None,
    *,
    seed_versions=None,
    sparse=False,
    native=False,
    timeout=0,
):
    start = time.perf_counter()
    if engine == "maxsat-target-first":
        if inventory is not None:
            raise ValueError("target-first requires unified solves")
        cache = copy.copy(cache) if cache else RecipeCache()
        cache.target_first = True
        engine = "maxsat-factored"
    if engine == "maxsat-sparse":
        sparse = True
        engine = "maxsat"
    if engine == "maxsat-factored":
        engine = "maxsat"
        relaxed = [Spec(root) for root in roots]
        if not any(r.concrete for r in relaxed) and any(
            r.architecture and r.architecture.target for r in relaxed
        ):
            for request in relaxed:
                request.architecture = None
            narrowed = copy.copy(cache) if cache else RecipeCache()
            narrowed.version_filter = {}
            args = (providers, toolchain, engine, duplicates, reuse, specs_factory)

            # Never publish seed or rejected-round closures into later rounds.
            def snapshot():
                if inventory is None:
                    return None
                return {key: list(group) for key, group in inventory.items()}

            attempt = solve_round(
                relaxed,
                *args,
                copy.copy(narrowed),
                snapshot(),
                seed_versions=narrowed.version_filter,
            )
            if attempt["status"] == "sat":
                seed_s = attempt["wall_s"]
                attempt = solve_round(roots, *args, narrowed, snapshot())
                if attempt["status"] == "sat" and (
                    inventory is None or len(attempt["solved"]) == len(roots)
                ):
                    attempt["seed_s"] = seed_s
                    attempt["wall_s"] = time.perf_counter() - start
                    return attempt
            # Restricted failure or incomplete coverage needs an unrestricted retry.
            result = solve_round(roots, *args, cache, inventory)
            result["fallback"] = (
                "partial coverage" if attempt["status"] == "sat" else attempt["status"]
            )
            result["wall_s"] = time.perf_counter() - start
            return result
    metadata = None
    deadline = None
    try:
        retained = {
            i: root
            for i, root in enumerate(roots)
            if (native or inventory is not None) and isinstance(root, Spec) and root.concrete
        }
        requests = [retained[i].name if i in retained else root for i, root in enumerate(roots)]
        if native and not cache.externals:
            cache.read_package_rules()
        metadata = Metadata(requests, providers, toolchain, cache, partial=inventory is not None)
        if native:
            for root in roots:
                metadata.validate_root_variants(root)
            metadata.validate_input_versions(roots)
        context = metadata.cache.context
        config = context.config
        if metadata.dependency_requests and (
            reuse is not False or retained or config.get("concretizer:splice:explicit")
        ):
            raise Unsupported("dependency constraints require fresh, unspliced recipes")
        virtual_roots = metadata.native_virtual_roots() if native else {}
        if metadata.cache.virtual_preferences and (
            reuse is not False
            or retained
            or inventory is not None
            or config.get("concretizer:unify") is not True
            or len(roots) != 1
            or metadata.cache.tests
            or metadata.compiler_requests
            or metadata.dependency_requests
            or any(metadata.scopes)
            or metadata.roots[0].architecture
            or metadata.compiler_exceptions is not None
            or config.get("concretizer:splice:explicit")
            or any(e.get("target") for e in config.get("packages", {}).values())
        ):
            raise Unsupported("virtual preference requires a fresh unified consumer")
        if metadata.recipes:
            metadata.recipes.sparse = sparse
        if inventory is not None:
            metadata.inventory = inventory
            if native and cache.previous_round:
                # ASP offers the entire last deployment, including its build
                # compilers, even if only a parent passed the original selector.
                previous = list(spack.traverse.traverse_nodes(cache.previous_round))
                metadata.check_compiler_inventory(previous, include_store=False)
                metadata.add_inventory(previous, from_round=True)
        if retained:
            if metadata.requires_fresh_builds:
                raise Unsupported("compiler policy with retained concrete roots")
            metadata.root_pins = {i: spec.dag_hash() for i, spec in retained.items()}
            # Keep the locked non-build closure, but do not expose historical build
            # tools as new reuse candidates outside the configured selector.
            metadata.add_inventory(
                spack.traverse.traverse_nodes(
                    list(retained.values()), deptype=NON_BUILD if native else "all"
                )
            )
        if duplicates == "minimal":
            metadata.limits = config.get("concretizer:duplicates:max_dupes", {})
        elif duplicates != "none":
            raise Unsupported(f"duplicate strategy: {duplicates}")
        if (
            metadata.recipes
            and metadata.compiler_requests
            and metadata.compiler_exceptions is None
            and engine != "pubgrub"
        ):
            # An unpinned client may avoid a second virtual slot or build set
            # by using a requested compiler instead of the site default.
            families = {metadata.virtuals[lang] for lang in LANGUAGES}
            for edges in metadata.compiler_requests.values():
                families.update(compiler_families(edges))
            if len(families) > 1:
                if (
                    families != {"gcc", "llvm"}
                    or metadata.virtuals["c"] != metadata.virtuals["cxx"]
                ):
                    raise Unsupported("unsupported C/C++ compiler family preferences")
                metadata.recipes.shared_families = tuple(sorted(families))
        inventory_start = time.perf_counter()
        if native and not cache.externals:
            # Filter against the original requests, before stripping compiler
            # constraints or replacing retained roots with their package names.
            trace.event("maxsat.inventory", retained=len(retained))
            selected = cache.selector.reusable_specs(roots, policy=metadata.recipes.policy)
            trace.event("maxsat.check-inputs", reusable=len(selected))
            # ASP also extracts all concrete input nodes, not just non-build pins.
            pinned = spack.traverse.traverse_nodes(list(retained.values()))
            metadata.check_compiler_inventory(
                itertools.chain(selected, pinned), include_store=True
            )
            if not virtual_roots and not cache.virtual_preferences:
                conflict = (
                    _locked_root_conflict(metadata, roots)
                    if retained
                    else metadata.proven_root_conflict(selected)
                )
                if conflict:
                    return {"status": "proven_conflict", "diagnostic": conflict}
                metadata.add_inventory(selected)
            externals = [s for s in selected if s.external]
            metadata.externals.update(host_toolchain(context, externals=externals))
            if virtual_roots or cache.virtual_preferences:
                host = {s.dag_hash() for group in metadata.externals.values() for s in group}
                if any(s.dag_hash() not in host for s in selected):
                    if cache.virtual_preferences:
                        raise Unsupported("reuse can change a virtual preference")
                    raise Unsupported("reuse can change the virtual root provider")
        elif not native and (
            reuse
            or (
                metadata.recipes
                and engine.startswith("maxsat")
                and metadata.cache.selector is None
            )
        ):
            if engine == "pubgrub":
                raise Unsupported("local reuse requires MaxSAT optimization")
            with config.override("concretizer:reuse", local_reuse(reuse, specs_factory)):
                metadata.index_reuse(specs_factory)
        if metadata.dependency_requests and metadata.inventory:
            raise Unsupported("dependency constraints with reusable or external recipes")
        if native:
            metadata.configure_compiler_slots()
        ready = time.perf_counter()
        restarts = 0
        stream = engine == "pubgrub" and not metadata.limits
        if timeout:
            deadline = time.monotonic() + timeout
        session = (
            encoding.maxsat_worker(deadline)
            if engine in ("maxsat", "maxsat-verify")
            else contextlib.nullcontext()
        )
        with session as worker:
            while True:
                if deadline is not None and time.monotonic() >= deadline:
                    raise encoding.SearchTimeout
                try:
                    if stream:
                        result = exchange(metadata)
                        if result["status"] == "sat":
                            try:
                                score, prefer = stream_preferences(metadata, result["selected"])
                                if unification_problem(metadata, result["selected"]):
                                    stream = False
                                    raise DomainChanged
                            except graphlib.CycleError:
                                # Replay through snapshots, which can retain cycle cuts.
                                stream = False
                                raise DomainChanged from None
                            if prefer:
                                trial = Metadata(roots, providers, toolchain)
                                trial.recipes = metadata.recipes
                                trial.externals = metadata.externals
                                trial.prefer = prefer
                                try:
                                    alternative = exchange(trial)
                                    if alternative["status"] == "sat":
                                        choices = alternative["selected"]
                                        cost, _ = stream_preferences(trial, choices)
                                        if cost < score and not unification_problem(
                                            trial, choices
                                        ):
                                            metadata, result, trial = trial, alternative, metadata
                                except (Unsupported, graphlib.CycleError):
                                    pass
                                finally:
                                    metadata.ipc_bytes += trial.ipc_bytes
                                    metadata.expansion_s += trial.expansion_s
                    elif engine in ("pubgrub", "maxsat", "maxsat-cold", "maxsat-verify"):
                        result = exchange_snapshots(
                            metadata,
                            engine=engine,
                            encoding=encoding,
                            worker=worker,
                            explain=not native,
                        )
                    else:
                        raise ValueError(f"unknown live engine: {engine}")
                    break
                except DomainChanged:
                    restarts += 1
                    trace.event(
                        "maxsat.restart",
                        restarts=restarts,
                        rounds=metadata.rounds,
                        expanded=len(metadata.requests),
                    )
                    previous = metadata
                    metadata = Metadata(
                        requests, providers, toolchain, previous.cache, partial=previous.partial
                    )
                    metadata.root_pins = previous.root_pins
                    metadata.recipes = previous.recipes
                    metadata.limits = previous.limits
                    metadata.inventory = previous.inventory
                    metadata.expansion_s = previous.expansion_s
                    metadata.ipc_bytes = previous.ipc_bytes
                    metadata.rounds = previous.rounds
                    metadata.worker_s = previous.worker_s
                    metadata.levels = previous.levels
                    metadata.root_conflicts = previous.root_conflicts
                    if engine != "pubgrub" and not metadata.partial:
                        # Only paths, never candidate IDs, prices or previous witnesses.
                        metadata.cycle_paths = previous.cycle_paths
        result["total_rounds"] = metadata.rounds
        if result["status"] == "unsat" and (
            metadata.requires_fresh_builds
            or CLANG in metadata.domains
            or len(metadata.compiler_requests) > 1
        ):
            raise Unsupported("restricted compiler choices cannot prove unsatisfiability")
        if engine != "pubgrub":
            result["worker_s"] = metadata.worker_s
            result["levels"] = metadata.levels
        result["restarts"] = restarts
        result["cycle_cuts"] = sum(c.startswith("@cycle:") for c in metadata.cuts)
        result["unification_cuts"] = len(metadata.cuts) - result["cycle_cuts"]
        solved = time.perf_counter()
        if seed_versions is not None and result["status"] == "sat":
            for key, index in result["selected"].items():
                if key in metadata.packages:
                    candidate = metadata.domains[key][index]
                    seed_versions.setdefault(candidate.fullname, set()).add(candidate.version)
            return {"status": "sat", "wall_s": time.perf_counter() - start}
        if result["status"] == "sat":
            if native:
                trace.event("maxsat.reconstruct", rounds=metadata.rounds, restarts=restarts)
            if virtual_roots:
                metadata.check_virtual_selection(virtual_roots, result["selected"])
            specs, result["reasons"] = metadata.reconstruct(result["selected"])
            if metadata.cache.virtual_preferences:
                metadata.check_provider_preference(result["selected"], specs)
            if metadata.partial:
                result["solved"] = [
                    i for i in range(len(roots)) if result["selected"][f"@input:{i}"] == 0
                ]
            if native:
                return {
                    "status": "sat",
                    "specs": specs,
                    "solved": result.get("solved", list(range(len(roots)))),
                    "cost": result["objective_costs"],
                    "rounds": metadata.rounds,
                    "restarts": restarts,
                    "reused_hashes": sorted(set(metadata.reused.values())),
                    "ipc_bytes": metadata.ipc_bytes,
                    "expansion_s": metadata.expansion_s,
                    "worker_s": metadata.worker_s,
                }
            result["roots"] = [s.dag_hash() for s in specs]
            result["nodes"] = {
                s.dag_hash(): {
                    "spec": label(s),
                    "external": s.external,
                    "target": str(s.target),
                    "package": s.name,
                    "version": str(s.version),
                    "variants": dict(v.yaml_entry() for v in s.variants.values()),
                    "edges": sorted(
                        (e.spec.dag_hash(), dt.flag_to_tuple(e.depflag), e.virtuals)
                        for e in s.edges_to_dependencies()
                    ),
                }
                for s in spack.traverse.traverse_nodes(specs)
            }
        else:
            if metadata.root_proof:
                result["reasons"] = metadata.root_proof
                result["diagnostic"] = "; ".join(metadata.root_proof)
                result["explanation_engine"] = "direct root contradiction"
                if metadata.build_proof:
                    result["build_conflict"] = metadata.build_proof
                    result["explanation_engine"] = "mandatory build conflict"
            else:
                result["reasons"] = metadata.explain(result["causes"])
            if metadata.recipes:
                forced, conditional = metadata.root_conflicts or ([], [])
                result["direct_conflicts"] = forced
                result["conditional_conflicts"] = conditional
        result["phase_s"] = {
            "setup": inventory_start - start,
            "expand": metadata.expansion_s,
            "rust_and_ipc": solved - ready - metadata.expansion_s,
            "reconstruct_or_explain": time.perf_counter() - solved,
        }
        if metadata.cache.selector is not None or metadata.partial:
            result["phase_s"]["inventory"] = ready - inventory_start
        if reuse or metadata.partial:
            result["eligible_hashes"] = sorted(
                spec.dag_hash()
                for specs in metadata.inventory.values()
                for spec in specs
                if not spec.external
            )
            result["reused_hashes"] = sorted(
                set(metadata.reused.values()).intersection(result["eligible_hashes"])
            )
        if metadata.partial and result["status"] == "sat" and len(result["solved"]) < len(roots):
            metadata.add_inventory(spack.traverse.traverse_nodes(specs))
        result["ipc_bytes"] = metadata.ipc_bytes
    except Unsupported as exc:
        # Python metadata expansion can outlast the worker without touching its pipes.
        if deadline is not None and time.monotonic() >= deadline:
            raise encoding.SearchTimeout from exc
        result = {"status": "unsupported", "diagnostic": str(exc)}
        if metadata:
            result["expanded"] = metadata.requests
            result["active_rules"] = [r.origin for rules in metadata.rules.values() for r in rules]
    result["wall_s"] = time.perf_counter() - start
    if metadata:
        result["domains"] = {key: len(domain) for key, domain in metadata.domains.items()}
        if metadata.recipes:
            result["profile"] = "declared-recipes"
        if MPI in metadata.domains:
            result["mpi_providers"] = metadata.providers
    return result
