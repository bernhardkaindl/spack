# P3.43 — identical requests with the shipped answer cache

2026-12-31 · `solver/p343-default-perf` · `d2161101c13a` · exploratory,
shared host. One serial cold/repeat pair per backend and workload, **new
Python process for each request**. No solver changes.

**HPC100 reversed on repeat.** MaxSAT saved 13.684 s cold but took
13.120 s longer on the second request. It ran the worker both times
while stock returned a cached answer. The small M4 case was faster
both times. Neither workload reused an incremental control.

## Time to a concrete answer

Seconds, **cold / repeat**. The ratio is backend wall divided by stock
wall for the same request; lower is better. The sum counts one of each,
not an assumed production hit rate.

| Input | Factory | Startup | API | Wall | × stock | Pair sum (× stock) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `m4+sigsegv` | clingo | 1.143 / 1.121 | 18.928 / 4.581 | 20.071 / 5.703 | 1 / 1 | 25.774 (1) |
| | maxsat | 1.245 / 1.119 | 7.352 / 1.192 | 8.597 / 2.311 | 0.428 / 0.405 | 10.908 (0.423) |
| | clingo-incremental | 1.237 / 1.263 | 21.622 / 5.007 | 22.859 / 6.270 | 1.139 / 1.099 | 29.129 (1.130) |
| HPC100 | clingo | 1.196 / 1.059 | 41.669 / 10.584 | 42.864 / 11.643 | 1 / 1 | 54.507 (1) |
| | maxsat | 1.048 / 1.083 | 28.133 / 23.680 | 29.180 / 24.762 | 0.681 / 2.127 | 53.943 (0.990) |
| | clingo-incremental | 1.024 / 0.946 | 40.647 / 10.836 | 41.671 / 11.782 | 0.972 / 1.012 | 53.453 (0.981) |

Wall starts in the parent just before launching Python and stops in
the child when `result.specs` is available (Linux monotonic clock).
Startup includes interpreter, imports, private config and checks up to
spec parsing. API includes parsing, `ensure_compilers_in_configuration`,
the configured factory, `solve_with_stats`, all worker/IPC, guard checks,
fallback work and reconstruction. No subtraction for refusals or retries.
Excluded: fixture preparation, waiting for the lock, post-answer QA and
serialization, interpreter shutdown, CLI rendering and installs. Not CPU
time or just the optimizer. The whole private cache starts empty, so
the repeat can also benefit from recipe indexes, even without a cached
answer. For example, the M4 compiler check alone took 6.33–6.90 s cold
and 0.39–0.47 s on repeat. No host page-cache flush.

Recovered all six completed M4 observations. The original HPC100 run
stopped after the first incremental cold result (47.297 s, fresh
clingo); excluded that unpaired sample. Restarted **all** HPC100 arms
with new private directories and the unchanged scripts and fixtures.
Ran incremental, MaxSAT, stock in that order under the same exclusive
measurement lock. One pair each, no variance or hit-rate estimate.

## Routes and equivalence

Observed real cache returns and stores, not elapsed-time classifications.
CPython `sys.monitoring` watched local `PY_RETURN` events for
`ConcretizationCache.fetch`, `store`, `_prefix_digest`, the reuse selector
and MaxSAT `_run`; `PY_YIELD` on the worker process context recorded
worker PIDs. No replacement solver, driver or inventory.

* **M4:** stock and incremental each missed and wrote `5pxlqbofab…` in
  their own cache. Incremental reported `fresh` (`multi-member one_of
  requirement`) and used ordinary clingo. Both repeats hit. MaxSAT ran
  natively twice (5 rounds each, 14,086 / 14,081 IPC bytes), with no
  answer-cache access. Its `maxsat` phases were 0.160 / 0.165 s.
* **HPC100:** stock and incremental missed, stored `qyqmis665l…` in
  separate namespaces and hit on repeat without grounding or solving.
  Incremental's cold request also used `fresh` for `multi-member one_of
  requirement`. MaxSAT used a new worker both times: 53 rounds, 13
  restarts each, 14,125,088 / 14,125,137 IPC bytes, no fallback or cache
  access. Expansion took 7.357 / 8.737 s, worker encode and optimize
  6.088 / 6.513 s inside 20.880 / 22.540 s MaxSAT phases. Skipping only
  worker time would not have closed the 13.120 s repeat gap.

Compared the ordered input mapping and full root hashes, checked each
concrete root satisfied the corresponding request, and required exact
transitive closure via [`complete_graph`](share/spack/qa/pubgrub/paired.py).
Compared canonical JSON **bytes** of all inputs, ordered root hashes,
[`baseline.graph`](share/spack/qa/pubgrub/baseline.py) and every reachable
`to_node_dict()` keyed by full DAG hash. This covers package and target,
external status, typed variants, compiler flags and edges with child hashes,
dependency types and virtuals. SHA-256 prefixes below identify those payloads;
not a comparison of solver-specific objectives.

* All six M4 answers: `5gxbsefa7amjkmtheyh36cgyjy2bs5lh`, `sigsegv=true`,
  9 nodes, 29 edges, 26 variant entries, payload `b3aae494f9aaee16`.
* All six HPC100 answers: ordered roots `4893e642ef9b80bb`, 395 nodes,
  3,102 edges, 1,876 variant entries, payload `c4e24f3736b23ff0`.
* All twelve processes saw the same six compiler externals and implicit
  libc from the selector; selected external GCC 14.2.0 and glibc 2.39.
  No installed artifact reuse. A cached answer is **not** an installed
  artifact or a retained clingo control.

## Fixture

Linux Ubuntu 24.04, Zen 2, CPython 3.12.3, `PYTHONHASHSEED=0`, no bytecode
writes. Cached clingo **5.5.0 LEGACY**, builtin
`9bf2c8fb37535a40d59fc22394c0647becf7ab04`, existing release worker
(SHA-256 prefix `17e55e8c01a9`) symlinked into this worktree. Copied the
configured `packages.yaml`: GCC 12.4.0, 13.3.0 (two entries), 14.2.0;
Clang/LLVM 18.1.3 and 20.1.2. Private HOME, data, config, state, cache,
temporary files and empty installation database **per workload and
backend**, retained only for its own repeat. Local builtin only, no
active environment, upstreams, mirrors, bootstrap, downloads or installs.

Read the effective [shipped defaults](etc/spack/defaults/base/concretizer.yaml);
only `concretizer:solver` changed for the opt-ins. `clingo`, `reuse: true`,
`unify: true`, `duplicates:strategy: minimal` with shipped maxima,
`concretization_cache: {enable: true}` (no URL override), `timeout: 0`,
`error_on_timeout: true`, `compiler_mixing: true`, host-compatible
microarchitectures, default-variant external completion, no automatic or
explicit splicing, `static_analysis: false`. One unified request with no
tests. The [HPC100 roots](share/spack/qa/pubgrub/baseline.py) are `ROOTS`
in order, from `hdf5+mpi netcdf-c+mpi` through `papi libceed heffte`.

## Reduced reproduction

From a clean worktree at the base with the cached paths above, set `LOCK`
to the shared `p342-measure.lock`. Save the following as `.p343/pair.py`
under a new private `.p343` directory. This short version omits the extra
monitoring and prints the measured phases, route, reason and IPC. It
compares the concrete graphs after timing.

```python
import json, os, runpy, shutil, socket, subprocess, sys, time
from pathlib import Path as P

def offline(*args):
    raise RuntimeError("network disabled")
socket.socket.connect = offline
qa = P("share/spack/qa/pubgrub")
if len(sys.argv) == 3:
    case, backend = sys.argv[1:]
    d = P(".p343").resolve() / case / backend
    (d / "config").mkdir(parents=True)
    shutil.copyfile(P.home()/".config/spack/packages.yaml", d/"config/packages.yaml")
    store = P.home()/".local/state/spack/bootstrap/store"
    so, = store.glob("*/clingo-bootstrap-*/lib*/python*/site-packages/clingo*.so")
    repo = P.home()/"spack-packages/repos/spack_repo/builtin"
    sys.path[:0] = [str(so.parent), str(P("lib/spack").resolve())]
    e = dict(HOME=str(d), TMPDIR=str(d), PATH=os.defpath, PYTHONHASHSEED="0",
             PYTHONPATH=os.pathsep.join(sys.path[:2]), PYTHONDONTWRITEBYTECODE="1",
             GIT_ALLOW_PROTOCOL="file", SPACK_SYSTEM_CONFIG_PATH=str(d/"system"))
    for key in ("CONFIG", "CACHE", "STATE", "DATA"):
        e[f"SPACK_{key}_HOME"] = str(d/key.lower())
    roots = ["m4+sigsegv"] if case == "m4" else runpy.run_path(str(qa/"baseline.py"))["ROOTS"]
    cmd = [sys.executable, "-Bs", __file__, backend, str(repo), *roots]
    for state in ("cold", "repeat"):
        start = time.monotonic()
        ready, end, *info = json.loads(subprocess.check_output(cmd, env=e))
        print(case, backend, state, ready-start, end-ready, end-start, info)
        data = (d/"answer").read_bytes()
        assert all(data == p.read_bytes() for p in d.parent.glob("*/checked"))
        (d/"checked").write_bytes(data)
    sys.exit()

import spack.concretize, spack.context, spack.solver.asp
from spack.spec import Spec
backend, repo, *roots = sys.argv[1:]
config = {"repos:": {"builtin": repo}, "bootstrap": {"enable": False, "sources:": []},
          "mirrors:": {}, "upstreams:": {}}
if backend != "clingo":
    config["concretizer"] = {"solver": backend}
with spack.config.CONFIG.override(spack.config.InternalConfigScope("private", config)) as c:
    ctx = spack.context.default()
    assert c.get("concretizer:solver") == backend and P.home() in P(ctx.store.root).parents
    ready = time.monotonic()
    specs = [Spec(s) for s in roots]
    spack.concretize.ensure_compilers_in_configuration()
    solver = spack.solver.create_solver(context=ctx)
    result, timer, stats = solver.solve_with_stats(specs)
    concrete = result.specs
    end = time.monotonic()
    assert not ctx.store.db.query() and result.satisfiable and not result.unsolved_specs
    assert list(result.specs_by_input) == specs and len(concrete) == len(roots)
    assert all(result.specs_by_input[s] is v and v.satisfies(s) for s, v in zip(specs, concrete))
    payload = dict(inputs=roots, root_hashes=[s.dag_hash() for s in concrete],
                   nodes=runpy.run_path(str(qa/"baseline.py"))["graph"](concrete),
                   details={s.dag_hash(): s.to_node_dict() for s in spack.traverse.traverse_nodes(concrete)})
    assert runpy.run_path(str(qa/"paired.py"))["complete_graph"](payload)
    (P.home()/"answer").write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    print(json.dumps([ready, end, timer.phases, getattr(solver, "route", None),
                      getattr(solver, "fallback_reason", None), stats.get("ipc_bytes")]))
```

```sh
set -eu
umask 077
w=lib/spack/spack/solver/maxsat/worker/target/release
mkdir -p "$w"
ln -s "$PWD/../spack/$w/spack-maxsat" "$w/spack-maxsat"
export TMPDIR="$PWD/.p343" PYTHONHASHSEED=0
pair() {
    flock -w 1800 "$LOCK" nice -n 19 timeout -k 5s 420s python3.12 -Bs .p343/pair.py "$@"
}
for backend in clingo maxsat clingo-incremental; do pair m4 "$backend"; done
for backend in clingo-incremental maxsat clingo; do pair hpc "$backend"; done
```
