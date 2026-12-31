# P3.68 — Tracing serial environment rounds and retries

2026-12-31 · `solver/p368-round-trace` · base `8397de0fc6e8`

## Scope

`spack -e myenv concretize --trace-dir NEW-DIR` now also accepts
`unify: when_possible` without additional spec groups. Keep the
[P3.46 transaction boundary](dev-log-p346-env-trace.md): trace the actual
edit, not a reconstruction of the manifest. Independent solves and groups
are still rejected before capture. No change to the solver, cache, retry
or write policy. `complete` precedes the lockfile write.

`solve_in_rounds` runs serially. Each MaxSAT worker closes before the next
attempt, and MaxSAT buffers partial results until it can cover all inputs.
Number sessions across workers and clingo controls, not by results yielded.
`maxsat.expand` and `maxsat.request` now include the session because frontier
and frame numbers start over in each worker. `maxsat.validate` is not an
acceptance signal. The [privacy and capture limits](lib/spack/docs/developer_guide.rst#tracing-and-replaying-slow-solves)
apply once per command, including retries.

## Offline checks

Linux, Python 3.12.3, seed 0, clingo 5.5.0 LEGACY, existing release worker,
cached builtin `46b7b83d39a7`. Private configuration, store and scratch
space; bounded children under the exclusive P342 lock at nice 15.

* `pytest lib/spack/spack/test/cmd/{concretize,solve}.py`: 25 passed.
  The split locked edit compared both saved programs and ordered rules
  with the real clingo calls. Interrupting the second round preserved
  the lock and in-memory roots. Covered limits, redaction, permissions,
  existing destinations, groups and independent solves.
* `check_live.py --maxsat`: `BuiltinRecipes.test_native_round_trace_retry`
  and `BuiltinRecipes.test_native_interrupt_during_expansion` passed.
* With reuse and answer caching disabled, lock `m4~sigsegv` under MaxSAT,
  add `fftw+mpi precision:=quad`, then trace the edit with `--dump-inputs`.
  Session 1 validated a tentative result. Session 2 ended in restricted
  UNSAT. After `maxsat.retry-clingo`, sessions 3 and 4 tried two roots,
  then one. The command ended `aborted`. Traced and untraced runs exited
  1 with identical output apart from trace messages and a byte-identical
  original lock.
* Replayed the two private streams separately with `--maxsat-stream`:
  four then three ordered frames, matching all reply statuses. Both
  clingo programs exhausted search with `replay_clingo.py`; the separate
  diagnostic replay also succeeded. No raw captures are included.
* `clingo-incremental` with `pcre2+jit` and `pcre2~jit` used two stock
  controls. A repeat skipped solving and preserved the lock mtime.
  `--force` hit both cached answers without creating native sessions.
* Ruff lint and formatting of changed code, targeted mypy, Python 3.8
  grammar and whitespace checks passed. Whole-file Ruff formatting of
  `check_live.py` also flags two unrelated pre-existing sections.
