# P3.59 — From the last MaxSAT reply to validated specs

2026-12-31 · `solver/p359-postsearch` · base `8de4d6e71568` · private QA only.

**Keep the existing reconstruction.** Sharing a child's formatted label
saved 52 and 128 ms of graph assembly CPU, but neither the time from the
last reply to `result.specs` nor the total wait improved in either order.
Removed the trial change. One discovery, two opposite-order fresh HPC100
pairs and targeted QA; no further timing runs.

## Where the time went

One instrumented fresh HPC100 factory request took 23.065 s including
startup. The last complete worker reply arrived **3.872 s** before
`result.specs`. Wall seconds below include observation overhead. Rows are
disjoint; costs in the notes are **inside** the corresponding row.

| Work | Seconds | Detail |
| --- | ---: | --- |
| Reply through `exchange_snapshots` return | 0.060 | Includes decoding, checking the reply and final search checks |
| Exchange return to reconstruction | 0.016 | Includes worker shutdown |
| Assemble nodes, edges and reasons | 0.262 | 4,313 child labels: 0.126 s |
| Freeze virtuals | 0.013 | One postorder traversal |
| Inject patches | 0.454 | 100 root calls; 31 nodes with patches |
| Assign hashes and mark concrete | 2.028 | 1.900 content hashing, 0.053 marking, 0.036 DAG hash computation |
| Compiler, propagation and root checks | 0.015 | Includes setup and policy checks |
| Recipe and dependency guard checks | 0.545 | 393 `RecipeDomains.validate` calls: 0.053 s |
| Check rule satisfaction and edge types | 0.337 | All selected fresh rules |
| Check unification on reconstructed nodes | 0.052 | `unification_problem` |
| Return native model to factory | 0.007 | Before `_result` |
| Factory validation through `result.specs` | 0.084 | 0.050 unifying by hash, 0.010 deprecations, 0.022 answer traversal, <0.001 input mapping |

**Hashing was mostly distinct recipe work.** The 393 `content_hash`
calls covered 392 qualified package names. Canonical source hashing took
1.495 s, including 1.233 s in `package_ast`. The selected spec affects
multimethod resolution; source artifacts and selected patches also feed
the content hash. A name alone is not a reuse key. Separately traversing
each returned root counted 5,057 node and 32,797 edge occurrences across
roots. Overlap does not justify skipping patch injection: dependency
patches can depend on the incoming parent and its conditions.

## One formatting trial

In [`Metadata.reconstruct`](lib/spack/spack/solver/maxsat/adapter.py),
4,313 calls to `label(child)` saw only 347 child objects. No object's
label varied during assembly. Calls after the first per object accounted
for 0.116 s in discovery. The candidate kept strings by `id(child)`
only within assembly, while the nodes were live and before patch
injection. It cleared the map before adding a different direct child
of the same name, since merging edges can constrain an existing subtree.
It still added every edge and appended every reason in order. No change
to hashing, validation, unification, splice handling or the result API.

Lightly observed seconds. A = base, B = trial. Assembly runs from
reconstruction entry through recursive root visits. Tail ends at the
validated answer. CPU is Python process time; total wall includes startup.

| Pair | Arm | Assembly CPU | Tail CPU | Tail wall | API wall | Total wall |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | A | 0.191 | 3.100 | 3.119 | 20.937 | 22.421 |
| 1 | B | 0.139 | 3.133 | 3.156 | 21.374 | 22.678 |
| 2 | B | 0.122 | 3.717 | 3.840 | 23.797 | 25.060 |
| 2 | A | 0.249 | 3.587 | 3.687 | 22.035 | 23.428 |

Tail wall increased by 0.037 and 0.154 s; total wall by 0.257 and
1.632 s. Variation outside assembly exceeded the local saving. These
shared-host samples do **not** establish a causal slowdown. Starting at
exchange return, as in [P3.54](dev-log-p354-final-epoch.md), the base
tails were 3.062 and 3.623 s. Do not treat the discovery breakdown as
fixed costs: `_result` alone took 0.518–0.627 s in the lighter pairs.

## Parity and controls

All nine requests returned natively with one real worker each, no fallback
or answer cache access. The single A/B correctness pairs took 2.218 / 2.386 s
total on M4 and 23.662 / 23.988 s on frozen HPC100. Counts and SHA-256
prefixes identify the matching results:

| Input | Nodes / edges (virtual) | Variants: bool / string / list | Eligible / reused | Reasons | Payload |
| --- | ---: | ---: | ---: | ---: | --- |
| Fresh HPC100 | 395 / 3,102 (649) | 1,197 / 607 / 72 | 0 / 0 | 4,313 | `c4e24f3736b23ff0` |
| `m4+sigsegv` | 9 / 29 (12) | 13 / 10 / 3 | 0 / 0 | 31 | `b3aae494f9aaee16` |
| Frozen HPC100 | 403 / 3,160 (667) | 1,243 / 617 / 75 | 81 / 64 | 3,906 | `997e4913e0ffab0c` |

The native costs in table order were
`[6,22,0,2,41,0,1,2,31,0,0,0,0,7,0,11]`,
`[0,0,0,0,0,0,0,0,0,0,0,0,0,7,0,0]` and
`[6,18,0,2,39,0,327,1,2,29,2,2,0,1,0,14,0,0,0,0,0,11]`.

* Compared bytes, not just digests: ordered inputs and root hashes,
  [`baseline.graph`](share/spack/qa/pubgrub/baseline.py), each
  `to_node_dict()`, typed variants, ordered edges, virtuals, flag maps
  (all seven groups empty), actual selector inventories and reuse, solved
  indices, answer order, criteria, native costs and all reasons. Checked
  root satisfaction, input mapping identity and exact closure with
  [`complete_graph`](share/spack/qa/pubgrub/paired.py).
* Raw worker requests and ordered choices, costs and SAT counts matched
  between arms. Fresh HPC100 reproduced 53 frames, 53,584 choices, 3,799
  SAT calls and request digest `4a8a28e5e087bfc0`. A focused M4 spy
  confirmed one compiler formatting call with both C and C++ reasons.
  `BuiltinRecipes.test_virtual_root_result_mapping` also passed.
* Both archived pairs in each `p340-large-{fresh,frozen}.jsonl` matched
  on the complete recorded graph, ordered roots and eligible/reused hashes
  for stock and native, plus the native cost vector. Stock objectives
  differ in layout. M4 matched the stock fresh graph's exact closure at
  `5gxbsefa7amjkmtheyh36cgyjy2bs5lh`. Fresh and M4 also reproduced
  [P3.49](dev-log-p349-repeat-control.md)'s full payload prefixes.
  All 64 reused node dictionaries matched `p328-inventory.json` after
  removing the separate hash key. No new clingo solve.

## Reproduction boundary

Use P3.49's shipped defaults except `concretizer:solver: maxsat`, empty
private stores, builtin `9bf2c8fb3753`, release worker `17e55e8c01a9`,
CPython 3.12.3 `-Bs`, hash seed 0 and cached clingo 5.5.0 LEGACY on
Ubuntu 24.04, Zen 2. Warm
compiler configuration, MPI provider index and factory creation without
solving, then clone that private home per process. Use `baseline.ROOTS`
in order, or M4; pass `baseline.FrozenInventory` only for the reuse pair.
Each run took the shared `p342-measure.lock` separately with
`flock -w 1800`, `nice -n 15 timeout -k 6 240`. No downloads or installs.

Use local `sys.monitoring` events for worker, selector, native model,
reconstruction and factory boundaries. Read `encoding._worker`'s last
`received` timestamp before JSON decoding; start tail CPU on that
function's return. In discovery only, time reconstruction and `_result`
line ranges and nested calls. In pairs, use a one-shot line marker after
root assembly instead. API starts before parsing and includes compiler
checks, `create_solver` and `solve_with_stats`; total starts before Python
exec. Exclude fixture preparation, lock wait, post-answer comparisons,
serialization, CLI rendering and interpreter shutdown.
