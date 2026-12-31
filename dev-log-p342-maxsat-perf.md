# P3.42 — MaxSAT factory wall times, 2026-12-31

At Spack `4b06b02c8c30`, the opt-in MaxSAT factory cut median process
wait by **89.7%** for `m4+sigsegv` and **41.0%** for the 100-root SAT
case. The larger gains on conflicts were **pre-search proofs**, not
measurements of native UNSAT search.

Wall seconds, in pair order: clingo (C) then MaxSAT (M), then M before C.
Samples show process (API); medians list C / M. Ratios use unrounded
C ÷ M medians; wait change is `100 × (M / C − 1)` for process time.

| Case (roots, result) | Pairs | C samples | M samples | Process medians | API medians | Process (API) ratio | Wait change |
| --- | ---: | --- | --- | --- | --- | --- | ---: |
| `m4` (1, SAT) | 2 | 13.674 (12.808), 13.367 (12.756) | 1.337 (0.878), 1.447 (0.970) | 13.520 / 1.392 | 12.782 / 0.924 | 9.71× (13.84×) | -89.7% |
| `serial-hdf5` (2, UNSAT) | 2 | 16.934 (16.259), 15.921 (15.248) | 1.572 (0.974), 1.524 (0.972) | 16.428 / 1.548 | 15.754 / 0.973 | 10.61× (16.19×) | -90.6% |
| `hpc-100` (100, SAT) | 2 | 38.913 (37.973), 42.641 (41.779) | 23.947 (23.432), 24.129 (23.512) | 40.777 / 24.038 | 39.876 / 23.472 | 1.70× (1.70×) | -41.0% |
| `serial-hdf5-100` (100, UNSAT) | 2 | 49.009 (48.031), 46.794 (45.756) | 2.063 (1.481), 2.263 (1.560) | 47.901 / 2.163 | 46.894 / 1.520 | 22.15× (30.84×) | -95.5% |

All eight pairs passed: no clingo retries, unknown routes, mismatches
or timeouts (120 s search, 180 s process). Both SAT cases ran the worker
and matched ordered root hashes, complete graphs including typed variants,
edge flags and virtuals, and empty reuse decisions. `m4` had 9 nodes / 29
edges; `hpc-100` had 395 / 3,102. Both UNSAT cases checked the explicit
`hdf5~mpi` and `netcdf-c+mpi` requests and the latter's mandatory
`hdf5+mpi` dependency in both diagnostics. The factory proved that
contradiction before worker startup.

Ubuntu 24.04 Zen 2, Python 3.12.3, cached clingo 5.5.0 LEGACY, builtin
`9bf2c8fb3753`, configured GCC 14.2.0 and glibc 2.39 selected on SAT,
release worker SHA-256 prefix `17e55e8c01a9`. No active environment;
private empty store, warmed provider index and answer cache off. Ran once
per case under a shared measurement lock:

```sh
PYTHONHASHSEED=0 python3 share/spack/qa/pubgrub/paired.py --factory \
  --duplicates minimal --reuse false --unify true --pairs 2 --case "$case"
```

Process time includes fresh `spack python` startup and QA output, not lock
wait. API time includes parsing, compiler checks, factory creation and
solving or diagnosing the failure. Two pairs on a shared host are not a
stable speedup estimate or a comparison under shipped cache/reuse defaults.
