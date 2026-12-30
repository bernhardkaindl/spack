# p332: opt-in incremental clingo 5.5.0

## 2026-12-30 - starting point

Branch `solver/p332-incremental` starts at `8d6986b0ca12`. The earlier
[QA experiment](lib/spack/docs/solver/clingo-incremental.md) is preserved on
`solver/p328-clingo6` at `d982475f0f5e`. This follow-up targets the Spack
bootstrap **5.5.0 LEGACY** binding only. No production selector or new
measurements yet.

* Earlier uncached 100-root experiment: `hdf5+mpi`, conflicting `hdf5~mpi`,
  then restore `hdf5+mpi`. Fresh vs guarded conflict wall was **52.47 vs
  29.83 s** (ground 11.06 vs 0.72, search 20.94 vs 5.66, explanation
  13.55 vs 16.79). Restoring the SAT request took 16.03 s. This was one
  exploratory sample on a shared host, not a production speedup. It excluded
  learning the edit domain from two fresh oracle programs.
* The earlier SAT comparison included 395 nodes, 3,102 edges, 1,876 actual
  variant entries, root hashes and costs. On HDF5 and NetCDF-C, toggling
  both MPI values, requesting a conflicting combination and toggling back
  also matched fresh results. Neither experiment proves parity for new
  recipes, different reuse inventories or ties between optima.
* Goal: selectable `concretizer:solver:clingo-incremental`, without changing
  the default `clingo` or the `maxsat` path. Keep control ownership explicit
  and bounded, rerun production setup and callbacks per request, and solve
  without a fresh oracle on each edit. Only reuse when the whole mutable
  domain is already grounded and the rest of the program is unchanged.
  Use a fresh control outside that boundary, including partial rounds.
  Do not retain failed or interrupted solver state.
* Validation plan: separate actual control reuse from cache hits and rebuilds.
  Compare against stock 5.5.0 with the cache disabled, including A/B/A edits,
  all dependency and reused-node variants, graph, hashes, costs, status and
  diagnostics. Start with mocks, then small real requests and a larger
  serial replay as host capacity permits. Keep all test state isolated.

## 2026-12-30 - binding and input probe

* Verified that this worktree's `bin/spack python` imports the existing
  `clingo.Control` 5.5.0 LEGACY with `tweety`, `domain,0` and `usc,oll`.
  Bootstrap is disabled, the store and caches point inside the isolated
  worktree, and the missing pytest runner was restored only there.
* On one tiny program with an external and two objective priorities, four
  assignments (on/off/on/off) gave call indices 0/1/2/3 and costs
  `[1,0]`/`[0,0]`/`[1,0]`/`[0,0]`. All four searches were exhausted with
  an optimal model. This tests the API, not Spack parity.
* Compared actual setup-only ASP for mock `fftw+mpi quantum-espresso+invino`
  and both off. Besides constraints and request messages, the latter adds
  two possible-value facts. A recipe already supplies one of the `effect_msg`
  occurrences. Plan: derive both alternatives from the literal and variant
  IDs on the first invocation, use actual fact membership on every request,
  and check the fixed input before reassigning externals. No fresh reference
  solves should be needed to determine the domain.

## 2026-12-30 - factory, grounding and first mock parity

* Added `concretizer:solver:clingo-incremental` to the schema and factory.
  Default `clingo` and `maxsat` selection are unchanged. The opt-in owns one
  control for at most eight native calls, with at most 80 guarded facts.
  Each solve reconstructs the normal ASP solver's request state. The first
  call grounds both values without acquiring a second input. Subsequent
  calls reassign every external after comparing the fixed ASP, rules and
  domain. Normal clingo callbacks, error causation, model reconstruction
  and input checks still run. Experimental cache entries are separate.
* `bin/spack python -m pytest` on the two incremental tests, solver result
  contract, MaxSAT context fallback and `errors.py::test_error_messages`:
  **7 passed in 6.62 s**. The injected-context test disables globals, flips
  both FFTW and Quantum ESPRESSO flags, triggers a mixed conflict and restores
  them. Native calls reached 3 with no re-ground after call 0. Compared
  concrete DAGs, costs, all returned variant values and exact error text to
  stock 5.5.0. Adding a root produced a fresh call 0; incompatible partial
  roots solved in separate ordinary rounds.
* Ruff found two formatting issues; after formatting, lint, format and
  Python 3.8 grammar checks passed on all five Python files. The editor
  syntax service timed out. Still to check: invalidation after interruption,
  cache and lifetime boundaries, concrete reuse and real workloads. The
  host is busy, so heavy runs remain deferred.

## 2026-12-31 - rollback and real hash decisions in mocks

* A new interruption test caught an early cache write: **3 passed, 1
  failed**. After a `KeyboardInterrupt` during post-processing, the next
  call incorrectly reported `cache`. The opt-in now stages its own entry
  and publishes only after exhausted search, reconstruction, validation and
  the control counter check. The stock cache and default path are unchanged.
* The focused `core.py` selection then passed **11/11 in 14.60 s**. A cached
  call-1 answer was correctly identified as `cache` with no solve phase.
  The first request after the interrupted answer or a simulated timeout
  used a new control. The ninth native solve restarted at call 0. Releasing
  an external, changing a control file or omitting an editable Boolean
  produced ordinary fresh solves.
* Offered an actual mock `fftw@1.0~mpi` DAG from an in-memory spec filter.
  `quantum-espresso~invino`, `+invino`, `~invino` selected, rejected and
  reselected that hash; the dependency's MPI values were false, true,
  false. Emptying the inventory forced a fresh solve. Verified hash choices
  at `SpecBuilder.hash`, all returned variants, costs and DAGs against stock.
  No package installations. Ruff lint, format and diff checks passed.
  Real recipe parity and timing are still pending.

## 2026-12-31 - independent factory QA and real m4 A/B/A

* Added [factory mode and reproduction steps](lib/spack/docs/solver/clingo-incremental.md)
  for the 5.5.0 QA driver. Each process runs just one selected backend.
  It observes the real ASP call without replacing callbacks. It rejects
  cache hits, retries and counter/grounding inconsistencies. References are
  compared after timing, including ordered inputs, ASP, costs, criteria,
  status, diagnostics, hash selections, DAGs and both sides of every
  returned variant map, including otherwise unnumbered reused dependencies.
* Four mock QA checks passed (2.717 s), including the separate factory
  conflict and restoration. Ruff, formatting and Python 3.8 grammar passed.
* Real `m4+sigsegv`, `m4~sigsegv`, restore on `ccff85f53cdd`, recipe tree
  `9bf2c8fb3753`, GCC 13.3.0, isolated empty store, 5.5.0 LEGACY,
  `clingo.Control`, cache disabled. Separate serial `nice -n 15` runs.
  Both pairs matched on all three requests. The variant toggled true,
  false, true and libsigsegv left and returned; 9/8/9 nodes and 26/25/26
  variants. Wall seconds (one busy-host sample per row):

  | Offered | Stock A/B/A | Incremental A/B/A |
  | --- | --- | --- |
  | none | 11.224 / 10.976 / 11.332 | 14.432 / 2.890 / 2.554 |
  | frozen m4 and libsigsegv | 11.777 / 11.852 / 11.279 | 12.139 / 2.618 / 2.230 |

* For B without inventory: stock ground 4.495 s, search 4.051 s; no new
  ground on the selected backend, assign 0.151 s, search 0.569 s. Native
  calls were 0/0/0 vs 0/1/2. With inventory both hashes were selected on A,
  neither on B, both on return. Seven more nodes behind those two reused
  nodes were checked. Setup remains significant and the first call was
  slower. Not a release benchmark; larger and conflicting inputs remain.

## 2026-12-31 - real MPI edits and diagnosis

At `af60fdccf434`, repeated the stock/selected pair with
`'hdf5+mpi' 'netcdf-c+mpi' --edit 'hdf5~mpi' 'netcdf-c~mpi' --edit 'hdf5~mpi'`.
Same isolated configuration and serial priority as m4. Both MPI values
changed true/true to false/false; the mixed request was a conflict, and the
original values returned. Equality of all four complete outcomes was checked
separately, **including byte-identical diagnostic text** and the restored
first outcome. No cache hits or retries.

| Input | Native calls stock / selected | Wall s | Ground s | Search s |
| --- | --- | --- | --- | --- |
| Both on | 0 / 0 | 13.712 / 14.800 | 4.182 / 4.663 | 5.275 / 5.722 |
| Both off | 0 / 1 | 12.010 / 3.745 | 4.537 / none | 4.541 / 1.374 |
| HDF5 off only | 0 / 2 | 13.910 / 4.531 | 4.620 / none | 6.032 / 1.358 |
| Restore | 0 / 3 | 13.269 / 3.346 | 4.497 / none | 5.658 / 0.878 |

All 37 costs matched; conflict error cost 1000, diagnosis 0.992 / 1.088 s.
SAT sizes were 54 nodes / 374 edges / 227 variants and 34 / 204 / 158.
Assignment took 0.095-0.151 s on edits. This single pair supports the
bounded path, not arbitrary edits. Larger uncached repetition is next.

## 2026-12-31 - CLI route visibility and type checks

* The existing `solve` command with `unify: false` calls one factory
  instance repeatedly. This gives a usable CLI path for independent single
  roots as well as the serial Python API for joint requests. Added route
  labels to `--timers` and `--stats`; the factory QA also checks the exact
  selected class. No change to default CLI output.
* Verified the CLI on mocks with `bin/spack -m -c
  concretizer:solver:clingo-incremental -c concretizer:unify:false -c
  concretizer:concretization_cache:enable:false solve --timers --show
  solutions 'hdf5+mpi' 'hdf5~mpi' 'hdf5+mpi'`: one ground, routes
  `initial/reuse/reuse`, concrete `+mpi/~mpi/+mpi`. Cache and partial-round
  tests passed (2/2), as did the separate factory identity test (1/1).
  A cache hit with stored call 1 prints `cache`, not `reuse`.
* CI-pinned mypy 2.3.1 (worktree-only install) found no issues in the five
  changed Spack Python files with project config and silent imports. Ruff
  lint and formatting passed. Deferred the heavy run while other solver
  processes were active. The CLI example does not edit a shared environment.

## 2026-12-31 - 100-root A/B/A/B/A, cache disabled

At `8c7752ccc5e0`, after the other active solver jobs finished, ran one
stock process then one selected process at `nice -n 19`, with the same
recipe revision, compiler, empty store and 5.5.0 LEGACY control as above.
Used `--hpc 100 --edit 'hdf5~mpi' --edit 'hdf5+mpi' --edit 'hdf5~mpi'`
on both; the driver restores A at the end. No control reuse in stock, one
ground and four real edits in the selected process, no retries. Each pair
below is **stock / incremental**, seconds.

| Input | Call | Setup | Ground | Search | Diagnosis | Wall |
| --- | --- | --- | --- | --- | --- | --- |
| A | 0 / 0 | 8.303 / 7.200 | 10.037 / 8.796 | 20.607 / 16.754 | - | 44.509 / 37.884 |
| B | 0 / 1 | 4.332 / 3.403 | 10.364 / none | 21.479 / 3.211 | 5.924 / 5.608 | 44.449 / 12.978 |
| A | 0 / 2 | 3.896 / 3.968 | 9.832 / none | 18.465 / 2.786 | - | 37.174 / 10.393 |
| B | 0 / 3 | 4.206 / 4.234 | 10.411 / none | 20.154 / 3.765 | 5.927 / 5.532 | 43.225 / 14.382 |
| A | 0 / 4 | 4.030 / 3.989 | 9.764 / none | 19.380 / 2.482 | - | 39.244 / 10.500 |

* All five outcomes matched **exactly** across processes and with their
  respective first A/B outcomes. Each A: 100 ordered roots, 395 nodes,
  3,102 edges, 1,876 variant entries, including `chai~mpi`. Both B errors
  matched the full diagnostic text and cost 1000. All 37 costs, criteria,
  ASP fingerprints, DAG hashes and hash decisions matched where applicable.
* Sum of request walls 208.600 / 86.138 s (2.42x in this sequence). The
  incremental input check cost 0.231-0.285 s and external reassignment
  0.259-0.295 s on edits. Whole QA processes: elapsed 210.96 / 87.73 s,
  peak RSS 2,168,008 / 2,142,048 KiB via `/usr/bin/time`. These include
  measurement code, not just clingo.
* This is one paired stream with correlated repeats, stock first on a busy
  host. No inference about cold-start speed, long-run memory, arbitrary
  tied optima, partial rounds or the default answer cache. The older
  52.47 / 29.83 s observation was a separate single replay sample. Keep
  this implementation opt-in.

## Final regression check at `b350fd16a5f0`

* No solver changes since the 100-root comparison. Rechecked the isolated
  5.5.0 LEGACY binding, disabled bootstrap and worktree-local install root.
  `bin/spack python -m pytest` on the selected `core.py` and `errors.py`
  cases passed **46/46 in 28.75 s** (606 deselected): incremental edits,
  invalidation, rollback, cache round trips, injected contexts, partial
  rounds, the solver contract, diagnostics and MaxSAT fallback. The mock
  QA driver passed **4/4 in 1.728 s**, including the expected conflicts.
* Schema validation accepted `clingo`, `clingo-incremental` and `maxsat`,
  and rejected an unknown value. Checked the actual factory classes for
  all three and confirmed the default still selects the stock ASP solver.
  In an uncached mock `hdf5+mpi` / `hdf5~mpi` sequence, allowing partial
  optimization and randomizing the input each forced `fresh`. Returning to
  ordinary settings after each produced `initial`. All five requests
  grounded at call 0 and returned the requested MPI value.
* Ruff lint and formatting passed for all seven affected Python files;
  project mypy with silent imports found no issues in the five Spack
  sources. `git diff --check` passed. These are focused checks, not a full
  suite or evidence for other bindings. Ready for opt-in evaluation only.
