# P3.38 — target preference versus reusable dependencies

`solver/p338-target-qa`, base `26b8ac0b3613`, 2026-12-31.

## Reproduction and fix

The existing `test_target_domains` and `test_shared_target_refinement` use
the adapter. The new `BuiltinRecipes.test_native_target_reuse` uses both
production `create_solver` backends via `baseline.measure`. For ordered
inputs `m4+sigsegv`, `libsigsegv`, the injected `SpecFilter` offers stock
concretizations of `libsigsegv@2.15 target=x86_64` and
`libsigsegv@2.16 target=haswell`. Only configured externals supplement
that inventory. Both runs prefer `[x86_64, haswell]`, with
`host_compatible: false`, minimal duplicates and no answer cache.

| Granularity | Stock ordered hashes (prefixes) | MaxSAT before | MaxSAT after |
| --- | --- | --- | --- |
| `generic` | `ftyiypej`, `v2l3nwdj` | Same | Same; x86_64, reused 2.15 |
| `microarchitectures` | `l4sdel36`, `cfx4ynzy` | `ftyiypej`, `v2l3nwdj` | Same as stock; Haswell, reused 2.16 |

Before the fix, MaxSAT accepted the older library without retrying: its
only fresh M4 target could not link to the newer library. The restricted
problem was satisfiable, so conflict-driven target refinement never ran.
Now a non-build edge with a matching artifact that **no** materialized
consumer target can use triggers the existing full configured-target
refinement. This does not admit filtered targets or relax compatibility,
and does not change compiler policy.

Four small pairs total: the initial run failed the microarchitecture reuse
assertion (65.986 s); both subtests passed after the fix (75.347 s).
`TrialDriver` checked actual hash selections, not just matching output
hashes. Both final pairs agreed on offered and reused hashes, ordered roots,
targets and complete graphs (9 nodes, 29 edges each), including typed YAML
variant values, edge flags and virtuals. ASP fallback was forbidden; both
native answers had worker IPC. Generic took 5 worker rounds, no restart;
microarchitectures took 69 rounds and one internal domain restart. Widening
can cost more or hit existing candidate limits; no scale claim.

## Offline verification

Linux x86_64 (zen2), Python 3.12.3, cached clingo 5.5.0 LEGACY, builtin
`9bf2c8fb37535a40d59fc22394c0647becf7ab04`, selected GCC 14.2.0.
Used a checkout-only link to the supplied release worker (SHA-256 prefix
`17e55e8c01a9`), then removed it. No builds, installs, live store, mirrors
or bootstrap. With that worker available, cached builtin and preconfigured
compilers, this reproduces the run without the extra trial printouts:

```sh
nice -n 19 timeout -k 4 210 python3.12 -IB - <<'PY'
import os, runpy, shutil, sys
from pathlib import Path

def check(*_):
    script = "share/spack/qa/pubgrub/check_live.py"
    sys.argv[:] = [script, "--maxsat", "-v", "BuiltinRecipes.test_native_target_reuse"]
    runpy.run_path(script, run_name="__main__")

base = Path(".p338qa").resolve()
base.mkdir(mode=0o700)
try:
    os.environ["TMPDIR"] = str(base)
    run = runpy.run_path("share/spack/qa/check_clingo_diagnostics.py")["run"]
    run.__globals__["compare"] = check
    run(base, True)
finally:
    shutil.rmtree(base)
PY
```

Ruff 0.17.5 lint and changed-range formatting, Python 3.8 grammar checks
and `git diff --check` passed. Pylance timed out. No full suite, other
architectures, buildcache inventory or host-compatible-only matrix tested.
