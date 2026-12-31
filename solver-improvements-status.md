# Spack solver improvements: decision and measurements

**2026-12-31 | Keep `clingo` as the default.** MaxSAT is worth testing for
fresh, unified Linux builds. It saved about 15 seconds on 100 HPC roots
with the same graph. The biggest reductions in time to an error came from
proving incompatible requirements **before** search. Incremental clingo can
help a caller editing an existing solver session, not separate invocations
of `spack spec`. Neither is ready to replace stock clingo.

This is the rolling summary. Replace comparisons when their code, inputs
or eligibility change; retain individual samples and failed checks in the
linked development logs. **Ratio = stock seconds / selected seconds**;
above 1 is faster. Wait change is `(selected / stock - 1) * 100`.
Times include fallback when it happened. Do not compare rows from different
timing boundaries or add speedups across workloads.

## MaxSAT vs stock

[P3.40 samples](dev-log-maxsat.md#p340---large-factory-replay), `b33a33da41f5`:
median process wall seconds, including startup, two fresh-process pairs
in opposite orders per unified case. Shared Linux/Zen 2 host, Python
3.12.3, clingo 5.5.0 LEGACY, builtin recipes `9bf2c8fb3753`, hash seed
0, minimal duplicates, 120 s search limit, answer cache off. Reuse off
unless noted. These are exploratory controls, **not shipped defaults**.

| Workload | Stock (s) | MaxSAT (s) | Ratio | Wait | Actual route and evidence |
| --- | ---: | ---: | ---: | ---: | --- |
| HPC100 | 34.23 | 18.79 | 1.82x | -45.1% | Native, 395 nodes |
| JupyterLab control 101 | 34.44 | 20.36 | 1.69x | -40.9% | Native, 395 nodes |
| HPC100, frozen reuse | 38.52 | 21.18 | 1.82x | -45.0% | Native, 403 nodes, 64 reused hashes |
| Serial HDF5 conflict 100 | 36.74 | 1.57 | 23.48x | -95.7% | Mandatory MPI edge, no worker |
| Shared HDF5 conflict 100 | 36.48 | 1.52 | 24.00x | -95.8% | Two mandatory paths, no worker |
| JupyterLab conflict 101 | 36.36 | 1.64 | 22.17x | -95.5% | Transitive conflict, no worker |
| Serial HDF5 conflict 100, frozen reuse | 43.80 | 2.06 | 21.25x | -95.3% | Mandatory edge, 81 eligible hashes |

All successful pairs matched the complete graph and actual reuse. No
unified row retried clingo. The frozen inventory had 92 records; its digest
is in the log. Reproduce with the [factory runner](share/spack/qa/pubgrub/paired.py)
and [workload definitions](share/spack/qa/pubgrub/baseline.py), not the
standalone adapter. Fresh small and expensive factory comparisons are being
refreshed; the old small adapter timings are not factory results.

**Costs we must not hide.** For the 101-root JupyterLab conflict with
`unify: when_possible`, the factory took 69.172 s vs 67.975 s stock in
one process pair (0.98x, +1.8%). It retried all inputs for an ambiguous
Axom/Umpire/Chai variant choice. Both returned the same two rounds.
`fftw+mpi precision:=quad` needed a real search: 13.017 s vs 13.220 s
median **API** wall in two pairs, but both MaxSAT attempts retried clingo.
Neither is a native win. No large search-intensive native UNSAT win is
established.

## Incremental clingo 5.5.0 vs stock

This measures a different workflow: retain a solver, edit a Boolean, then
restore it. Charge the initial grounding and all edits. A fresh ground
on each call is not incremental reuse, even if selected by configuration.

- [Earlier small builtin zlib](dev-log-p335-incremental-multi.md):
  one A/B/A sequence took 17.280 s vs 35.580 s summed API wall
  (2.06x, -51.4%), calls 0/1/2. This predates the current tie guard.
- [HPC100 eligibility](dev-log-p337-incremental-scale.md): five multi-member
  `one_of` requirements force fresh grounding. The historical 52.47 to
  29.83 s conflict result does **not** apply now. New paired factory
  measurements must report the observed routes, not the old speedup.
- [Guarded proof worker](dev-log-p341-incremental-worker.md), **QA only**:
  2.852 s vs 2.502 s parent wall (0.88x, +14.0%) on one mock A/B/A.
  The failed edit needed fresh stock diagnosis. Its output matched exactly;
  recovering safely did not pay for itself. This is not the factory path.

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
