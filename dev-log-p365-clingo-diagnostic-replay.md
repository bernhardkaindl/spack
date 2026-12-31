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
  concretizer settings and ordered reuse inventory, ordered deprecation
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

## HPC100: one synthetic repeat, two live stock references

**The same 2,167-byte record reproduced both live diagnoses exactly.**
This includes a change in cause order. The warm synthetic repeat reached
the exception in **7.687 s**, including startup, normal input setup and
exact validation. The warm stock reference took **39.622 s**. These are
three individual requests on a shared machine, not a production speedup.

At `fd92bf3a3e75`, unmodified solver code from `53fcba4f92c7`, ran the
[100 roots](share/spack/qa/pubgrub/baseline.py) in order with only
`ROOTS[0]` changed to `hdf5~mpi` against `netcdf-c+mpi`. Clean local builtin
`9bf2c8fb37535a40d59fc22394c0647becf7ab04`, configured compilers, seven
offered externals, 1,266 possible packages, 1,698 refused deprecations.
One serial group under the shared lock. **Two** full stock calls, no
retries. New process each column, left to right. Warm means the same
private index and compiler caches, not a retained solver or answer.

### Where the time went

Seconds, wall unless noted. Rows include overlapping totals. Launch is
the parent's monotonic timestamp immediately before `bin/spack python`;
the first report ends at the return of the first `tty.error`. API starts
just before parsing. Stop at the caught exception, before QA export,
cross-checks and interpreter shutdown. No fixture preparation or lock wait.

| Boundary or phase | Stock cold, seed 0 | Synthetic warm, seed 0 | Stock warm, seed 1 |
| --- | ---: | ---: | ---: |
| Startup | 0.546 | 0.588 | 0.538 |
| Compiler check | 5.232 | 0.402 | 0.378 |
| Factory through setup entry | 0.725 | 0.500 | 0.406 |
| ASP setup | 4.505 | 5.879 | 5.882 |
| Ordering | 0.217 | 0.127 | 0.124 |
| Ordinary answer-cache check | 0.088 | 0.065 | 0.064 |
| **Launch through miss** | **11.314** | **7.562** | **7.392** |
| Load | 2.353 | - | 1.611 |
| Ground | 9.507 | - | 9.050 |
| Primary solve | 17.452 | - | 17.165 |
| Search end through diagnosis and exception | 4.383 | - | 4.404 |
| **Miss through exception** | **33.695** | **0.126** | **32.230** |
| Launch through first report | 40.884 | 7.687 | 35.469 |
| API CPU | 43.631 | 7.086 | 38.915 |
| API wall | 44.463 | 7.099 | 39.084 |
| **Launch through exception** | **45.008** | **7.687** | **39.622** |
| Peak RSS through exception (MiB) | 2,270 | 410 | 2,100 |

* Synthetic validation took **124.573 ms**: 100.111 ms to assemble the
  current identity and check the primary key input, then 24.462 ms to
  read and compare the private reference, check the record and decode it.
  Indexing, formatting, printing and unwinding took another 1.044 ms.
  The two preview/exception times round to the same value; they were
  7.687099 and 7.687177 s. No solve, diagnostic control or reconstruction.
* Producing the reference after the cold exception cost **0.629 s** extra:
  0.097 s identity, 0.520 s extraction, projection and round trip, 0.012 s
  buffered write. Charging this once gives 53.325 s for cold + capture +
  synthetic versus 84.631 s for cold + live warm. The latter uses a
  different seed; the same-seed reference started cold. No estimate of
  variance, cache hit rate, durable publication cost or net benefit.
* All three fetched the P362 key `25ngkhbyiflo3jahahhyufurv3s7bv7d`
  once, missed and never stored. The two native searches each used a fresh
  `tweety` / `domain,0` / `usc,oll` / `opt` control. Both returned eight
  models, one reported optimal with errors, 60,665 choices, 274 conflicts
  and the same 37 costs equal to the lower bounds. Secondary SAT, one
  model, zero choices, not exhausted. No statistics were synthesized.

### What actually matched

The four full decoded lists occupied 4,404,779 JSON bytes. From one initial
error, six secondary errors, 44,645 reasons and 56,964 edges, retained all
seven errors, 16 reasons and 13 edges. Six distinct start pairs reached
16 pairs. Both stock captures yielded identical compact bytes. This is
**not** a 2 KiB proof: the separate identity data occupied 33,169,377 bytes
including 32,908,620 bytes of ordered ASP. With framing, checksum and
record the temporary reference occupied 33,171,844 bytes.

In both seeds the replay matched the numbered preview, five additions
numbered 2-6, all ten cause traversals and 21 explanation lines, empty
stdout, 1,950 stderr bytes and the full 1,861-byte printed exception.
Across seeds the header and first print matched but the **order of causes
within messages 2, 5 and 6** changed. The stock exceptions and stderr
therefore differed across seeds. No normalization or reordering was
allowed in the within-seed comparisons.

With the same record, swapped the first two request entries or changed
one byte of the ordered program, `concretize.lp` or `error_messages.lp`,
or changed a deprecation message. Each isolated comparison refused the
changed component before output. These were in-memory identity controls,
not five more HPC100 setups.

### Decision

**Reporting passed for this fixture. Skipping search is not established.**
The experiment trusted a private record from the same pinned checkout.
It did not certify a unique diagnostic optimum, a stable tie winner on
another platform or the provenance of a record read from a shared cache.
One reported optimum is not a uniqueness proof. Other argument types,
initial causes, CLI output modes, traces, timeouts, partial solves,
interrupts, native UNSAT and internal failures are outside this test.

Do not apply this check at the ordinary answer-cache lookup for
`clingo-incremental`. Lookup precedes eligibility. A guarded program,
external assignments, previous calls and retained state can affect the
winner or the next edit. Even though P362 fell back to fresh clingo for
this input, P365 exercised **only** stock. A follow-up would have to show
when a fresh search is equivalent, handle invalid or over-budget records
by solving normally, and measure the cost and frequency of exact repeats.
