# P3.41 — stock answer cache and the MaxSAT factory

2026-12-31 · `solver/p341-cache-qa` · base `e216c23020ed`

**No isolation defect observed.** Added
`BuiltinRecipes.test_native_concretization_cache` in
[`check_live.py`](share/spack/qa/pubgrub/check_live.py) and updated only the
[cache row](lib/spack/docs/solver/maxsat-settings.md). No solver or cache
implementation changes.

## Evidence

Both backends came from `spack.solver.create_solver` with the same context,
empty private store, enabled private answer cache, `reuse: false` and
`duplicates.strategy: minimal`. The test observes real cache reads, writes
and worker starts. It checks input mapping, concrete root hashes and the full
`baseline.graph` including typed variants, dependency hashes, flags and
virtuals. Every hit must reconstruct specs without a solve phase and return
the original clingo statistics.

- A = `m4+sigsegv`, `5gxbsefa7amjkmtheyh36cgyjy2bs5lh`, true, 9 nodes / 29 edges.
- B = `m4~sigsegv`, `jqw3z2rasgwv3zzvkane725i75jtnsb6`, false, 8 nodes / 23 edges.

| Factory request in order | Observed route | Stock entries (prefixes) |
| --- | --- | --- |
| clingo A, A | miss, solve and store; hit | `5pxlqbofab` |
| MaxSAT A, B | native, 5 rounds each, 14,083 / 13,250 IPC bytes; no fetch or store | `5pxlqbofab` |
| Same MaxSAT solver A, B, A with ASP output | hit; miss, solve and store; hit | `5pxlqbofab`, plus `ztz7mi2ujs` from B |
| Fresh clingo factory B | hit on the retry's entry | both |

`out=io.StringIO()` requests the ASP program without changing the input
problem or enabling setup-only mode. All three retries reported
`ASP program requested`, emitted ASP and did not start the worker. Both
native graphs matched clingo. B was still cold after native B; restoring A
recovered its earlier graph and statistics, not B's.

## Offline reproduction

Linux, Python 3.12.3, cached clingo **5.5.0 LEGACY**, builtin
`9bf2c8fb37535a40d59fc22394c0647becf7ab04`, selected GCC 14.2.0.
In the fresh worktree I linked the existing `../spack` release worker
(SHA-256 prefix `17e55e8c01a9`) at the same relative path,
`lib/spack/spack/solver/maxsat/worker/target/release/spack-maxsat`.
The diagnostics launcher uses preconfigured compilers and cached recipes,
private home/config/store/caches, no bootstrap, mirrors or upstreams.
No installs or fetches. With that worker available:

```sh
nice -n 19 timeout -k 4 180 python3.12 -IB - <<'PY'
import os, runpy, shutil, socket, sys, tempfile
from pathlib import Path
from unittest.mock import patch

def check(*_):
    script = 'share/spack/qa/pubgrub/check_live.py'
    sys.argv[:] = [script, '--maxsat', '-v', 'BuiltinRecipes.test_native_concretization_cache']
    runpy.run_path(script, run_name='__main__')

base = Path('.p341qa').resolve()
base.mkdir(mode=0o700)
try:
    os.environ['TMPDIR'] = tempfile.tempdir = str(base)
    run = runpy.run_path('share/spack/qa/check_clingo_diagnostics.py')['run']
    run.__globals__['compare'] = check
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('network access')):
        run(base, True)
finally:
    shutil.rmtree(base)
PY
```

First run with a Python return observer for the table: **1 passed in
33.455 s**. Final run above after adding private path and intact request
checks: **1 passed in 33.683 s**. Ruff 0.17.5 `check` and `format --check
--range 2554-2628` on the live driver, Python 3.8 grammar and `git diff
--check` passed. Removed the worker link and scratch state.

Bounded to one unified graph edit and the ASP-output retry. Not a test of
partial rounds, worker failures, shared-cache concurrency or pruning.
