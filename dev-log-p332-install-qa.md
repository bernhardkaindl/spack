# P3.32 install QA

## Checkpoint 1 — isolation preflight

Started at `8d6986b0ca12`. The existing native environment tests stop at
lockfile reload. The new check will use `SpackCommand` with a private
`use_store`, no views or modules, no binary mirrors, and only fake builds.

`bin/spack python -c` preflight confirmed a cached builtin repository and
configured GCC. With `bootstrap:enable` disabled, `compat.clingo()` could
not see the already provisioned reference. Next: allow only the cached
module lookup, with bootstrap sources disabled. No installs attempted.

## Checkpoint 2 — reference ready, test drafted

The `bin/spack python -c` probe using an isolated store and
`bootstrap:sources:: []` returned `compat.clingo().__version__ == "5.5.0"`.
Added `share/spack/qa/pubgrub/check_install.py` to exercise a pinned m4
dependency, inspect the real planner before fake installation, reopen the
database, retry the locked installation and request unpinned store reuse.
Runtime validation pending.

## Checkpoint 3 — first CLI run

`bin/spack -E python share/spack/qa/pubgrub/check_install.py -v` reported
one setup error before any installation: the active-environment accessor
is in `spack.active_environment`. Corrected the import and reran.

## Checkpoint 4 — paired run passed

`bin/spack -E python share/spack/qa/pubgrub/check_install.py -v`:
**1 test passed** (39.274 s). Each backend started with an empty private
store, concretized `m4+sigsegv ^libsigsegv@2.14` with reuse and the solve
cache off, and reloaded the lock before `install --only-concrete --fake
--no-cache`. The real planner received concrete nodes with matching hashes.
Reopening the DB recovered the explicit root and the complete graph,
including variants, dependency types and virtuals. On reinstall the planner
pruned the root and queued nothing. Without the environment, a less
constrained request retained the installed DAG and MaxSAT reported reuse of
both m4 and libsigsegv. Both clingo solve entry points were forbidden
during MaxSAT execution.

The run redirected HOME, temporary files and caches into the checkout;
existing compiler configuration, builtin recipes and the clingo reference
were inputs only. The test disables views, modules, mirrors and upstreams.
No real build, download, toolchain installation, or production-store
validation is covered. No core changes or integration blockers.

## Checkpoint 5 — report directory and planner checks

Follow-up inspection found that `install` creates `reports/junit` even
when no report was requested. The first successful run created two empty
state directories outside its disposable store. Verified their matching
creation times, absence of other contents and lack of symlinks, then
removed only those two empty directories. No report files were written.
The QA now redirects **state and data** after resolving the cached
prerequisites, guards the report path before installation, disables
bootstrap thereafter and pins the local builtin recipe path for installer
children. Added comparisons for the planner's actual parent-to-child
relationships and `spack find --format '{hash}'` after reopening the store.
Retest pending.

## Checkpoint 6 — scope correction

The focused retest stopped before installing: a top-level `repos::`
override via `Configuration.override` raised `IndexError`. Switched to
an internal scope with an explicit repository replacement and a guard
checking the resulting configuration.

## Checkpoint 7 — complete

`bin/spack -E python share/spack/qa/pubgrub/check_install.py -v`:
**1 paired test passed** (39.886 s) with both the planner-edge and
CLI-find checks. Verified the default report directory remained absent.
`git diff --check` and a Python 3.9 syntax parse passed. The editor
language server timed out; the runtime result is from Spack itself.

Reproduce from a Linux/GCC checkout with a cached builtin repository,
configured compiler, cached clingo 5.5.0 and a release worker. The test
creates and cleans its working directory beneath the checkout. For this
run the launcher also used a checkout-local HOME, TMPDIR and
SPACK_CACHE_HOME, preserving the existing SPACK_CONFIG_HOME, SPACK_DATA_HOME
and SPACK_STATE_HOME inputs for prerequisite lookup. No inventory,
prefixes or command output are saved. The result covers the new installer
in fake mode only, not actual build success or other installer backends.
