# p338: bounded proof of a unique observable clingo optimum

## 2026-12-31 - scope

`solver/p338-incremental-proof` starts at verified `8920f7113ae3`.
The [p336 counterexamples](dev-log-p336-incremental-ties.md) rule out
using equal cost or the ordinary `opt` model count as a uniqueness test.
The [p337 check](dev-log-p337-incremental-scale.md) found five independent
reasons not to use the guarded program for the 100-root MPI edit.

QA only, on 5.5.0 LEGACY. No changes to the production exclusion, stock
solver or default. Check whether one already grounded control can certify
that **every** optimum has the same observable answer on a given shot.
Cover both ties, hidden choices, actual attributes and error causation.
Reject incomplete or interrupted proofs. Require a new proof after every
edit. Try at most one small real A/B/A if the mock checks justify it.
No 100-root run or performance extrapolation.

## 2026-12-31 - native projection is not enough

* Checked the worktree `bin/spack python` and `bin/spack -m python` with
  the existing 5.5.0 LEGACY `clingo.Control`, `domain,0`, `usc,oll`, GCC
  13.3.0, `PYTHONHASHSEED=0`, private empty store and cache, bootstrap
  disabled. Builtin recipes at `9bf2c8fb3753`. Serial probes at nice 19
  with a 6 GiB address-space limit.
* On a tiny ground program, `#external switch` false/true/false, two
  independent hidden bits and `{attr("hash","x")} :- switch.`, unprojected
  `optN` exhausted **4/8/4** proven models, but **1/2/1** shown answers.
  There was one additional, unproven callback on each shot. With
  `models=2` all three calls stopped unexhausted. The two proven callbacks
  on the middle shot even agreed on the shown answer. Never count such
  agreement as a proof.
* `project=show`, `models=2` gave **1/2/1** proven callbacks, exhaustive
  only on calls 0 and 2. The control retained its external and changed
  costs `(0,0)` / `(0,1)` / `(0,0)`. Leave
  `enable_enumeration_assumption` on: the 5.5 API documents removal of
  enumeration-specific learnt information between solve calls only in
  that mode. `interrupt()` before solving gave no callbacks, signal 65,
  interrupted, not exhausted.
* **Diagnostic counterexample:** same shown `error(1,"problem")`, but
  optional `condition_holds(1,root)` on the middle shot. Unprojected
  `optN` exhausted two full models there; `project=show` exhausted just
  one. [The stock callback](lib/spack/spack/solver/asp.py#L798) also
  passes true atoms of 22 unshown diagnostic signatures to error
  causation. A proof must account for those inputs or decline errors.
  No Spack tie or real edit verdict yet.

## 2026-12-31 - step-local blocking probe

* Kept projection **off**. In the first `optimality_proven` callback of
  `optN`, used `model.context.add_clause` with the **inverse** of the
  entire observable truth assignment. Include positive literals for
  absent shown atoms as well as negative literals for present ones.
  On errors also invert the truth of each grounded diagnostic atom.
  The clause asks for at least one difference at the proven cost and
  applies only to this solve. Cap at two proven models.
* With seven hidden bits (128 completions per answer), the hash probe on
  one grounding, switch false/true/false/true, gave **1/2/1/2** proven
  callbacks, exhausted only on calls 0 and 2. The diagnostic probe gave
  the same pattern. In particular the second answer on call 1 **added**
  `condition_holds(1,root)` without losing any true atom. A block of
  just the first answer's positive atoms would have hidden this tie.
* `models=1` gave a single proven callback but **not exhausted** on all
  four calls. Interrupting during the first proven callback likewise
  left one proven model, signal 65 and incomplete search. Both must
  decline. Next check the real P336 ties and ordinary Spack callbacks.

## 2026-12-31 - a graph is not the entire shown answer

First QA run: native hash, dependency edge, priority and hidden cause
edits passed, as did both incomplete cases. The mock test had two failed
assertions and an unexpected decline. **All three** mpileaks searches
found a second optimum. The first difference was the [virtual MPI
version](lib/spack/spack/solver/concretize.lp#L400), not `shared` or
`static`. Witness order is not guaranteed. The two-model test must
reject these cases but cannot be required to find a particular tie first.

To check this, on each stock control ran `opt` (call 0), the new
two-answer probe (1), then plain unprojected `optN` capped at 64 (2).
The latter exhausted with the **same 37 costs** as stock on every
optimum. This last search was for QA diagnosis, not part of the proof.

| Mock input and policy from p336 | Distinct shown optima | `shared` / `static` pairs | MPI versions |
| --- | ---: | ---: | ---: |
| `mpileaks+debug`, conditional | 16 | 2 | 8 |
| `mpileaks~debug`, conditional | 8 | 1 | 8 |
| `mpileaks~fortran`, unconditional | 16 | 2 | 8 |
| `mpileaks+debug ^mpi@=3`, conditional | 2 | 2 | 1 |
| `zlib+optimize`, no policy | 1 | - | - |

The first three blocked 1,346 shown literals apiece. Do not substitute
the entire symbolic atom table for `model.symbols`: on `+debug` the
table had another 272 entries, including 48 with literal zero. None
was shown in any of the 16 models. The complete truth assignment for
the block uses the displayed atoms and their displayed complement.
`SpecBuilder` skips virtual nodes, but keep this test stricter rather
than silently discard any shown attributes. Check the two original
declines, then pin just the virtual version to isolate the actual
variant tie and a genuinely unique control.

## 2026-12-31 - bounded Spack proof, still QA only

`bin/spack -m python share/spack/qa/check_clingo_optima.py -v`:
**3 tests passed** in 1.379 s. No cache or installed-spec reuse. The
[probe](share/spack/qa/check_clingo_optima.py) uses the stock factory's
already grounded control for each mpileaks check (native calls 0 then
1). Both original p336 cases declined. With `^mpi@=3` fixed, both
still declined, this time witnessing `~shared+static` **and**
`+shared~static` at the full stock vector. Conditional `~debug ^mpi@=3`
exhausted with just `+shared+static` and was accepted.

* Four small native A/B/A controls exercised hash selection, dependency
  edge, priority and a hidden diagnostic input separately. Each accepted
  A, rejected B at two witnesses and restored A (native 0/1/2) despite
  128 hidden completions. Reusing even after a decline **only** here is
  a deliberate test of clause lifetime. Never publish a declined answer.
* The test with `models=1` and the test interrupting **after** a proven
  callback both declined. Require the positive evidence of one proved
  model, matching costs and native optimal count, exhaustion, SAT and
  no interrupt or signal. Disable other projection; keep enumeration
  assumptions enabled. Restore the solve options in `finally`.
* Separate mock error audit, again calls 0/1/2 (stock, block, plain
  enumeration). `zlib+optimize` with a `~optimize` requirement: accepted
  one unique error model, 832 grounded diagnostic inputs, 1,449 block
  literals. `fftw~mpi quantum-espresso+invino`: declined after two
  witnesses, 1,856 diagnostic inputs, 3,125 block literals. Plain
  enumeration exhausted **1 and 8** distinct answers respectively;
  each QA witness matched one of them, all 37 costs matched including
  error cost 1,000. No zero diagnostic literal in either case. These
  are optimal Spack error models, not hard native UNSAT certificates.
* Ruff lint and formatting and Python 3.8 grammar passed; the editor
  syntax checker timed out. The mock evidence permits one small builtin
  A/B/A. There is **no** production change or evidence of scale yet.

## 2026-12-31 - mock integration at `eab63765f327`

Before the builtin run, checked the actual main callbacks on a guarded
mock `zlib~optimize` / `zlib+optimize` / restore. Used
`packages:zlib:require: [{one_of: ["+shared", "~shared"]}, "~optimize"]`.
Production preflight excluded all three. In a separate QA process used
`_edit_facts` and `_Program.guarded()` on the generated inputs and
wrapped the grounded control for **one** `optN` solve per request. No
ordinary solve in the proof process. The stock callback sees the first
proved model; a decline raises on leaving the solve handle, before
diagnosis, caching or DAG reconstruction.

* SAT / diagnosed conflict / SAT; stock calls 0/0/0, QA calls 0/1/2.
  **3/3 exact matches**, including the entire model sent to
  `ErrorHandler` (56/579/56 symbols as multisets), all 37 costs,
  variants, hashes, and **byte-identical** diagnostic text including
  both cause branches. Checked all ten external truth values in each
  proved model. Each shot exhausted with one proved model.
* Block lengths 621/1,358/534. The shown **complement** need not have
  the same size even on restored A. Recompute it and the diagnostic
  literals on every shot, never reuse a block or a prior verdict.
  Measured from entry into the first proved callback to proof return,
  including callback and statistics: 5.94/36.78/1.93 ms. One noisy
  check of the integration and diagnostic path, not a speed claim.

The [QA check](share/spack/qa/check_clingo_optima.py) now includes this
bounded `aba()` replay and a regression for the whole conflict sequence.
It requires the existing production exclusion, never selects an
alternative production backend, and compares actual guard truth to the
current input in the native callback. Guarded `incremental` timing now
includes the **extra preflight** as well as rebuilding the QA partition.
The harness aborts the stream on a decline; it does not implement a
fallback solver. No global installation or cache reads for answers.

Rechecked the mock JSON: eight of ten guards changed, diagnostic 415
bytes. `bin/spack -m python share/spack/qa/check_clingo_optima.py -v`:
**4 passed in 2.727 s**, including the expected pair of printed zlib
conflicts. Ruff check, format check and Python 3.8 grammar passed.
