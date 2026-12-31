# P3.72 — Shipped solver waits on the experimental integration

2026-12-31 · `solver/p372-shipped` · clean base
`b4269d15b874c0610d0c9847f1e31ee86be7dbf0`. **All 12 concrete results
matched stock.** On HPC100, MaxSAT saved 19.683 s cold but took 6.131 s
longer than stock's cache hit (57.8% more wait). One cold plus one repeat
saved 13.552 s (25.9%). MaxSAT beat stock on both M4 requests. Neither
incremental pair reused a control.

## Time to `result.specs`

Wall seconds, **cold / immediate identical repeat**, each a fresh process.
Ratio = **stock clingo wall / selected wall**; pair ratios divide sums.
Calculations precede rounding. Δ is current wall minus the published,
rounded [P3.66](dev-log-p366-shipped.md) wall, not a concurrent control.

| Input | Factory | Startup | API | Wall | Ratio | Pair wall (ratio) | Δ vs P3.66 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `m4+sigsegv` | clingo | 0.962 / 0.979 | 16.880 / 3.713 | 17.843 / 4.691 | 1 / 1 | 22.534 (1) | −1.567 / −0.945 |
| | maxsat | 1.011 / 1.042 | 6.612 / 0.864 | 7.623 / 1.906 | 2.341 / 2.461 | 9.529 (2.365) | −0.608 / −0.340 |
| | clingo-incremental | 0.995 / 0.976 | 17.891 / 3.874 | 18.886 / 4.850 | 0.945 / 0.967 | 23.736 (0.949) | −1.258 / −0.472 |
| HPC100 | clingo | 1.103 / 0.958 | 40.581 / 9.653 | 41.685 / 10.611 | 1 / 1 | 52.296 (1) | −1.344 / −0.536 |
| | maxsat | 1.007 / 1.060 | 20.995 / 15.683 | 22.001 / 16.743 | 1.895 / 0.634 | 38.744 (1.350) | −1.440 / −1.567 |
| | clingo-incremental | 1.061 / 1.068 | 41.005 / 9.532 | 42.066 / 10.600 | 0.991 / 1.001 | 52.666 (0.993) | −2.188 / −0.405 |

All six pairs were faster than at P3.66. The HPC100 MaxSAT repeat gap
fell from 7.163 s to 6.131 s; pair savings rose from 12.425 s to
13.552 s. The 0.011 s difference between the HPC100 clingo hits does
not establish a speed advantage.

Selected API components in seconds, not additive. Incremental creates
the inner solver during `solve_with_stats`, not in the factory call.

| Input | Factory | Compiler check | `create_solver` | ASP setup | Cache check | Cold ground / solve |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| M4 | clingo | 5.613 / 0.333 | 0.674 / 0.360 | 2.546 / 2.836 | 0.026 / 0.044 | 3.655 / 3.529 |
| | maxsat | 5.741 / 0.334 | 0.719 / 0.369 | — | — | — |
| | clingo-incremental | 5.920 / 0.325 | 0.006 / 0.004 | 2.749 / 2.993 | 0.027 / 0.035 | 3.833 / 3.499 |
| HPC100 | clingo | 6.000 / 0.330 | 0.673 / 0.439 | 5.463 / 6.331 | 0.062 / 0.631 | 8.363 / 15.615 |
| | maxsat | 5.715 / 0.361 | 0.667 / 0.394 | — | — | — |
| | clingo-incremental | 5.871 / 0.443 | 0.004 / 0.004 | 5.364 / 6.186 | 0.062 / 0.623 | 8.018 / 16.236 |

## Observed routes and results

**Clingo.** Both factories missed, searched and stored, then hit their
own unchanged entry (`concretization/v2` vs `concretization/clingo-incremental-v2/v2`;
keys `5pxlqbofab…` M4 and `qyqmis665l…` HPC100). Incremental cold took
`fresh` for `multi-member one_of requirement` (checks 0.100 and 0.214 s);
both repeats took `cache`. Each miss used one new control through grounding
and search. No previous, supplied or retained session. Hits rebuilt specs
from the fetched answer without a control, grounding, search or callbacks.
Compared complete key inputs, ordered callbacks (3 M4, 8 HPC100), costs,
criteria, search counters and serialized answer bytes across the clingo
paths and against the private [P3.60](dev-log-p360-shipped.md) evidence.

**MaxSAT.** Four native answers, no clingo retry or answer-cache activity.
Each used a distinct `spack-maxsat --maxsat-stream` worker. Verified the
command, nice level, `/proc/<pid>/exe` identity and release binary digest.
Expansion and stream I/O are inside `maxsat`; encode + optimize is inside
I/O. Validation is separate.

| Input | `maxsat` | Expansion | Stream I/O | Encode + optimize | Validate | IPC bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| M4 | 0.140 / 0.141 | 0.012 / 0.014 | 0.002 / 0.002 | 0.001 / 0.001 | 0.001 / 0.001 | 14,083 / 14,082 |
| HPC100 | 14.544 / 14.858 | 6.422 / 6.339 | 3.690 / 3.737 | 3.357 / 3.398 | 0.056 / 0.046 | 10,717,402 / 10,717,404 |

Within each pair, matched raw requests, frames per epoch, replies excluding
clocks and peak RSS, ordered choices, costs, solved indices and reconstruction
reasons. Final selections, roots, costs and reasons also matched P3.60.
Digests below are SHA-256 prefixes.

* M4: 5 rounds, 0 restarts, 84 SAT calls, 5,652 request bytes
  (`73812f58411ed43c`), unchanged from P3.66.
* HPC100: **29 rounds, 12 restarts**, 2,368 SAT calls, 9,554,029 request
  bytes (`c4c2ea250ebc48f4`). Frames per epoch:
  `0,0,1,0,0,1,2,2,3,1,3,3,13`. P3.66 had 34 rounds, 12 restarts,
  2,700 calls and 9,822,707 request bytes. The last epoch fell from 18
  frames to 13; the earlier counts were unchanged.

**Parity.** Checked ordered input-to-result mapping, identity and
satisfaction, no unsolved roots, and [exact closure](share/spack/qa/pubgrub/paired.py).
All six results per workload matched each other and P3.60 byte for byte:
compact sorted-key JSON of ordered inputs, full ordered root hashes,
[`baseline.graph`](share/spack/qa/pubgrub/baseline.py) and every reachable
`to_node_dict()`. This includes targets, package hashes, typed variants,
externals, child hashes, edge types and virtuals. Separately matched
ordered flag details in all seven compiler flag groups, all empty.

| Input | Root hash or ordered-list digest | Nodes / edges (with virtuals) | Variants: bool / string / list | Payload digest |
| --- | --- | ---: | ---: | --- |
| M4 (`sigsegv=true`) | `5gxbsefa7amjkmtheyh36cgyjy2bs5lh` | 9 / 29 (12) | 13 / 10 / 3 | `b3aae494f9aaee16` |
| HPC100 | `4893e642ef9b80bb` | 395 / 3,102 (649) | 1,197 / 607 / 72 | `c4e24f3736b23ff0` |

One selector call in each of 14 requests; identical seven externals
(`a803ab39edfaf985`), empty install database, no eligible or reused
installed artifacts. The DAGs and clingo hash choices used external
GCC 14.2.0 and glibc 2.39. Native `reused_hashes` was empty.

## HPC100 conflict — MaxSAT only

Changed only root 0 to `hdf5~mpi`, retaining `netcdf-c+mpi`. Two fresh
`bin/spack python` processes, measuring to catch `UnsatisfiableSpecError`
as at P3.66, not to CLI output or exit. Both took `proven_conflict`
before search. Identical 214-byte exception text (`7be1f672ce6a2a8a`)
and attributes, `printed=False`. No worker starts, frames, answer-cache
reads or writes, or clingo fallback. No DAG or stock diagnostic comparison.

| Request | Startup | Compiler check | Factory | Solve to catch | API wall | Launch to catch | Δ vs P3.66 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Cold | 1.080 | 4.763 | 0.627 | 0.457 | 5.848 | **6.927** | −0.680 |
| Repeat | 1.139 | 0.269 | 0.323 | 0.547 | 1.140 | **2.279** | −0.129 |

## Protocol and limits

* Followed [P3.60's order and boundaries](dev-log-p360-shipped.md#reproduction-and-limits):
  `m4+sigsegv` with clingo, maxsat, clingo-incremental, then all 100
  ordered `baseline.ROOTS` together in reverse **factory** order, then
  the conflict pair. A new empty private home, config, data, state,
  caches and store for each pair. Only its repeat shared the home.
* Ubuntu 24.04 Zen 2, CPython 3.12.3 `-Bs` (equivalent environment flags
  for `bin/spack python`), `PYTHONHASHSEED=0`. Verified worktree module
  paths, builtin `9bf2c8fb37535a40d59fc22394c0647becf7ab04`,
  `packages.yaml` `40f15611c6ac8049`, clingo 5.5.0 **LEGACY**
  `1986379cf68fa121` and the existing release worker `17e55e8c01a91a5f`
  via an ignored symlink. No active environment, network, bootstrap,
  mirrors, upstreams or installs.
* Compared effective [shipped settings](etc/spack/defaults/base/concretizer.yaml)
  except solver choice: unified, reuse and cache on, no cache URL override,
  minimal duplicates with shipped limits, timeout 0, error on timeout,
  compiler mixing, host-compatible microarchitectures, default variant
  completion, no splicing, static analysis or tests.
* Separate exclusive `flock -x -w 1800` on `p342-measure.lock` for each
  pair, nice 15, no core dumps, 4 GiB address space, `timeout -k 5s 240s`
  per child. Parent monotonic launch to child answer. Startup ends before
  parsing. API includes parsing, compiler check, `create_solver(context=ctx)`,
  `solve_with_stats(specs)`, guards, IPC, reconstruction and validation
  through `result.specs`. Observed selector, cache, controls, callbacks,
  native results and worker exchanges with local `sys.monitoring` events.
  Excluded lock wait, fixture prep, post-answer QA, export and shutdown.
* A configuration-only CLI preflight called nonexistent `spack.config.get`;
  corrected to `spack.config.CONFIG.get` before the conflict pair. It ran
  no solve. All 14 measured helpers exited 0 with empty output; no failed
  parity checks, timeouts, reruns or exclusions. One instrumented sample
  per condition on a shared host without a page-cache flush. No estimate
  of variance or real-world hit rate, proof of global optimality, or
  attribution of timing changes to a single patch.

## Follow-up — three-way HPC100 conflict at the exception boundary

Added only the four missing `bin/spack python` processes at the same
`b4269d15b874` base. Stock clingo cold and repeat, then clingo-incremental
cold and repeat, each pair under a separate exclusive lock. The MaxSAT
row uses the two measurements above; **no reruns**. Same 100 ordered
inputs with `hdf5~mpi`, private offline configuration, pinned legacy
5.5.0 binding, limits and timing boundaries. All six had the same
effective concretizer settings except solver. The selector ran once per
request with the same seven externals and no installed inventory.

Seconds **cold / repeat**. Startup and API use the boundaries above,
ending at the catch of `UnsatisfiableSpecError`. First report is launch
to the return of the first `tty.error`. Ratio = **stock launch-to-catch
wall / selected launch-to-catch wall**. Pair ratios divide sums.

| Factory | Startup | API | First report | Launch to catch | Ratio | Pair wall (ratio) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| clingo | 1.213 / 1.149 | 39.510 / 35.964 | 37.153 / 33.538 | 40.723 / 37.113 | 1 / 1 | 77.836 (1) |
| clingo-incremental | 1.143 / 1.106 | 40.649 / 35.239 | 37.901 / 32.885 | 41.792 / 36.345 | 0.974 / 1.021 | 78.137 (0.996) |
| maxsat | 1.080 / 1.139 | 5.848 / 1.140 | — | 6.927 / 2.279 | 5.879 / 16.285 | 9.206 (8.455) |

**Different diagnostics.** All three identified explicit `hdf5~mpi`
versus `netcdf-c+mpi` requiring `hdf5+mpi`. MaxSAT proved one root
conflict without search or output (`printed=False`, 214 bytes). Both
clingo paths ran primary optimization and secondary diagnosis on every
request, printed six errors including paths through `py-netcdf4`,
`py-h5py`, `openpmd-api` and `h5bench`, and raised the full report.
Incremental / MaxSAT launch-to-catch was 6.033 / 15.948. These are
observed waits for **unequal reporting**, not equivalent-work speedups.

**Four misses, zero stores.** Observed the production `create_solver`
factories, `solve_with_stats` and [P3.62-style](dev-log-p362-clingo-failure.md)
local monitoring and traceback checks. All four fetched
`25ngkhbyiflo3jahahhyufurv3s7bv7d` once, returning `(None, None)` in
their respective namespaces. No store, publish, entry write, pending
answer, on-disk entry or reconstruction. Incremental took `fresh` for
`multi-member one_of requirement` twice (0.225 / 0.210 s checks).
No guards were assigned and no control was supplied, reused or retained.
Both factories passed the original unguarded program to the base loader.

**Byte parity across all four clingo requests.** Compared the raw ASP
(33,014,551 bytes), sorted ASP (32,908,620), five primary files in load
order, full cache input (33,051,486; `274fc944542c1c26`) and diagnostic
rules. The primary control completed call 0, SAT with errors, eight
models and one reported optimum; the diagnostic control was new, one
model. Matched callback costs, non-timing statistics, all 609,132
ordered winning symbols, 389,934 projected facts and 101,615 secondary
symbols. Compared initial and final error arguments, ordered messages
(one preview then five additions), ten cause trees and 21 explanation
lines, both print calls, exception type, arguments, attributes including
`printed=True`, full 1,861-byte text (`b7567adc74602909`), empty stdout
and 1,950-byte stderr (`513e8e2755ea27bf`). All four helpers exited 0
after catching the expected exception; no mismatches or timeouts.
