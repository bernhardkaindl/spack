# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Run one unified solver trial in a fresh `spack python` process. Emit one JSON record."""

import argparse
import contextlib
import json
import pathlib
import platform
import resource
import runpy
import subprocess
import sys
import time

import spack
import spack.concretize
import spack.config
import spack.context
import spack.deptypes as dt
import spack.solver.asp as asp
import spack.solver.compat
import spack.spec
import spack.spec_filter
import spack.traverse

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

    def load(self):
        start = time.perf_counter()
        with self.path.open() as stream:
            specs = [spack.spec.Spec.from_dict(entry) for entry in json.load(stream)]
        self.load_s = time.perf_counter() - start
        return specs

    def __call__(self, is_usable, configuration):
        return [spack.spec_filter.SpecFilter(self.load, is_usable)]


class TrialDriver(asp.PyclingoDriver):
    """Keep the phase timer even when Spack raises instead of returning a Result."""

    inventory_start: float

    def solve(self, setup, specs, reuse=None, *args, **kwargs):
        self.inventory_s = time.perf_counter() - self.inventory_start
        self.eligible = {
            s.dag_hash() for s in reuse or () if not s.external and s.name != "gcc-runtime"
        }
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


def measure(roots, factory=None):
    context = spack.context.default()
    driver = TrialDriver()
    start = time.perf_counter()
    cpu = time.process_time()
    specs = [spack.spec.Spec(root) for root in roots]
    spack.concretize.ensure_compilers_in_configuration()
    driver.inventory_start = time.perf_counter()
    solver = asp.Solver(context=context, specs_factory=factory)
    solver.driver = driver
    record: dict
    try:
        result = solver.solve(specs)
        concrete = result.specs
    except asp.UnsatisfiableSpecError as error:
        if driver.control is None:
            raise
        # Spack reports solver timeouts using the same exception as a conflict.
        message = str(error)
        status = "timeout" if message.startswith("Spack is taking more than") else "unsat"
        record = {"status": status, "diagnostic": message}
    else:
        record = {"status": "sat"}
    record["wall_s"] = time.perf_counter() - start
    record["cpu_s"] = time.process_time() - cpu
    record["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    driver.timer.stop()
    record["phase_s"] = {p: driver.timer.duration(p) for p in driver.timer.phases}
    record["phase_s"]["inventory"] = driver.inventory_s
    record["eligible_hashes"] = sorted(driver.eligible)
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
    if record["status"] == "sat":
        record["reused_hashes"] = sorted(driver.reused)
        nodes = list(spack.traverse.traverse_nodes(concrete))
        record["cost"] = min(result.answers)[0]
        record["root_hashes"] = [s.dag_hash() for s in concrete]
        record["nodes"] = {
            s.dag_hash(): {
                "spec": str(s),
                "external": s.external,
                "edges": sorted(
                    (e.spec.dag_hash(), int(e.depflag), e.virtuals)
                    for e in s.edges_to_dependencies()
                ),
            }
            for s in nodes
        }
    return record


def measure_live(roots, engine, reuse=False, factory=None):
    resolve = runpy.run_path(str(pathlib.Path(__file__).with_name("live.py")))["resolve"]
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter()
    cpu = time.process_time()
    spack.concretize.ensure_compilers_in_configuration()
    ready = time.perf_counter()
    strategy = spack.config.CONFIG.get("concretizer:duplicates:strategy")
    record = resolve(roots, engine=engine, duplicates=strategy, reuse=reuse, specs_factory=factory)
    record["wall_s"] = time.perf_counter() - start
    record["cpu_s"] = time.process_time() - cpu
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    record["child_cpu_s"] = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    record["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if "phase_s" in record:
        record["phase_s"]["compiler_check"] = ready - start
    if record["status"] == "sat":
        record["root_hashes"] = record.pop("roots")
        for node in record["nodes"].values():
            node["edges"] = sorted(
                (child, int(dt.canonicalize(flags)), virtuals)
                for child, flags, virtuals in node["edges"]
            )
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--engine", choices=("clingo", "pubgrub", "maxsat", "maxsat-cold"), default="clingo"
    )
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--size", type=int, choices=(10, 30, 100), default=100)
    inputs.add_argument("--roots", nargs="+", help="explicit unified workload instead of a prefix")
    twins = parser.add_mutually_exclusive_group()
    twins.add_argument(
        "--conflict", action="store_true", help="request serial HDF5 with MPI NetCDF"
    )
    twins.add_argument(
        "--jupyter",
        choices=("control", "conflict"),
        help="pin JupyterLab 4.6 and add a compatible or incompatible JSON Schema root",
    )
    parser.add_argument("--timeout", type=int, default=120, help="clingo search limit in seconds")
    parser.add_argument("--duplicates", choices=("none", "minimal"), default="minimal")
    parser.add_argument("--reuse", choices=("false", "true", "dependencies"), default="false")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--inventory", type=pathlib.Path, help="replay a frozen local store")
    source.add_argument("--freeze-local", action="store_true", help="emit installed specs as JSON")
    args = parser.parse_args()
    if args.freeze_local:
        store = spack.context.default().store
        with store.db.read_transaction():
            print(json.dumps([s.to_dict() for s in store.db.query(installed=True)]))
        return
    reuse = {"true": True, "false": False, "dependencies": "dependencies"}[args.reuse]
    factory = FrozenInventory(args.inventory) if args.inventory and reuse else None
    if args.roots and args.conflict:
        parser.error("--conflict applies only to the baseline prefixes")
    roots = args.roots or ROOTS[: args.size]
    if args.conflict:
        roots[0] = "hdf5~mpi"
    if args.jupyter:
        if args.roots or args.size != 100:
            parser.error("--jupyter requires the 100-root prefix")
        roots[roots.index("py-jupyterlab")] = "py-jupyterlab@4.6"
        flag = "+" if args.jupyter == "control" else "~"
        roots.append(f"py-jsonschema{flag}format-nongpl")
    if args.timeout < 0:
        parser.error("--timeout must be non-negative")
    settings = {
        "unify": True,
        "reuse": reuse,
        "duplicates:strategy": args.duplicates,
        "concretization_cache:enable": False,
        "timeout": args.timeout,
        "error_on_timeout": True,
    }
    with contextlib.ExitStack() as stack, contextlib.redirect_stdout(sys.stderr):
        for path, value in settings.items():
            if path == "reuse" and value:
                if args.engine != "clingo":
                    continue  # The live adapter scopes its own selector override.
                live = runpy.run_path(str(pathlib.Path(__file__).with_name("live.py")))
                value = live["local_reuse"](reuse, factory)
            stack.enter_context(spack.config.CONFIG.override(f"concretizer:{path}", value))
        if args.engine == "clingo":
            record = measure(roots, factory)
        else:
            record = measure_live(roots, args.engine, reuse, factory)
        if factory:
            record["inventory_load_s"] = factory.load_s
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
