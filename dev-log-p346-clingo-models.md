# P346: retaining clingo models

## 2026-12-31 - production driver, private comparison

`solver/p346-clingo-models` from `09480b68368a`. Stock keeps all callback
tuples until after diagnosis. The candidate kept the first minimum of
`(model.cost, symbols)` with a strict `<`, counted callbacks separately
and otherwise used the same `_run_clingo`. In particular it still collected
true hidden atoms **before** comparing error models. No changes to the
program, solver settings, retries, eligibility, cache or packet format.

**Memory result, not a speedup.** On a real conflict, retaining one
symbol list rather than eight saved 29.08 MiB of list storage and lowered
process peak RSS by 21.14 and 19.39 MiB in opposite orders. That's about
1% of the peak; grounding, search and the shared diagnostic index still
cost much more. SAT peak barely changed. CPU and wall did not consistently
improve; the second candidate was slower. This warrants testing a small
per-call memory bound, not a new solver path.

### Inputs and accounting

* Worktree `bin/spack python`, CPython 3.12.3, verified cached **5.5.0
  LEGACY**, external GCC 13.3.0, clean local builtin recipes
  `9bf2c8fb37535a40d59fc22394c0647becf7ab04`. Private empty store, config
  and caches, prebuilt provider index. No bootstrap, network, installs,
  answer cache, static analysis or installed-spec reuse.
* [Baseline](share/spack/qa/pubgrub/baseline.py) `ROOTS[:10]`, in order:
  `hdf5+mpi netcdf-c+mpi petsc trilinos slepc hypre mfem sundials adios2 amrex`.
  Change only the first root to `hdf5~mpi` for the failure. Unified, minimal
  duplicates, `concretizer:solver:clingo`, `PYTHONHASHSEED=0`. Each arm a
  fresh process, `spack.solver.create_solver(context=ctx).solve(specs)`
  with stock `Solver`, `PyclingoDriver` and native `Control`. Used the
  unmodified base method or its in-memory running-minimum replacement.
* Serial nice 19, one job, 3 GiB address-space limit per process, core
  dumps off. Exclusive `flock -w 1800` on `p342-measure.lock` per pair
  outside the 120 s per-process deadline and 60 s strict search timeout.
  Execution order: conflict stock first, SAT candidate first, conflict
  candidate first. No timeouts or retries.
* Request CPU (`process_time`) and wall (`monotonic`) include trace,
  setup, native execution, through the printed exception or reconstruction
  and checking for unsolved inputs. RSS at `clingo.search-end` from
  `/proc/self/status`, process high water through the request from
  `getrusage(RUSAGE_SELF)`. Private export and byte comparison **after**
  those samples. Columns within pairs are **stock / candidate**.

| Case | CPU s | Wall s | Ground s | Search s | Search-end RSS KiB | Peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Conflict 1 | 24.970 / 24.681 | 25.124 / 24.849 | 7.448 / 7.063 | 8.808 / 9.053 | 1738592 / 1715272 | 1814628 / 1792980 |
| SAT | 23.709 / 23.864 | 23.895 / 24.107 | 7.316 / 7.444 | 8.465 / 8.340 | 1634168 / 1633520 | 1809904 / 1809524 |
| Conflict 2 | 24.646 / 26.856 | 24.877 / 27.389 | 7.183 / 7.515 | 8.857 / 10.055 | 1739080 / 1716344 | 1810476 / 1790620 |

At search end, `sum(sys.getsizeof(symbols))` over retained models was
34,983,904 / 4,493,720 bytes for each conflict (4,069,904 / 512,678
entries), 261,448 / 45,064 bytes for SAT. These are shallow list sizes,
not copies of the symbols or estimated RSS. The old and new best can
coexist during a callback. The candidate does not skip diagnostic work.

### Exact checks

* Byte-compared generated sorted ASP (conflict 29,085,899 bytes, SAT
  29,085,897; 1,053 possible packages), all five rule files in load order,
  ordered primary symbols, outcome, native search counts and trace fields
  except elapsed time and wall-dependent waits. Both reverse runs also
  matched the first stock conflict. Only the second candidate had a
  periodic wait (7 models); all six search ends reported 8, finished.
* Native call 0, 8 enumerated, 1 optimal, exhausted, no signal or restarts.
  Choices / conflicts / analyzed: 10,568 / 121 / 114 for failure and
  10,409 / 115 / 108 for SAT. Matched all 37 costs. Nonzero at indices
  `11:9 14:97 26:11 30:4 32:1 33:4 36:1034`, plus `0:1000` for failure.
* Failure is a **Spack** conflict, not native UNSAT. Winning 512,678
  symbols include 507,048 with diagnostic signatures. Secondary model
  also byte-identical in order: 39,726 reasons, 5,361 causes, 2 errors;
  one enumeration, no choices or conflicts. Matched the initial and final
  message lists (1 and 2), stdout/stderr (0/519 bytes), full 430-byte
  exception, type, arguments and `printed` state.
* SAT: 5,626 winning symbols, `Answer` including ordered attrs and
  `nmodels=8`, `Result.nmodels=8`, 36 criteria, all ten ordered roots,
  101 nodes, 758 typed edges with virtuals, 836 variant entries, ordered
  compiler flags and hashes matched. No output or unsolved roots.

Checkpoint: measured prototype only. Check retention, equal costs, hidden
causes, timeout, interrupt and retry behavior before changing the driver.
