# p335: two Boolean variants on one incremental root

## 2026-12-31 - starting point

`solver/p335-incremental-multi` starts at the verified `3d3fb12f83a2`
tip of `solver/p334-incremental-edits`. The [p334 checks](dev-log-p334-incremental-edits.md)
covered one Boolean per editable root, not two on a single literal. No
new measurements yet.

* Target only the opt-in, serial clingo 5.5.0 LEGACY path. Compare the
  generated ASP of all four combinations before extending the domain.
  Preserve the fixed version constraint, fixed program and rules check,
  80-fact / eight-call limits, unchanged-request fallback and rollback.
  No extra setup or reference solve in the selected path.
* Check actual guard assignments and native calls for one change, both
  changes and restoration. Compare stock status, ordered roots, hashes,
  graph, variant values, costs and diagnostics. Exercise unsupported
  changes and partial rounds. Use mocks and at most one small real
  uncached A/B/A pair with separate factories, serially at low priority.
