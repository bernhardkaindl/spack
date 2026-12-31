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

## 2026-12-31 - production setup probe at `3031372e77d8`

* Verified `bin/spack python` uses the existing 5.5.0 LEGACY binding,
  stock default, disabled bootstrap and worktree-local config/store.
  Restored missing pytest and mypy only into private scratch.
* Mock `quantum-espresso@1.0` with all four combinations of `veritas`
  and `invino`: setup canonicalized the names to `invino` first even
  when parsed in the opposite order. After omitting `% Spec:` comments,
  the four ASP multisets shared 1,567 lines including the same imposed
  version. Each remaining program had **one joint reason and one joint
  effect message**, two `variant_set` and two CLI-default constraints.
  Disabling a flag also added its `False` possible-value fact.
* The current selector gave `fresh` / `fresh` with real grounding at call
  0 on both `+veritas+invino` and `~veritas+invino`. The chosen libelf
  changed from 0.8.12 to 0.8.13. A tiny native two-external check saw
  true/false, false/true and true/false via `model.is_true` on calls 0/1/2.
  This supports checking actual assignments, not just a route label.
* Next: enumerate the joint messages in canonical order but guard each
  flag's constraints independently. Do not accept half an eligible root.
  No production changes or real sequence yet.
