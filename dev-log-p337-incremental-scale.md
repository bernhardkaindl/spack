# p337: eligibility of the 100-root MPI edit after the tie guard

## 2026-12-31 - scope and baseline

`solver/p337-incremental-scale` starts at verified `cb8f02b66b0d`.
The [p336 guard](dev-log-p336-incremental-ties.md) rejects an emitted
multi-member `one_of` **before** the first guarded grounding. It applies
to the possible input graph, not just the returned DAG.

The [p332 measurement](dev-log-p332-incremental.md) was one uncached
**five**-request A/B/A/B/A stream (208.600 s stock, 86.138 s selected).
Check whether that route is still available, not whether two fresh
solves have different timings. Same [100 roots](share/spack/qa/pubgrub/baseline.py),
`spack-packages` `9bf2c8fb3753`, GCC 13.3.0 and legacy 5.5.0. A starts
with `hdf5+mpi netcdf-c+mpi`; B replaces only the first root with
`hdf5~mpi`. The driver, roots, stock ASP generator and main rules have
no changes from the p332 measurement at `8c7752ccc5e0`.

Check the real factory decision before loading or grounding. If eligible,
run only one serial, low-priority pair of **three**-request A/B/A streams,
with no answer cache or installed-spec reuse, and compare full outcomes.
If excluded, identify the emitted group(s) and stop without benchmarking.

* Verified the worktree `bin/spack python` at nice 15: `clingo.Control`
  **5.5.0 LEGACY**, `domain,0`, `usc,oll`, `opt`. Verified the actual
  stock and `clingo-incremental` factory classes, clean recipe revision,
  local compiler definition, disabled bootstrap, private empty install
  tree and private cache. The 100-root prefix ends with `papi libceed heffte`.
  No solve yet.
