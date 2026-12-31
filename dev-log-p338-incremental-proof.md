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

## 2026-12-31 - one builtin A/B/A at `f74cd8d81f5e`

**A proof was possible for this stream. Keep the production exclusion.**
One serial pair, stock first, in separate `bin/spack python` processes,
nice 19, 95 s and 6 GiB per process, 15 s solve timeout with errors
enabled. Same 5.5.0 LEGACY `clingo.Control`, compiler, recipes, empty
store, private config and hash seed as above. No answer cache, installed
inventory, retry or fallback. Only the QA process replaces the stock
loader and wraps its grounded control. It performs **one native main
solve per request**, not a fresh solve followed by `optN`.

A = `m4@1.4.20+sigsegv`, B = `m4@1.4.20~sigsegv`. Configured an active
`one_of: ["+sigsegv", "~sigsegv"]` on m4. Both inputs emitted that
two-member group, plus cairo (2), fujitsu-mpi (3), intel-oneapi-mkl (4)
and openmpi (2). All were group 0 on their respective packages. The
production `_prepare` check declined **before grounding** on every
request. The following guarded times are **not** what selecting
`clingo-incremental` currently delivers.

### Outcome and overhead

* **3/3 exact matches.** Compared the ordered input, raw sorted ASP
  (14,036,127 / 14,036,129 / 14,036,127 bytes) and rule text, full
  model passed to the stock error handler (296/270/296 symbols as
  multisets), SAT status, all 37 costs, criteria, both `hash` selections
  (gcc and glibc), ordered root hashes, all node records, variants and
  edges. No extra unrepresented dependencies. A had 9 nodes, 26 variant
  entries and 29 edges, root `mihraaerag`; B had 8/25/23, root
  `vtvbyciaik`. `sigsegv` and libsigsegv went off and back on.
* Nonzero costs by zero-based index: A `2:1 14:5 26:11 30:4 32:1
  33:4 36:66`; B `1:1 2:1 14:4 26:11 30:4 32:1 33:4 36:55`.
  The initial A and restoration matched within each process too.
* Three stock controls, one QA control, one QA grounding. On A,
  guards 0,3,5,6,8,9 of ten were true; on B 1,2,4,7,8,9; restoration
  exactly reversed the eight changes. Checked inside the native model.
  The signed clauses contained 134,344 / 118,909 / 118,909 literals.
  Each QA call exhausted with one proved model. Native callback counts
  were **not** equal: two stock vs three `optN` per request. Only the
  first proved model is passed on, so this is not a claim of `nmodels`
  parity.

Seconds, wall from the factory request timer, including setup, excluding
process startup, export and comparison. `Tail` is **included** in solve.

| Request | Stock wall | Ground | Solve | QA wall | Ground | Solve | Tail | Stock / QA call |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| A | 13.802 | 4.589 | 4.535 | 12.154 | 4.164 | 4.108 | 0.164 | 0 / 0 |
| B | 12.457 | 5.183 | 4.399 | 2.873 | - | 0.841 | 0.139 | 0 / 1 |
| A | 11.959 | 4.970 | 4.481 | 3.009 | - | 0.767 | 0.121 | 0 / 2 |
| **Total** | **38.219** | **14.743** | **13.415** | **18.037** | **4.164** | **5.715** | **0.423** | |

QA preflight plus partition 0.842 s, assignments 0.225 s. Setup
7.048 vs 5.854 s and load 2.611 vs 0.798 s. The 0.423 s tail includes
the callback, block construction, remaining search and statistics. It
does **not** isolate the extra cost of `optN` before the first proved
callback. These correlated edits and warmup differences do not estimate
an average speedup. The measurement observer kept references to all
three stock controls to check identity; do not compare peak memory.

### Reproduction

With the isolated settings above, run this snippet as a private file
twice with the worktree `bin/spack python`, first with argument `stock`,
then `proof`. Use a new private directory; the JSON is not for sharing.
The helper uses the existing [factory recorder](share/spack/qa/clingo_incremental.py)
and adds the complete sorted symbol list. This minimal reproduction
checks the ASP ID; the run above also retained and compared the input
text itself and checked the emitted group memberships.

```python
import json
import pathlib
import runpy
import sys

import spack.context

qa = runpy.run_path("share/spack/qa/check_clingo_optima.py")
policy = [{"one_of": ["+sigsegv", "~sigsegv"]}]
assert sys.argv[1] in ("stock", "proof")
proof = sys.argv[1] == "proof"
with spack.context.default().config.override("packages:m4:require", policy):
    rows = qa["aba"]("m4@1.4.20+sigsegv", "m4@1.4.20~sigsegv", guarded=proof)
assert [r["call"] for r in rows] == ([0, 1, 2] if proof else [0, 0, 0])
for row in rows:
    print(row["wall_s"], row["phase_s"], row.get("tail_s"), row.get("block"))
answers = json.loads(json.dumps([r["outcome"] for r in rows]))
assert answers[0] == answers[2]
reference = pathlib.Path(__file__).with_name("stock.json")
if proof:
    assert answers == json.loads(reference.read_text())
else:
    with reference.open("x") as stream:
        json.dump(answers, stream)
```

### Decision

The certificate is for **one assignment** of an already fixed program
with the current signature-only `display.lp` and stock diagnostic inputs.
It is not a proof of the guard rewrite, serialization order or exact
tie-breaking in general. A later edit needs its own proof. Never
publish or cache a candidate before completion. Discard on ambiguity,
unsupported input, timeout, cancellation or failed validation. A real
fallback would still need to pay for stock after a failed attempt.

Even a small root needed a six-figure clause. Two witnesses bound the
enumeration, **not** the cost of ruling out a second one. Virtual-version
differences alone can cause conservative declines; in particular the
100-root MPI stream may still be excluded. No 100-root solve, production
change or recovery of the historical p332 win. Stop here.
