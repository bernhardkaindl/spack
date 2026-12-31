# P370: live clingo diagnosis

2026-12-31, `solver/p370-clingo-diagnosis` from `dab34638669d`. The
[P362 failure](dev-log-p362-clingo-failure.md) spent about four seconds
between primary search and the exception. **Keep the diagnostic rules.**
Skipping compiler reachability was within noise; a faster dependency join
changed the printed explanation. A one-pass Python index instead saved
**0.202 CPU seconds (5.8%)** per diagnosis in six paired comparisons.

## Stock reference and scope

* Worktree `bin/spack python`, CPython 3.12.3, cached clingo **5.5.0
  LEGACY**, `PYTHONHASHSEED=0`. Same [private offline fixture](dev-log-p362-clingo-failure.md#reproduction-boundary):
  clean local builtin `9bf2c8fb37535a40d59fc22394c0647becf7ab04`, configured
  compilers, seven external reuse candidates, empty store, shipped unified
  clingo settings, reuse and answer cache on. One job, nice 15, no
  bootstrap. Exclusive `p342-measure.lock` with 1,800 s wait outside the
  4 GiB address space, 150/155 s CPU, 180 s child and 420 s group limits.
* One stock primary solve of the [100 roots](share/spack/qa/pubgrub/baseline.py)
  with only `hdf5+mpi` replaced by `hdf5~mpi` against `netcdf-c+mpi`.
  Answer-cache miss, eight models, exhausted optimum with error cost
  1,000, no store. API to printed exception: 41.984 s wall / 41.562 s CPU.
  Of this, `ErrorHandler.raise_if_errors` used **3.989 s wall**: 0.109
  through the first print, 0.128 creating the control and filtering, 0.735
  inserting and loading, 2.437 grounding, 0.100 solving and 0.480 formatting,
  printing additions and raising. These are not CLI startup times.
* Captured the ordered **609,132** winning symbols privately. Fresh handler
  and secondary control on every comparison, including the real projection
  to **389,934** facts. Required one SAT secondary model, zero choices, no
  interruption, all **101,615** shown symbols in order (6 errors, 44,645
  reasons, 56,964 edges), both ordered error argument lists, all ten cause
  traversals, initial/final/new messages (1/6/5), header, tty calls,
  progress phases and counts, stdout/stderr (0/1,950 bytes) and the entire
  exception (1,861 text bytes, type, args, attributes and `printed=True`).
  No deprecation error in this model. Compared after timing, not by sorting.

## Why not change the ASP?

Grounding groups separately on the same projected facts pointed to the
dependency-cause rule (1.332 CPU s), variant conflict (0.881 s), version
membership (0.164 s) and link/run reachability (0.028 s). This changes
grounder scheduling and index reuse; **do not sum** these probes.

* `link_run_reaches/2` only feeds compiler-bound attribution and the
  closer-source check. Requiring an `error(10,_,_,_,_)` before seeding
  link/run edges eliminated all 7,703 reachability atoms here, with exact
  output. Ground CPU improved in only three of six pairs.
* Joining `dependency_holds` to actual typed edges before deriving causes
  preserved the multiset, but changed **54,730** cause positions starting at
  zero-based offset 44,646. One traversal changed, as did additions, stderr
  and the exception. Matching only the error rows would miss this.
* Moving the two variant values together, factoring pairs, or prefiltering
  conflicting variants matched only 6, 10 and 11 of 12 ordered synthetic
  cases. A node filter passed all 12 but only 30 of 40 multi-package and
  mixed cases. Binding version membership to selected versions passed
  10 of 18 range/duplicate/compiler cases. These included reversed and
  shuffled facts, multiple sources, a nearer transitive link/run source
  and a build-only control. Even changes confined to `error_args` failed
  the strict gate. Non-binding filters did not establish a paired gain.

## Paired live secondary controls

One warm-up of each arm, then all six orderings on that same primary
model. S = stock, R = conditional reachability, F = stock rules with
the two scalar condition predicates indexed together. GC before each arm.
Measured from handler entry through the caught exception, including fact
filtering, fresh grounding, solving and reporting, excluding primary
search, reading the capture and comparing results. Observed Python calls
with local `sys.monitoring` events. All 21 reports matched the live oracle.

| Order | S CPU s | R CPU s | F CPU s | S / F format CPU s | S / F total wall s |
| --- | ---: | ---: | ---: | ---: | ---: |
| SRF | 3.467 | 3.379 | 3.290 | 0.496 / 0.274 | 3.619 / 3.295 |
| FRS | 3.442 | 3.510 | 3.245 | 0.473 / 0.261 | 3.464 / 3.290 |
| RFS | 3.532 | 3.570 | 3.325 | 0.446 / 0.276 | 3.537 / 3.331 |
| SFR | 3.831 | 3.472 | 3.422 | 0.611 / 0.270 | 3.928 / 3.526 |
| FSR | 3.524 | 3.440 | 3.280 | 0.463 / 0.270 | 3.559 / 3.282 |
| RSF | 3.524 | 3.526 | 3.360 | 0.464 / 0.281 | 3.526 / 3.362 |

F reduced formatting CPU in **6/6** pairs (median 0.468 to 0.272 s,
43.2% paired). Total CPU fell in **6/6**, by 0.164-0.409 s; median
paired wall saving 0.241 s (6.8%). R's paired CPU change ranged from
0.068 s slower to 0.359 s faster. Differences and fractions are medians
within pairs, not differences or ratios of medians. One shared host and
one error graph; this is **not** a 5.8% speedup of a full request.

The private F arm kept every reason and every ordered parent list
(4,770 keys), comparing the complete indexes with stock. It also matched
live mock references for compiler bounds, versions, a two-label deprecation
and an FFTW conflict, including the latter on a reused incremental control.
**Decision at this checkpoint:** validate the Python-only change in the
actual factories. No cache, guard, primary search or ASP edits.
