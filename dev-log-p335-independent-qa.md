# P3.35 — independent MaxSAT bootstrap

Branch `solver/p335-independent-qa`, base `a06902428c06`.

## 2026-12-31 — checkpoint 1: process boundary

Verified the base and a clean worktree. The release worker is not tracked
or pre-staged in this worktree; an existing release executable is available
as a read-only input. Found exactly one cached clingo Python extension via
`check_offline_build.input_home`, version **5.5.0**. Python 3.12.3 on Linux,
`fork`. The editor symbol lookup timed out; checked the call sites and ran
the utility directly.

`imap_unordered(..., maxtaskperchild=1, serialize_env=True)` returned task
PIDs in the parent for one task or disabled parallelism. With zero tasks
there were no child starts. With two tasks and parallelism enabled, **both
jobs=1 and jobs=2 ran two distinct child task PIDs**. Counting actual pool
starts gave three and two respectively in this run: a pool may replenish a
worker as it exits. The announced process count is a concurrency limit,
not a no-fork test. The parent must still prepare clingo for either pool.

Status: production unchanged. Next verify the dispatcher, native worker
and fallback paths with a private configuration and store.

## Checkpoint 2: reproduced before changing production

Copied only the prebuilt executable into this checkout's ignored
`opt/maxsat/bin` for the check. The probe reused
`check_offline_build.cached_builtin` with fetch disabled, a private copy
of compiler configuration, private HOME, caches and empty store, and
`baseline.separate_factory` for two-root solves. Disabled mirrors,
upstreams, bootstrap, reuse and the answer cache. No clingo extension
on the import path; bootstrap entry was a stop sentinel.

* The one-pair shortcut bypassed `_concretize_separately` and solved
  `m4~sigsegv` natively (one Rust child, five exchanges, no clingo).
* A one-root environment using the real `ReusableSpecsFactory`, a
  concrete plus one new root, and two roots with parallelism disabled
  **all** attempted `spack.concretize`'s clingo import and entered
  bootstrap before a single solve or worker launch.

Status: reproduced. Offline `uv` can run cached pytest 8.4.2. Next add
the guard and regression checks; retain unchanged parent preparation
for every pool.

## Checkpoint 3: guard and live controls

Before the fix the two serial import-order regressions failed and the
four parent-preparation controls passed. The guard now uses the actual
task count and `ENABLE_PARALLELISM`. The six new tests plus three existing
dispatch/UI checks passed (9 in 4.98 s). Ruff check and format passed.

The live probe recorded the dispatch, solver calls, imports, fallback
reasons, Python pool starts, Rust process IDs and IPC. Successful serial
runs started with **no importable clingo**. Two roots:
`gmake@=4.4.1~guile %gcc` (`vqqsz6oplxwhqaijntafqit63quf3u7s`, 5 nodes)
and `m4~sigsegv` (`jqw3z2rasgwv3zzvkane725i75jtnsb6`, 8 nodes).
Every returned root matched the default clingo run in order, by hash
and `baseline.graph` including versions, variants, edge flags and virtuals.

| First patched run | Python pool starts / task-bearing children | Rust starts | Route |
| --- | ---: | ---: | --- |
| One-pair shortcut | 0 / 0 | 1 | native |
| One new environment root | 0 / 0 | 1 | native |
| Concrete root plus one pending | 0 / 0 | 1 | native |
| Two pending, parallelism disabled | 0 / 0 | 2 | native twice |
| Missing binary, one pending | 0 / 0 | 0 | clingo once |
| Lost worker, one pending | 0 / 0 | 1 | clingo once |
| Default, parallelism disabled | 0 / 0 | 0 | clingo twice |
| Two pending, jobs=1 | 2 / 2 | 2 | native twice |
| Two pending, jobs=2 | 3 / 2 | 2 | native twice |
| Missing binary, jobs=2 | 3 / 2 | 0 | clingo twice |

The missing path reported `release worker unavailable` before entering
ASP, which called `compat.clingo()` and only then the controlled bootstrap
hook. The hook exposed the existing 5.5.0 extension, never installed it.
Closing the real streaming worker's input and waiting for its exit before
the first write produced `worker failure` and one ASP retry. The two
forced import misses with a pool entered the hook once, in the parent
before the first child; neither fallback child attempted bootstrap.
No packages appeared in the private database.

Status: live checks passed. Next finish documentation and final controls.

## Checkpoint 4: final production validation

The repeat passed all **12** cases. It added a previously paired concrete
spec (identity retained) and a negative control with neither binding nor
worker: the real disabled-bootstrap error propagated **after** the ASP
retry, not as UNSAT or a partial answer. With the compatibility cache
cleared the lost worker and both fallback children imported clingo only
after their ASP retries. Again no bootstrap in children. This time the
two-job native pool started two processes, not three. Seven ancillary
compiler/loader probes occurred on the initial one-pair shortcut only,
none during independent dispatch. They are not solver workers.

Added a broken-pipe regression that needs no Rust executable. Seven
focused cases and the existing parallel, progress, one-pair and all-
concrete checks passed: **11 passed in 6.05 s** (one Python 3.12
multi-threaded fork deprecation warning in `test_parallel_concretization`).
Used `uv run --offline --no-project --with pytest` with the cached
extension on `PYTHONPATH` and checkout-local HOME and temporary paths.
Ruff lint and format and Python 3.8 grammar checks passed on both files;
the editor syntax service timed out.

Status: code and tests ready. No changes to pool lifecycle or solver
fallback. The isolated check did not attempt a real bootstrap installation.

## Checkpoint 5: complete

Pushed the tested unit `1460ecd39f97` and verified the new branch tip on
`origin`. Removed the staged release executable, then reran the seven
focused tests without it: **7 passed in 3.75 s**. Removed the private
probe, fixtures and caches. Checked all four local links in the
[design note](lib/spack/docs/solver/maxsat-independent-bootstrap.md)
without building Sphinx.

No blocker for the in-process guard. Deferring clingo for pools would
require a separate design for safe retries, not a jobs-count shortcut.
Only Linux `fork` and the existing 5.5.0 binding were exercised.
