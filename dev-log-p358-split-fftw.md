# P3.58 — two-source FFTW conflict at 101 roots

2026-12-31 · `5a51ac1c7bfd` plus QA changes only. The
[two-source proof](lib/spack/docs/solver/maxsat-exact-conflicts.md#two-sources-for-the-same-build)
from `17ccac98ed4f` saved **39.399 s** of median process wait by avoiding
search. The compatible control saved **17.681 s** with a matching graph,
below the 2× goal. Four verified pairs; no timeouts, fallback or mismatch.

## Inputs and route

In both cases replaced `baseline.ROOTS[15]` and appended `pfft` at index
100. All other HPC100 requests and their order are unchanged. Neither
request sets MPI directly on FFTW.

- **`fftw-split`** — `fftw precision:=quad`. Stock made 58,234 choices
  and hit 258 conflicts in each solve (16.873 and 17.865 s solve phase).
  Both sides named the explicit FFTW and PFFT inputs, PFFT's mandatory
  `fftw+mpi+pfft_patches` dependency, `precision=quad`, `+mpi` and
  `fftw: Quad precision is not supported in MPI`. Stock also names AMReX
  and repeats the message; native reports just the sufficient causes.
  Neither MaxSAT request launched a worker. This is a pre-search proof,
  **not** a faster Rust UNSAT search.
- **`fftw-split-control`** — `fftw precision:=double,float`. Stock made
  58,580 choices and hit 282 conflicts each time. Each native run used
  one worker, 53 rounds and 13 domain restarts. PFFT 1.0.8-alpha
  (`wgbcce4e5ebkseq4jx33y7gez7vhszda`) had a direct build/link edge to
  FFTW 3.3.11 (`qlasuuhadqh5befi6fsdcpjra2z2yctz`), with `+mpi`,
  `+pfft_patches` and exactly `double,float`.

All four SAT results matched all 101 ordered root hashes and the complete
reachable graph: 396 nodes, 1,878 typed variant entries, 3,112 edges
including flags and virtuals. Package, version, target, external status and
patches matched. Eligible and actually reused hash lists were empty.
Compact key-sorted JSON SHA-256 prefixes: `root_hashes` `c30eb8a9ca782b3c`,
`nodes` `21fac18684fa34eb`.

## Individual samples and medians

Pair 1, pair 2 → median. API wall is `baseline.measure`; process wall
includes startup, reporting and exit. Ratios are stock / MaxSAT. Wait
changes use unrounded medians relative to stock.

| Case | Factory | API s | Process s | Sampled peak tree PSS MiB |
| --- | --- | --- | --- | --- |
| `fftw-split` | Stock | 38.654, 41.778 → 40.216 | 40.371, 43.495 → 41.933 | 2069.6, 2068.9 → 2069.3 |
| `fftw-split` | MaxSAT | 1.208, 1.219 → 1.213 | 2.574, 2.493 → 2.534 | 71.5, 66.7 → 69.1 |
| `fftw-split-control` | Stock | 35.245, 39.670 → 37.458 | 36.858, 41.368 → 39.113 | 2062.5, 2059.2 → 2060.8 |
| `fftw-split-control` | MaxSAT | 18.724, 21.118 → 19.921 | 20.104, 22.760 → 21.432 | 188.2, 188.2 → 188.2 |

| Case | API ratio | API wait | Process ratio | Process wait |
| --- | ---: | ---: | ---: | ---: |
| `fftw-split` | 33.15× | −39.003 s (−96.98%) | 16.55× | −39.399 s (−93.96%) |
| `fftw-split-control` | 1.88× | −17.536 s (−46.82%) | 1.82× | −17.681 s (−45.21%) |

## Replay

Used the [P3.47 private fixture](dev-log-p347-fftw-pairs.md#workloads-and-measurement):
Ubuntu 24.04 Zen 2, Python 3.12.3, clingo 5.5.0 LEGACY, builtin `9bf2c8fb3753`,
same compiler config and linked release binary. Empty private store, warm
provider index, no active environment, installed reuse or answer cache.
120 s search and 180 s process limits. For one stock-first pair, with
`case` set to either name above:

```sh
PYTHONHASHSEED=0 flock -w 1800 "$lock" nice -n 19 \
    python3 share/spack/qa/pubgrub/paired.py --factory --duplicates minimal \
    --unify true --reuse false --pairs 1 --case "$case"
```

The measurement driver called `paired.trial` in fresh processes, reversing
the order for pair 2 and releasing the lock after **each pair**. It sampled
`paired.tree_pss` about every 200 ms; samples can miss peaks. Worker counts
come from calls to `encoding._worker_process`, not RSS samples. Nine focused
tests passed. Rechecked all four pairs and the six earlier P3.47 pairs with
`paired.agreement`. Two pairs per case on a shared machine are exploratory,
not a general performance estimate.
