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

## 2026-12-31 - production parity blocker at `a5bcad81e783`

* Twelve further mock sequences agreed: conditional pair or triple
  conflicts on dep-with-variants, parent-foo-bar-fee, manyvariants,
  splice-h and boost; two symmetric one-of groups on zlib with and
  without an extra condition; four overlapping pairwise conflict cases
  on splice-h; and zlib as both a root and a link dependency. Each
  had two or three optimal graphs on A. These are not a parity guarantee.
* **Counterexample:** mock `mpileaks+debug`, `mpileaks~debug`, restore.
  Set `packages:mpileaks:conflict` to a single entry
  `{spec: "+static+shared", when: "+debug"}`. The edit activates or
  deactivates a conflict between two defaults of equal weight.
* `optN` on the captured stock A exhausted 16 proven models but only
  **two distinct graphs**. On B, eight proven models gave one graph.
  All 37 costs agreed with stock on each input. With caches disabled:

| Request | Stock (fresh, call 0) | Selected (native call) |
| --- | --- | --- |
| A | `~shared+static` (`2tbhjkz`) | `+shared~static` (`ilajl3f`, initial 0) |
| B | `+shared+static` (`pzzfypp`) | `+shared+static` (`pzzfypp`, reuse 1) |
| A | `~shared+static` (`2tbhjkz`) | `~shared+static` (`2tbhjkz`, reuse 2) |

The initial guard rewrite alone can change the chosen variants and
root hash. The same control can then return a different A after B.
Forgetting a control **only after** the first request cannot fix this.
Next verify with separate processes and look for a pre-solve boundary.
The inline `-c` parser rejected the nested YAML before solving; use a
temporary `-C` scope instead.

## 2026-12-31 - independent failures on initial solve and reuse

At `025861ac996b`, separate `bin/spack -m python` processes with the
existing factory QA reproduced the conditional debug example above
(`--reference` exit 3, `reference case 0, round 0: different nodes`).
Both used the same mock compiler config (GCC 13.3.0), `PYTHONHASHSEED=0`,
5.5.0 LEGACY, `clingo.Control` and no answer cache or installed reuse.
On each shot the inputs, ASP ID, statuses, all costs, all 33 edges, and
all nodes except the root matched. Of the 18 variant entries on 10
nodes, just `shared` and `static` differed on A.

The reverse sequence passed, as did the unconditional debug case,
the inline three-flag conflict and the two `mvdefaults@0.9` ties with
mpileaks debug or fortran edits (`foo=b`). An equivalent conditional
`require: [{one_of: ["+shared+static", "@:"], when: "+debug"}]` failed
like `conflict`. Conditional `+opt` also failed on the first request,
but unconditional opt and conditional fortran agreed.

An **unconditional** conflict plus a fortran edit failed on actual
**reuse**, also in separate processes. Minimal reproduction on this
revision (use private `$work`, mock repo, same compiler, cache and
empty store settings):

```bash
qa=share/spack/qa/clingo_incremental.py
policy='packages:mpileaks:conflict:[+shared+static]'
bin/spack -m -c "$policy" python "$qa" --expect 5.5.0 --factory clingo \
  'mpileaks+fortran' --edit 'mpileaks~fortran' > "$work/stock.json"
bin/spack -m -c "$policy" python "$qa" --expect 5.5.0 --factory clingo-incremental \
  --reference "$work/stock.json" 'mpileaks+fortran' --edit 'mpileaks~fortran' \
  > "$work/selected.json"
```

* `--reference` exit 3, **case 1**, despite the same 37 costs. A and
  restore agreed (`ie7pion`); on B stock chose `+shared~static`
  (`d3qnwd7`), reuse call 1 chose `~shared+static` (`5dt3ymd`). No
  re-ground or retry. Both A and B had 16 proven models and two graphs.
* Ordinary `opt` on stock B reported **one** optimal model, not a
  uniqueness certificate. A QA-only re-solve on the already grounded
  stock control using `optN` exhausted 18 callbacks, 16 proven at the
  stock cost, with two different complete `variant_selected` maps.
* The common generated ASP shape is a `one_of` policy with two group
  members. `conflict` compiles to just such a choice against `@:`.
  Checking only the YAML key, conditionality, or the edited flag is
  insufficient. Plan: exclude multi-member `one_of` groups from the
  guarded program before the first solve, including equivalent policies.
  Avoid reusing pre-fix cache entries. This is **not** a general tie test.

## 2026-12-31 - pre-ground exclusion and regressions

* At `c9500b010811` the new tests gave **3 failed, 1 passed**. The mock
  fixture observed an unexpected initial route, a concrete root hash
  mismatch, and a pre-fix cache hit. Which shot differs can depend on the
  input configuration. The tests compare with fresh stock rather than
  hard-code the selected hash or variant.
* The opt-in driver now reads only `requirement_group_member` and
  `requirement_policy` terms while partitioning the actual program.
  Match package **and** group ID, regardless of fact order or YAML vs
  recipe origin. A multi-member `one_of` uses the unmodified stock
  program, without guard assignment or a retained control. This also
  declines some unambiguous programs. No extra production search, no
  changes to the default, partial rounds or MaxSAT.
* Cache lookup comes first, so use a new experimental cache namespace.
  With the old location populated, the first call now grounds fresh and
  a repeat hits only the new validated entry. No old entries are deleted.
* **4 new tests passed** after the change. Test-only `optN` on each
  targeted stock control required exhaustion within 64 models, proven
  optimality, the exact stock cost and both values of the tied variant.
  The existing `mvdefaults@0.9` recipe still demonstrated `foo=a` /
  `foo=b` with separate single requirements and a preference on zlib.
  Actual `initial/reuse/reuse` calls 0/1/2 matched stock on all three
  requests, not just the requested zlib Boolean.
* Replayed both independent failing factory sequences against their
  **original** stock JSON. **6/6 strict matches**, all `fresh`, call 0,
  actual ground, no assignment. Restored ordered hashes, all node and
  dependency records, variant maps, costs, criteria and statuses matched.
* Low-priority `bin/spack python -m pytest` on `core.py` and `errors.py`
  with `-k 'incremental or solver_result_contract or solve_in_rounds_reads_no_global
  or when_possible_above_all or test_error_messages'`: **31 passed, 639
  deselected in 41.65 s**. `bin/spack -m python
  share/spack/qa/check_clingo_incremental.py`: **4 passed**, including
  expected FFTW conflict diagnostics.
* Ruff lint/format, Python 3.8 grammar and mypy 2.5 with
  `--follow-imports=silent` passed on both edited modules. Editor
  Pylance timed out. Full import checking on these modules reported
  four errors under mypy 2.5 (requirements and environment), one under
  1.20.2 (environment list); `--shadow-file` with both pre-change modules
  reproduced the same findings on each version.
* **Not cleared for production parity.** The fallback covers the
  demonstrated requirement shape. It cannot guarantee stock's exact
  choice for ties from other rules, preferences, providers or histories.
  No performance inference from these small, deliberately tied mocks.
