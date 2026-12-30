# p332: opt-in incremental clingo 5.5.0

## 2026-12-30 - starting point

Branch `solver/p332-incremental` starts at `8d6986b0ca12`. The earlier
[QA experiment](lib/spack/docs/solver/clingo-incremental.md) is preserved on
`solver/p328-clingo6` at `d982475f0f5e`. This follow-up targets the Spack
bootstrap **5.5.0 LEGACY** binding only. No production selector or new
measurements yet.

* Earlier uncached 100-root experiment: `hdf5+mpi`, conflicting `hdf5~mpi`,
  then restore `hdf5+mpi`. Fresh vs guarded conflict wall was **52.47 vs
  29.83 s** (ground 11.06 vs 0.72, search 20.94 vs 5.66, explanation
  13.55 vs 16.79). Restoring the SAT request took 16.03 s. This was one
  exploratory sample on a shared host, not a production speedup. It excluded
  learning the edit domain from two fresh oracle programs.
* The earlier SAT comparison included 395 nodes, 3,102 edges, 1,876 actual
  variant entries, root hashes and costs. On HDF5 and NetCDF-C, toggling
  both MPI values, requesting a conflicting combination and toggling back
  also matched fresh results. Neither experiment proves parity for new
  recipes, different reuse inventories or ties between optima.
* Goal: selectable `concretizer:solver:clingo-incremental`, without changing
  the default `clingo` or the `maxsat` path. Keep control ownership explicit
  and bounded, rerun production setup and callbacks per request, and solve
  without a fresh oracle on each edit. Only reuse when the whole mutable
  domain is already grounded and the rest of the program is unchanged.
  Use a fresh control outside that boundary, including partial rounds.
  Do not retain failed or interrupted solver state.
* Validation plan: separate actual control reuse from cache hits and rebuilds.
  Compare against stock 5.5.0 with the cache disabled, including A/B/A edits,
  all dependency and reused-node variants, graph, hashes, costs, status and
  diagnostics. Start with mocks, then small real requests and a larger
  serial replay as host capacity permits. Keep all test state isolated.
