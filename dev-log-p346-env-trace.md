# P3.46 — Tracing unified environment edits

2026-12-31 · `solver/p346-env-trace` · base `d7e41dc3af03`

## Command boundary

`spack -e myenv concretize --trace-dir DIR` traces the real
`Environment.concretize` call, not a separate solve of the manifest.
The command checks the refreshed environment inside its write transaction.
It accepts only `unify: true` with no additional spec groups. Independent
solves can start child processes even with one job, and groups can override
unification. Reject these and the multi-round `when_possible` mode before
creating a trace, concretizing or writing. Opting out skips both the checks
and the trace's root read.

The shared `spack solve` flags and [capture mechanism](lib/spack/docs/developer_guide.rst#tracing-and-replaying-slow-solves)
keep the same redaction, permission and size limits. `--dump-inputs` is a
separate opt-in. `roots.json` describes the user specs; replay the native
input to retain constraints from the lock. No new specs yields
`environment.no-new-specs`, not a synthetic search. The trace closes before
display and the existing environment write, so `complete` is not a lockfile
commit signal. No changes to solver selection, reuse, or lockfile handling.

## Offline verification

Linux, Python 3.12.3, cached clingo 5.5.0 LEGACY, seed 0, `builtin_mock`,
private configuration, store, cache and scratch space. Runs used the
exclusive P342 lock outside bounded timeouts. No benchmarks or raw inputs
are included.

* `pytest lib/spack/spack/test/cmd/{concretize,solve}.py`: 22 passed,
  including opt-out reads, a locked edit, unchanged and forced runs,
  rejection before solve/write, invalid destinations, solver failure and
  interruption. Ruff checks and formatting, targeted mypy 1.20.2,
  Python 3.8 grammar and whitespace checks passed.
* Separate `bin/spack -e` invocations with reuse and answer cache disabled
  retained the original root hash when adding a test-bearing root.
  `--quiet --test root` kept stdout empty with progress on stderr.
  The private capture replayed with `share/spack/qa/replay_clingo.py` in
  another process: exhausted search, two models, one optimal.
  A repeat left the lock mtime unchanged and had no native inputs.
  `--force --test all` ran a new search.
* An incompatible edit returned no native models and `aborted`, without
  a secondary diagnosis. Its exit status, stdout and stderr (apart from
  progress) matched the untraced failure. Both kept the lock byte-identical.
