# Solver status and P3.5 handover

P3.4 added maximum-coverage rounds to the Linux/GCC QA adapter. The 100-root
conflict split 99 + 1 and matched clingo with and without local reuse. The
prototype still prices every pending name as a root, even when it was
skipped and selected only as a dependency. Clingo remains the production solver.
See the [native design](lib/spack/docs/solver/maxsat-design.rst).

## P3.5 plan

1. Make fresh and reused root prices conditional on **any solved input**
   for that slot. Charge once, even for repeated requests. Preserve lazy
   delta and cold-snapshot equivalence.
2. Compare equal-coverage choices with clingo, separating a difference in
   policy costs from an arbitrary tie. Do not weaken the exact DAG gate.
3. Exercise at least three rounds, input order, progress and accumulated
   reuse. Check retained concrete hashes across an incremental environment
   edit, including a new incompatible request.
4. Run focused regressions and two alternating benchmark pairs. Check the
   original 100-root split and report remaining limitations explicitly.

Review the [adapter](share/spack/qa/pubgrub/live.py), [worker](share/spack/qa/pubgrub/src/maxsat.rs)
and [comparison harness](share/spack/qa/pubgrub/paired.py). No change to
production solver selection or the lockfile format is planned.
