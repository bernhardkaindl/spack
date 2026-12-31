# P3.49 — Repeating shipped factory requests after P3.45

2026-12-31 · `solver/p349-repeat-control` · base `ce88a6cea211`,
including [P3.45](dev-log-p345-restart-cost.md) (`2c86f0b0b6dc`).
Shared host, exploratory. No shipped solver, worker or cache changes.

**HPC100 still took 13.072 s longer on repeat with MaxSAT than with
stock clingo** (2.076× stock). That is 99.6% of the 13.120 s gap in
[P3.43](dev-log-p343-default-perf.md) (2.127× then). MaxSAT saved
16.437 s cold and beat stock on both M4 requests. One pair per case,
no reruns: neither the small difference between runs nor the change
in cold time isolates the effect of P3.45.

## Shipped factory times

Seconds, **cold / repeat**, including interpreter startup in wall.
Ratios use stock wall for the corresponding request. Pair sums count
one of each, not an assumed hit rate. Calculations precede rounding.

| Input | Factory | Startup | API | Wall | × stock | Pair sum (× stock) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `m4+sigsegv` | clingo | 1.080 / 1.114 | 19.604 / 4.343 | 20.684 / 5.458 | 1 / 1 | 26.141 (1) |
| | maxsat | 1.288 / 1.017 | 7.490 / 1.114 | 8.778 / 2.131 | 0.424 / 0.390 | 10.910 (0.417) |
| | clingo-incremental | 1.064 / 1.028 | 18.339 / 4.168 | 19.403 / 5.196 | 0.938 / 0.952 | 24.599 (0.941) |
| HPC100 | clingo | 1.116 / 1.096 | 45.123 / 11.052 | 46.240 / 12.149 | 1 / 1 | 58.388 (1) |
| | maxsat | 1.058 / 1.194 | 28.745 / 24.027 | 29.802 / 25.220 | 0.645 / 2.076 | 55.023 (0.942) |
| | clingo-incremental | 1.063 / 1.099 | 43.526 / 10.090 | 44.589 / 11.189 | 0.964 / 0.921 | 55.778 (0.955) |

## What a worker-only cache would miss

The one private HPC100 repeat with **no worker process** took **16.338 s**
to the answer (1.398 startup, 14.940 API), **4.190 s above the stock
hit**. This is a diagnostic oracle, not a shipped route, speedup
estimate or lower bound. It knows the entire reply sequence in advance.
There is no general cache key, invalidation, miss or lookup policy.

* The real native HPC100 cold / repeat spent 21.648 / 22.930 s in
  `maxsat`, including 7.354 / 8.640 s expanding metadata. The stream
  exchange took 7.360 / 8.162 s, **including** 6.657 / 7.428 s of
  worker encode + optimize. Stock still spent 7.204 s in ASP setup
  on its hit, but did not ground or solve.
* The control spent 13.905 s in `maxsat`: 7.921 s expanding metadata,
  0.031 s in stream exchange and 5.953 s elsewhere in that phase.
  Responding for free at the worker boundary still requires Python to
  expand and restart domains, price and serialize frames, check replies
  and reconstruct the graph. Startup, factory setup and validation also
  remain. The control's reply timing fields are recorded numbers, not
  work done by the control. Expansion time varied on this shared host.

All three HPC100 native paths made 53 requests in 14 epochs (13 restarts).
Frames per epoch: `0, 0, 1, 0, 0, 1, 2, 3, 5, 3, 6, 6, 5, 21`. Counting
root declarations alone misses four empty epochs. Requests matched byte
for byte: 11,920,883 bytes, SHA-256 prefix `4a8a28e5e087bfc0`. Real
cold / repeat replies were 2,204,233 / 2,204,276 bytes. The control
matched **all** repeat reply bytes (`6c963dd469c2226b`), not just costs.
Its 14,125,159 logical bytes did not cross a process boundary. On all
three paths the 53,584 ordered choices, frame cost vectors, 3,799 SAT
calls, core/probe counts and 4,313 reconstruction reasons matched.

## Result and route checks

All 13 Python processes returned satisfying, complete results. Checked
ordered input mapping, identity and satisfaction per root, full root
hashes and exact closure via [`complete_graph`](share/spack/qa/pubgrub/paired.py).
Compared compact sorted-key JSON **bytes**, not just digests, for inputs,
ordered hashes, [`baseline.graph`](share/spack/qa/pubgrub/baseline.py)
and every reachable `to_node_dict()` keyed by DAG hash. This includes
typed variant **values**, flags, targets, externals, child hashes, edge
types and virtuals. Both payload prefixes reproduce P3.43.

* Six M4 results: root `5gxbsefa7amjkmtheyh36cgyjy2bs5lh`,
  `sigsegv=true`, 9 nodes, 29 edges, 26 variants
  (13 booleans, 10 strings, 3 lists), payload `b3aae494f9aaee16`.
* Seven HPC100 results including the control: ordered root hashes
  `4893e642ef9b80bb`, 395 nodes, 3,102 edges (649 with virtuals),
  1,876 variants (1,197 booleans, 607 strings, 72 lists), payload
  `c4e24f3736b23ff0`. Control and native repeat also matched on the
  final native model apart from phase timings.
* Observed `ReusableSpecsSelector.reusable_specs` on return, without
  calling it again. Ordered full `to_dict()` inventories were byte
  identical (`a803ab39edfaf985`): six configured compiler externals
  plus implicit libc. All selected GCC 14.2.0 and glibc 2.39. Clingo's
  two `hash` choices were external; native `reused_hashes` was empty.
  No eligible or reused installed artifacts, despite `reuse: true`.

`sys.monitoring` observed cache fetches, prefix digests and stores,
actual clingo answers, native `_run` returns and worker process yields.
Stock and incremental each missed, solved to exhaustion and stored
`5pxlqbofab…` (M4) or `qyqmis665l…` (HPC100) in separate namespaces.
Both incremental cold requests reported `fresh` for
`multi-member one_of requirement`. Both repeats reported `cache`,
no fallback reason.
Neither backend loaded a program, grounded or solved on its hit; no
incremental control was reused. The compressed entry and canonical
statistics stayed byte-identical **within each pair**. Canonical
`Answer` bytes also matched **between** clingo backends per input.

All four real MaxSAT requests started separate workers with no fallback
or answer-cache access. M4 used five frames, no restarts, 5,652 request
bytes and 14,076 / 14,083 total IPC bytes; ordered choices, costs and 31
reconstruction reasons matched. Warmer recipe indexes can still help:
the M4 compiler check alone fell from 6.545 to 0.394 s for MaxSAT.

## Reproduction and timing boundary

Use [P3.43's offline fixture and pair driver](dev-log-p343-default-perf.md)
at this base. Link the cached release `spack-maxsat` into this tree's
`lib/spack/spack/solver/maxsat/worker/target/release/` (SHA-256 prefix
`17e55e8c01a9`). Ubuntu 24.04, Zen 2. Use CPython 3.12.3 `-Bs`,
`PYTHONHASHSEED=0`, cached clingo **5.5.0 LEGACY** and builtin
`9bf2c8fb37535a40d59fc22394c0647becf7ab04`. Copy only the configured
`packages.yaml` into each case: GCC 12.4.0, 13.3.0 (twice), 14.2.0 and
LLVM 18.1.3, 20.1.2. Private HOME, temporary files, Spack config, data,
state, caches and empty store **per workload and backend**. No network,
active environment, bootstrap, mirrors, upstreams or installs.

Keep [shipped defaults](etc/spack/defaults/base/concretizer.yaml), changing
only `concretizer:solver` for the opt-ins: unify and reuse true, minimal
duplicates with shipped limits, answer cache enabled with no URL override,
timeout 0, error on timeout, compiler mixing, host-compatible microarchitectures,
default variant completion, no splicing, static analysis or tests. Check
effective settings and copied package configuration for equality.
Request `m4+sigsegv` or all 100
[`ROOTS`](share/spack/qa/pubgrub/baseline.py) in order, unified. Start
empty, then repeat identically in a **new Python process** with that
case's private caches. Do not flush the host page cache.

Run M4 in order clingo, maxsat, clingo-incremental, then HPC100 in
reverse order. For each pair and the separate control take a new
`flock -x -w 1800 "$LOCK"` on the shared `p342-measure.lock`, wrapping
`nice -n 19 timeout -k 5s 420s python3.12 -Bs` and the private driver.
Release between cases. Stop on any failed check, without retries.

Wall starts in the parent just before launching Python and ends on
`result.specs` in the child (Linux monotonic clock). Startup ends before
spec parsing. API includes parsing, `ensure_compilers_in_configuration`,
`create_solver`, `solve_with_stats`, retries, IPC, validation and
reconstruction. Excludes lock wait, fixture preparation, post-answer QA,
serialization of evidence, process shutdown and CLI rendering.

## Independent repeat control procedure

1. Before the actual HPC100 MaxSAT repeat, copy its post-cold private
   directory, preserving timestamps. During the real repeat observe
   `PY_START` on `adapter.exchange_snapshots` and `PY_RETURN` on
   `encoding._worker` with `sys.monitoring`. At each start record the
   number of completed frames. At each return retain the exact local
   `frame` and `response` bytes, including line feeds. Save these only
   **after** the answer timestamp. Do not re-encode JSON or sort fields.
2. After the six shipped pairs, restore that post-cold snapshot at the
   same absolute HOME. Start one more Python process with the same
   inputs, settings, hash seed and instrumentation. In this private
   control only, replace `encoding._worker_process` with an in-process
   stream. Leave factory, metadata expansion, restarts, pricing,
   serialization, protocol checks, cost verification, reconstruction
   and validation in place. Include reading the tape in wall time.
3. Require exactly the recorded start offsets, in order, **including
   repeated offsets**. On each `stdin.write`, require the expected
   epoch and byte equality against the next recorded request. Only
   after that write and flush allow `stdout.readline` to return the
   corresponding raw reply once. Fail on any divergence, fallback,
   out-of-order operation, missing or extra frame, restart or unread
   byte. Check the complete results as for a real solve.
