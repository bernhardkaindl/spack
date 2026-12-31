# P340: bounded QA proofs on guarded clingo edits

## 2026-12-31 - scope

`solver/p340-incremental-guarded-proof` starts at verified P339
`35a7b069066e`. [P339](dev-log-p339-incremental-observables.md) used
stock `opt` before checking a successful result on the same control.
Here the first and only native search per guarded request must itself
establish the optimum and rule out another observable success. Keep
the full witness, the original strict oracle and production exclusions.
No change to a solver backend or default.

Require a multi-member `one_of` and an actual Boolean edit of identical
remaining ASP. Check all guards on every shot. Compare to independent
stock controls. Do not retain or publish a candidate on ambiguity,
errors, cancellation, budget overrun or failed validation. Investigate
how early the legacy API can bound a signed block, including its absent
atoms. An in-process check is not a hard time or memory limit.

Only cached 5.5.0 LEGACY, private configuration, no bootstrap or package
installation. Run serially at nice 19 with external wall and address
space limits. Start small; at most one small builtin edit sequence if
the controls pass. No 100-root run.

## 2026-12-31 - preallocation probe on `35a7b069066e`

Verified `bin/spack -m python`, cached 5.5.0 LEGACY, GCC 13.3.0,
bootstrap disabled, empty private store, config and cache, seed 0.
Nice 19, 6 GiB virtual address limit, 40 s process timeout.

`Model.symbols` constructs a whole Python list. Counting only after
calling it cannot bound the allocation. Tested the native ground
observer (`register_observer`, not replacing the solver):

* One shown fact plus 430 guarded choices: **431** `output_atom`
  notifications by the end of grounding; 1 present + 430 absent at
  the first model. A conditional `#show` counterexample had only
  **one** output atom but four `output_term` notifications and five
  displayed symbols. Reject terms and CSP outputs; they are not the
  stock signature-only display.
* Used the P338 QA guarded loader with P339's successful block, **not**
  `from_stock`, on `mpileaks~debug`, `mpileaks+debug`, restore. Active
  `packages:mpileaks:require` = `[{one_of: ["~debug", "+debug"]}]`.
  One grounding, native calls 0/1/2, hashes `pzzfypp` / `fqs36up` /
  `pzzfypp`, `debug` false/true/false. No separate oracle yet.
* **1,344** output atoms at ground return, no terms. The displayed
  assignment measured 295 + 1,049 / 295 + 872 / 295 + 872. Every
  displayed symbol belonged to the original output set; 177 stopped
  appearing after the first call. Block lengths 1,320 / 1,143 / 1,143.
  Use the initial count as a ceiling, **not** as the block, and
  recalculate both polarities and the exclusions on every shot.

This justifies a pre-solve output cap on this fixed, single-ground
program. Python cannot preempt native grounding, conversion to lists
or `add_clause`. Also require cooperative deadlines and external
process limits. Still to test discard and independent stock parity.
