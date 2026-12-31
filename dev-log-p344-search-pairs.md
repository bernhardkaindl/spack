# P3.44 — search-heavy factory controls

2026-12-31 · `b32e3e5b508c` · experimental, not defaults.

**Neither clears the 2× process-wall target.** Native MaxSAT saved 8.423 s
on one JupyterLab root. The 100-root failure took 5.663 s longer including
clingo retry; it establishes a search-heavy control, not a native UNSAT proof.

## Fresh-process pairs

Cells show pair 1, pair 2 → median. Pair 2 reversed the engine order.
API is `baseline.measure` wall; process includes startup,
reporting and exit. The driver sampled `paired.tree_pss(pid)` on communication
timeouts about every 200 ms for **both** engines. These peaks can miss spikes.

| Case | Requested → actual | API s | Process s | Peak tree PSS MiB |
| --- | --- | --- | --- | --- |
| `quad100` | Stock clingo | 37.394, 36.656 → 37.025 | 38.985, 38.188 → 38.587 | 2049.9, 2046.7 → 2048.3 |
| `quad100` | MaxSAT → clingo | 43.341, 41.767 → 42.554 | 44.958, 43.542 → 44.250 | 2047.8, 2049.0 → 2048.4 |
| `py-jupyterlab` | Stock clingo | 17.035, 17.701 → 17.368 | 18.346, 19.134 → 18.740 | 1118.3, 1095.2 → 1106.7 |
| `py-jupyterlab` | MaxSAT native | 8.984, 9.026 → 9.005 | 10.246, 10.389 → 10.317 | 92.3, 92.4 → 92.4 |

Ratios are stock / requested MaxSAT factory. Wait changes are relative to
stock, from unrounded medians. Two pairs on a shared host are exploratory.

| Case | API ratio | API wait | Process ratio | Process wait |
| --- | ---: | ---: | ---: | ---: |
| `quad100` including retry | 0.87× | +5.529 s (+14.93%) | 0.87× | +5.663 s (+14.68%) |
| `py-jupyterlab` native | 1.93× | −8.363 s (−48.15%) | 1.82× | −8.423 s (−44.95%) |

## Correctness and route

**`quad100` — UNSAT.** All four matched the ordered inputs and full diagnostic
byte for byte (UTF-8 SHA-256 prefix `08b9cd0d23b2012a`).
`fftw: Quad precision is not supported in MPI` appeared twice.
Both `precision=quad` and `+mpi` traced to the explicit FFTW request and
`amrex depends on fftw@3 when ~cuda+fft~rocm~sycl` from explicit AMReX.
Stock saw 1,266 possible packages; its solve phase took 16.373 and 16.256 s.
All four clingo searches reported 60,879 choices, 275 conflicts and 8 models.
Both MaxSAT requests started Rust, then retried clingo: `no solution in the
restricted MaxSAT domains`. `paired.agreement` rejected both as native
comparisons. The table measures only total factory cost for this failure.

**`py-jupyterlab` — SAT.** Both stock searches saw 900 possible packages,
29,531 choices, 275 conflicts and 10 models (solve: 8.323 and 8.393 s).
Both MaxSAT runs completed
natively (112 rounds each, no fallback). `paired.agreement`: `same DAG`
twice. All four matched the ordered request and root (4.6.6,
`o4ba5bwxrxsugm73daafx6axdno6l7nq`), complete reachable closure and
canonical JSON node payloads: 221 nodes, 471 typed variant entries,
1,615 edges including hashes, flags and virtuals. Package, version, target
and external markers matched, including external GCC 14.2.0 and glibc 2.39.
Eligible and actually reused hash lists were explicitly empty in every
SAT result. No claim about enabled reuse, cache hits or global optimality.

## Replay

Linux Ubuntu 24.04 Zen 2, Python 3.12.3, clingo **5.5.0 LEGACY**,
builtin `9bf2c8fb37535a40d59fc22394c0647becf7ab04`, existing compiler
configuration (six entries; `packages.yaml` SHA-256 prefix `40f15611c6ac`).
Linked the existing `spack-maxsat` release binary (`17e55e8c01a9` SHA-256
prefix) at the worktree's `lib/spack/spack/solver/maxsat/worker/target/release/`.
Private home, config, empty store and caches; warmed the recipe provider index
without solving. No active environment, installed reuse, answer cache, mirrors,
upstreams or bootstrap. `PYTHONHASHSEED=0`, 120 s search limit with errors on
timeout, 180 s process cap. No timeouts.

Used [`paired.trial`](share/spack/qa/pubgrub/paired.py) with
[`baseline.py`](share/spack/qa/pubgrub/baseline.py), not the standalone
adapter. Replay each `case` separately under `flock -w 1800 "$lock"`, releasing
between cases. For a replay without the extra PSS sampling, put `lib/spack`,
the QA directory and cached binding on `PYTHONPATH` and pass `quad100` or
`py-jupyterlab` as the script argument:

```python
import json, sys, baseline, paired

case, = sys.argv[1:]
roots = baseline.ROOTS.copy()
assert len(roots) == 100 and roots[15] == "fftw"
roots[15] = "fftw+mpi precision:=quad"
paired.CASES.update({"quad100": roots, "py-jupyterlab": ["py-jupyterlab"]})
for engine in ("clingo", "maxsat-factory", "maxsat-factory", "clingo"):
    record = paired.trial(engine, case, "minimal", reuse="false", unify="true")
    print(json.dumps(record), flush=True)
```
