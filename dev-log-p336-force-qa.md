# P336 — Environment force and rollback QA

Base: `3b69b9c591b9`. The existing native environment and incremental
tests passed (2 tests, 34.509 s) but did not force a new solution or
check a failed write transaction.

`BuiltinRecipes.test_native_force_environment` runs the same environment
through stock clingo and the production MaxSAT factory. It locks `m4` with
`~sigsegv`, changes the preference to `+sigsegv` and adds `libsigsegv`.
Ordinary `concretize` retains the old hash; `--force` solves both roots
and adds the edge to the new library root. Explicit API `force=False`
and `force=True` each override the opposite setting. The CLI replays each
case from the same starting lock as the API. Root mappings and full
graphs (variant values, dependency flags, virtuals and hashes) match.

Contradictory `m4+sigsegv` and `m4~sigsegv` roots make `concretize --force`
raise without changing lock bytes or the in-memory or reloaded concrete
roots. MaxSAT ran five worker sessions (seed, two API solves, two CLI
solves); the conflict required no search. ASP fallback was forbidden.
No production fix was needed.

## Verification

Linux, Python 3.12.3, clingo 5.5.0, builtin recipes `9bf2c8fb3753`, existing
release worker. Used worktree-local configuration, store, cache and scratch,
one job, offline. The new test passed alone (104.030 s), then all three
passed together (125.217 s):

```console
nice -n 15 bin/spack -E python share/spack/qa/pubgrub/check_live.py --maxsat -v \
  BuiltinRecipes.test_native_force_environment \
  BuiltinRecipes.test_native_incremental_environment \
  BuiltinRecipes.test_native_solver_and_environment
```

Python compilation, Ruff lint and range formatting, and `git diff --check`
passed. This covers `unify: true` with reuse and concretization caching
disabled; it does not test forced solves with an installed inventory,
partial rounds, or filesystem write errors.
