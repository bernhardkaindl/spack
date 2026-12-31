# Spack solver improvements: decision and measurements

**2026-12-31 | Keep `clingo` as the default.** With the shipped settings
MaxSAT saved 13.7 seconds on the first HPC100 solve but **lost 13.1 seconds
on repeat**. It matched the graph both times. Early contradiction proofs
help, but paying for both solvers on a late failure hurts. The current
incremental factory grounded every measured builtin edit afresh. Neither
alternative passes the default-switch gates.

This is the rolling summary. Replace comparisons when their code, inputs
or eligibility change; retain individual samples and failed checks in the
linked development logs. **Ratio = stock seconds / selected seconds**;
above 1 is faster. Wait change is `(selected / stock - 1) * 100`.
Times include fallback when it happened. Do not compare rows from different
timing boundaries or add speedups across workloads.

## Shipped settings: time to the answer

[P3.43 observations](dev-log-p343-default-perf.md), `d2161101c13a`.
One cold request and one identical repeat per factory, separate processes,
empty install store, configured compilers, `reuse: true`, answer cache
enabled. Wall starts before Python and ends at the concrete specs. It
includes compiler discovery but not subsequent reporting or exit. Each
backend warmed only its own caches. These are not CLI or install times.

| Workload | Stock (s) | MaxSAT (s) | Ratio | Incremental (s) | Ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| M4 cold | 20.071 | 8.597 | 2.33x | 22.859 | 0.88x |
| M4 repeat | 5.703 | 2.311 | 2.47x | 6.270 | 0.91x |
| HPC100 cold | 42.864 | 29.180 | 1.47x | 41.671 | 1.03x |
| HPC100 repeat | 11.643 | 24.762 | **0.47x** | 11.782 | 0.99x |

All six answers per workload matched, including ordered hashes, typed
variants, edges and full node dictionaries. Stock and incremental both
missed then hit **separate** answer caches. Both incremental misses used
ordinary clingo because of `one_of`. Neither hit reused a grounded control.
MaxSAT ran a new worker every time: 5 rounds on M4, 53 rounds and 13
restarts on HPC100. The HPC100 repeat regression (+112.7%) is a blocker,
not cancelled by a cold win. See the [cache decision](lib/spack/docs/solver/maxsat-cache.md).

## Fresh MaxSAT vs stock, answer cache off

[P3.42](dev-log-p342-maxsat-perf.md) at `4b06b02c8c30` and
[P3.44](dev-log-p344-search-pairs.md) at `b32e3e5b508c`: median process
wall, two alternating fresh-process pairs per case, including startup and
reporting. Unified, minimal duplicates, reuse off, warm provider index.
Shared Linux/Zen 2, Python 3.12.3, clingo 5.5.0 LEGACY, builtin `9bf2c8fb3753`,
hash seed 0, 120 s search limit. Exploratory, not release estimates.

| Workload | Stock (s) | MaxSAT (s) | Ratio | Wait | Actual route |
| --- | ---: | ---: | ---: | ---: | --- |
| M4 | 13.520 | 1.392 | 9.71x | -89.7% | Native, 9 nodes |
| JupyterLab alone | 18.740 | 10.317 | 1.82x | -45.0% | Native, 221 nodes |
| HPC100 | 40.777 | 24.038 | 1.70x | -41.0% | Native, 395 nodes |
| Serial HDF5 conflict, 2 roots | 16.428 | 1.548 | 10.61x | -90.6% | Mandatory edge, no worker |
| Serial HDF5 conflict, 100 roots | 47.901 | 2.163 | 22.15x | -95.5% | Mandatory edge, no worker |
| FFTW MPI/quad conflict, 100 roots | 38.587 | 44.250 | **0.87x** | +14.7% | Rust then clingo, not native UNSAT |

On JupyterLab, sampled peak process-tree PSS fell from 1,106.7 to 92.4 MiB.
On FFTW the complete error matched, but both attempts retried all 100
roots, including 60,879 clingo choices. Do not count the HDF5 proofs as
native UNSAT search. A [subsequent pricing change](dev-log-p344-expansion.md)
reduced MaxSAT-only HPC100 median process wall from 19.291 to 18.533 s
in separate pairs with byte-identical worker requests. No new stock ratio
can be calculated from those samples.

### Additional controls

[P3.40 samples](dev-log-maxsat.md#p340---large-factory-replay), `b33a33da41f5`:
same process boundary and settings, reuse off unless noted.

| Workload | Stock (s) | MaxSAT (s) | Ratio | Wait | Actual route and evidence |
| --- | ---: | ---: | ---: | ---: | --- |
| JupyterLab control 101 | 34.44 | 20.36 | 1.69x | -40.9% | Native, 395 nodes |
| HPC100, frozen reuse | 38.52 | 21.18 | 1.82x | -45.0% | Native, 403 nodes, 64 reused hashes |
| Shared HDF5 conflict 100 | 36.48 | 1.52 | 24.00x | -95.8% | Two mandatory paths, no worker |
| JupyterLab conflict 101 | 36.36 | 1.64 | 22.17x | -95.5% | Transitive conflict, no worker |
| Serial HDF5 conflict 100, frozen reuse | 43.80 | 2.06 | 21.25x | -95.3% | Mandatory edge, 81 eligible hashes |

All successful pairs matched the complete graph and actual reuse. No
unified row retried clingo. The frozen inventory had 92 records; its digest
is in the log. Reproduce with the [factory runner](share/spack/qa/pubgrub/paired.py)
and [workload definitions](share/spack/qa/pubgrub/baseline.py), not the
standalone adapter.

**Costs we must not hide.** For the 101-root JupyterLab conflict with
`unify: when_possible`, the factory took 69.172 s vs 67.975 s stock in
one process pair (0.98x, +1.8%). It retried all inputs for an ambiguous
Axom/Umpire/Chai variant choice. Both returned the same two rounds.
`fftw+mpi precision:=quad` needed a real search: 13.017 s vs 13.220 s
median **API** wall in two pairs, but both MaxSAT attempts retried clingo.
Neither is a native win. No large search-intensive native UNSAT win is
established.

## Incremental clingo 5.5.0 vs stock

This workflow retains one solver, edits a Boolean and restores the
original request. [P3.42](dev-log-p342-inc-perf.md), `4b06b02c8c30`,
summed API seconds including the initial grounding, no answer cache.
All nine comparisons matched the complete stock outcome and every
restore matched the original, including a 1,861-byte conflict diagnostic.

| A / B / A | Pairs | Stock (s) | Incremental (s) | Ratio | Wait | Calls |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| M4, flip `sigsegv` | 2 | 35.328 | 38.026 | 0.93x | +7.6% | 0/0/0 |
| HPC100, flip HDF5 MPI into conflict | 1 | 112.190 | 124.389 | 0.90x | +10.9% | 0/0/0 |

Both workloads reached the multi-member `one_of` tie guard. The factory
correctly used fresh clingo for **every** request. The historical 52.47 to
29.83 s result does not apply. No current builtin edit win is established.

- [Earlier small builtin zlib](dev-log-p335-incremental-multi.md):
  one A/B/A sequence took 17.280 s vs 35.580 s summed API wall
  (2.06x, -51.4%), calls 0/1/2. This predates the current tie guard.
- [HPC100 eligibility](dev-log-p337-incremental-scale.md): five such
  groups. Removing the guard risks changing variants on tied models.
- [Guarded proof worker](dev-log-p341-incremental-worker.md), **QA only**:
  2.852 s vs 2.502 s parent wall (0.88x, +14.0%) on one mock A/B/A.
  The failed edit needed fresh stock diagnosis. Its output matched exactly;
  recovering safely did not pay for itself. This is not the factory path.
- [Builtin refusal](dev-log-p342-incremental-builtin.md), **QA only**:
  the first result exceeded 128 KiB; 17.130 s to refusal, no result.
  [Lossless opt-in](dev-log-p343-incremental-packet.md) passed small
  positive, corruption, deadline and retirement controls. It retains
  the 128 KiB wire cap and allows 256 KiB decoded, not unlimited replies.

## Investigating a slow or stuck solve

Use `spack solve --trace-dir NEW-DIR` with the original settings and
roots. The last event distinguishes setup, grounding, search, a worker
request, fallback or diagnosis, even before a result. Add `--dump-inputs`
only for a **private** reproducer: it can contain paths, flags and model
facts. [Replay instructions and limits](lib/spack/docs/developer_guide.rst#tracing-and-replaying-slow-solves)
cover the clingo control, separate explanation and ordered MaxSAT frames.
Capture is opt-in and not included in timings.

## Default decision and next checks

1. **Parity first.** Any extra, missing or changed variant on any reachable
   node is a regression, even at equal cost or if matching a recipe default.
   Check ordered inputs, typed edges, hashes, coverage, actual reuse and
   failure causes. See [parity and ties](lib/spack/docs/solver/maxsat-verification.md).
2. **Measure user wait.** Target at least 2x on waits over 10 s and no
   material regressions on small, repeated or failed requests. Check
   shipped cache misses **and hits**: native MaxSAT bypasses the stock
   answer cache. Include fallback, startup and process-tree memory.
3. **Keep the scope honest.** See the [MaxSAT settings matrix](lib/spack/docs/solver/maxsat-settings.md),
   [incremental limits](lib/spack/docs/solver/clingo-incremental.md) and
   [rollout gates](lib/spack/docs/design/pubgrub-solver.md#performance-plan-for-the-default-solver).
   Prioritize faster, actionable contradictions and reproducible slow
   solves. Do not widen an eligibility guard just to improve a timing.
