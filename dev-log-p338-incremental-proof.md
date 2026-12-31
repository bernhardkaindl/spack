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
