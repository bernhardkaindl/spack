# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Resolve a bounded, recipe-only problem with the live PubGrub QA provider."""

import argparse
import contextlib
import itertools
import json
import pathlib
import runpy
import subprocess
import time
from typing import Dict, List, NamedTuple, Sequence, Tuple

import spack.compilers.config
import spack.compilers.libraries as libraries
import spack.context
import spack.deptypes as dt
import spack.externals
import spack.package_base
import spack.repo
import spack.spec
import spack.traverse
import spack.version
from spack.spec import Spec

BINARY = pathlib.Path(__file__).parent / "target" / "release" / "spack-pubgrub-poc"
MPI = "virtual:mpi"
LANGUAGES = ("c", "cxx")
BUILTIN_PROVIDERS = {"c": "gcc", "cxx": "gcc", "libc": "glibc", "iconv": "libiconv"}
LIMIT = 4096


class Unsupported(Exception):
    """The prototype cannot represent this problem, not evidence of a conflict."""


class Rule(NamedTuple):
    spec: Spec
    flags: dt.DepFlag
    origin: str
    guards: tuple = ()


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


def fresh_node(pkg, version):
    spec = Spec(pkg.fullname)
    spec.versions = spack.version.VersionList([version])
    spec.architecture = spack.spec.ArchSpec.default_arch()
    for flag in spack.spec.FlagMap.valid_compiler_flags():
        spec.compiler_flags[flag] = []
    return spec


def candidates(pkg, versions=None):
    # The I/O profile binds both grouped Fortran capabilities to the same runtime key.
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


def active_conflicts(pkg, spec, compiled, defer_nonlocal=False):
    """Reduce a conflict to a local rejection or an exclusion on the shared compiler."""
    for when, conflicts in pkg.conflicts.items():
        for constraint, message in conflicts:
            if defer_nonlocal and (
                when.edges_to_dependencies() or constraint.edges_to_dependencies()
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
                    raise Unsupported(f"{pkg.fullname}: non-local conflict {predicate}")
                elif not spec.satisfies(local(predicate)):
                    break
            else:
                reason = f"{label(spec)} conflicts({constraint}) when {str(when) or 'always'}"
                yield compiler, message or reason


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


class GccRuntime:
    """Recognize the GCC recipe's runtime rules for a single shared compiler."""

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
        # Every build uses the same GCC key, so the link/run upper bound holds by equality.
        if self.package != "*" or when != self.guard or constraint != f"gcc@:{self.version}":
            raise Unsupported(f"unmodeled GCC propagation: {constraint} when {when}")


def host_toolchain(repo):
    context = spack.context.default()
    arch = spack.spec.ArchSpec.default_arch()
    if arch.platform != "linux":
        raise Unsupported("expected a Linux host with external GCC and glibc")
    cache = libraries.FileCompilerCache(context.misc_cache)
    compilers = {}
    libcs = {}
    for compiler in spack.compilers.config.compilers_for_arch(
        arch, config=context.config, repo=repo
    ):
        if (
            compiler.fullname != "builtin.gcc"
            or compiler.architecture.os != arch.os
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
        external = spack.externals.external_spec(
            {"spec": str(libc), "prefix": libc.external_path}, repo=repo
        )
        libcs[external.dag_hash()] = external
        compilers[compiler.dag_hash()] = compiler
    if not compilers or len(compilers) > LIMIT or len(libcs) != 1:
        raise Unsupported("expected configured host GCC externals targeting one glibc")
    return {"builtin.gcc": list(compilers.values()), "builtin.glibc": list(libcs.values())}


class IOProfile:
    """Finite release and feature policy for the builtin parallel I/O experiment."""

    roots = {"hdf5", "netcdf-c", "netcdf-fortran", "parallel-netcdf", "h5bench", "openpmd-api"}
    releases = {"hdf5": "@1.14:", "netcdf-c": "@4.9.3:", "openmpi": "@5"}
    search_versions = {"prrte", "c-blosc2", "mpdecimal", "zfp"}
    features = {
        "hdf5": ("mpi", "hl", "shared"),
        "netcdf-c": ("mpi",),
        "openpmd-api": ("hdf5",),
        "zstd": ("programs",),
        "zlib-ng": ("new_strategies",),
    }
    providers = {
        **BUILTIN_PROVIDERS,
        "pkgconfig": "pkgconf",
        "szip": "libaec",
        "zlib-api": "zlib-ng",
        "uuid": "util-linux-uuid",
        "fortran": "gcc",
        "fortran-rt": "gcc-runtime",
        "libgfortran": "gcc-runtime",
    }

    def __init__(self, roots):
        self.guards = {}
        self.cmake = None
        # H5bench and openPMD's MGARD dependency need Python, so PRRTE can share it too.
        self.allow_python = bool(roots.intersection({"h5bench", "openpmd-api"}))

    def versions(self, pkg):
        ordered = spack.package_base.sort_by_pkg_preference(pkg.versions, pkg=pkg)
        versions = [
            v
            for v in ordered
            if not v.isdevelop()
            and (
                not pkg.needs_commit(v)
                or spack.version.is_git_commit_sha(pkg.versions[v].get("commit") or "")
            )
        ]
        if pkg.name in self.releases:
            constraint = Spec(self.releases[pkg.name]).versions
            versions = [v for v in versions if v in constraint]
        elif pkg.name not in self.search_versions:
            versions = versions[:1]
        if not versions:
            raise Unsupported(f"{pkg.fullname}: no release in the I/O profile")
        return versions

    def variants(self, pkg, node, choices):
        # Re-evaluate conditions after assigning defaults, with later definitions winning.
        for _ in range(len(pkg.variants) + 2):
            values = {}
            for when, definitions in pkg.variant_items():
                if not node.satisfies(when, deps=False):
                    continue
                edges = when.edges_to_dependencies()
                if edges:
                    if len(edges) != 1 or not edges[0].direct or edges[0].spec.name != "cmake":
                        raise Unsupported(f"{pkg.fullname}: conditional variants when {when}")
                    # This profile admits only the preferred release of CMake.
                    if self.cmake is None:
                        cmake = spack.repo.PATH.get_pkg_class("cmake")
                        self.cmake = fresh_node(cmake, self.versions(cmake)[0])
                    if not self.cmake.satisfies(edges[0].spec):
                        continue
                for name, variant in definitions.items():
                    value = variant.make_default()
                    if name in choices:
                        value = variant.make_variant(choices[name])
                    value.concrete = True
                    values[name] = value
            if dict(node.variants) == values:
                return
            node.variants.clear()
            for value in values.values():
                node.variants.set(value)
        raise Unsupported(f"{pkg.fullname}: variant defaults did not stabilize")

    def domain(self, pkg):
        if pkg.splice_specs or pkg.provided_together:
            raise Unsupported(f"{pkg.fullname}: splices or grouped provides")
        versions = self.versions(pkg)
        axes: Dict[str, Sequence] = {}
        for name in self.features.get(pkg.name, ()):
            default = pkg.variant_definitions(name)[0][1].default
            axes[name] = (default, not default)
        if pkg.name == "toml11":
            variant = pkg.variant_definitions("cxx_std")[0][1]
            axes["cxx_std"] = sorted(variant.values, key=lambda v: v != variant.default)
        guards = []
        for when in pkg.dependencies:
            edges = when.edges_to_dependencies()
            if edges and not edges[0].virtuals and not edges[0].direct:
                if any(e.spec.name not in ("hdf5", "netcdf-c") for e in edges):
                    raise Unsupported(f"{pkg.fullname}: dependency guard {when}")
                guards.append(when)
        count = len(versions) * 2 ** len(guards)
        for values in axes.values():
            count *= len(values)
        if count > LIMIT:
            raise Unsupported(f"{pkg.fullname}: I/O candidate budget exceeded")
        domain: List[Spec] = []
        for version in versions:
            for bits in itertools.product(*axes.values(), *[(False, True)] * len(guards)):
                node = fresh_node(pkg, version)
                self.variants(pkg, node, dict(zip(axes, bits)))
                if pkg.needs_commit(version):
                    pkg._resolve_git_provenance(node)
                if guards:
                    self.guards[pkg.fullname, len(domain)] = dict(zip(guards, bits[len(axes) :]))
                domain.append(node)
        return domain

    def active(self, node, when, guards):
        if not node.satisfies(when, deps=False):
            return False
        edges = when.edges_to_dependencies()
        if not edges:
            return True
        if when in guards:
            return guards[when]
        if len(edges) == 1 and edges[0].direct and edges[0].spec.name == "apple-clang":
            return False  # The only configured compiler family in this profile is GCC.
        if len(edges) == 1 and len(edges[0].virtuals) == 1:
            edge = edges[0]
            virtual = edge.virtuals[0]
            if virtual == "zlib-api" and str(edge.spec) == edge.spec.name:
                return self.providers[virtual] == edge.spec.name
        raise Unsupported(f"{node.name}: dependency guard {when}")

    def restrict(self, rules, guards):
        if not guards:
            return
        # The NetCDF-Fortran predicates all pass through its required NetCDF-C child.
        child = (
            "netcdf-c"
            if any(e.spec.name == "netcdf-c" for w in guards for e in w.edges_to_dependencies())
            else "hdf5"
        )
        for i, rule in enumerate(rules):
            if rule.spec.name == child:
                rules[i] = rule._replace(guards=tuple(guards.items()))
                return
        raise Unsupported(f"guard without required dependency: {child}")

    def matches(self, child, index, guards):
        for when, truth in guards:
            holds = True
            for edge in when.edges_to_dependencies():
                if edge.spec.name == child.name:
                    holds = holds and child.satisfies(edge.spec)
                else:
                    # NetCDF-C already encodes whether its HDF5 is parallel and static.
                    inherited = self.guards.get((child.fullname, index), {})
                    predicate = Spec(f"^{edge.spec}")
                    if predicate not in inherited:
                        raise Unsupported(f"unmodeled transitive guard {when}")
                    holds = holds and inherited[predicate]
            if holds != truth:
                return False
        return True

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
        for when, conflicts in pkg.conflicts.items():
            if node.satisfies(when):
                for constraint, message in conflicts:
                    if node.satisfies(constraint):
                        raise Unsupported(
                            message or f"{node.name}: conflicts({constraint}) when {when}"
                        )
        for when, requirements in pkg.requirements.items():
            if node.satisfies(when):
                raise Unsupported(f"{node.name}: active requirements when {when}: {requirements}")
        if any(node.satisfies(w) for _, w in pkg.extendees.values()):
            raise Unsupported(f"{node.name}: active extension")


class Metadata:
    def __init__(self, roots, providers, toolchain):
        self.repo = spack.repo.PATH
        self.roots = [local(Spec(text)) for text in roots]
        names = {s.name for s in self.roots}
        self.io = None
        if (
            names.intersection(IOProfile.roots)
            and names <= IOProfile.roots | {"mpi", "openmpi", "zlib-ng"}
            and self.repo.repo_for_pkg("hdf5").namespace == "builtin"
        ):
            self.io = IOProfile(names)
            if providers is not None and list(providers) != ["openmpi"]:
                raise Unsupported("the I/O profile requires Open MPI")
            providers = ["openmpi"]
        self.providers = list(
            dict.fromkeys(providers if providers is not None else ["multi-provider-mpi"])
        )
        self.virtuals = self.io.providers if self.io else BUILTIN_PROVIDERS
        self.c_edges = fixed_c_edges(toolchain)
        self.externals = {}
        self.packages = {}
        self.domains = {}
        self.new_domains = {}
        self.proxies = []
        self.rules = {}
        self.origins = {}
        self.rejected = {}
        self.compiler_conflicts = {}
        self.requests = []
        self.expansion_s = 0.0
        self.ipc_bytes = 0

    def domain(self, request):
        local(request)
        if not request.name:
            raise Unsupported(f"unnamed request: {request}")
        if request.name == "mpi":
            if request.variants or request.architecture or request.namespace:
                raise Unsupported(f"only MPI version constraints are supported: {request}")
            if MPI not in self.domains:
                eligible = {s.name for s in self.repo.providers_for("mpi")}
                if not self.providers:
                    raise Unsupported("no MPI provider pool configured")
                for name in self.providers:
                    if name not in eligible:
                        raise Unsupported(f"{name} is not an MPI provider")
                    key = self.domain(Spec(name))
                    for i, candidate in enumerate(self.domains[key]):
                        spack.repo.freeze_provided_virtuals([candidate], repo=self.repo)
                        if candidate.satisfies("mpi"):
                            self.proxies.append((key, i))
                            if len(self.proxies) > LIMIT:
                                raise Unsupported("MPI provider domain exceeds candidate budget")
                self.domains[MPI] = [self.domains[k][i] for k, i in self.proxies]
                self.new_domains[MPI] = list(range(len(self.proxies)))
            return MPI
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
            return key
        if any(e.spec.name == request.name for e in self.c_edges):
            raise Unsupported(f"cannot constrain fixed toolchain separately: {request}")
        if self.repo.is_virtual_safe(request.fullname):
            raise Unsupported(f"unmodeled virtual: {request}")
        pkg = self.repo.get_pkg_class(request.fullname)
        key = pkg.fullname
        if key not in self.domains:
            self.packages[key] = pkg
            if (
                key in ("builtin.gcc", "builtin.glibc", "builtin.gcc-runtime")
                and not self.externals
            ):
                self.externals = host_toolchain(self.repo)
            if key in self.externals:
                self.domains[key] = self.externals[key]
            elif key == "builtin.gcc-runtime":
                runtimes = {
                    c.version: GccRuntime(c, self.repo) for c in self.externals["builtin.gcc"]
                }
                self.domains[key] = candidates(pkg, list(runtimes))
                if self.io:
                    spack.repo.freeze_provided_virtuals(self.domains[key], repo=self.repo)
                    for runtime in self.domains[key]:
                        required = runtimes[runtime.version].fortran
                        if set(required) != {
                            "gcc-runtime",
                            "fortran-rt",
                            "libgfortran",
                        } or not all(runtime.satisfies(s) for s in required.values()):
                            raise Unsupported(f"unmodeled GCC Fortran ABI for {runtime}")
            elif self.io:
                self.domains[key] = self.io.domain(pkg)
            else:
                self.domains[key] = candidates(pkg)
            self.new_domains[key] = list(range(len(self.domains[key])))
        for name in request.variants:
            if not pkg.has_variant(name):
                raise Unsupported(f"{key}: unknown variant {name}")
            pkg.variant_definitions(name)[0][1].validate_or_raise(request.variants[name], pkg.name)
        return key

    def active_rules(self, key, index):
        if key == "root":
            return [Rule(s, dt.NONE, f"root {i}: {s}") for i, s in enumerate(self.roots)]
        pkg = self.packages[key]
        spec = self.domains[key][index]
        if key in self.externals:
            return []
        for when in pkg.deprecations:
            if spec.satisfies(local(when)):
                raise Unsupported(f"{key}: deprecation policy for {when}")
        rules = []
        guards = self.io.guards.get((key, index), {}) if self.io else {}
        for when, deps in pkg.dependencies.items():
            active = self.io.active(spec, when, guards) if self.io else spec.satisfies(local(when))
            if not active:
                continue
            for dep in deps.values():
                flags = dep.depflag & ~dt.TEST
                if flags:
                    origin = f"{label(spec)} depends_on({dep.spec})"
                    if str(when):
                        origin += f" when {when}"
                    rules.append(Rule(dep.spec, flags, origin))
        if self.io:
            if not self.io.allow_python and any(rule.spec.name == "python" for rule in rules):
                self.rejected[key, index] = f"{label(spec)} needs Python outside the I/O profile"
                return []
            self.io.restrict(rules, guards)
        languages = [r for r in rules if r.spec.name in (*LANGUAGES, "fortran")]
        compiled = bool(languages) and key.startswith("builtin.")
        for compiler, reason in active_conflicts(
            pkg, spec, compiled, defer_nonlocal=bool(self.io)
        ):
            if compiler is None:
                self.rejected[key, index] = reason
                return []
            self.compiler_conflicts.setdefault((key, index), []).append((compiler, reason))
        if compiled:
            if any(r.flags != dt.BUILD for r in languages):
                raise Unsupported(f"{key}: expected build-only compiler dependencies")
            origin = f"{label(spec)} built with GCC"
            rules.extend(
                [
                    Rule(Spec("compiler-wrapper"), dt.BUILD, f"{origin} needs compiler-wrapper"),
                    Rule(Spec("gcc-runtime"), dt.LINK, f"{origin} links gcc-runtime"),
                    Rule(Spec("libc"), dt.LINK, f"{origin} links the detected libc"),
                ]
            )
            if self.io and any(r.spec.name == "fortran" for r in languages):
                for capability in ("fortran-rt", "libgfortran"):
                    rules.append(Rule(Spec(capability), dt.LINK, f"{origin} links {capability}"))
        if key == "builtin.gcc-runtime":
            rules.append(
                Rule(
                    Spec(f"gcc@={spec.version}"), dt.BUILD, f"{label(spec)} requires matching GCC"
                )
            )
        return rules

    def expand(self, key, index):
        self.new_domains = {}
        self.requests.append((key, index))
        requires = {}
        if key == MPI:
            real, candidate = self.proxies[index]
            requires[real] = {candidate}
        else:
            rules = self.active_rules(key, index)
            self.rules[key, index] = rules
            for rule in rules:
                if rule.spec.name == "c" and self.c_edges:
                    if (
                        str(rule.spec) != "c"
                        or rule.flags != dt.BUILD
                        or not key.startswith("builtin_mock.")
                    ):
                        raise Unsupported(rule.origin)
                    continue
                if (rule.spec.name == "fortran" and not self.io) or (
                    rule.spec.name in LANGUAGES
                    and key != "root"
                    and not key.startswith("builtin.")
                ):
                    raise Unsupported(f"no fixed toolchain for {rule.origin}")
                child = self.domain(rule.spec)
                if child == key:
                    raise Unsupported(f"self dependency: {rule.origin}")
                self.origins.setdefault((key, index, child), []).append(rule.origin)
                domain = self.domains[child]
                allowed = requires.get(child, range(len(domain)))
                requires[child] = {i for i in allowed if domain[i].satisfies(rule.spec)}
                if self.io and key == "root" and not any(s.satisfies(rule.spec) for s in domain):
                    raise Unsupported(f"outside I/O release or variant policy: {rule.spec}")
                if rule.guards:
                    assert self.io is not None
                    requires[child] = {
                        i for i in requires[child] if self.io.matches(domain[i], i, rule.guards)
                    }
                if child == "builtin.gcc" and rule.spec.name in LANGUAGES:
                    for constraint, reason in self.compiler_conflicts.get((key, index), ()):
                        excluded = {i for i in requires[child] if domain[i].satisfies(constraint)}
                        if excluded:
                            requires[child] -= excluded
                            self.origins[key, index, child].append(reason)
                if not requires[child]:
                    # A custom unavailability leaf has no child key. Retain only its causes.
                    self.rejected[key, index] = "; ".join(self.origins[key, index, child])
                    break
        return {
            "domains": self.new_domains,
            "requires": [(k, sorted(ids)) for k, ids in requires.items()],
            "unavailable": self.rejected.get((key, index)),
        }

    def explain(self, causes):
        origins = []
        for key, index, child in causes:
            if key == MPI:
                provider = self.domains[key][index]
                capability = next(v for v in provider.provided_virtuals if v.name == "mpi")
                origins.append(f"{label(provider)} provides {capability}")
            elif (key, index) in self.rejected:
                origins.append(self.rejected[key, index])
            else:
                origins.extend(self.origins[key, index, child])
        return list(dict.fromkeys(origins))

    def direct_root_conflicts(self):
        """Separate forced root conflicts from rules avoidable by changing a default."""
        forced: List[dict] = []
        conditional: List[dict] = []
        for i, root in enumerate(self.roots):
            key = f"builtin.{root.name}"
            if key not in self.packages:
                continue
            candidates = [s for s in self.domains[key] if s.satisfies(root)]
            if not candidates:
                continue
            for when, deps in self.packages[key].dependencies.items():
                if when.edges_to_dependencies() or not candidates[0].satisfies(when):
                    continue
                for j, other in enumerate(self.roots):
                    dep = deps.get(other.name)
                    if i == j or dep is None or not dep.depflag & ~dt.TEST:
                        continue
                    if not other.intersects(dep.spec):
                        conflicts = (
                            forced if all(s.satisfies(when) for s in candidates) else conditional
                        )
                        conflicts.append(
                            {"root": i, "against": j, "requires": str(dep.spec), "when": str(when)}
                        )
        return forced, conditional

    def reconstruct(self, selected):
        nodes: Dict[str, Spec] = {}
        visiting, reasons = set(), []

        def visit(request):
            key = self.domain(request)
            if key == MPI:
                key, index = self.proxies[selected[MPI]]
                if selected[key] != index:
                    raise RuntimeError("provider selection disagrees with virtual")
            if key in visiting:
                raise Unsupported(f"cycle through {key}")
            if key in nodes:
                return nodes[key]
            visiting.add(key)
            index = selected[key]
            node = self.domains[key][index].copy()
            nodes[key] = node
            for rule in self.rules[key, index]:
                if rule.spec.name == "c" and self.c_edges:
                    for edge in self.c_edges:
                        node.add_dependency_edge(
                            edge.spec, depflag=edge.depflag, virtuals=edge.virtuals, direct=True
                        )
                    reasons.append(f"{rule.origin} via fixed GCC closure")
                    continue
                child = visit(rule.spec)
                virtuals = (rule.spec.name,) if rule.spec.name != child.name else ()
                node.add_dependency_edge(child, depflag=rule.flags, virtuals=virtuals, direct=True)
                reasons.append(f"{rule.origin} -> {label(child)}")
            visiting.remove(key)
            return node

        roots = [visit(s) for s in self.roots]
        spack.repo.freeze_provided_virtuals(roots, repo=self.repo)
        for root in roots:
            spack.spec._inject_patches_variant(root, repo=self.repo)
        spack.spec.assign_hashes(roots, repo=self.repo)
        for root, abstract in zip(roots, self.roots):
            if not root.satisfies(abstract):
                raise RuntimeError(f"incorrect root: {root} does not satisfy {abstract}")
        for key, node in nodes.items():
            if self.io and key not in self.externals:
                self.io.validate(self.packages[key], node)
                guards = self.io.guards.get((key, selected[key]), {})
                for when in self.packages[key].dependencies:
                    if when.edges_to_dependencies() and node.satisfies(when) != self.io.active(
                        node, when, guards
                    ):
                        raise Unsupported(f"{key}: inconsistent dependency guard {when}")
            for rule in self.rules[key, selected[key]]:
                if not any(
                    edge.spec.satisfies(rule.spec) and edge.depflag & rule.flags == rule.flags
                    for edge in node.edges_to_dependencies()
                ):
                    raise RuntimeError(f"missing dependency: {rule.origin}")
        return roots, reasons


def exchange(metadata):
    with subprocess.Popen(
        [BINARY, "--live"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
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
                reply = metadata.expand(*message["expand"])
                metadata.expansion_s += time.perf_counter() - start
                payload = json.dumps(dict(reply, protocol=1, request=number))
                metadata.ipc_bytes += len(payload.encode()) + 1
                print(payload, file=proc.stdin, flush=True)
            raise RuntimeError("provider exited without a verdict")
        finally:
            if proc.poll() is None:
                proc.terminate()


def exchange_maxsat(metadata, *, persistent):
    """Optimize a lower bound, then reveal the selected candidates' missing edges."""
    encoding = runpy.run_path(str(pathlib.Path(__file__).with_name("encoding.py")))
    packages: Dict[str, List[dict]] = {"root": [{"id": 0}]}
    prices: Dict[Tuple[str, int], int] = {}
    pending = [("root", 0)]
    rounds: List[dict] = []
    session = encoding["maxsat_worker"]() if persistent else contextlib.nullcontext()
    with session as worker:
        while pending:
            start = time.perf_counter()
            for key, index in pending:
                reply = metadata.expand(key, index)
                for child, ids in reply["domains"].items():
                    packages[child] = [{"id": i} for i in ids]
                    # The proxy refers to an already priced real provider.
                    if child != MPI:
                        prices.update({(child, i): i for i in ids if i})
                requires = reply["requires"]
                if reply["unavailable"] is not None:
                    packages.setdefault("@rejected", [])
                    requires = [("@rejected", [])]
                packages[key][index]["requires"] = requires
            metadata.expansion_s += time.perf_counter() - start

            # New domains may have new parents. Rebuild support clauses and
            # objective bounds; only the process survives between rounds.
            result = encoding["maxsat"](packages, [prices], worker=worker)
            metadata.ipc_bytes += result["request_bytes"] + result["response_bytes"]
            if rounds and result["status"] == "optimal" and result["cost"] < rounds[-1]["cost"]:
                raise RuntimeError("relaxed optimum decreased after adding dependencies")
            rounds.append(
                {
                    "expanded": len(pending),
                    "cost": result.get("cost"),
                    "sat_calls": result["sat_calls"],
                    "optimize_s": result["optimize_s"],
                    "peak_rss_kib": result["peak_rss_kib"],
                }
            )
            if result["status"] == "unsat":
                # Independently verify the relaxed contradiction and recover
                # rule origins using PubGrub's existing derivation reporter.
                proof = encoding["solve"](packages, measure=True)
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
            pending = [
                (key, index)
                for key, index in selected.items()
                if "requires" not in packages[key][index]
            ]
    return {
        "status": "sat",
        "selected": selected,
        "expanded": metadata.requests,
        "rounds": rounds,
        "rank_cost": result["cost"][0],
    }


def resolve(roots, providers=None, toolchain=None, *, engine="pubgrub"):
    start = time.perf_counter()
    metadata = None
    try:
        metadata = Metadata(roots, providers, toolchain)
        ready = time.perf_counter()
        if engine == "pubgrub":
            result = exchange(metadata)
        elif engine in ("maxsat", "maxsat-cold"):
            result = exchange_maxsat(metadata, persistent=engine == "maxsat")
        else:
            raise ValueError(f"unknown live engine: {engine}")
        solved = time.perf_counter()
        if result["status"] == "sat":
            specs, result["reasons"] = metadata.reconstruct(result["selected"])
            result["roots"] = [s.dag_hash() for s in specs]
            result["nodes"] = {
                s.dag_hash(): {
                    "spec": label(s),
                    "edges": sorted(
                        (e.spec.dag_hash(), dt.flag_to_tuple(e.depflag), e.virtuals)
                        for e in s.edges_to_dependencies()
                    ),
                }
                for s in spack.traverse.traverse_nodes(specs)
            }
        else:
            result["reasons"] = metadata.explain(result["causes"])
            if metadata.io:
                forced, conditional = metadata.direct_root_conflicts()
                result["direct_conflicts"] = forced
                result["conditional_conflicts"] = conditional
        result["phase_s"] = {
            "setup": ready - start,
            "expand": metadata.expansion_s,
            "rust_and_ipc": solved - ready - metadata.expansion_s,
            "reconstruct_or_explain": time.perf_counter() - solved,
        }
        result["ipc_bytes"] = metadata.ipc_bytes
    except Unsupported as exc:
        result = {"status": "unsupported", "diagnostic": str(exc)}
        if metadata:
            result["expanded"] = metadata.requests
            result["active_rules"] = [r.origin for rules in metadata.rules.values() for r in rules]
    result["wall_s"] = time.perf_counter() - start
    if metadata:
        result["domains"] = {key: len(domain) for key, domain in metadata.domains.items()}
        if metadata.io:
            result["profile"] = "parallel-io"
        if MPI in metadata.domains:
            result["mpi_providers"] = metadata.providers
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+")
    parser.add_argument(
        "--engine", choices=("pubgrub", "maxsat", "maxsat-cold"), default="pubgrub"
    )
    parser.add_argument("--mpi-provider", action="append", help="ordered MPI provider pool")
    parser.add_argument(
        "--c-toolchain", type=pathlib.Path, help="mock mpich2 JSON, GCC closure only"
    )
    args = parser.parse_args()
    toolchain = None
    if args.c_toolchain:
        with args.c_toolchain.open() as stream:
            toolchain = Spec.from_json(stream)
    result = resolve(args.roots, args.mpi_provider, toolchain, engine=args.engine)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
