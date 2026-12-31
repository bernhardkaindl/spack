# p336: tied variant optima on clingo 5.5.0

## 2026-12-31 - starting point

`solver/p336-incremental-ties` starts at the verified `ee5b63f6d96b`
tip of `solver/p335-incremental-multi`. The [p335 log](dev-log-p335-incremental-multi.md)
records agreement for its sampled edits, not uniqueness of the best
variant assignment. No new evidence yet.

* Find a small mock input with at least two different variant maps at
  the **same proven minimum** of the full Spack cost vector. Establish
  this separately from the ordinary solver runs, on the original ASP.
* Compare the actual stock and selected factories on the first request,
  a Boolean edit and restoration. Disable answer caching; check control
  calls, ordered hashes, full node maps, edges and costs. A differing
  returned variant blocks production parity even at equal cost.
* Keep the default and partial rounds untouched. No extra production
  solve to check for ties. Prefer a reproducible QA witness over an
  unsound generalization. Use only small, low-priority, offline 5.5.0
  LEGACY tests and private worktree state.
