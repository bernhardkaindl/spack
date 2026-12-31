# P3.60 — Wait for a concrete answer after P3.55–59

2026-12-31 · `solver/p360-shipped` · base `3a732b51b9ad` · shipped
factory settings, shared host. Six pairs, **12 requests in 12 new Python
processes**, no replay, reruns or solver changes.

**HPC100 still reversed on repeat.** MaxSAT saved 17.561 s cold but
took 7.568 s longer than the stock cache hit (63.8% more wait). Its
repeat fell from 25.220 to 19.427 s since
[P3.49](dev-log-p349-repeat-control.md); stock's fell from 12.149 to
11.859 s. The gap narrowed by about 5.504 s (42%) from P3.49's 13.072 s.
MaxSAT saved 9.993 s over one cold plus one repeat, and beat stock on
both M4 requests. **No incremental control was reused.**

## Time to `result.specs`

Wall seconds, **cold / identical repeat**. Ratio = **stock / selected**
for the same request (higher is faster, the inverse of P3.49's convention).
Saved = stock minus selected, in seconds. The pair ratio divides sums,
not individual ratios. Calculations precede rounding.

| Input | Factory | Startup | API | Wall | Ratio | Saved | Pair wall (ratio) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `m4+sigsegv` | clingo | 1.070 / 1.139 | 18.540 / 4.483 | 19.610 / 5.622 | 1 / 1 | 0 / 0 | 25.232 (1) |
| | maxsat | 1.105 / 1.040 | 7.700 / 1.233 | 8.805 / 2.273 | 2.227 / 2.473 | +10.805 / +3.349 | 11.078 (2.278) |
| | clingo-incremental | 1.249 / 1.131 | 19.695 / 4.735 | 20.944 / 5.866 | 0.936 / 0.958 | −1.334 / −0.244 | 26.810 (0.941) |
| HPC100 | clingo | 1.039 / 1.093 | 43.124 / 10.765 | 44.163 / 11.859 | 1 / 1 | 0 / 0 | 56.022 (1) |
| | maxsat | 1.367 / 1.026 | 25.235 / 18.401 | 26.602 / 19.427 | 1.660 / 0.610 | +17.561 / −7.568 | 46.029 (1.217) |
| | clingo-incremental | 1.212 / 1.069 | 42.213 / 10.919 | 43.425 / 11.988 | 1.017 / 0.989 | +0.738 / −0.130 | 55.413 (1.011) |

Changes in wall seconds; negative means less waiting. Historical deltas
use the published, rounded P3.49 times, not a concurrent control.

| Factory | M4 repeat − cold | M4 vs P3.49 | HPC100 repeat − cold | HPC100 vs P3.49 |
| --- | ---: | ---: | ---: | ---: |
| clingo | −13.988 | −1.074 / +0.164 | −32.305 | −2.077 / −0.290 |
| maxsat | −6.532 | +0.027 / +0.142 | −7.175 | −3.200 / −5.793 |
| clingo-incremental | −15.079 | +1.541 / +0.670 | −31.437 | −1.164 / +0.799 |

## What ran

Selected API components in seconds, not an additive breakdown.
`create_solver` for incremental makes a wrapper; it constructs the
ordinary solver inside `solve_with_stats`. On the two incremental
misses the guard check took 0.100 s (M4) and 0.216 s (HPC100).

| Input | Factory | Compiler check | `create_solver` | ASP setup | Cache check | Ground, cold | Solve, cold |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| M4 | clingo | 6.267 / 0.414 | 0.871 / 0.536 | 2.781 / 3.345 | 0.025 / 0.040 | 4.032 | 3.654 |
| | maxsat | 6.582 / 0.539 | 0.940 / 0.507 | — | — | — | — |
| | clingo-incremental | 6.127 / 0.493 | 0.005 / 0.005 | 2.915 / 3.465 | 0.026 / 0.040 | 4.598 | 4.085 |
| HPC100 | clingo | 6.308 / 0.462 | 0.756 / 0.473 | 5.711 / 6.558 | 0.072 / 0.582 | 8.519 | 16.612 |
| | maxsat | 6.321 / 0.387 | 0.808 / 0.470 | — | — | — | — |
| | clingo-incremental | 6.819 / 0.382 | 0.004 / 0.005 | 5.900 / 7.024 | 0.062 / 0.585 | 8.111 | 15.465 |

**Clingo paths.** Observed actual `ConcretizationCache.fetch` returns,
prefixes and stores. Stock and incremental each missed, searched and
stored on cold, then hit in their own directory (`concretization/v2`
vs `concretization/clingo-incremental-v2/v2`). Each key's sorted ASP
plus five rule files in load order matched byte for byte across all
four requests for that input:

* M4: `5pxlqbofabzc565twlhepfdiw7h6jyb3`, 14,223,896 bytes.
* HPC100: `qyqmis665lymfa66ufhwerpk22o32c2e`, 33,051,484 bytes.

Both incremental cold requests reported `fresh` for `multi-member one_of
requirement`; both repeats reported `cache` without a fallback reason.
Each miss created one ordinary control. Its identity matched at grounding,
search and driver return (call 0, exhausted, one optimum, no signal).
No supplied, previous or retained session. The hits had **zero callbacks**, no
control, load, grounding, solve or guard assignment. Incremental still
imported the binding on a hit; stock did not. Both rebuilt specs.

Compared compact JSON bytes of **every** ordered callback's cost vector
and ordered symbol strings between the two cold clingo paths. The last
callback was the first minimum on each search. Matched the winning
attributes and priorities, all 37 costs, 36 criteria, model counts,
search counters and canonical `Answer.to_dict()` bytes. Within each
process the searched or fetched `Answer` was the one
used to reconstruct. Within each pair the compressed entry and canonical
statistics were unchanged; hit statistics describe the earlier search.
Fingerprints here and below are SHA-256 prefixes.

| Input | Callbacks | Symbols, all / winner | Choices / conflicts / restarts | Callback bytes digest | Answer bytes (digest) |
| --- | ---: | ---: | ---: | --- | --- |
| M4 | 3 | 911 / 299 | 224 / 14 / 0 | `61adf0f326441add` | 18,804 (`3cc837c765b9acfc`) |
| HPC100 | 8 | 143,234 / 19,965 | 58,955 / 285 / 2 | `63c73645e6b6aa65` | 1,366,842 (`57557c85a60b0153`) |

**MaxSAT.** Four native answers, four distinct release workers, no
clingo retry or answer-cache reads or writes. Expansion and stream I/O
are inside `maxsat`; worker encode + optimize is inside the write,
flush and read interval. Validation is separate. Seconds except IPC.

| Input | `maxsat` | Expansion | Stream I/O | Worker encode + optimize | Validate | Total IPC bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| M4 | 0.162 / 0.164 | 0.013 / 0.018 | 0.003 / 0.004 | 0.001 / 0.001 | 0.001 / 0.001 | 14,078 / 14,099 |
| HPC100 | 18.048 / 17.474 | 6.894 / 5.756 | 6.180 / 5.828 | 5.630 / 5.291 | 0.045 / 0.048 | 12,578,037 / 12,578,022 |

Within each pair, matched raw request bytes including newlines, frames
per epoch, all ordered selections, frame costs and counters, solved
indices, final costs and reconstruction reasons. Compared replies
excluding clocks and peak RSS; their raw lengths varied.

* M4: 5 rounds, 0 restarts, 5,652 request bytes (`73812f58411ed43c`),
  53 choices, 84 SAT calls, 31 reasons.
* HPC100: **48 rounds, 12 restarts**, 10,617,983 request bytes
  (`35744bc5e9d07b35`), 47,733 choices, 3,376 SAT calls, 4,313 reasons.
  Frames per epoch: `0, 0, 1, 0, 0, 1, 2, 3, 5, 3, 6, 6, 21`.
  This matches [P3.57's batched repairs](dev-log-maxsat.md#p357---batch-active-boolean-repairs),
  not P3.49's 53 rounds and 13 restarts. The repeat gap still exceeded
  worker encode + optimize alone. No worker-only control was run here.

## Result and reuse checks

All six results per input matched exactly. Checked the ordered
`specs_by_input` keys, object identity and satisfaction of each concrete
root, no unsolved inputs, and exact transitive closure via
[`complete_graph`](share/spack/qa/pubgrub/paired.py). Compared compact,
sorted-key JSON **bytes** for the ordered input strings, full ordered
DAG hashes, [`baseline.graph`](share/spack/qa/pubgrub/baseline.py) and
all reachable `to_node_dict()` values keyed by full hash. This covers
targets, package hashes, typed variant values, externals, child hashes,
edge types and virtuals. Separately compared ordered flag details for
all seven compiler flag groups; all empty.

| Input | Nodes | Edges (with virtuals) | Variants (bool / string / list) | Node dictionaries | Payload bytes (digest) |
| --- | ---: | ---: | ---: | --- | --- |
| M4 | 9 | 29 (12) | 26 (13 / 10 / 3) | `f5d26c73816aeada` | 13,978 (`b3aae494f9aaee16`) |
| HPC100 | 395 | 3,102 (649) | 1,876 (1,197 / 607 / 72) | `7e8830d519d6f820` | 953,410 (`c4e24f3736b23ff0`) |

M4 root `5gxbsefa7amjkmtheyh36cgyjy2bs5lh`, `sigsegv=true`; HPC100
ordered root hash list `4893e642ef9b80bb`. Both payloads reproduce
P3.49. The actual selector ran once per request. Its ordered `to_dict()`
inventory was byte-identical across all 12 (`a803ab39edfaf985`): LLVM
18.1.3 and 20.1.2, GCC 12.4.0, 14.2.0 and 13.3.0 twice, implicit glibc
2.39. All selected external GCC 14.2.0 and glibc 2.39. The two clingo
`hash` choices were exactly these external hashes. Native `reused_hashes`
was empty. **Zero eligible and zero reused installed artifacts** despite
`reuse: true`; a cached answer is not installed-spec reuse.

## Reproduction and limits

1. Use [P3.43's offline pair procedure](dev-log-p343-default-perf.md)
   from a clean worktree at `3a732b51b9ad`. Ubuntu 24.04 Zen 2, CPython
   3.12.3 `-Bs`, `PYTHONHASHSEED=0`. Use the local `packages.yaml`
   (`40f15611c6ac8049`), cached builtin `9bf2c8fb37535a40d59fc22394c0647becf7ab04`,
   clingo 5.5.0 **LEGACY** (`1986379cf68fa121`) and existing release
   `spack-maxsat` (`17e55e8c01a91a5f`) symlinked under this tree's
   `lib/spack/spack/solver/maxsat/worker/target/release/`. Set `PYTHONPATH`
   to the extension directory and **this tree's** `lib/spack`; checked
   module paths, worker command and running executable identity.
2. Use six empty private homes outside the repo, each with its own
   temporary files, Spack config, data, state, caches and empty store.
   Copy only `packages.yaml`; no active environment, network, bootstrap,
   mirrors, upstreams or installs. Keep [shipped defaults](etc/spack/defaults/base/concretizer.yaml),
   changing only `concretizer:solver` for the opt-ins. Compared effective
   settings and copied package bytes: unified, reuse on, minimal duplicates
   with shipped limits, cache enabled without URL override, timeout 0,
   error on timeout, compiler mixing, host-compatible microarchitectures,
   default variant completion, no splicing, static analysis or tests.
3. One `m4+sigsegv` request per process in order clingo, maxsat,
   clingo-incremental; then all 100 `baseline.ROOTS` together in order
   (`hdf5+mpi netcdf-c+mpi` through `papi libceed heffte`), reversing
   factory order. Repeat each cold request immediately with identical
   arguments and home but a new process. Wrap **each pair** in
   `flock -x -w 1800 "$LOCK" nice -n 15` on the shared `p342-measure.lock`;
   release between pairs. Inside the driver prefix **each child** with
   `timeout -k 5s 240s`, not the lock wait or the whole pair.
4. Start the parent's monotonic clock just before child launch. Startup
   ends before spec parsing. API includes parsing, compiler check,
   `create_solver(context=ctx)`, `solve_with_stats(specs)`, all guards,
   IPC, reconstruction and validation through `result.specs`. Exclude
   fixture prep, lock wait, post-answer QA, serialization, shutdown and
   CLI rendering. Observe local `sys.monitoring` returns for the selector,
   cache, controls, `on_model`, driver, worker exchange and native model;
   record worker yields and `exchange_snapshots` starts. Retain callback
   candidates and frame bytes for comparison **after** the timestamp.

All 12 exited successfully with empty stdout and stderr. No timeout,
material discrepancy or excluded sample. One observation per cell with
instrumentation, shared-host noise and no host page-cache flush. P3.49
used nice 19 rather than 15. Warm recipe indexes can help even without
an answer hit. This is not a production hit-rate estimate, evidence of
global MaxSAT optimality, or an isolated effect of any one change since
P3.49.
