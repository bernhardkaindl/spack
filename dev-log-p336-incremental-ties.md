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

## 2026-12-31 - two verified ties at `d82b118bd5cc`

* Confirmed `bin/spack -m python`, 5.5.0 LEGACY `clingo.Control`, stock
  `opt`, `usc,oll`, disabled bootstrap and isolated store/config. Local
  cached wheels provide pytest and mypy read-only. On a tiny test with
  `optN`, only the last two of three callbacks were proven optimal.
* Used both unmodified factories with answer caching and installed-spec
  reuse off. Afterward, on a separate QA control, enumerated the exact
  captured stock ASP and rule files with `optN`, checking exhaustion,
  `optimality_proven`, all 37 costs and successful reconstruction of both
  DAGs. No timing claim or production enumeration.
* Mock `zlib+optimize` / `zlib~optimize` / restore, with
  `packages:zlib:conflict: ['+pic+shared']`: both inputs have two optimal
  maps. Either pic or shared must turn off, with the same penalty. Both
  factories chose `~pic+shared` at each step.
* Added the existing mock `mvdefaults@0.9` as a second root instead of
  the zlib conflict, with `packages:mvdefaults:variants: foo=a,b`. Its
  recipe forbids exactly `foo:=a,b` at 0.9. `foo=a` and `foo=b` had equal
  optimal vectors and different hashes. Both factories chose `foo=b`.
* All six complete outcomes matched, stock calls 0/0/0, selected 0/1/2.
  Both edits were independent of the tied decision. Next, couple the
  edited flag to a competing choice and check whether the choice on
  restoration depends on history. Agreement so far is not a proof.

## 2026-12-31 - coupling the edit to the tie

* Six more isolated zlib A/B/A sequences on `9524540b6d4b`. Two kept
  `+pic+shared` forbidden and added a conflict on just `+shared` or
  `+pic` when `~optimize`. Each forced the *other* map on B. Each
  restored the stock map on A. A third enabled the pair conflict only
  when `+optimize`; both variants were true on B.
* Reversed the last sequence and rotated the edited flag through
  optimize, shared and pic. This put the two-way tie on the first
  `reuse` instead of on `initial` and restore. Separate `optN` proofs
  gave two graphs on the tied input and one on the other in all six
  cases. All 18 complete factory comparisons matched (stock 0/0/0,
  selected 0/1/2). These tests only had two competing Boolean defaults
  on one leaf. Next check a choice with more alternatives or dependencies.
