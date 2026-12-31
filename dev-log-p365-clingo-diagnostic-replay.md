# P365: replaying a clingo diagnosis from decoded arguments

2026-12-31, `solver/p365-clingo-diagnostic-replay` from `53fcba4f92c7`.
**Bounded private QA experiment only.** No production path, persistent
cache, guard or solver option changed. [P362](dev-log-p362-clingo-failure.md)
identified the work after a miss. This check asks what it takes to reproduce
the report, not whether a previous optimum is valid for a new solve.

## Small controls

The same decoded FFTW record reproduced two **different** live reports.
With `PYTHONHASHSEED=0` the dependency explanation came first; with
`PYTHONHASHSEED=1` the explicit request came first. Stock's `handle_error`
iterates over `set(causes)`. The input, loaded program, rules and compact
record were identical. Reusing rendered output would have failed.

| Mock input | All rows -> retained rows | JSON bytes | Preview / final / additions | stdout / stderr / exception bytes |
| --- | --- | ---: | ---: | ---: |
| `quantum-espresso+invino ^fftw~mpi` | 1,2,71,29 -> 1,2,2,1 | 4,252 -> 538 | 1 / 2 / 1 | 0 / 550 / 461 |
| `deprecated-with-labels@2.0` | 2,2,34,1 -> 2,2,0,0 | 1,901 -> 303 | 1 / 1 / 0 | 42 / 419 / 341 |

Rows are counts of initial errors, secondary errors, reasons and edges, in
that order. The two label errors merged into one numbered message using the
current setup's refused-deprecation entry. The second print in this case
went to stdout (`No additional error causes discovered`), not stderr.
Both seed-0 fresh-process replays matched their live references byte for
byte. A second live FFTW solve at seed 1 matched the seed-0 record rendered
in that process. There were three primary models per live FFTW solve, two
for deprecation, and one secondary model in each. Both synthetic requests
created **zero** controls.

For each mock, independently changed the request, ordered ASP, first
primary rule file, diagnostic rule file and a deprecation message in the
in-memory identity comparison. All ten changes were refused before
reporting. No recipe or rule file was edited.

## Method and boundaries

* Recreated the private offline [P362 fixture](dev-log-p362-clingo-failure.md#reproduction-boundary);
  its exported records had been removed. Worktree `bin/spack python`,
  CPython 3.12.3, cached **5.5.0 LEGACY**, ordinary `clingo` factory,
  shipped concretizer defaults, one unlimited unified solve, no tests,
  empty private store, reuse and answer cache on. For the mocks use
  `spack.platforms.Test()`, `builtin_mock` and the test compiler template
  with `debian6`. Separate private fixture per case. No network or
  bootstrap. Exclusive `flock -w 1800` on `p342-measure.lock` per group
  outside the limits: nice 15, one job, 4 GiB address space, 150/155 s
  CPU, 180 s per child and 420 s per group.
* Capture only a completed, printed `UnsatisfiableSpecError` from the
  unmodified stock factory. Check fresh controls, call 0, no interruption,
  a finished and exhausted primary optimization with positive error cost
  and a reported optimum, and a SAT secondary solve with one model and no
  choices. The secondary control need not report exhaustion. Read the
  [handler](lib/spack/spack/solver/asp.py#L688) locals from the caught
  traceback after timing. Require initial and final errors.
* Save the decoded `initial_error_args` and `error_args` **before** merging
  deprecations or formatting. Extract `condition_reason` and
  `condition_cause` from the secondary model with `asp.extract_args`.
  Keep the entire reachable subgraph, not the order in which a previous
  traversal happened to print it. In pseudocode:

  ```text
  pending = all (condition, set_id) pairs after startcauses in final errors
  seen = empty set
  until pending is empty:
      pop key; skip if seen; add key to seen
      add every parent of key to pending
  keep each reason whose condition occurs in seen, in original row order
  keep each edge whose (effect, effect_id) is in seen, in original row order
  ```

  Check the start keys against all live `get_cause_tree` calls. Preserve
  duplicates and every error's original argument order. Require all
  reachable reasons. No terminal text, previous traversal state, primary
  atom list or previous deprecation objects in the record. Plain compact
  JSON, uncompressed; only flat string arguments, no initial cause pairs,
  at most 150,000 secondary symbols, 64 errors per phase, 256 reachable
  pairs and 64 KiB of record data. Check tuple round trip and closure.
* Keep a separate **exact-byte oracle** for this test, not a proposed
  storage format. Frame each component by name and byte length, in order:
  request spellings and resolved specs, runtime and source identity,
  concrete settings and ordered reuse inventory, ordered deprecation
  constraints/reasons/severities/labels/messages, sorted ASP actually
  passed to clingo, each named primary file and `error_messages.lp`.
  No includes. Compare the bytes themselves, not the successful-answer
  key. Limit identity data to 40 MiB; checksum the bounded JSON separately.
  Pin the Spack Python tree, local recipes, clingo extension and stock
  control settings. Vary the hash seed deliberately.
* In the fresh seed-0 synthetic process intercept **only** that driver's
  `_run_clingo` at a real answer-cache miss. Check identity, decode and
  populate a new `ErrorHandler` with current specs, refused deprecations,
  `dict(reasons)` and ordered parent lists. Use its current `error_messages`,
  `get_cause_tree` and `_numbered` methods. The private shim mirrors header
  elision, preview, duplicate suppression, continued numbering, tty calls
  and raising with `printed=True`. Format before emitting; it reproduces
  the preview wording, not a live progress indication.
* Compare the two error argument lists, header, initial/final/new message
  lists, ordered cause roots and traversals, tty call arguments, both
  streams, exception type, text, arguments and attributes. Observe local
  `sys.monitoring` events including fetch/store, control factories, phases,
  cause traversals and tty calls. Stop on the first mismatch. For the
  second seed, after the independently timed stock solve, verify the same
  identity and compact bytes and render the **original** record using that
  process's current input and table. Compare against that live seed, not
  the previous seed's text.

Passing these controls says nothing about other optima, arbitrary
diagnostics, eligibility or untrusted records. See the
[design constraints](lib/spack/docs/solver/clingo-front-end.md#repeating-a-failed-request).
