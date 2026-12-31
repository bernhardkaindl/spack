# P3.38 — factory reuse from an environment path

2026-12-31 · `solver/p338-reuse-path` · base `26b8ac0b3613`

**Status: both pairs passed natively.** The path/filter check requested in
[MaxSAT settings](lib/spack/docs/solver/maxsat-settings.md) is covered by
`BuiltinRecipes.test_native_reuse_environment_path_filters` in
[`check_live.py`](share/spack/qa/pubgrub/check_live.py). No solver defect
observed; no production, compiler, target or shared documentation changes.

The existing `test_native_reuse_sources` mocks store/mirror inventory.
`test_native_reuse_spliced_environment` and the adapter-only
`test_included_environment_filters_and_pins` supply an environment factory
without a path. Stock `test_reuse_environment_dependencies` checks a path
but not these filter overrides or native parity.

## Evidence

One fresh clingo solve seeded an uninstalled `m4~sigsegv` in a disposable
environment lock. Both factories then received `m4`, `libsigsegv` in that
order. The only configured source was `type: environment` with the absolute
directory `path`; no active environment or injected specs factory.
`baseline.measure` called `create_solver` and recorded the real selector
inventory and hash decisions (excluding externals and `gcc-runtime`).

| Policy | Both solvers: eligible / reused | Both graphs | Native rounds / IPC bytes |
| --- | --- | --- | --- |
| Global `include: [libsigsegv]`, `exclude: [m4]`; source `include: [m4]`, `exclude: []` | locked m4 / locked m4 | 9 nodes, 28 edges; `m4@1.4.21~sigsegv`, no direct libsigsegv edge | 5 / 14,940 |
| Global `include: [m4]`; source `exclude: [m4]` | empty / empty | 9 nodes, 29 edges; fresh `m4@1.4.21+sigsegv` links to the second root | 5 / 14,200 |

All node records, typed variant maps, dependency hashes, flags and virtuals
matched exactly. Ordered root hashes (stock = native):

- Allowed: `jqw3z2rasgwv3zzvkane725i75jtnsb6`, `fxvz27avwyqttl5skva7qrgyl23a2tcg`.
- Filtered: `5gxbsefa7amjkmtheyh36cgyjy2bs5lh`, `fxvz27avwyqttl5skva7qrgyl23a2tcg`.

The locked hash disappeared from the entire filtered graph. The source lock
was byte-identical after each pair and the private store stayed empty.
Both native runs forbade ASP retry, reported `maxsat` and used the worker.

## Validation and limits

`nice -n 19 timeout -k 5s 240s python3.12 -IB` with a checkout-local
launcher using `check_clingo_diagnostics.py`'s builtin setup in place of
its diagnostic case, plus `check_offline_build.py`'s network isolation.
Ran only `check_live.py --maxsat -v BuiltinRecipes.test_native_reuse_environment_path_filters`:
**1 test passed in 50.645 s** (one seed and two serial pairs, one CPU).
Linux, Python 3.12.3, cached clingo **5.5.0 LEGACY**, builtin `9bf2c8fb3753`,
minimal duplicates. Private home, config, store and caches; bootstrap, mirrors,
upstreams and answer cache off. Removed the worktree-only release worker
symlink and scratch state.

Ruff lint and changed-range formatting, Python 3.8 grammar and
`git diff --check` passed. Pylance timed out. An initial no-solve inspection
used the wrong variant key type; the builtin recipe and the runs confirmed
the default. This covers one separate lockfile and two filter policies, not
named or already-included environments, package builds or a full suite.
