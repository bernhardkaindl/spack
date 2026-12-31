# P3.54 — What the last HPC100 epoch already knew

2026-12-31 · `solver/p354-final-epoch` · `63d6f55607bc` · private QA only.

**Seeding 48 variant axes removed all 13 restarts, but did not reproduce
the last epoch.** The same release worker needed 34 frames, not 21.
The final typed graph and cost matched; the search did not. Stopped at
that comparison. The waiting in-memory continuation was discarded
without starting another worker. All last-epoch timings below are from
the **original factory solve**, not a restored-state run.

## Where time went

One unseeded request and one axes-only request, both with warm indexes,
fresh Python processes and real MaxSAT search. Seconds to `result.specs`:

| Request | Startup | API to first exchange | API total | Wall |
| --- | ---: | ---: | ---: | ---: |
| Factory reference | 1.149 | 1.611 | 25.337 | 26.486 |
| Axes only | 1.351 | 1.804 | 15.020 | 16.371 |

Time inside `exchange_snapshots`, including calls aborted by
`DomainChanged`. Expansion and worker time are **within** exchange;
Python CPU is a separate overlapping measure, not an extra phase.

| Interval | Exchange wall | Python CPU | Metadata expansion | Worker encode + optimize |
| --- | ---: | ---: | ---: | ---: |
| Reference epochs 1–13 | 14.112 | 9.234 | 7.975 | 4.058 |
| Reference epoch 14 | 6.102 | 2.128 | 1.462 | 3.566 |
| Reference total | 20.214 | 11.362 | 9.437 | 7.624 |
| Axes only, one epoch | 9.764 | 4.799 | 4.100 | 4.464 |

In the reference, **9.366 s remained** from the last `Metadata`
construction to the answer: 0.077 to re-enter exchange, 6.102 in it,
3.187 afterwards including worker shutdown, reconstruction and validation.
This interval starts **17.120 s into the process**. It is not a standalone
solve. The first 13 exchanges alone spent almost eight seconds expanding
metadata, work a worker-only cache still has to do.

The axes control's wall was close to [P3.49](dev-log-p349-repeat-control.md)'s
16.338 s worker-reply oracle, not a demonstration of beating it or the
12.149 s stock hit. The larger opportunity suggested here is to avoid
both repeated Python expansion **and** the sequence of relaxed solves
that learns which rules to expose. The reference's last epoch had both
axes and accumulated recipe work; supplying the former did not recreate
the latter. No timing here is a cache speedup or a bound.

## Same answer, different search

| Observed work | Reference, all | Reference, last | Axes only |
| --- | ---: | ---: | ---: |
| `Metadata.expand` calls | 4,066 | 590 | 599 |
| `RecipeDomains.domain` calls / uncached | 4,184 / 434 | 402 / 1 | 406 / 402 |
| `variant_changes` calls | 14,891 | 1,220 | 11,109 |
| `active_rules` calls | 711 | 80 | 599 |
| Frames | 53 | 21 | 34 |
| Request bytes incl. line feeds | 11,920,883 | 2,741,121 | 3,548,876 |
| Reply bytes incl. line feeds | 2,204,272 | 1,020,852 | 1,386,461 |
| SAT calls | 3,799 | 1,674 | 2,263 |
| Ordered selected entries over all frames | 53,584 | 24,559 | 33,778 |
| Request stream SHA-256 prefix | `4a8a28e5e087bfc0` | `112674e4467bdd29` | `81c6d7b466c8ad61` |

The reference reproduced P3.49's request digest and frames per epoch:
`0, 0, 1, 0, 0, 1, 2, 3, 5, 3, 6, 6, 5, 21`. At entry to epoch 14,
the recipe object had 401 cached domains (11,290 candidates), 510
cached rule entries, 1,201 matches and 1,900 cached pricing defaults.
The axes control began with **zero** of each. On a restart,
[`exchange_snapshots`](lib/spack/spack/solver/maxsat/adapter.py) adds
cached candidate rules to the current expansion frontier. Epoch 14's
first frame declared 1,421 domains (1,375,720 bytes); the control's
declared 101 (334,572 bytes). It ultimately declared nine additional
`@route` domains. No request frame was byte-identical across runs.

* Every worker reply reported `optimal` for its current restricted
  problem. Only the last four cost vectors matched when aligned from
  the end. Both final vectors were `[6,22,0,2,41,0,1,2,31,0,0,0,0,7,0,11]`.
  This does not establish global Spack optimality.
* Final selected keys matched, but only **1,202 of 1,204** values matched
  literally. All 395 package and 802 route decisions agreed. Two
  `@cycle` witnesses exchanged IDs 2 and 4. Matching each cut by its
  sorted incoming `(parent, candidate ID, allowed witness IDs)` tuples
  identified the same three cuts, two numbered differently. Under that
  relabeling the selections and selected requirement multisets agreed.
  This explains the difference; it does **not** pass byte parity.
* Compared canonical JSON bytes of the two full results, not just
  hashes. Verified ordered input mapping and satisfaction, exact closure
  with [`complete_graph`](share/spack/qa/pubgrub/paired.py), full root
  hashes, [`baseline.graph`](share/spack/qa/pubgrub/baseline.py), every
  `to_node_dict()`, native solved indices and cost, and 4,313
  reconstruction reasons. The 100 ordered roots (`4893e642ef9b80bb`),
  payload (`c4e24f3736b23ff0`) and actual ordered selector inventory
  (`a803ab39edfaf985`) reproduced P3.49. No new clingo trial.
* Both had 395 nodes, 3,102 typed edges (649 with virtuals) and 1,876
  identical variant values (1,197 booleans, 607 strings, 72 lists).
  The selector supplied six compiler externals and implicit libc;
  selected GCC 14.2.0 and glibc 2.39. Empty eligible and reused
  artifact hashes, no clingo retry or answer-cache reads or writes.

## Reproduction and limits

1. Use P3.49's offline HPC100 fixture and shipped defaults with only
   `concretizer:solver: maxsat`. Ubuntu 24.04 Zen 2, CPython 3.12.3
   `-Bs`, hash seed 0, builtin `9bf2c8fb3753`, cached clingo 5.5.0
   LEGACY, linked release worker `17e55e8c01a9`. In a private empty
   installation, warm compiler configuration, MPI provider index and
   factory setup **without solving**. Copy this state to two private
   homes. This controls index warmth, not all effects of a prior solve.
   Hold a fresh exclusive `flock -x -w 1800` on `p342-measure.lock` for
   preparation and each run separately; nice 19, 240 s process alarm
   per active run. No downloads, installs or host cache flushes.
2. In a private driver wrap the metadata constructor and exchange
   boundary. Record monotonic and process clocks, including exceptional
   exits. Count Python starts with `sys.monitoring`; at `_worker`
   return retain raw request and reply bytes for post-answer comparison.
   Observe selector return, worker PID, native result, reconstruction
   and cache events. Wall starts before Python launch; excludes lock
   wait, preparation, post-answer QA and shutdown.
3. Export only nonempty `RecipeDomains.axes` as ordered pairs of package,
   ordered variant names and lists of value tuples. Preserve types and
   insertion order, not sorted keys. Here 27 packages had 48 axes, each
   with one alternative (46 booleans and two strings). In the second
   process populate the empty axes mapping immediately after the first
   `Metadata.__init__`; reading and injection took 0.0006 s inside the
   API. **No** candidate lists, rule or price caches, choices, DAG,
   worker replies or learned state supplied. Run the normal factory,
   worker, reconstruction and validation. This seed depends on the
   completed reference search, not a known production key or policy.
4. For the optional continuation, preserve the single-threaded reference
   in memory by copy-on-write immediately before the final metadata
   rebuild (0.010 s fork included in reference). Close the child's copies
   of the worker pipes and park it without a worker. Require equality to
   the reference suffix from frame 33, including ordered selections,
   costs and search counters, excluding reply clocks and RSS. On failure
   discard it as here; do not replay or time another solve. Shared host,
   single observations, no attribution of wall differences to one change.
