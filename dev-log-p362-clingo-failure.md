# P362: repeating the HPC100 MPI conflict

2026-12-31, `solver/p362-clingo-failure` from `3a732b51b9ad`. **Four
requests, four answer-cache misses, zero stores.** Both repeats reused
recipe indexes and compiler information, not a remembered failure.
Both factories ran a new primary optimization and a new diagnostic solve
each time. No production change or experimental cache.

## Wait for the failure

Seconds except peak RSS. Cold and repeat are **different processes**.
First error and exception are both measured from launch. The first
report names the conflict; the exception includes the causes.

| Factory | Request | Startup | API wall | API CPU | First error | Exception | Peak MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| clingo | cold | 0.573 | 41.515 | 41.038 | 38.250 | **42.089** | 2,269 |
| clingo | repeat | 0.585 | 36.834 | 36.716 | 33.418 | **37.419** | 2,099 |
| clingo-incremental | cold | 0.532 | 42.231 | 41.680 | 38.836 | **42.763** | 2,270 |
| clingo-incremental | repeat | 0.751 | 38.008 | 37.862 | 34.674 | **38.760** | 2,102 |

Repeat saved 4.670 s (11.1%) and 4.004 s (9.4%) respectively. One pair
each on a shared host, no estimate of variance, real-world repeat rate or
relative solver speed. No SAT trial here.

### Where the wall time went

Seconds, in execution order. Bold rows are **subtotals**, not extra work.
`solve` includes all primary callbacks, not the secondary program.

| Phase | Stock cold | Stock repeat | Incremental cold | Incremental repeat |
| --- | ---: | ---: | ---: | ---: |
| Parse roots | 0.0006 | 0.0004 | 0.0008 | 0.0006 |
| Ensure compilers | 5.476 | 0.301 | 5.559 | 0.408 |
| Create factory through setup entry, including selection | 0.798 | 0.419 | 0.720 | 0.417 |
| ASP setup | 4.571 | 5.536 | 4.653 | 5.681 |
| Ordering | 0.129 | 0.144 | 0.119 | 0.123 |
| Cache check | 0.064 | 0.067 | 0.063 | 0.064 |
| **Launch through miss, including startup** | **11.611** | **7.051** | **11.646** | **7.445** |
| Incremental eligibility | - | - | 0.223 | 0.246 |
| Load | 1.573 | 1.665 | 1.584 | 1.747 |
| Ground | 8.464 | 8.326 | 8.589 | 8.572 |
| Solve | 16.397 | 16.134 | 16.548 | 16.404 |
| **Miss to search end** | **26.434** | **26.125** | **26.959** | **26.987** |
| Search end through first report | 0.205 | 0.241 | 0.231 | 0.242 |
| Filter diagnostic facts | 0.124 | 0.177 | 0.123 | 0.131 |
| Insert facts and load diagnostic rules | 0.774 | 0.753 | 0.805 | 0.858 |
| Diagnostic ground | 2.343 | 2.391 | 2.432 | 2.479 |
| Diagnostic solve | 0.088 | 0.087 | 0.088 | 0.090 |
| Format, print additions and unwind | 0.509 | 0.592 | 0.478 | 0.526 |
| **Search end to exception** | **4.043** | **4.242** | **4.158** | **4.327** |

Subtotals include gaps between timers, e.g. control creation. The stock
factory creates its selector immediately; the incremental wrapper creates
the inner solver during `solve_with_stats`. Counting both to setup entry
avoids treating deferred work as a saving.

* Inside the compiler check, [repository indexing](lib/spack/spack/repo.py#L663)
  wrote provider, tag and patch indexes cold and read fresh indexes on
  repeat: 5.211 / 0.017 s stock and 5.271 / 0.021 s incremental. No
  repeat writes to those files. ASP setup itself took **longer** on both
  repeats. A fresh process reading indexes does not inherit the previous
  process's loaded recipe classes.
* [Compiler output cache](lib/spack/spack/compilers/libraries.py#L422):
  30 lookups per request, 24 direct hits plus six probes cold, 30 hits
  and no probes on repeat. Inclusive time 0.377 / 0.012 and 0.330 / 0.010 s.
  These times are already charged above. The three recipe indexes and
  compiler cache kept their contents and mtimes. Only the mtime of a
  separate `indices/contents.json` changed, not its contents.

## What matched

* The ordinary factory used `asp.Solver` and `PyclingoDriver`. Both
  selected requests used `incremental.Solver` and `_Driver`, reporting
  **`fresh`**, `multi-member one_of requirement`. The base loader got the
  original unguarded program. No guard assignments, retained session or retry.
* All four fetched `25ngkhbyiflo3jahahhyufurv3s7bv7d` once, returning
  `(None, None)`. Roots under the private misc cache: `concretization/v2`
  and `concretization/clingo-incremental-v2/v2`. No call to either
  `store`, `publish`, `_write_entry` or reconstruction. No pending answer
  or on-disk entry. The [driver](lib/spack/spack/solver/asp.py#L1061)
  cannot store an answer if [diagnosis](lib/spack/spack/solver/asp.py#L947)
  raises before constructing it.
* Matched all ordered inputs, effective concretizer settings except
  solver name, 1,266 possible packages, 1,698 refused deprecation entries,
  33,014,551 raw and 32,908,620 sorted ASP bytes. Compared all five
  primary files in load order (`concretize`, `heuristic`, `display`,
  `direct_dependency`, `libc_compatibility`), checked the 33,051,486-byte
  key input and separately compared `error_messages.lp`.
* The ordered selector inventory matched in full (`to_dict()` JSON,
  SHA-256 prefix `a803ab39edfaf985`): LLVM 18.1.3, 20.1.2, GCC 12.4.0,
  14.2.0, 13.3.0 twice and implicit glibc 2.39. The winning model's
  two `hash` choices were external GCC 14.2.0 and glibc 2.39. No installed
  artifacts and **no successful DAG**.
* **Spack conflict, not native UNSAT.** New `clingo.Control`, call 0,
  `tweety`, `domain,0`, `usc,oll`, `opt`. Native SAT, finished, exhausted,
  no signal, eight models, one reported optimal (not proof of uniqueness).
  60,665 choices, 274 conflicts, two restarts. All 37 costs matched the
  lower bounds; the first was 1,000. Matched the non-timing problem,
  solving and summary statistics on both controls.
* Matched all 609,132 ordered winning symbols, including 589,163 with
  diagnostic signatures, and all 389,934 projected facts. The second
  control was also new on call 0: SAT, one model, no choices or conflicts.
  Its `exhausted` flag was **false**, unlike the primary optimization.
  All 101,615 shown symbols matched in order: 44,645 reasons, 56,964
  cause edges and six errors. The private JSON-lines comparisons of
  primary, projected and secondary symbols occupied 38,444,823,
  26,496,856 and 5,720,979 bytes respectively, not cache size estimates.
* Compared initial and final error arguments, both ordered message lists
  (one then six), ten cause-tree traversals and all 21 explanation lines.
  `hdf5~mpi` conflicts with `netcdf-c+mpi` requiring `hdf5+mpi`; other
  paths include `py-netcdf4`, `py-h5py`, `openpmd-api` and `h5bench`.
  Two error prints: preview then five additions. Matched stdout (empty),
  stderr (1,950 bytes), and `UnsatisfiableSpecError` type, arguments,
  attributes including `printed=True` and full 1,861-byte text. Compared
  the bytes themselves, not just counts or hashes.

## Decision

**Worth a bounded follow-up for exact repeats, not a production cache
based on these samples.** Primary load, ground and solve alone took
26.125 / 26.723 s (69.8% / 68.9% of repeat wall). The entire interval
after the miss was 30.367 / 31.315 s. That is a ceiling on work at this
boundary, **not** time saved: it includes diagnosis, reporting and the
selected route check. An identical request still paid 7.051 / 7.445 s
through lookup. Check actual repeat frequency, cost of validation and
exact failure parity before pursuing storage. A changed root is not an
identical failure. See the [identity and reporting constraints](lib/spack/docs/solver/clingo-front-end.md#repeating-a-failed-request).

## Reproduction boundary

* Use the [P343 private pair fixture](dev-log-p343-default-perf.md) with
  just the two clingo factories. CPython 3.12.3, cached **5.5.0 LEGACY**,
  clean local builtin `9bf2c8fb37535a40d59fc22394c0647becf7ab04`,
  `PYTHONHASHSEED=0`, no bytecode writes. New private home, config, data,
  state, temporary files, empty cache and empty install database per
  backend; byte-identical copies of configured `packages.yaml`. Keep each
  fixture only for its repeat. No active environment, network, mirrors,
  upstreams, bootstrap, package installs or host page-cache flush.
* Use [shipped defaults](etc/spack/defaults/base/concretizer.yaml).
  Only override `concretizer:solver` for the selected pair. Unified,
  `reuse: true`, minimal duplicates with shipped maxima, answer cache on
  with no URL override, timeout 0, error on timeout, compiler mixing,
  host-compatible microarchitectures, default variant completion, no
  splicing, static analysis or tests. Take all 100 [baseline roots](share/spack/qa/pubgrub/baseline.py)
  in order, replacing only `ROOTS[0]` with `hdf5~mpi`.
* Stock pair first, then incremental. A separate exclusive `flock -w 1800`
  on the shared `p342-measure.lock` per pair, outside the limits.
  Nice 15, one job, 4 GiB address space, no core dumps,
  150/155 s CPU limits, 180 s per child, 420 s per pair. No retries.
* Launch worktree `bin/spack python` anew each time. Start the monotonic
  clock in the parent before launch. Startup includes imports and private
  configuration checks. In the child time parsing, compiler check,
  `spack.solver.create_solver(context=ctx)` and `solve_with_stats(specs)`
  through catching the expected printed exception. Take process CPU and
  peak RSS before export. Exclude fixture preparation, lock wait, post-run
  checks, serialization, interpreter shutdown and top-level CLI handling.
* Use local `sys.monitoring` start/return events on the selector, index
  and cache methods, control factories, loader, `trace.event`, `_error_facts`,
  `get_cause_tree` and `tty.error`. No trace capture or solver replacement.
  Keep the projected list for comparison. On the caught traceback read
  the driver timer, both controls, winning model and handler locals.
  Compare each run's 18 private evidence files to stock cold, separating
  timing and route metadata. All four helpers exited 0 after catching the
  intended failure; this is not a successful concretization exit code.
