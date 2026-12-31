# P3.42 - clingo-incremental factory edits

2026-12-31, `solver/p342-inc-perf` at `4b06b02c8c30`. **No control
reuse** on either builtin workload. The selected factory rejected every
edit for `multi-member one_of requirement`, including the first and
restored requests. All calls were native clingo call 0 with a new load,
ground and solve. Do not extrapolate the older guarded speedup to these
inputs or disable the tie guard to obtain it.

## Observations

One fresh process per A/B/A sequence with a single solver instance.
Seconds per call and summed API seconds from the
[factory driver](share/spack/qa/clingo_incremental.py). Outer seconds
are the enclosing process measurements, including work outside the API.
All six processes exited 0. The interrupted investigation left two
complete M4 pairs and one complete HPC100 pair, not a release benchmark.

| Case | Factory | A | B | Restore A | API sum | Outer |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| M4 1 | clingo | 11.733 | 11.552 | 11.736 | 35.021 | 37.637 |
| M4 1 | clingo-incremental | 12.766 | 12.581 | 12.286 | 37.632 | 39.571 |
| M4 2 | clingo | 12.144 | 12.003 | 11.488 | 35.635 | 38.022 |
| M4 2 | clingo-incremental | 13.099 | 12.225 | 13.097 | 38.421 | 40.264 |
| HPC100 | clingo | 37.543 | 38.639 | 36.008 | 112.190 | 114.939 |
| HPC100 | clingo-incremental | 42.591 | 42.612 | 39.187 | 124.389 | 126.862 |

M4 median API sums: 35.328 vs 38.026 s (stock/selected **0.93x**,
+7.6% wait); outer 37.829 vs 39.917 s (0.95x, +5.5%). HPC100:
**0.90x**, +10.9% API; 0.91x, +10.4% outer. Incremental preparation
alone took 0.097-0.181 s on M4 and 0.232-0.362 s on HPC100 per request.
It does not explain the full difference on a shared machine.

Rechecked canonical sorted-key JSON bytes of all nine outcomes against
their stock counterparts, and every restore against A. SAT comparison
includes ordered inputs, roots, nodes, variants, edges, costs, criteria,
hash selections and extra dependencies. M4: 9 / 8 / 9 nodes; HPC100:
395 / conflict / 395. The 1,861-byte HDF5 conflict diagnostic matched
exactly, including both conflicting MPI requirements. SHA-256 prefixes
of compact outcome JSON: M4 `57b1e3dc12a2` / `a2258c03ed63`; HPC100
`e3b87ed9a77b` / `316b63c95627`. These are recorded factory outcomes,
not a comparison of the separate QA proof worker.

## Reproduction

Use the same builtin recipes, compiler configuration and cached legacy
clingo **5.5.0** for both arms. The saved factory settings fix unified
solves, minimal duplicates, no answer cache or installed reuse, 120 s
search timeout and errors on timeout. Use the
[factory commands](lib/spack/docs/solver/clingo-incremental.md#comparing-the-actual-factory-paths)
with `m4+sigsegv --edit m4~sigsegv`, then `--hpc 100 --edit hdf5~mpi`
instead of those arguments. Keep each reference and result private.
Run sequentially; check every exit code, `route`, `call`, `fallback_reason`
and `phase_s` before interpreting times. No test of cache hits here.
