# P3.52 — Replay direct dependency guards without rescanning candidates

2026-12-31 · `solver/p352-replay-cpu` · base `bb8373cc081b`

**Keep the direct-guard change.** Across two fresh unified HPC100 pairs,
median Python CPU in cached-rule expansions fell from 2.287 to 2.073 s
(−9.3%). The counted pair avoided 33,920 guard evaluations. The 13
restarts, all 53 worker requests and the selected DAG stayed the same.
Process wall improved in one pair, not both.

## What repeated

One private, instrumented [P3.47](dev-log-p347-restart-profile.md) run
timed edge operations with `process_time_ns`. Of 4,066 expansions,
3,355 started with a cached rule list. For those expansions:

| Operation | Calls | Candidate checks | CPU (s) |
| --- | ---: | ---: | ---: |
| Resolve dependency domain | 42,748 | — | 1.032 |
| Look up request matches | 42,748 | — | 0.368 |
| Route build dependencies | 3,179 | — | 0.287 |
| Filter guards | 880 | 33,667 | 0.234 |
| Scan raw request misses | 8,219 | 41,499 | 0.225 |
| Filter targets | 24,802 | 571,296 | 0.182 |

A repeated domain lookup can still declare a domain, request new axes
or check a compiler. Routing creates fresh slots and origins. Those
inclusive times are not removable work. **Guards were the largest
demonstrably redundant candidate filter**: 874 of the 880 calls saw
the same child domain object, ordered guard tuple and set of surviving
IDs as an earlier call. Those repeats took 0.233 s versus 0.180 s for
repeated target filters and 0.162 s for repeated raw scans. The child
was `builtin.python` in 631 guard calls (29,330 checks). These are
instrumented intervals for locating work, not an end-to-end estimate.

## What may be reused

Only a direct predicate on a fresh recipe candidate is memoized. Keep
its Boolean by ordered guard tuple (including required truth) and
candidate ID in that child's recipe match cache. Rebuilding the child
discards both raw request matches and guard results. Replaying a parent
does **not** reuse the previous edge's allowed set. Apply target and
sibling restrictions first and check only surviving IDs. A narrower
edge cannot preclude a later, wider one.

Inventory-extended lists, proxies and externals do not have the exact
fresh list identity. Virtual capabilities can be frozen later; inherited
predicates can depend on another guard. Keep those checks on the old
path. No shared state between solves, solver policy, proof, compiler,
worker or protocol change. See the
[design boundary](lib/spack/docs/solver/maxsat-design-considerations.rst).

## Fresh paired measurements

The existing `paired.trial("maxsat-factory", "hpc-100", "minimal")`
ran in fresh processes in A/B then B/A order. A is the P3.47 adapter,
B the change. Private observers timed whole `Metadata.expand` calls;
guarded replay is the subset whose cached rule list contained a guard
(861 calls), not time exclusively inside the filter. Only pair 1
counted `RecipeDomains.matches` entries. Pair 2 omitted the counter
to control for its overhead. Seconds below always read A → B.

| Interval | Pair 1 | Pair 2 |
| --- | ---: | ---: |
| Guarded replay CPU | 0.895 → 0.645 | 0.795 → 0.661 |
| All cached-rule expansion CPU | 2.384 → 2.074 | 2.189 → 2.072 |
| All expansion wall | 6.675 → 6.106 | 6.299 → 6.260 |
| Factory API CPU | 13.027 → 12.362 | 12.416 → 12.497 |
| Worker encode + optimize | 6.700 → 6.634 | 6.693 → 6.571 |
| Factory API wall | 20.514 → 19.710 | 19.786 → 19.912 |
| Process wall | 22.148 → 21.196 | 21.195 → 21.456 |

Guard evaluations fell from 41,212 to 7,292 (−82.3%), including
33,639 to 5,743 before the final epoch. Guarded replay CPU fell in
21 of 22 applicable epoch comparisons, median total 0.845 → 0.653 s
(−22.7%). Median process wall fell 21.672 → 21.326 s, but the
counter-free pair was 0.261 s slower overall. Median Python peak RSS
was 198,750 → 198,822 KiB including observers. These two shared-host
pairs support a local CPU reduction, not a wall-time or clingo ratio
claim. The worker and the cost of discovering new demands remain.

## Controls

Ubuntu 24.04 Zen 2, Python 3.12.3, cached clingo 5.5.0 LEGACY,
builtin `9bf2c8fb3753`, configured GCC 14.2.0 and externals, unchanged
release worker `17e55e8c01a9`. Private empty store, warmed provider
index, bootstrap, reuse and answer cache disabled, hash seed 0. Each
heavy run held the exclusive P342 lock at nice 10; lock waits were
outside the 120 s search and 180 s paired-trial caps.

* Native route only, no retries. The profile and four HPC100 runs matched
  byte for byte: 11,920,883 bytes, SHA-256
  `4a8a28e5e087bfc0dd528cffc97d6a32098e83d096cd391b5928bd7205039de6`.
  All 53,584 ordered selections (compact JSON SHA-256 prefix
  `1ed681005ed1a44b`), per-frame costs and search counters matched,
  including 3,799 SAT calls. Final costs:
  `[6,22,0,2,41,0,1,2,31,0,0,0,0,7,0,11]`. Excluded response timing,
  RSS and timing-dependent response lengths, not request bytes.
* `factory_problem`, `same_dag` and canonical typed JSON matched both
  archived P3.40 stock runs: 100 ordered roots, 395 nodes, 3,102 typed
  edges (649 with virtuals), 1,876 variants (1,197 booleans, 607 strings,
  72 lists), no eligible or reused hashes. Sorted compact JSON SHA-256
  prefixes: roots `4893e642ef9b80bb`, nodes `74b1e0c2a3e1c27a`.
* One `m4` run per arm preserved all five frames, 53 ordered selections,
  costs and the P3.31 stock graph (9 nodes, 29 edges, 26 variants).
  `serial-hdf5-100` returned the same pre-search rejection with zero
  frames; both P3.40 stock diagnostics passed `same_factory_conflict`.
* The NetCDF-C regression failed on a rescan at the base. After adding
  `hdf5~shared`, old IDs now satisfying the opposite guard were rechecked;
  another replay with the unchanged child needed no scan. A separate
  two-target check alternated x86_64 and Zen 2 parents. The same guard
  admitted 46 and 92 IDs, checking 46, 46, 0 and 0 candidates. Appending
  a concrete external HDF5 instead admitted and rechecked 47, 93, 47 and
  93 IDs. Every list matched independent filtering of the current domain.
* 15 focused `check_live.py --maxsat` checks passed, including target
  refinement, reuse, transitive guards and delta/core replay. An aggregate
  QA cap expired after six passes; the two remaining builtin checks were
  run individually. Ruff lint and scoped formatting, Python 3.8 grammar,
  3.12 compilation, targeted mypy 1.20.2 and whitespace checks passed.
* **One pre-existing failure:** `test_openpmd_can_disable_hdf5` disagreed
  with stock on the standalone OpenPMD root hash on **both** revisions
  (`qz2ab37` vs `yyr7yd6`). Comparing native A to native B directly
  matched all 21 frames (273,030 bytes), ordered choices, costs, three
  restarts and the entire 88-node, 649-edge, 475-variant graph. This is
  not stock parity and is not a speed result. No policy change was made.
