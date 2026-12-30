# MaxSAT integration development log

Branch: `solver/first-pubgrub-PoC-for-Linux-gcc-only`. This log records
checkpoints on the integration branch. The [design](lib/spack/docs/design/pubgrub-solver.md)
has the earlier experiments and the [user guide](lib/spack/docs/build_settings.rst)
describes the opt-in boundary. Clingo remains the default. A retry is not a
native success. Any variant difference, including one on a dependency or
reused node, blocks release.

## 2026-12-30 - P3.31, integrated through `8d6986b0ca12`

* `5b69be2e718f`: bound recipe reads, configured compiler discovery and
  preferences to the injected context. Unified and partial builtin requests
  succeeded with the five context globals disabled; non-builtin requests
  still use clingo. Four focused live checks, 16 mock adapter tests and six
  MaxSAT core tests passed. The developer bootstrap could not solve for
  `python-venv`; the core tests used cached offline pytest with the bootstrap
  clingo module. Fixed a mypy annotation on compiler maps; mypy and Ruff passed
  on the production changes.
* `09b0f65cb34e`: integrated the [guarded clingo replay experiment](lib/spack/docs/solver/clingo-incremental.md).
  Three replay checks and three production diagnostic tests passed on
  clingo 5.5.0. The earlier 52.47 s fresh vs 29.83 s replayed MPI conflict
  used a known edit domain; it is not a cold-start comparison or a general
  solution for partial rounds. A separate chat is pursuing a selectable
  clingo 5.5.0 path. Work on 5.8.3 and 6.x is deferred.
* `8d6986b0ca12`: integrated fresh MPI and zlib virtual roots alongside
  named dependencies, using the request's provider policy. Seven of eight
  combined live tests passed initially. The provider-policy guard correctly
  rejected `mpi:prefer` earlier than the virtual-root guard. Updated the
  assertion to require that specific reason. All four affected retry and
  result-mapping checks passed on rerun. Mypy and Ruff passed.

### First integrated factory measurements

Linux/Ubuntu 24.04, Zen 2, Python 3.12.3, clingo 5.5.0, builtin
`9bf2c8fb3753`, `PYTHONHASHSEED=0`. Unified, minimal duplicates,
concretization cache off. Fresh Spack processes; elapsed time includes
startup and CPU includes waited-for children. Numbers below are seconds,
clingo / MaxSAT. Shared host; not a stable speedup estimate.

| HPC100 | Pairs | Process elapsed | API elapsed | Process tree CPU | Parity |
| --- | ---: | ---: | ---: | ---: | --- |
| Fresh, alternating order | 2 | 50.223 / 28.121 | 48.607 / 27.257 | 48.267 / 26.628 | 395 nodes, 3,102 edges, 1,876 variant values |
| Frozen installed inventory | 1 | 53.961 / 28.243 | 52.963 / 27.557 | 51.461 / 26.999 | 403 nodes, 3,160 edges, 1,935 variant values; 64 of 81 eligible hashes reused |

Both ordered 100-root graphs matched exactly in all three pairs with no
fallback. The fresh row is a median; the reuse row is one observation.
The first batch was interrupted before conflict results were written.
Do not count incomplete trials. Re-run those cases and retain the separate
`when_possible` Chai ambiguity as a blocker.

Reproduce with `python3 share/spack/qa/pubgrub/paired.py --factory
--duplicates minimal --case hpc-100 --pairs 2`. For the reuse check, add
`--reuse true --inventory FILE` and use one pair. Keep the snapshot and
raw JSON local.
