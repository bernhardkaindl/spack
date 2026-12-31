# P3.47 — FFTW factory pairs

2026-12-31 · `09480b68368a` · experimental, not defaults.

**MaxSAT proved both conflicts before search.** Median process wait fell by
94.32% for MPI/quad and 93.78% for the exact-set conflict. This is not a
faster Rust UNSAT search. The compatible case matched stock
at 1.87×, below the 2× goal. No timeouts, retries or semantic mismatches
in six pairs. Two pairs per case do not establish general performance.

## Workloads and measurement

Used the [P3.44 fixture](dev-log-p344-search-pairs.md#replay) on the same
shared Linux Ubuntu 24.04 Zen 2 host. Python 3.12.3, clingo 5.5.0 LEGACY,
builtin `9bf2c8fb3753`, existing compiler config and release Rust binary
(SHA-256 prefixes `40f15611c6ac` and `17e55e8c01a9`). Private empty store,
no active environment, provider index warmed without solving. Hash seed 0,
unified, minimal duplicates, installed reuse and answer cache off.

For each case copied [`baseline.ROOTS`](share/spack/qa/pubgrub/baseline.py)
and changed only index 15 (`fftw`), preserving order:

| Case | Replacement | Appended |
| --- | --- | --- |
| `quad100` | `fftw+mpi precision:=quad` | — |
| `ok100` | `fftw+mpi precision:=double,float` | — |
| `libemos101` | `fftw precision:=double` | `libemos` |

An ephemeral driver registered these in [`paired.CASES`](share/spack/qa/pubgrub/paired.py)
and called `paired.trial(engine, case, "minimal", reuse="false", unify="true")`.
Fresh processes in order `clingo`, `maxsat-factory`, `maxsat-factory`,
`clingo`, with `nice -n 19` and a separate `flock -w 1800` per case.
Limits: 120 s search, 180 s process. Counted
successful `spack-maxsat` launches at `subprocess.Popen` in each interpreter;
sampled `paired.tree_pss` every ~200 ms on both sides. Sampling can miss peaks.

## Wait and memory

Pair 1, pair 2 → median. Process wall includes startup, reporting and exit;
API is `baseline.measure` wall. Ratios are stock / MaxSAT, wait changes
relative to stock, computed before rounding.

| Case | Factory | API s | Process s | Sampled peak tree PSS MiB |
| --- | --- | --- | --- | --- |
| `quad100` | Stock | 42.201, 37.730 → 39.966 | 44.233, 39.460 → 41.847 | 2047.7, 2049.8 → 2048.8 |
| `quad100` | MaxSAT | 1.011, 1.105 → 1.058 | 2.338, 2.418 → 2.378 | 61.6, 58.8 → 60.2 |
| `ok100` | Stock | 36.350, 35.422 → 35.886 | 37.896, 36.991 → 37.444 | 2048.1, 2050.1 → 2049.1 |
| `ok100` | MaxSAT | 18.749, 18.800 → 18.775 | 20.079, 20.039 → 20.059 | 187.5, 191.8 → 189.7 |
| `libemos101` | Stock | 40.246, 39.377 → 39.812 | 41.861, 41.185 → 41.523 | 2054.1, 2049.8 → 2051.9 |
| `libemos101` | MaxSAT | 1.281, 1.235 → 1.258 | 2.612, 2.550 → 2.581 | 69.8, 72.4 → 71.1 |

| Case | API ratio | API wait | Process ratio | Process wait |
| --- | ---: | ---: | ---: | ---: |
| `quad100` | 37.76× | −38.907 s (−97.35%) | 17.60× | −39.469 s (−94.32%) |
| `ok100` | 1.91× | −17.111 s (−47.68%) | 1.87× | −17.384 s (−46.43%) |
| `libemos101` | 31.65× | −38.554 s (−96.84%) | 16.09× | −38.942 s (−93.78%) |

## Correctness and route

Checked ordered inputs, settings, revisions, backend, fallback status and
eligible hashes on every run. The driver checked specific causes for each
failure rather than matching UNSAT status or requiring identical text.

**`quad100` — UNSAT.** Same ordered inputs as P3.44. Stock again made
60,879 choices and hit 275 conflicts (18.828 and 17.086 s solve phase).
Unlike [P3.44](dev-log-p344-search-pairs.md), both MaxSAT requests proved
the contradiction before worker startup, without retrying clingo. Checked
the explicit request, `precision=quad` and `+mpi` in both explanations
and the exact recipe message `fftw: Quad precision is not supported in MPI`.
Native reports the sufficient root; only stock includes the AMReX path
and repeats the message. The explanations are not textually identical.

**`ok100` — SAT.** One streaming Rust worker per MaxSAT run, 53 rounds,
13 restarts each. Stock made 62,767 choices and hit 287 conflicts each time.
`paired.agreement`: `same DAG` twice. All four matched all 100 ordered root
hashes and the full reachable graph by canonical JSON: 395 nodes, 1,876 typed
variant entries, 3,102 edges including dependency hashes, flags and virtuals.
Package, version, target and external status matched. Eligible and actually
reused hash lists were explicitly empty. FFTW 3.3.11 had MPI and precisely
`double,float`, hash `7mbp4i4nc3bdhjorglkvrfikdfgfuqpx`. SHA-256 prefixes
of compact, key-sorted JSON: `root_hashes` `4893e642ef9b80bb`, `nodes`
`74b1e0c2a3e1c27a`.

**`libemos101` — UNSAT.** Stock made 68,420 choices and hit 349 conflicts
(19.389 and 18.204 s solve phase). Both explanations identified `float` as
the only extra value in FFTW `precision`. Stock names the FFTW node, not
the dependency path. Native names both explicit roots, states that
`precision:=double` excludes `float` and gives the mandatory edge
`'libemos' requires 'fftw precision=double,float'`. Neither MaxSAT run
launched the worker or fell back.
