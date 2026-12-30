# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Linux/GCC: python3 -IB share/spack/qa/pubgrub/check_offline_build.py --preflight

Use --build instead to install the native answer and run the resulting GNU Make.
Requires Landlock ABI 4+, libseccomp, a release worker and cached Spack inputs.
"""

import argparse
import ctypes
import errno
import hashlib
import multiprocessing
import os
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

QA = Path(__file__).resolve().parent
ROOT = QA.parents[3]
REQUEST = "gmake@=4.4.1~guile %gcc"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def isolate(base):
    import spack.sandbox

    # Apply to the entire run, including staging, not just the install phase.
    sandbox = spack.sandbox.get_sandbox()
    sandbox.allow_read("/")
    sandbox.allow_write(base)
    sandbox.allow_write(os.devnull)
    sandbox.apply(block_network=True)

    # Landlock covers TCP only. Deny socket creation (including UDP) and
    # asynchronous I/O rings in this process and all its descendants.
    for fd in map(int, os.listdir("/proc/self/fd")):
        try:
            mode = os.fstat(fd).st_mode
        except OSError as exc:
            if exc.errno != errno.EBADF:
                raise
            continue  # The directory's own descriptor is already closed.
        if stat.S_ISSOCK(mode):
            require(fd > 2, "socket-backed standard stream")
            os.close(fd)
    seccomp = ctypes.CDLL("libseccomp.so.2")
    seccomp.seccomp_init.restype = ctypes.c_void_p
    context = ctypes.c_void_p(seccomp.seccomp_init(0x7FFF0000))  # SCMP_ACT_ALLOW
    require(context, "cannot initialize seccomp")
    try:
        deny = 0x00050000 | errno.EPERM  # SCMP_ACT_ERRNO
        for name in (b"socket", b"io_uring_setup", b"io_uring_enter"):
            number = seccomp.seccomp_syscall_resolve_name(name)
            require(number >= 0, "unsupported seccomp syscall")
            require(not seccomp.seccomp_rule_add(context, deny, number, 0), "seccomp rule failed")
        require(not seccomp.seccomp_load(context), "cannot enforce offline mode")
    finally:
        seccomp.seccomp_release(context)
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        try:
            with socket.socket(socket.AF_INET, kind):
                raise RuntimeError("socket creation unexpectedly allowed")
        except PermissionError:
            pass


def input_home(key, default):
    xdg = Path(os.environ.get(f"XDG_{key}_HOME", Path.home() / default))
    return Path(os.environ.get(f"SPACK_{key}_HOME", xdg / "spack")).resolve()


def prepare(base):
    data = input_home("DATA", ".local/share")
    state = input_home("STATE", ".local/state")
    config = input_home("CONFIG", ".config")
    os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:2])
    os.chdir(base)
    os.environ.clear()
    os.environ.update(PATH=os.defpath, HOME=str(base / "home"), PYTHONDONTWRITEBYTECODE="1")
    for location in ("DATA", "CONFIG", "CACHE", "STATE"):
        os.environ[f"SPACK_{location}_HOME"] = str(base / location.lower())
    tempfile.tempdir = str(base / "tmp")
    os.environ.update(TMPDIR=tempfile.tempdir, TEMP=tempfile.tempdir, TMP=tempfile.tempdir)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "lib" / "spack"))
    isolate(base)
    for directory in ("home", "config", "tmp"):
        (base / directory).mkdir()
    shutil.copyfile(config / "packages.yaml", base / "config" / "packages.yaml")
    if (config / "repos.yaml").is_file():
        shutil.copyfile(config / "repos.yaml", base / "config" / "repos.yaml")
    # Import the cached extension directly: even a bootstrap DB lock is unnecessary.
    modules = list(
        state.glob("bootstrap/store/*/clingo-bootstrap-*/lib*/python*/site-packages/clingo*.so")
    )
    require(len(modules) == 1, "requires a unique cached clingo extension")
    sys.path.insert(0, str(modules[0].parent))
    return data


def cached_builtin(config, data):
    import spack.caches
    import spack.config
    import spack.repo

    lookup = spack.config.InternalConfigScope(
        "input-recipes", {"config": {"locations": {"data:": [str(data)]}}}
    )
    with config.override(lookup):
        descriptors = spack.repo.RepoDescriptors.from_config(config)
        require(set(descriptors) == {"builtin"}, "requires builtin only")
        repo = descriptors["builtin"]
        if isinstance(repo, spack.repo.RemoteRepoDescriptor):
            require(repo.fetched(), "requires cached builtin")
        repos, errors = descriptors.construct(spack.caches.misc_cache(config=config), fetch=False)
        require(not errors, "unable to open cached builtin")
        return repos.get_repo("builtin").root


def solve(config, graph):
    import spack.context
    import spack.solver.asp as asp
    import spack.solver.maxsat as maxsat
    from spack.spec import Spec

    with config.override("concretizer:solver", "clingo"):
        solver = spack.solver.create_solver(context=spack.context.default())
        (reference,) = solver.solve([Spec(REQUEST)]).specs
    with config.override("concretizer:solver", "maxsat"), patch.object(
        asp.Solver, "solve_with_stats", side_effect=AssertionError("clingo retry")
    ), patch.object(asp.Solver, "solve_in_rounds", side_effect=AssertionError("clingo retry")):
        solver = spack.solver.create_solver(context=spack.context.default())
        require(isinstance(solver, maxsat.Solver), "expected native solver")
        result, _, stats = solver.solve_with_stats([Spec(REQUEST)])
        require(solver.fallback_reason is None and stats["ipc_bytes"], "no native answer")
        (root,) = result.specs
    require(root.satisfies(REQUEST) and not root.external, "expected source gmake")
    require(root.dag_hash() == reference.dag_hash(), "different root hashes")
    require(graph([root]) == graph([reference]), "different concrete DAGs")
    return root


def seed_sources(root, base, sources):
    import spack.fetch_strategy

    for spec in root.traverse():
        if spec.external:
            require(spec.name in ("gcc", "glibc") and not spec.external_modules, "bad external")
            continue
        require(base / "store" in Path(spec.prefix).resolve().parents, "non-private prefix")
        package = spec.package
        if not package.has_code:
            require(spec.name == "gcc-runtime", "unexpected no-code dependency")
            continue
        require(spec.name in ("gmake", "compiler-wrapper"), "unexpected build dependency")
        (stage,) = package.stage  # No remote patches or resources for this case.
        require(base / "stage" in Path(stage.path).resolve().parents, "non-private stage")
        require(stage.checksum and not stage.mirrors, "unsafe source settings")
        require(
            isinstance(stage.default_fetcher, spack.fetch_strategy.URLFetchStrategy),
            "not an archive",
        )
        digest = package.versions[spec.version].get("sha256")
        require(digest and stage.default_fetcher.digest == digest, "missing recipe SHA-256")
        relative = Path(stage.mirror_layout.path)
        source = sources / relative
        require(
            sources in source.resolve().parents and source.is_file(), f"missing cached {spec.name}"
        )
        cache = Path(stage.download_cache.root)
        require(cache.resolve() == base / "sources", "non-private cache")
        archive = cache / relative
        require(cache in archive.resolve().parents, "invalid cache layout")
        archive.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, archive)
        require(
            hashlib.sha256(archive.read_bytes()).hexdigest() == digest, f"bad cached {spec.name}"
        )


def install(root, store, expected):
    import spack.fetch_strategy
    import spack.installer
    import spack.installer.ui
    import spack.solver
    import spack.stage

    generate = spack.stage.Stage._generate_fetchers

    def cache_only(stage, mirror_only=False):
        (fetcher,) = generate(stage, mirror_only=True)
        require(isinstance(fetcher, spack.fetch_strategy.CacheURLFetchStrategy), "non-cache fetch")
        yield fetcher

    # Linux fork workers inherit this additional guard against URL/search retries.
    with patch.object(spack.stage.Stage, "_generate_fetchers", cache_only), patch.object(
        spack.solver, "create_solver", side_effect=AssertionError("unexpected solve")
    ):
        installer = spack.installer.PackageInstaller(
            [root.package],
            store=store,
            explicit=True,
            root_policy="source_only",
            dependencies_policy="source_only",
            fail_fast=True,
            concurrent_packages=1,
            ui=spack.installer.ui.InstallerUI(),
        )
        require(not installer.fake and not installer.has_mirrors, "unsafe installer settings")
        require(1 <= installer.jobs <= 2, "unexpected job count")
        require(set(installer.build_graph.nodes) == set(expected), "unexpected install plan")
        installer.install()


def smoke(store, graph, expected):
    (installed,) = store.db.query_local(explicit=True)
    require(graph([installed]) == expected, "installed graph mismatch")
    store.layout.ensure_installed(installed)
    make = Path(installed.prefix) / "bin" / "make"
    require(Path(store.root) in make.resolve().parents, "non-private executable")
    require(make.is_file() and make.resolve() == make, "expected installed make executable")
    version = subprocess.check_output([make, "--version"], text=True, timeout=10)
    require(version.splitlines()[0] == "GNU Make 4.4.1", "wrong GNU Make version")
    result = subprocess.check_output(
        [make, "-s", "-j1", "-f", "-"],
        input="all:\n\t@echo '$(MAKE_VERSION) $@'\n",
        text=True,
        timeout=10,
    )
    require(result == "4.4.1 all\n", "installed make did not execute the target")


def run(base, build):
    data = prepare(base)
    import spack.compilers.config
    import spack.config
    import spack.modules
    import spack.repo
    import spack.solver.compat
    import spack.store
    from spack.active_environment import active_environment

    config = spack.config.CONFIG
    settings = {
        "repos:": {"builtin": cached_builtin(config, data)},
        "bootstrap": {"enable": False, "sources:": []},
        "mirrors:": {},
        "upstreams:": {},
        "config": {
            "build_stage:": [str(base / "stage")],
            "source_cache": str(base / "sources"),
            "misc_cache": str(base / "misc"),
            "checksum": True,
            "build_jobs": 2,
        },
        "concretizer": {
            "reuse": False,
            "duplicates": {"strategy": "minimal"},
            "concretization_cache": {"enable": False},
        },
    }
    scope = spack.config.InternalConfigScope("offline-build", settings)
    with config.override(scope), spack.modules.disable_modules():
        require(active_environment() is None, "unexpected active environment")
        require(not config.get("mirrors") and not config.get("upstreams"), "non-local inputs")
        require(base in Path(spack.config.reports_path()).resolve().parents, "non-private reports")
        require(spack.solver.compat.clingo().__version__ == "5.5.0", "requires clingo 5.5.0")
        compilers = spack.compilers.config.all_compilers(
            config, repo=spack.repo.PATH, init_config=False
        )
        require(any(c.name == "gcc" for c in compilers), "requires configured GCC")
        graph = runpy.run_path(str(QA / "baseline.py"))["graph"]
        tree = base / "store"
        with spack.store.use_store(tree) as store:
            require(Path(store.root).resolve() == tree and not store.db.query_local(), "not fresh")
            root = solve(config, graph)
            seed_sources(root, base, data / "downloads")
            print("PASS: clingo 5.5.0 and native MaxSAT agree; sources verified", flush=True)
            if not build:
                return
            expected = graph([root])
            install(root, store, expected)
        with spack.store.use_store(tree) as store:
            smoke(store, graph, expected)
            print("PASS: source install, database reload and GNU Make runtime")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--build", action="store_true")
    args = parser.parse_args()
    require(sys.platform == "linux" and os.geteuid() != 0, "requires unprivileged Linux")
    multiprocessing.set_start_method("fork")
    # The parent must remain able to remove the sandbox itself.
    with tempfile.TemporaryDirectory(dir=ROOT) as directory:
        child = multiprocessing.Process(target=run, args=(Path(directory), args.build))
        child.start()
        child.join()
        sys.exit(child.exitcode)
