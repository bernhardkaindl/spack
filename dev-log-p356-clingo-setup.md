# P356: work before the clingo answer-cache lookup

## 2026-12-31 - shipped HPC100 setup profile

`solver/p356-clingo-setup` from `e36a5f6f887f`. This is the setup shared
by ordinary clingo, the incremental driver and retries through clingo.
A hit still has to emit the facts. Earlier [front-end changes](lib/spack/docs/solver/clingo-front-end.md)
already share configured compilers, bisect sorted version constraints
and use specialized writers for condition facts.

### Workload and boundary

* The 100 [baseline roots](share/spack/qa/pubgrub/baseline.py) in order,
  `hdf5+mpi netcdf-c+mpi` through `papi libceed heffte`. Worktree
  `bin/spack python`, CPython 3.12.3, `PYTHONHASHSEED=0`, verified cached
  clingo **5.5.0 LEGACY**, clean local builtin
  `9bf2c8fb37535a40d59fc22394c0647becf7ab04`. Private config, home,
  caches and empty store; offline, no bootstrap, downloads or installs.
  Serial, nice 19, one job, 3 GiB address space, 120 s process limit,
  exclusive `flock -w 1800` on `p342-measure.lock` outside the deadline.
* [Shipped settings](etc/spack/defaults/base/concretizer.yaml), including
  `reuse: true`, unified, minimal duplicates, no tests, static analysis
  off, answer cache enabled. The real selector passed six compiler
  externals (GCC 12.4.0, 13.3.0 twice, 14.2.0, LLVM 18.1.3 and 20.1.2)
  and glibc 2.39. No installed artifacts.
* Called `ensure_compilers_in_configuration`, `create_solver` and
  `solve_with_stats` in that order. Timed just `SpackSolverSetup.setup`.
  Captured raw output with `out=StringIO()` and sorted text at
  `_make_cache_key`. Unlike `setup_only=True`, this exercised production
  ordering and cache lookup. Stopped on the miss at `_run_clingo` before
  loading or grounding. These are **not** full requests or cache hits.

### Reference

One fresh setup took 6.391 process CPU / 6.827 wall s; a new solver in
the same process with recipe metadata warm took 3.880 / 3.977 s.
Both matched the separate profile's **33,014,549 raw bytes** (673,216
builder entries) and **32,908,618 sorted bytes** exactly, plus five rule
files in load order, inputs, reuse order and hashes. 1,266 possible
packages; key prefix `qyqmis665l`, as in the
[shipped-cache trial](dev-log-p343-default-perf.md).

`cProfile` on setup only: 22,124,319 calls in 14.151 s. Cumulative
seconds below overlap and include profiling overhead; they locate work,
not expected savings.

| Operation | Calls | Cumulative s |
| --- | ---: | ---: |
| `pkg_rules` | 1,266 | 8.606 |
| `_get_condition_id` | 73,085 | 4.416 |
| `spec_clauses` | 58,233 | 3.863 |
| `_variant_clauses` | 29,246 | 1.868 |
| `_record_possible_values` | 41,926 | 1.531 |
| `prevalidate_variant_value` | 41,926 | 1.323 |

Prevalidation called `has_variant` and `variant_definitions` 41,926
times each (0.235 and 0.283 s). Both scan the package's variant
dictionaries. Test whether one lookup per package class and variant name
**within one clause generator** helps. Cache definitions only, not the
42,512 `intersects` decisions or 42,487 calls to `validate_or_raise`:
the same name can have different applicable definitions on another spec,
and validators can reject different value combinations. No code change
at this checkpoint.

## 2026-12-31 - private definition lookup trial

Patched the two methods in memory, not the repository. On a non-reserved
variant, look up `(pkg_cls, variant.name)` in a dictionary owned by that
`SpecClauseGenerator`. On a miss use the original presence check and
ordered, override-resolved definitions. On every call use the original
intersection, validation, error and value-recording logic.

The profile now counted **3,510** presence checks and definition lookups
each, down 38,416 (91.6%). The keys covered 1,198 package classes; 22
keys had multiple definitions. Still 41,926 prevalidations, 42,512
intersections and 42,487 validations. Cumulative prevalidation under
`cProfile` fell from 1.323 to 0.808 s; this is not an uninstrumented gain.

### Setup seconds, stock / prototype

New solver each time. No profiler in the pairs. Collected garbage before
each call. Warm: one process after the profile, alternating first arm.
Fresh: separate interpreters with the private recipe indexes on disk,
two orders each for A and B. B changes only the first root to `hdf5~mpi`.

| Input | First | Process CPU | Wall |
| --- | --- | ---: | ---: |
| Warm A | Stock | 3.510 / 3.356 | 3.530 / 3.359 |
| Warm A | Prototype | 3.481 / 3.392 | 3.485 / 3.395 |
| Warm A | Stock | 3.714 / 3.546 | 3.756 / 3.562 |
| Warm A | Prototype | 3.575 / 3.526 | 3.577 / 3.538 |
| Fresh A | Stock | 5.919 / 5.680 | 5.952 / 5.713 |
| Fresh A | Prototype | 5.691 / 5.764 | 5.696 / 5.790 |
| Fresh B | Stock | 6.022 / 5.950 | 6.155 / 5.976 |
| Fresh B | Prototype | 5.888 / 5.949 | 6.005 / 5.993 |

All raw and sorted ASP, control files, inventories and key IDs matched
their respective references exactly. B has 33,014,551 raw / 32,908,620
sorted bytes and key prefix `25ngkhbyif`. Warm setup improved in all
four pairs: median paired CPU saving **0.121 s (3.46%)**, wall 0.130 s
(3.71%). But the second process used less CPU in **every** fresh pair
regardless of arm. Fresh median CPU reduction was just 0.08% across A
and B. This does **not** establish a win on independent CLI launches.

Decision gate: compare six alternating A pairs starting each setup from
the same process snapshot before recipe expansion, still running the
entire setup and checking both byte streams. Look for at least 0.1 s
median paired CPU reduction with at least five pairs improving. Otherwise
stop at evidence. A positive result still needs actual solve and edit
parity before a production change.

## 2026-12-31 - fixed paired gate and stock references

**Passed the predeclared setup gate.** Three separately locked groups,
each starting a single-threaded Python process through the same fixture.
After the compiler check, before creating a solver or expanding the
recipes, collect garbage, then `os.fork()` one child at a time and wait
for its successful exit before the next. Each child made a fresh solver
and ran through the real cache lookup as above. The parent did no setups.
Order in each group: stock, prototype, prototype, stock. Added a process
CPU timer around `pkg_rules` in both arms. No profiler.

| Pair | Setup CPU s | Setup wall s | `pkg_rules` CPU s (included) |
| --- | ---: | ---: | ---: |
| 1 | 6.092 / 5.807 | 6.139 / 5.851 | 3.046 / 2.958 |
| 2 | 6.234 / 5.620 | 6.309 / 5.647 | 3.247 / 2.936 |
| 3 | 5.942 / 5.758 | 6.011 / 5.791 | 3.130 / 2.963 |
| 4 | 5.949 / 5.713 | 5.974 / 5.794 | 3.002 / 2.880 |
| 5 | 6.089 / 5.844 | 6.205 / 5.883 | 3.041 / 3.128 |
| 6 | 5.910 / 5.850 | 5.926 / 5.949 | 2.930 / 3.002 |

Stock / prototype. Same exact reference in all 12 children. Median of
paired setup savings: **0.240 CPU s (3.99%, 6/6)** and **0.253 wall s
(4.17%, 5/6)**. Peak RSS through setup (`ru_maxrss`) grew 640-1,116 KiB,
median 1,092 KiB. Do not assign the whole saving to the lookup:
`pkg_rules` itself saved a median 0.105 CPU s, improving in 4/6 pairs.
There is noise outside the affected work even with matching starts.

Stock smaller case: `hdf5+mpi cflags="-O2 -fPIC"` and `netcdf-c+mpi`,
flip just HDF5 to `~mpi`, then restore. Two real searches (eight models
each) and an observed hit, no search on the restore. Additionally froze
the 51 non-external, non-`gcc-runtime` specs from the successful DAG
without installing anything. Via `baseline.FrozenInventory` the normal
selector passed **50** of those plus the seven externals into HPC100
setup. Stock and prototype matched 33,149,589 raw and 33,043,607 sorted
bytes, rule files, inventory and key `zi6ma4h2gr...`. This additional
setup is a correctness check, not a timing pair or proof that an
installed artifact was selected in a solution.

## 2026-12-31 - applied change and correctness checks

**Keep the setup-local lookup cache.** `SpecClauseGenerator` owns the
dictionary and passes it to `prevalidate_variant_value` only when recording
possible values. It holds the recipe's ordered `(when, definition)` lists
by package class and variant name. Reserved names still bypass the lookup;
an unknown name still raises. The validator never caches the applicable
subset, the verdict or the input spec. `SpackSolverSetup.setup` creates a
new generator on every call. No change to solver selection, guards,
control lifetime, policy, cache keys or result storage.

### Applied HPC100 setup versus stock

Rechecked the actual modules, without the prototype patch, from separate
processes against the saved `e36a5f6f887f` references. All three matched
**every byte** of both streams, the five rule files in order, input and
reuse identities and key IDs. All had 1,266 possible packages and 3,510
lookup entries (22 with multiple definitions). All stopped at the real
cache miss before grounding.

| Input | Reuse passed to setup | Raw bytes | Sorted bytes | Setup CPU / wall s |
| --- | --- | ---: | ---: | ---: |
| A | 7 externals | 33,014,549 | 32,908,618 | 6.308 / 6.618 |
| B (`hdf5~mpi`) | 7 externals | 33,014,551 | 32,908,620 | 5.716 / 5.720 |
| A with frozen inventory | 7 externals + 50 specs | 33,149,589 | 33,043,607 | 5.822 / 5.919 |

These are individual correctness runs, not additional timing pairs.

### Real clingo 5.5.0 LEGACY results

Ran the two-root sequence above with the ordinary factory and driver,
one process per request, separate initially empty answer caches for stock
and applied. Exact comparisons included raw and sorted ASP, rules, cache
identity, non-timing search statistics, costs, trace phases and counts,
warnings, stdout and stderr (trace progress redirected separately).

* **SAT:** 14,276,304 raw / 14,228,157 sorted bytes. Eight models, 2,311
  choices, 39 conflicts, 37 cost entries, 2,333 ordered winning symbols.
  The serialized answer, 36 criteria, root order and mapping, all specs
  and hashes, 54 nodes, 374 typed edges with virtuals, 227 variant entries
  and ordered flag details including `-O2 -fPIC` matched.
* **Conflict:** 14,276,306 raw / 14,228,159 sorted bytes. Eight models,
  2,264 choices, 39 conflicts, 37 cost entries. Matched all 249,471
  ordered winning symbols including hidden diagnostics, the single
  secondary model (20,941 symbols), both ordered message lists (one and
  two messages), full exception (435 bytes of text), stderr (524 bytes)
  and empty stdout. No answer constructed.
* **Restore:** an observed cache hit in each arm. Same program, saved
  eight-model count, answer, graph and statistics as the first request.
  No clingo control, grounding or search. All three setups built their
  own 1,783-entry lookup table.

### Focused checks and limits

* `bin/spack python -m pytest`: **72 passed in 29.28 s** across variant
  definitions, strict and conditional validation, propagation, reuse,
  cache round trip, incremental edits/conflicts, rollback, reused
  dependencies, injected MaxSAT failures with clingo fallback, and
  diagnostic messages. The new `test_variant_definition_lookup_per_setup`
  checks same-name variants in different classes, value validity across
  versions and fresh lookup in a second generator.
* Ruff 0.17.5 initially flagged a long exception line. After formatting,
  lint and format checks passed on all three modules; the new test plus
  both inconsistent-recipe variant errors passed again (3 in 1.82 s).
* mypy 1.20.2 with `--follow-imports=silent` passed on all three files.
  With imported errors reported, both the applied code and the three
  original modules supplied via `--shadow-file` gave the same single
  assignment error in `lib/spack/spack/environment/list.py:142`.

The measured gain is limited to setup under matched starts, not a claim
about total request time, native MaxSAT, or fresh CLI processes. No
HPC100 search, other clingo versions or full test suite in this step.
