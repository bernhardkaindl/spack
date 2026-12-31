# p335: two Boolean variants on one incremental root

## 2026-12-31 - starting point

`solver/p335-incremental-multi` starts at the verified `3d3fb12f83a2`
tip of `solver/p334-incremental-edits`. The [p334 checks](dev-log-p334-incremental-edits.md)
covered one Boolean per editable root, not two on a single literal. No
new measurements yet.

* Target only the opt-in, serial clingo 5.5.0 LEGACY path. Compare the
  generated ASP of all four combinations before extending the domain.
  Preserve the fixed version constraint, fixed program and rules check,
  80-fact / eight-call limits, unchanged-request fallback and rollback.
  No extra setup or reference solve in the selected path.
* Check actual guard assignments and native calls for one change, both
  changes and restoration. Compare stock status, ordered roots, hashes,
  graph, variant values, costs and diagnostics. Exercise unsupported
  changes and partial rounds. Use mocks and at most one small real
  uncached A/B/A pair with separate factories, serially at low priority.

## 2026-12-31 - production setup probe at `3031372e77d8`

* Verified `bin/spack python` uses the existing 5.5.0 LEGACY binding,
  stock default, disabled bootstrap and worktree-local config/store.
  Restored missing pytest and mypy only into private scratch.
* Mock `quantum-espresso@1.0` with all four combinations of `veritas`
  and `invino`: setup canonicalized the names to `invino` first even
  when parsed in the opposite order. After omitting `% Spec:` comments,
  the four ASP multisets shared 1,567 lines including the same imposed
  version. Each remaining program had **one joint reason and one joint
  effect message**, two `variant_set` and two CLI-default constraints.
  Disabling a flag also added its `False` possible-value fact.
* The current selector gave `fresh` / `fresh` with real grounding at call
  0 on both `+veritas+invino` and `~veritas+invino`. The chosen libelf
  changed from 0.8.12 to 0.8.13. A tiny native two-external check saw
  true/false, false/true and true/false via `model.is_true` on calls 0/1/2.
  This supports checking actual assignments, not just a route label.
* Next: enumerate the joint messages in canonical order but guard each
  flag's constraints independently. Do not accept half an eligible root.
  No production changes or real sequence yet.

## 2026-12-31 - bounded implementation and native-model checks

* Extended only the opt-in edit-domain generator. Both definitions must
  qualify before either flag is guarded. The four canonical literals each
  get a reason and a message. The imposed values, CLI defaults and possible
  values are per flag, so changing one does not forbid the other's current
  value. No changes to setup passes, control ownership, cache, callbacks,
  the default solver or partial rounds.
* Worktree `bin/spack python -m pytest` on the incremental, result-contract,
  error-message, injected-round and `when_possible` priority cases in
  `core.py` and `errors.py`: **27 passed, 639 deselected in 34.60 s**.
  With fixed `quantum-espresso@1.0` and a second root, the sequence
  `++ / ~+ / +~ / ++ / ~~ / ++` (invino, veritas) alternated root order.
  Checked **every external's truth in every native model** against actual
  membership in the corresponding unguarded stock program. One ground,
  calls 0-5, exact ordered hashes, graph, variant maps, costs and criteria.
* An unversioned two-flag root matched stock on the mixed FFTW conflict,
  including diagnostic text, native costs and the restored solution.
  `quantum-espresso@=1.0+veritas` selected, rejected and reselected the
  offered FFTW hash as invino changed. Merely reversing flag spelling,
  changing version or flag names, a third flag, mixed value kinds and
  propagation all gave fresh controls. Existing rollback, cache, lifetime,
  lost-guard, fixed-rule and ordinary partial-round tests also passed.
* Ruff lint/format, project mypy, Python 3.8 grammar and whitespace passed
  for the two Python files. Editor Pylance requests timed out. Independent
  factory checks and the single small real sequence are pending.

## 2026-12-31 - separate mock factories and bounds at `0fa85842d04c`

`bin/spack -m python share/spack/qa/clingo_incremental.py --expect 5.5.0`,
first `--factory clingo`, then `--factory clingo-incremental --reference`
with the first JSON. Both serial, `nice -n 19`, no cache or installed-spec
reuse. The driver restores the first request after the last edit:

```bash
'quantum-espresso@=1.0+veritas+invino' 'fftw@1.0+mpi' \
  --edit 'fftw@1.0~mpi' 'quantum-espresso@=1.0~invino+veritas' \
  --edit 'quantum-espresso@=1.0~veritas+invino' 'fftw@1.0~mpi' \
  --edit 'quantum-espresso@=1.0~veritas~invino' 'fftw@1.0~mpi'
```

* Four distinct ASP inputs. All five complete outcomes were strictly
  equal across processes, including 37 costs and the 462-byte conflict
  diagnostic (error cost 1000). Verified ordered roots, both QE values,
  FFTW MPI and the libelf 0.8.12/0.8.13 choice. SAT graphs had 10/9/9/10
  nodes and 18/16/16/18 variant entries. Stock calls were all 0; selected
  calls 0/1/2/3/4, one ground, all five assigned, no fallback or retry.
* A separate small mock check combined three two-flag roots and two
  single-flag roots (QE, zlib, mpileaks, FFTW and HDF5). Exactly 80
  guards allowed a real mpileaks edit, calls 0/1. Adding `mpich+debug`
  exceeded the budget: `fresh`, call 0, no assignment or retained control.
  Compared all three results to stock. Opposing `zlib@1.2.11+shared+pic`
  and `zlib@1.2.11~shared~pic` also matched stock in two ordinary
  `when_possible` rounds without a retained control.

## 2026-12-31 - one real zlib A/B/A at `ba12d37bbf4b`

Used the [two-flag example](lib/spack/docs/solver/clingo-incremental.md#two-boolean-root-check-p335)
once with real recipes (`spack-packages` `9bf2c8fb3753`), GCC 13.3.0,
empty isolated store and 5.5.0 LEGACY `clingo.Control`. One stock process
then one selected process, `nice -n 19`, no answer cache, installed-spec
reuse, fallback or retry. Seconds below are **stock / selected**; stock
grounded at call 0 each time.

| zlib 1.3.1 | Selected route / call | Ground | Search | Wall |
| --- | --- | --- | --- | --- |
| `+pic+shared` | initial / 0 | 5.005 / 4.289 | 4.083 / 3.934 | 13.396 / 12.460 |
| `~pic~shared` | reuse / 1 | 4.540 / none | 4.005 / 0.360 | 11.235 / 2.472 |
| `+pic+shared` | reuse / 2 | 4.416 / none | 4.143 / 0.421 | 10.949 / 2.348 |

* Strict equality of all three complete outcomes, including 37 costs,
  criteria, all hashes, 6 nodes, 11 edges and 24 variant entries per
  request. Both Booleans changed true / false / true. `optimize` stayed
  true and `build_system` stayed `makefile`. Two distinct root hashes;
  the first and restored outcomes were identical.
* Selected edits spent 1.651 / 1.482 s on setup, 0.105 / 0.102 s on the
  program check and 0.158 / 0.129 s assigning guards. Sum of request
  walls: 35.580 / 17.280 s. One correlated sequence on a busy host, not
  a general speedup or a reason to change the default.
* Ready for opt-in evaluation within the tested bounds. The sample does
  not guarantee identical choices among tied optima or cover arbitrary
  edits, long-lived sessions, other bindings or cross-process state.
