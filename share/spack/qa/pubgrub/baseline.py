# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Run one solver trial in a fresh `spack python` process. Emit one JSON record."""

import argparse
import contextlib
import functools
import json
import multiprocessing
import pathlib
import platform
import resource
import subprocess
import sys
import tempfile
import time
from typing import Callable, Dict, List
from unittest.mock import patch

import spack
import spack.concretize
import spack.config
import spack.context
import spack.deptypes as dt
import spack.package_base
import spack.package_prefs
import spack.repo
import spack.solver
import spack.solver.asp as asp
import spack.solver.compat
import spack.solver.input_analysis
import spack.spec
import spack.spec_filter
import spack.subprocess_context
import spack.traverse
from spack.solver.maxsat import adapter as live
from spack.solver.maxsat import encoding

# Nested CPU workloads. Change only HDF5's MPI setting for the conflict twin.
ROOTS = """
hdf5+mpi netcdf-c+mpi petsc trilinos slepc hypre mfem sundials adios2 amrex
netcdf-fortran parallel-netcdf superlu superlu-dist suite-sparse fftw netlib-scalapack
kokkos kokkos-kernels ginkgo boost conduit axom raja umpire caliper zfp py-numpy py-scipy py-h5py
arborx argobots blt camp chai fmt spdlog libpressio sz3 mgard
openpmd-api h5bench mpifileutils zstd lz4 libpng libtiff libxml2 libyaml yaml-cpp
gsl gmp mpfr mpc eigen openblas swig cmake ninja bison
flex ccache gdb valgrind git python py-matplotlib py-pandas py-cython py-pip
py-pybind11 py-setuptools py-mpi4py py-netcdf4 py-petsc4py py-sympy py-numba py-scikit-learn
py-jupyterlab py-pyyaml py-xarray py-dask py-distributed py-pytest py-ipython py-seaborn
py-pillow py-requests py-cffi py-packaging py-sphinx py-sqlalchemy py-flask py-tqdm py-psutil
py-pygments adios papi libceed heffte
""".split()


class FrozenInventory:
    def __init__(self, path):
        self.path = path
        self.load_s = 0.0

    @functools.cached_property
    def specs(self):
        start = time.perf_counter()
        with self.path.open() as stream:
            specs = tuple(spack.spec.Spec.from_dict(entry) for entry in json.load(stream))
        self.load_s = time.perf_counter() - start
        return specs

    def __call__(self, is_usable, configuration):
        return [spack.spec_filter.SpecFilter(lambda: list(self.specs), is_usable)]


def route(solver):
    """Distinguish an actual native result from a clingo retry, even on UNSAT."""
    if not isinstance(solver, spack.solver.maxsat.Solver):
        return {"backend": "clingo"}
    if solver.fallback_reason is not None:
        return {"backend": "clingo", "fallback_reason": solver.fallback_reason}
    return {"backend": "maxsat"}


def eligible_hashes(specs):
    return {s.dag_hash() for s in specs if not s.external and s.name != "gcc-runtime"}


class TrialDriver(asp.PyclingoDriver):
    """Keep the phase timer even when Spack raises instead of returning a Result."""

    inventory_start: float

    def attach(self, solver):
        solver.driver = self
        self.eligible = set()
        if not isinstance(solver, spack.solver.maxsat.Solver):
            return

        # Capture the inventory offered to the solver, not just the subset
        # retained by its domain filters. Do not call the selector twice.
        self.native_steps = []
        select = solver.selector.reusable_specs
        run_round = solver._run_round

        def select_and_record(*args, **kwargs):
            selected = select(*args, **kwargs)
            self.eligible = eligible_hashes(selected)
            return selected

        def run_and_record(specs, cache, *args, **kwargs):
            if cache.previous_round:
                nodes = spack.traverse.traverse_nodes(cache.previous_round)
                self.eligible.update(eligible_hashes(nodes))
            model = run_round(specs, cache, *args, **kwargs)
            if model["status"] == "sat":
                self.native_steps.append(
                    dict(
                        eligible_hashes=sorted(self.eligible),
                        reused_hashes=sorted(self.eligible.intersection(model["reused_hashes"])),
                        rounds=model["rounds"],
                        restarts=model["restarts"],
                        worker_s=model["worker_s"],
                        expansion_s=model["expansion_s"],
                        ipc_bytes=model["ipc_bytes"],
                    )
                )
            return model

        solver.selector.reusable_specs = select_and_record
        solver._run_round = run_and_record

    def decisions(self, solver, step=0):
        if route(solver)["backend"] == "maxsat":
            return self.native_steps[step]
        return dict(eligible_hashes=sorted(self.eligible), reused_hashes=sorted(self.reused))

    def solve(self, setup, specs, reuse=None, *args, **kwargs):
        self.inventory_s = time.perf_counter() - self.inventory_start
        self.eligible = eligible_hashes(reuse or ())
        return super().solve(setup, specs, reuse, *args, **kwargs)

    def _run_clingo(self, specs, setup, problem_str, control_file_paths, timer):
        self.timer = timer
        self.possible_packages = len(setup.pkgs)
        self.asp_bytes = len(problem_str.encode())
        start = time.perf_counter()
        try:
            answer = super()._run_clingo(specs, setup, problem_str, control_file_paths, timer)
            # Rebuilding can produce the identical DAG hash. Inspect actual hash decisions.
            self.reused = {
                args[1]
                for name, args in answer.attrs
                if name == "hash" and args[1] in self.eligible
            }
            return answer
        finally:
            self.clingo_wall = time.perf_counter() - start


def graph(concrete):
    return {
        s.dag_hash(): {
            "spec": str(s),
            "external": s.external,
            "target": str(s.target),
            "package": s.name,
            "version": str(s.version),
            "variants": dict(v.yaml_entry() for v in s.variants.values()),
            "edges": sorted(
                (e.spec.dag_hash(), int(e.depflag), e.virtuals) for e in s.edges_to_dependencies()
            ),
        }
        for s in spack.traverse.traverse_nodes(concrete)
    }


def measure(roots, factory=None):
    context = spack.context.default()
    driver = TrialDriver()
    start = time.perf_counter()
    cpu = time.process_time()
    specs = [spack.spec.Spec(root) for root in roots]
    spack.concretize.ensure_compilers_in_configuration()
    driver.inventory_start = time.perf_counter()
    solver = spack.solver.create_solver(context=context, specs_factory=factory)
    driver.attach(solver)
    record: dict
    try:
        # Sampling RSS can miss a short-lived worker, including one that fails.
        with patch.object(encoding, "_worker_process", wraps=encoding._worker_process) as worker:
            result = solver.solve(specs)
            concrete = result.specs
    except asp.UnsatisfiableSpecError as error:
        if driver.control is None and route(solver)["backend"] == "clingo":
            raise
        # Spack reports solver timeouts using the same exception as a conflict.
        message = str(error)
        status = "timeout" if message.startswith("Spack is taking more than") else "unsat"
        record = {"status": status, "diagnostic": message}
    else:
        record = {"status": "sat"}
    record["wall_s"] = time.perf_counter() - start
    record["cpu_s"] = time.process_time() - cpu
    record["worker_starts"] = worker.call_count
    record["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    record.update(route(solver))
    if record["status"] == "sat":
        record.update(driver.decisions(solver))
        record["cost"] = min(result.answers)[0]
        record["root_hashes"] = [s.dag_hash() for s in concrete]
        record["nodes"] = graph(concrete)
    else:
        record["eligible_hashes"] = sorted(driver.eligible)
    if record["backend"] == "maxsat":
        return record
    driver.timer.stop()
    record["phase_s"] = {p: driver.timer.duration(p) for p in driver.timer.phases}
    record["phase_s"]["inventory"] = driver.inventory_s
    record["possible_packages"] = driver.possible_packages
    record["asp_bytes"] = driver.asp_bytes
    if record["status"] == "unsat":
        # Includes best-model inspection and the secondary error-causation solve.
        record["diagnostic_s"] = driver.clingo_wall - sum(
            record["phase_s"][name] for name in ("load", "ground", "solve")
        )
    if record["status"] != "timeout":
        stats = driver.control.statistics
        record["search"] = {
            key: int(stats["solving"]["solvers"][key]) for key in ("choices", "conflicts")
        }
        record["models"] = int(stats["summary"]["models"]["enumerated"])
    return record


def measure_rounds(roots, factory):
    start = time.perf_counter()
    spack.concretize.ensure_compilers_in_configuration()
    specs = [spack.spec.Spec(root) for root in roots]
    solver = spack.solver.create_solver(context=spack.context.default(), specs_factory=factory)
    driver = TrialDriver()
    driver.inventory_start = start
    driver.attach(solver)
    remaining = list(range(len(specs)))
    passes = []
    record = {"status": "sat", "passes": passes}
    try:
        for result in solver.solve_in_rounds(specs):
            solved = result.specs_by_input
            indices = [i for i in remaining if specs[i] in solved]
            if not indices:
                raise RuntimeError("clingo made no progress")
            concrete = [solved[specs[i]] for i in indices]
            passes.append(
                dict(
                    status="sat",
                    indices=indices,
                    nodes=graph(concrete),
                    root_hashes=[s.dag_hash() for s in concrete],
                    **driver.decisions(solver, len(passes)),
                )
            )
            remaining = [i for i in remaining if specs[i] not in solved]
    except asp.UnsatisfiableSpecError as error:
        message = str(error)
        status = "timeout" if message.startswith("Spack is taking more than") else "unsat"
        record.update(
            status=status,
            diagnostic=message,
            remaining=remaining,
            eligible_hashes=sorted(driver.eligible),
        )
    record.update(route(solver))
    record["wall_s"] = time.perf_counter() - start
    return record


def measure_live(roots, engine, reuse=False, factory=None, unify=True):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter()
    cpu = time.process_time()
    spack.concretize.ensure_compilers_in_configuration()
    ready = time.perf_counter()
    strategy = spack.config.CONFIG.get("concretizer:duplicates:strategy")
    record = live.resolve(
        roots, engine=engine, duplicates=strategy, reuse=reuse, specs_factory=factory, unify=unify
    )
    record["wall_s"] = time.perf_counter() - start
    record["cpu_s"] = time.process_time() - cpu
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    record["child_cpu_s"] = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    record["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if "phase_s" in record:
        record["phase_s"]["compiler_check"] = ready - start
    normalize_live(record)
    return record


def normalize_live(record):
    if "passes" in record:
        for step in record["passes"]:
            normalize_live(step)
        return
    if record["status"] == "sat":
        record["root_hashes"] = record.pop("roots")
        for node in record["nodes"].values():
            node["edges"] = sorted(
                (child, int(dt.canonicalize(flags)), virtuals)
                for child, flags, virtuals in node["edges"]
            )


class SeparateDriver(TrialDriver):
    """Report decisions that Spack's pool does not return with the concrete spec."""

    def __init__(self, directory):
        super().__init__()
        self.directory = directory
        self.inventory_start = time.perf_counter()

    def attach(self, solver):
        super().attach(solver)
        solve = solver.solve

        def solve_and_report(specs, **kwargs):
            try:
                result = solve(specs, **kwargs)
            except asp.UnsatisfiableSpecError as error:
                self.report(
                    specs, diagnostic=str(error), eligible_hashes=sorted(self.eligible),
                    **route(solver),
                )
                raise
            self.report(specs, **route(solver), **self.decisions(solver))
            return result

        solver.solve = solve_and_report

    def report(self, specs, **fields):
        with tempfile.NamedTemporaryFile(mode="w", dir=self.directory, delete=False) as stream:
            json.dump(dict(root=str(specs[0]), **fields), stream)
        # Another worker can fail and cause the pool to terminate during a write.
        path = pathlib.Path(stream.name)
        path.rename(path.with_suffix(".json"))


def separate_factory(roots, factory):
    specs = [spack.spec.Spec(root) for root in roots]
    create = spack.solver.create_solver
    with tempfile.TemporaryDirectory() as directory:

        def solver(*, context, specs_factory=None):
            instance = create(context=context, specs_factory=factory)
            SeparateDriver(directory).attach(instance)
            return instance

        # Use the production dispatcher, including its pool lifetime and input ordering.
        with patch.object(spack.solver, "create_solver", solver):
            try:
                concrete = spack.concretize.concretize_spec_pairs([(s, None) for s in specs])
            except (asp.UnsatisfiableSpecError, RuntimeError) as error:
                # The pool wraps worker exceptions in RuntimeError. Only a typed
                # driver failure with this exact message is a solver verdict.
                for path in pathlib.Path(directory).glob("*.json"):
                    trace = json.loads(path.read_text())
                    if trace.get("diagnostic") == str(error):
                        status = (
                            "timeout"
                            if str(error).startswith("Spack is taking more than")
                            else "unsat"
                        )
                        return dict(
                            trace,
                            status=status,
                            failed_index=list(map(str, specs)).index(trace["root"]),
                        )
                raise
        traces: Dict[str, List[dict]] = {}
        for path in pathlib.Path(directory).glob("*.json"):
            trace = json.loads(path.read_text())
            traces.setdefault(trace["root"], []).append(trace)
        results = []
        if len(specs) != len(concrete):
            raise RuntimeError("incomplete independent solver result")
        for abstract, spec in zip(specs, concrete):
            if not spec.satisfies(abstract):
                raise RuntimeError(f"incorrect root: {spec} does not satisfy {abstract}")
            trace = traces[str(abstract)].pop()
            results.append(
                dict(trace, status="sat", root_hashes=[spec.dag_hash()], nodes=graph([spec]))
            )
        return {"status": "sat", "results": results}


solve_root: Callable[[List[str]], dict]


def init_worker(marshaler, solve):
    global solve_root
    marshaler.restore()
    solve_root = solve


def separate_task(item):
    index, root = item
    result = solve_root([root])
    normalize_live(result)
    result["root"] = str(spack.spec.Spec(root))
    if result["status"] == "sat":
        for field in ("expanded", "rounds", "domains", "reasons"):
            del result[field]
    return index, result


def separate_live(roots, engine, reuse, factory, jobs):
    _ = spack.repo.PATH.provider_index
    spack.concretize.ensure_compilers_in_configuration()
    solve = functools.partial(
        live.resolve,
        engine=engine,
        duplicates=spack.config.CONFIG.get("concretizer:duplicates:strategy"),
        reuse=reuse,
        specs_factory=factory,
        cache=live.RecipeCache(),
    )
    state = spack.subprocess_context.GlobalStateMarshaler(serialize_env=True)
    with multiprocessing.Pool(jobs, initializer=init_worker, initargs=(state, solve)) as pool:
        return live.independent_results(pool.imap_unordered(separate_task, enumerate(roots)))


def measure_separately(roots, engine, reuse, factory, jobs):
    start = time.perf_counter()
    if factory:
        _ = factory.specs  # One snapshot inherited by all forked workers.
    if engine in ("clingo", "maxsat-factory"):
        record = separate_factory(roots, factory)
    else:
        record = separate_live(roots, engine, reuse, factory, jobs)
    record["wall_s"] = time.perf_counter() - start
    record["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return record


def annotate_quality(record):
    """Rank concrete selections independently of either optimizer's cost vector."""
    context = spack.context.default()
    analysis = spack.solver.input_analysis.NoStaticAnalysis(
        configuration=context.config, repo=context.repo
    )
    preference = spack.package_prefs.target_sort_key(context.config)
    targets = analysis.candidate_targets()
    targets.sort(key=lambda t: preference(spack.spec.Spec(f"target={t}")))
    ranks = {str(t): i for i, t in enumerate(targets)}
    versions = {}
    for step in record.get("passes", [record]):
        nodes = step["nodes"]
        runtime = set()
        pending = list(step["root_hashes"])
        while pending:
            key = pending.pop()
            if key in runtime:
                continue
            runtime.add(key)
            pending.extend(
                h for h, flags, _ in nodes[key]["edges"] if flags & (dt.LINK | dt.RUN)
            )
        for key, node in nodes.items():
            node["runtime"] = key in runtime
        for node in nodes.values():
            name = node["package"]
            if name not in versions:
                pkg = context.repo.get_pkg_class(name)
                order = spack.package_base.sort_by_pkg_preference(pkg.versions, pkg=pkg)
                versions[name] = {str(v): i for i, v in enumerate(order)}
            node["version_rank"] = versions[name].get(node["version"])
            node["target_rank"] = ranks.get(node["target"])
            node["mismatches"] = sum(
                nodes[h]["target"] != node["target"]
                for h, flags, _ in node["edges"]
                if flags & (dt.LINK | dt.RUN)
                and nodes[h]["package"] not in ("gcc-runtime", "glibc")
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--engine",
        choices=(
            "clingo", "pubgrub", "maxsat", "maxsat-cold", "maxsat-factored",
            "maxsat-sparse", "maxsat-target-first", "maxsat-factory",
        ),
        default="clingo",
    )
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--size", type=int, choices=(10, 30, 100), default=100)
    inputs.add_argument("--roots", nargs="+", help="explicit workload instead of a prefix")
    twins = parser.add_mutually_exclusive_group()
    twins.add_argument(
        "--conflict", action="store_true", help="request serial HDF5 with MPI NetCDF"
    )
    twins.add_argument(
        "--shared-conflict",
        action="store_true",
        help="replace HDF5 with serial libSplash, conflicting with MPI NetCDF",
    )
    twins.add_argument(
        "--jupyter",
        choices=("control", "conflict"),
        help="pin JupyterLab 4.6 and add a compatible or incompatible JSON Schema root",
    )
    twins.add_argument(
        "--fftw",
        choices=("control", "quad", "exact", "split", "split-control"),
        help="pin FFTW precision for HPC100; split cases impose MPI via PFFT",
    )
    twins.add_argument("--mixed-targets", action="store_true", help="pin HDF5 to the CPU family")
    parser.add_argument("--timeout", type=int, default=120, help="clingo search limit in seconds")
    parser.add_argument("--duplicates", choices=("none", "minimal"), default="minimal")
    parser.add_argument("--reuse", choices=("false", "true", "dependencies"), default="false")
    parser.add_argument("--unify", choices=("true", "false", "when_possible"), default="true")
    parser.add_argument("--jobs", type=int, help="limit independent-root workers")
    parser.add_argument("--quality", action="store_true", help="annotate concrete choices")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--inventory", type=pathlib.Path, help="replay a frozen local store")
    source.add_argument("--buildcache", type=pathlib.Path, help="replay frozen mirror specs")
    source.add_argument("--freeze-local", action="store_true", help="emit installed specs as JSON")
    args = parser.parse_args()
    if args.engine == "maxsat-factored" and args.unify == "false":
        parser.error("factored targets require unified or round solves")
    if args.engine in ("maxsat-sparse", "maxsat-target-first") and args.unify != "true":
        parser.error("experimental target policies require unified solves")
    if args.freeze_local:
        store = spack.context.default().store
        with store.db.read_transaction():
            print(json.dumps([s.to_dict() for s in store.db.query(installed=True)]))
        return
    reuse = {"true": True, "false": False, "dependencies": "dependencies"}[args.reuse]
    factory = FrozenInventory(args.inventory) if args.inventory and reuse else None
    if args.buildcache:
        if not reuse:
            parser.error("--buildcache requires reuse")
        reuse = {"roots": reuse is True, "from": [{"type": "buildcache"}]}
    if args.roots and (args.conflict or args.shared_conflict):
        parser.error("conflict twins apply only to the baseline prefixes")
    roots = args.roots or ROOTS[: args.size]
    if args.mixed_targets:
        host = spack.spec.ArchSpec.default_arch().target
        if args.roots or host == host.family:
            parser.error("--mixed-targets needs a specialized host and the HPC prefix")
        roots[0] += f" target={host.family}"
        roots[1] += f" target={host}"
    if args.conflict:
        roots[0] = "hdf5~mpi"
    if args.shared_conflict:
        roots[0] = "libsplash~mpi"
    if args.jupyter:
        if args.roots or args.size != 100:
            parser.error("--jupyter requires the 100-root prefix")
        roots[roots.index("py-jupyterlab")] = "py-jupyterlab@4.6"
        flag = "+" if args.jupyter == "control" else "~"
        roots.append(f"py-jsonschema{flag}format-nongpl")
    if args.fftw:
        if args.roots or args.size != 100:
            parser.error("--fftw requires the 100-root prefix")
        if args.fftw == "exact":
            roots[roots.index("fftw")] = "fftw precision:=double"
            roots.append("libemos")
        elif args.fftw in ("split", "split-control"):
            precision = "quad" if args.fftw == "split" else "double,float"
            roots[roots.index("fftw")] = f"fftw precision:={precision}"
            roots.append("pfft")
        else:
            precision = "quad" if args.fftw == "quad" else "double,float"
            roots[roots.index("fftw")] = f"fftw+mpi precision:={precision}"
    if args.timeout < 0:
        parser.error("--timeout must be non-negative")
    unify = {"true": True, "false": False, "when_possible": "when_possible"}[args.unify]
    if args.jobs is not None and (unify or args.jobs < 1):
        parser.error("--jobs requires --unify false and a positive limit")
    if not unify and (multiprocessing.get_start_method() != "fork" or args.engine == "pubgrub"):
        parser.error("independent trials require fork and clingo or MaxSAT")
    settings = {
        "unify": unify,
        "reuse": reuse,
        "duplicates:strategy": args.duplicates,
        "concretization_cache:enable": False,
        "timeout": args.timeout,
        "error_on_timeout": True,
    }
    with contextlib.ExitStack() as stack, contextlib.redirect_stdout(sys.stderr):
        backend = "maxsat" if args.engine == "maxsat-factory" else "clingo"
        stack.enter_context(spack.config.CONFIG.override("concretizer:solver", backend))
        if args.buildcache:
            mirror = FrozenInventory(args.buildcache)
            stack.enter_context(
                patch("spack.solver.reuse._specs_from_mirror", lambda **kwargs: list(mirror.specs))
            )
        for path, value in settings.items():
            if path == "reuse" and value:
                if args.engine not in ("clingo", "maxsat-factory"):
                    continue  # The live adapter scopes its own selector override.
                value = live.local_reuse(reuse, factory)
            stack.enter_context(spack.config.CONFIG.override(f"concretizer:{path}", value))
        if not unify:
            if args.jobs:
                stack.enter_context(spack.config.CONFIG.override("config:build_jobs", args.jobs))
            jobs = spack.concretize._processes_for(spack.concretize.solve_kind(False), len(roots))
            settings["jobs"] = jobs
            record = measure_separately(roots, args.engine, reuse, factory, jobs)
        elif args.engine in ("clingo", "maxsat-factory") and unify == "when_possible":
            record = measure_rounds(roots, factory)
        elif args.engine in ("clingo", "maxsat-factory"):
            record = measure(roots, factory)
        else:
            record = measure_live(roots, args.engine, reuse, factory, unify)
        if factory:
            record["inventory_load_s"] = factory.load_s
        if args.quality and unify and record["status"] == "sat":
            annotate_quality(record)
    repo = spack.context.default().repo.repo_for_pkg("hdf5")
    record.update(
        engine=args.engine,
        roots=roots,
        settings=settings,
        spack=spack.get_version(),
        recipes=subprocess.check_output(
            ["git", "-C", repo.root, "rev-parse", "HEAD"], text=True
        ).strip(),
        python=platform.python_version(),
        clingo=spack.solver.compat.clingo().__version__,
        arch=str(spack.spec.ArchSpec.default_arch()),
    )
    print(json.dumps(record, sort_keys=True))


if __name__ == "__main__":
    main()
