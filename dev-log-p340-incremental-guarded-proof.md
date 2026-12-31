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

## 2026-12-31 - guarded first, independent oracle second

Added a [QA session](share/spack/qa/check_clingo_guarded.py). Reused
the [earlier proof loop](share/spack/qa/check_clingo_optima.py), input
and virtual-root checks, guarded partition and assignment. Extracted
the proven-model callback so the guarded probe can check time **before**
either list allocation and **after** native clause insertion. The
strict oracle still blocks the full signed display plus hidden
diagnostic inputs. The narrower probe retains the full witness.

* One to four abstract roots, at most three calls. Create a fresh
  stock factory for input generation each time. Require the production
  preflight to decline a multi-member `one_of`; reject an attempted
  production ground. Compare exact fixed program, rules and editable
  domain, require different requested facts, reassign every external.
  Do not call P339 `from_stock` on a guarded request.
* One native `optN` solve per request, enumeration assumptions enabled,
  projection off, limit two. Accept one proved success only after
  exhaustion, guard truth, expected call, costs and deadlines pass.
  The stock callback stages data in a **local** list; it cannot start
  diagnosis, make an `Answer` or leave the driver with a result until
  the proof context exits normally. No answer cache or installed-spec
  reuse. Check out and clear the only retained state before every shot;
  an exception leaves a permanently closed stream. Break the
  driver/proof reference cycle even on cancellation.
* Input and guarded text each capped at 24 MiB, ground output at
  **160,000** atoms before solving. Check again before fetching the
  displayed model and its complement. At most 35 s per guarded request,
  15 s per solve and **2 s including the block** (symbols, filtering,
  guard reads, callback, clause construction and native insertion).
  Recheck while forming the signed clause every 1,024 symbols. These
  are cooperative **acceptance** deadlines. They veto a late return;
  native work cannot be forcibly preempted by the callback.
* The comparison requires independent stock call 0 per input, matching
  full ASP and rules key, status, all costs and criteria, input order,
  returned root dictionaries, every node's variants, compiler flag
  values and propagation, hashes, selected hashes and typed edges
  including virtuals. Preserve raw models; only the proven shot's
  exact P339 exclusions may differ. Never normalize real variants or
  providers.

`bin/spack -m python -m unittest discover -v -s share/spack/qa -p
'check_clingo_[go]*.py'` under a 100 s process timeout: **13 passed**
in 7.747 s, and **13 passed** in 7.982 s after adding the guarded-text
cap and cycle cleanup. Expected earlier zlib and mpileaks diagnostic
tests still printed conflicts. Ruff lint, format check, Python 3.8
grammar and whitespace checks passed. Editor syntax check timed out.

* Guarded A/B/A first, stock A/B/A afterwards: `mpi@2:`,
  `mpileaks~debug` / `+debug` / `~debug`, `mpich cflags="-g -O1"`.
  Same debug `one_of` as above. **3/3 matched**. The virtual and real
  provider roots mapped to the same hash either side of the edited
  root. Verified the build+link MPI edge, ordered flags, assignments
  and restoration. Flipping a flag's propagation bit failed comparison.
* The P336 unconditional tie declined initially; its conditional tie
  and a conflicting `~debug` requirement declined on reuse. Also
  tested native interrupt **after** the proved callback, injected
  expired block/solve deadlines and a wrong guard bit. Sentinels
  rejected any attempted cache fetch/store, diagnosis or reconstruction
  on these shots. All discarded the control and refused further edits.
* Unchanged requests and a version change declined. Reducing the
  display cap to 32 stopped before native solve. The conditional
  `#show` control was refused. Next: check a real timeout and at most
  one small builtin pair. No production or large workload changes.

## 2026-12-31 - crossing real deadlines at `9b7f79bb86f5`

Two further small mock `~debug` to `+debug` probes with the active
two-member requirement, one at a time. Used sleeping test callbacks
instead of an expensive problem to force genuine elapsed-time overruns.
Each native call 1 reported **three callbacks, one proved optimum**.

* 30 ms block budget, sleep 60 ms after 65 signed symbols: declined
  `block deadline exceeded` 60.7 ms after starting the delay,
  unexhausted, no signal. This reached the check during construction,
  not a timeout in the search for the first optimum.
* One-second Spack solve timeout, sleep 1.120 s after inserting the
  block but before returning from the proved callback: declined with
  the original Spack timeout as cause, unexhausted, native signal 9.
  Returned 1.121 s after starting the delay. Cancellation did **not**
  preempt the callback at one second.
* Neither reached diagnosis, reconstruction or cache access. Both
  discarded the control and refused the next request. This demonstrates
  the difference between a bounded acceptance policy and a hard
  execution bound. Use an externally supervised worker for the latter;
  do not opt in to this inside a production solver process.

## 2026-12-31 - independent process check

Rehearsed the paired measurement on the three-root mock stream in two
private processes (guarded first, stock second, 35 s cap each). Counted
native constructors and parsed the actual generated groups. Compared
the original sorted ASP plus all rules **byte for byte** in addition
to the QA result check. The only multi-member `one_of` was mpileaks
group 0 with two members, on every input.

* One guarded control, native 0/1/2. Three stock controls, 0/0/0.
  **3/3 exact**, even the 302 raw symbols each time. Each complete
  37-entry cost vector agreed; B added 1 at index 1. Guarded two
  callbacks and one proved model vs stock one and one on each shot.
* The middle root `shokmnvsid` / `zyycgafhwk` / `shokmnvsid`
  changed between two `4s7zlqvkpx` roots. Ten nodes, 18 variant
  entries, 33 edges including MPI mask 5 (build + link), both flags
  present, gcc and glibc hashes selected. Six of ten guards changed
  each way. Output ceiling 1,359; signed blocks 1,332 / 1,151 / 1,151
  after excluding 27 literals per shot.

The same recorder is ready for **one** two-shot builtin sequence.
Use an actual MPI consumer with a Boolean edit and a direct MPI edge;
keep a flagged provider and the virtual root fixed.

## 2026-12-31 - one builtin MPI A/B at `95831135005e`

**Both guarded shots certified without an earlier stock solve on the
control. Both matched independent stock results. Keep this QA only.**
One serial pair, guarded first then fresh, in separate `bin/spack
python` processes. Same private settings as above, nice 19, 80 s per
process, 6 GiB address space, cached 5.5.0 LEGACY `clingo.Control`,
`domain,0`, `usc,oll`, `auto`, no projection and enumeration assumptions
enabled. Builtin recipes `9bf2c8fb3753`. No installs or benchmark
execution: this measured **concretization** only.

Inputs, in order:

1. `mpi`, requiring `mpi-serial`.
2. `intel-mpi-benchmarks@2021.7+io` (A), then
   `intel-mpi-benchmarks@2021.7~io` (B).
3. `mpi-serial@2.5.3 cflags="-g -O1"`.

The edited consumer depends on MPI at `@2019:`. Its active group 0
was `one_of: ["+io", "~io"]`. Both generated programs also emitted
multi-member group 0 for cairo (2), fujitsu-mpi (3), intel-oneapi-mkl
(4) and openmpi (2). The production preflight declined both. Inputs
were 14,095,872 / 14,095,874 bytes, 848 possible packages and 32
possible virtuals. Compared unguarded ASP plus rules byte for byte.

* One guarded constructor and grounding; native calls **0, 1**.
  Two independent stock constructors and groundings; calls **0, 0**.
  No retry, oracle, diagnosis or cache on the guarded path. A enabled
  guards 0,3,5,6,8,9; B enabled 1,2,4,7,8,9. Verified all ten in the
  respective callbacks, including the eight changes.
* Ordered root hashes (prefixes) were `2e2wsj4vb5`, `chcmqs7qpr`,
  `2e2wsj4vb5` on A. Only the middle changed, to `ps23yebtfs` on B.
  `io` true then false, direct build+link MPI edge to the same real
  provider with ordered `-g`, `-O1`. Seven nodes, 32 variant entries,
  17 edges, no unrepresented dependencies. The `hash` selections were
  gcc `f2rrcew` and glibc `vwplttp`. Compared full hashes, not prefixes.
* Both complete outcomes and all **283** sorted raw symbols per shot
  matched, even without excluding any virtual differences in the
  comparison. Neither selected an internal MPI version. All 36
  priorities and all 37 cost entries agreed. A nonzero indices:
  `14:3 26:11 30:4 32:1 33:4 36:44`; B additionally `1:1`.
  One proved model per shot. Each guarded solve had two native
  callbacks vs stock one; `Answer.nmodels` was one on both paths.
* Output ceiling **134,949**. A displayed 134,949 and blocked 134,917;
  B displayed 119,142 and blocked 119,110. Each block excluded 32
  virtual-version literals (26 MPI). A unique result does not mean the
  block is small.

Seconds from the factory recorder. The block and proof tail are
**included** in solve; do not add the columns.

| Path | Wall | Setup | Load | Ground | Solve | Block | Tail |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Guarded A | 12.073 | 2.448 | 0.732 | 4.976 | 3.407 | 0.193 | 0.216 |
| Guarded B | 2.574 | 1.432 | - | - | 0.608 | 0.149 | 0.174 |
| Stock A | 9.713 | 2.361 | 0.748 | 3.469 | 2.929 | - | - |
| Stock B | 9.537 | 1.473 | 0.697 | 3.909 | 3.261 | - | - |

Guarded **14.647 s** vs stock **19.250 s** for this pair. The first
guarded shot was slower; the second saved grounding. Guarded preflight
and partition 0.465 s, assignment 0.113 s total. Tail includes the
proved callback, block and remaining proof through statistics, not
the extra cost of finding a proved model in the first place. Wall
includes measurement hooks for ASP capture/checking but excludes
process startup, final export and comparison. Peak RSS 1,165,612 /
1,156,756 KiB guarded / stock. One sample on a shared host, not a
speedup estimate or evidence for 100 roots.

### Minimal reproduction

Use the isolated settings and external process caps above. Run the
following private file with the worktree `bin/spack python`, first
with argument `guarded`, then `stock` only if the first process
succeeds. Use a fresh private directory; do not publish its JSON.
This checks the full program key; the measurement additionally counted
constructors, parsed groups and compared the original text directly.

```python
import contextlib
import json
import pathlib
import runpy
import sys

import spack.solver

q = runpy.run_path("share/spack/qa/check_clingo_guarded.py")
path = pathlib.Path(__file__).with_name("guarded.json")
name = "intel-mpi-benchmarks"
edits = ["+io", "~io"]
cases = [["mpi", name + "@2021.7" + v, 'mpi-serial@2.5.3 cflags="-g -O1"'] for v in edits]
assert sys.argv[1] in ("guarded", "stock")
with contextlib.ExitStack() as stack:
    ctx = q["oracle"]["stock_settings"](stack)
    stack.enter_context(ctx.config.override("packages:mpi:require", "mpi-serial"))
    stack.enter_context(ctx.config.override(f"packages:{name}:require", [{"one_of": edits}]))
    if sys.argv[1] == "guarded":
        session = q["GuardedSession"](ctx)
        rows = [session.shot(inputs) for inputs in cases]
        with path.open("x") as stream:
            json.dump(rows, stream)
    else:
        rows = [q["request"](spack.solver.create_solver(context=ctx), x) for x in cases]
        q["compare"](rows, json.loads(path.read_text()))
    for row in rows:
        print(row["call"], row["wall_s"], row["phase_s"], row.get("block_s"))
```

### Decision and next gate

The certificate is for a **single guarded assignment**, not a proof
that rewriting arbitrary inputs preserves their optima. It says
nothing about all future edits, raw answer order, search metadata or
cache interchangeability. No production change or large run.

Before considering scale, put the QA stream behind a killable,
memory-limited worker and test **discard plus fresh-stock recovery**
on a small SAT / MPI conflict / restore sequence. Check exact stock
diagnostics, prove a fresh control on restore and charge both the failed
attempt and fallback. A conflicting edit cannot use this success-only
certificate. Measure the grounded output ceiling before permitting
any larger proof; do not raise the cap just to get a timing.
