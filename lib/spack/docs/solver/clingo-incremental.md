# Clingo 5 and 6: replaying Spack variant edits

## Opt-in edit sessions on legacy 5.5.0 (p332, p334, p335, p336)

`clingo` remains the default. Select `concretizer:solver:clingo-incremental`
and retain **one** [factory](../../spack/solver/__init__.py) instance for
successive unified solves. See [the usage example](../build_settings.rst).
There is no state across invocations of `spack spec`, and no incremental
implementation of `when_possible`.

Unlike the historical replay below, the [opt-in solver](../../spack/solver/incremental.py)
does **not** need an oracle or a second program before solving A. Production
setup records the literal's condition and effect IDs. An editable root can
have one or two Booleans, optionally with a single standard version
constraint: `pkg+flag`, `pkg@1.2~flag` or `pkg@=1.2+a~b`. Either or both
values can change, but not the variant names. The version stays in the
literal text and the imposed version constraint must be present in the
**fixed** program. A prefix is not rewritten to an exact version. Version
lists, wider ranges, Git refs, development versions and additional root
constraints are not editable. Other roots can stay fixed.

The driver predeclares the reason and effect message for each **whole**
literal (two or four combinations, in canonical variant order). It
enumerates the imposed Boolean constraint, CLI default and possible values
**per flag**: changing `a` must not disable the constraint on `b`. A
two-flag root with one definition per flag needs 20 distinct facts, not
four independent solver programs. The driver replaces each such fact `f` by
`f :- spack_incremental_guard(i).` and declares that guard external. Every
guard is assigned from actual membership in the current input, including
recipe copies of a literal's facts. No guard appears in the objective. With
the assignments fixed, projecting away the guards leaves the original
facts, rules and costs. **This does not preserve the choice between tied
optima in general.** Use stock `clingo` when that choice must match.

Each request gets a new selector, setup, callback, spec reconstruction and
post-processing. The session retains the grounded control, its program
description, the native call count and the previous request's required
facts. The driver compares the fixed sorted ASP (except `% Spec:`
comments), the full set of guardable facts and the exact rule text. It
checks that the requested facts are present, and that the other reasons
and opposite imposed constraints are absent. Recipes may supply any effect
message or possible value. A `reuse` requires a change in the requested Boolean
facts, not just a repeat or a different input order. On a cache miss,
unchanged requests, edits outside the domain, missing facts or guards,
randomized ordering and timeouts that allow partial optimization use a
fresh control. There is a limit of 80
guarded facts and eight native calls per control. An interrupted solve is
discarded; a fully diagnosed conflict with an exhausted optimum can be
followed by another edit. Successful cache entries are published separately
from stock clingo and only after validation. The [shared driver](../../../../dev-log-p377-timeout-cache.md)
also requires an exhausted, signal-free search to accept an old entry or
queue a new one for publication. This is not enough to retain a control:
the call count and reported optimum must still pass the session checks.

### Tied variant choices (p336)

The first guarded solve and subsequent edits have both returned different
variants and DAG hashes from stock at the **same proven cost**. The
[p336 reproducer](../../../../dev-log-p336-incremental-ties.md) uses mock
mpileaks with a conflict between `+shared` and `+static`. Changing `debug`
or `fortran` exposed the difference. An exhausted `opt` solve reporting
one optimum does not establish uniqueness.

On a cache miss, any emitted `one_of` group with more than one member
now forces `fresh` before grounding, even if its condition is inactive.
This includes `packages.yaml` conflicts, encoded as `one_of` between the
conflicting spec and `@:`. Single-member groups and `any_of` preferences
do not by themselves disable edits. The new `clingo-incremental-v2`
cache namespace excludes old answers that could bypass this check.

This is a conservative exclusion, **not** a general tie detector.
Recipe conflicts can still produce ties. The
[regression tests](../../spack/test/concretization/core.py) use `optN`
only on stock test controls to demonstrate distinct optimal variant maps.
Production does not enumerate optima or run a second solve to compare.

### Checking observable uniqueness (p338, QA only)

The [5.5.0 QA check](../../../../share/spack/qa/check_clingo_optima.py)
tries to find a second, different optimum on the already grounded control.
In `optN` it blocks the first proved model's **entire** displayed truth
assignment for that solve, including false atoms. For error models it
also blocks the assignment of the hidden atoms used by error causation;
`project=show` alone misses these. It accepts one proved answer only
after exhaustion without interruption. A changed external assignment
requires a new proof.

Both p336 ties were rejected. One [builtin m4 A/B/A](../../../../dev-log-p338-incremental-proof.md)
with a two-member requirement matched stock, but even an irrelevant
virtual version can cause rejection and the two-witness limit does not
bound the work needed to prove uniqueness. This experiment **does not
change production eligibility** or establish a win on the 100-root case.

### Virtual versions and successful results (p339, QA only)

The [success-only probe](../../../../dev-log-p339-incremental-observables.md)
found two raw MPI optima that reconstructed to the same six-node
`mpi-serial` graph. They differed only in a virtual MPI version and its
satisfied range. For a verified active virtual node, the probe can omit
exactly those attributes from the blocking clause. It still replays the
complete witness through Spack and checks the input mapping, nodes, hashes
and cost against a successful stock solve on the same grounding.

Changes to real versions, providers, flags or variants remain visible.
Errors, interruptions, ambiguous virtual roots and incomplete searches do
not qualify. This does not permit changing cached answers or reusing a
proof after an edit. The production `one_of` guard is unchanged.

### Bounded guarded edits (p340, QA only)

The [guarded-session probe](../../../../dev-log-p340-incremental-guarded-proof.md)
certifies each successful edit without a prior stock solve on that
control, then compares it with an independent stock result. It rejects
ties, errors, changed fixed programs and incomplete or late proofs.
One mock A/B/A stream and one builtin MPI A/B pair matched their stock
graphs, flags, variants and costs.

The display cap is checked before model allocation, but Python deadlines
cannot preempt native grounding or clause insertion. P341 tests process
isolation and fresh-stock recovery without changing production eligibility.

### Supervising guarded proofs (p341, Linux QA only)

An in-process deadline can reject a late model but cannot interrupt a
blocked native callback. The [worker check](../../../../share/spack/qa/check_clingo_worker.py)
runs the [success-only proof](../../../../share/spack/qa/check_clingo_guarded.py)
in a separate process, not in the production factory. It uses mock
packages, cached 5.5.0 LEGACY and disabled bootstrap. One supervisor
allows three requests of up to four roots, each with a 35 s wall budget
including launch. The child reports absolute solve and block deadlines
(15 s and 2 s). A late packet cannot extend either deadline.

Linux `prlimit` caps virtual address space at 2 GiB **per process**, not
per process tree. Guarded text and display limits remain 24 MiB and
160,000 atoms. A complete reply must fit one 128 KiB Unix sequenced
packet. A timeout or interruption discards the worker and any staged
answer, kills its private process group and reaps the child. In the
[forced stall](../../../../dev-log-p341-incremental-worker.md), the
supervisor killed a callback after it had staged a model; the retry
grounded in a new process and returned the edited variant. This does
not widen production eligibility or demonstrate large-case feasibility.

**An error model is not a diagnosis.** Only this refusal starts a
separate stock worker, after reaping the guarded one. It gets the
remainder of the original request deadline, not a new 35 s. An
interruption, timeout, tie or invalid edit cannot supply a result.
The check also stopped a fallback with `SIGSTOP` and verified that its
deadline killed and reaped it without publishing a partial diagnostic.

In the [mock FFTW sequence](../../../../dev-log-p341-incremental-worker.md),
`fftw+mpi` succeeded on call 0. `fftw~mpi` conflicted with
`quantum-espresso+invino` on reused call 1. Fresh stock diagnosed the
conflict; restoring `+mpi` required **another new process, ground and
call 0**. All three outcomes matched independent stock, including
ordered graphs, flags, variants, hashes, all 37 costs and byte-exact
diagnostics. The failed attempt cost 0.102 s and fallback 0.799 s.
The sequence was **slower** in this single sample (2.852 s vs 2.502 s
fresh). Even this mock's diagnostic packet took 103,098 bytes. Check
reply size as well as program and display size before considering
larger inputs; the historical 100-root ASP already exceeds 24 MiB.

Run `bin/spack -m python share/spack/qa/check_clingo_worker.py -v`
with private configuration, cache and store paths exported to child
processes. This does not select or modify a production backend.

### Builtin MPI conflict preflight (p342, QA only)

The [builtin fixture](../../../../dev-log-p342-incremental-builtin.md)
fixes `mpi`, PFFT and a flagged `mpi-serial` provider. PFFT requires
`fftw+mpi+pfft_patches`, so changing the explicit FFTW root from
`fftw@3.3.11+mpi` to `fftw@3.3.11~mpi` contradicts a recipe dependency.
Both inputs still trigger the production `one_of` exclusion. In the QA
partition eight of ten guards change, but the fixed program, rules and
guard domain stay identical. The 14,245,015-byte guarded program fits
the 24 MiB text limit.

**The first result does not fit the default worker protocol.** The guarded
worker proved A on call 0 within the display (135,124 atoms), address
space (1,441,300 KiB peak virtual) and time limits. Its exact compact
JSON reply needed **225,258 bytes** for a 131,072-byte packet. The
outcome alone needed 144,259 bytes, including 107,794 for the full
per-input spec dictionaries. Dropping the 78,374-byte raw model would
both invalidate the comparison and fail to solve the size problem.
The attempt cost 17.130 s through discard. No row was delivered, no
conflict, restore or independent reference was run, and there is no
parity or speed claim. The [QA worker](../../../../share/spack/qa/check_clingo_worker.py)
now reports size refusals as counts only and retires the worker. Such
a refusal is not an error model and must not trigger stock diagnosis.

After the refusal, a private level-1 zlib round trip of the exact bytes
produced 26,549 bytes and restored the original byte for byte. Nothing
compressed went on the wire. P342 did not reach the conflict.

### Single-packet reply format (p343, Linux QA only)

The [packet checks](../../../../dev-log-p343-incremental-packet.md)
keep the **128 KiB wire limit** for every message. Requests, progress,
refusals and all results that fit remain ordinary compact JSON. The
default still refuses larger results. In the QA harness,
`WorkerSession(compress_replies=True)` opts in on the supervisor and
on each child exec, including fresh stock fallback. This is not a
concretizer option or a field in a request. Only this opt-in permits a
final result with **131,073 to 262,144 decoded bytes**:

* Stage at most the selected JSON budget. Count escaped bytes, not
  Python characters or nodes. For larger-than-wire results, send `SPZ1`,
  a four-byte unsigned big-endian decoded length and one level-1 zlib
  stream. All eight header bytes count against the one packet. Never send
  parts of a result, drop fields or fall back to an unbounded encoding.
* Reject excess wire size, bad header or out-of-range declaration before
  inflating. Allow only the declared length plus one detection byte;
  require exact length, end of stream, no unused bytes and no unconsumed
  tail. Never flush more output. Only then parse JSON. Require a final
  row, not a phase or refusal, and byte-exact compact re-encoding.
* These are serialized byte limits, not bounds on the Python object
  graph or an individual escaped token allocated by the JSON library.
  The worker's 2 GiB address limit and original deadlines still matter.

Encoding, receipt, inflation and validation share the existing request
deadline. A blocked encoder can be killed in the worker. The supervisor
checks the previous deadline after decoding, before accepting the row
or changing phase; this rejects a late decoder, not a hard preemption
of Python in the supervisor. Corruption, timeout and size refusals
retire the worker without publishing even a partial result. Only a
guarded error model can request fresh diagnosis, not a transport error.

Direct socket checks included an exact 131,072-byte compressed packet
and rejection of a 131,073-byte packet. With a long compiler flag in the
small mock FFTW fixture, initial success, a reused Boolean edit and a
fresh conflict diagnosis all matched independent stock. A **225,460-byte**
diagnosis used 16,189 wire bytes. A longer flag produced a **277,683-byte**
diagnosis, correctly refused even with the opt-in. Both workers were
reaped and restoration grounded anew. These deliberately repetitive
inputs test transport and discard, not representative compression or
speed. P343 covered mock packages only.

### Builtin diagnosis exceeds the decoded limit (p344, Linux QA only)

In the [one builtin attempt](../../../../dev-log-p344-incremental-builtin-packet.md),
`WorkerSession(builtin=True, compress_replies=True)` delivered A on call
0: **225,257 decoded bytes in 26,561 wire bytes**. B changed eight guards
on the same control. Call 1 reached an error model without regrounding.
The supervisor retired that worker and started fresh stock within B's
original deadline. Stock diagnosed the conflict locally but **could not
return the result**. Its 15,176,962-byte JSON exceeded 256 KiB before
compression. Only a size refusal crossed the socket.

The limiting field was the **sorted model**, not the error text:
15,172,319 bytes versus 4,193 for the whole outcome. Stock adds true
hidden diagnostic atoms (243,460 of 244,647 symbols) that are not part
of the guarded display bound. Even an array of that many empty strings
would exceed the decoded cap. Better compression cannot fix this.

A cost 19.659 s and B 17.767 s including both attempts and cleanup.
Both workers were reaped. No restore or independent comparison ran;
neither parity nor speedup is established. Keep the production `one_of`
exclusion. Before pairing a smaller fixture, check its complete stock
diagnosis against **both** limits. A JSON array of `n > 0` strings needs
at least `3*n + 1` bytes for quotes, commas and brackets. This lower
bound can reject a candidate, never certify one. Count actual model
entries, not all grounded candidates; do not omit hidden atoms or
substitute hashes.

### A successful proof can change the public model count (p345, QA only)

**No-go for full stock parity.** In the [builtin SAT pair](../../../../dev-log-p345-incremental-sat-edit.md)
without PFFT, `fftw@3.3.11+mpi` and the flagged `mpi-serial` provider
gave identical outcomes in the worker comparison: all 37 costs, ordered
graphs, flags, variants, hashes and all 762 sorted model symbols matched.
The reply fit without compression. But stock returned `Result.nmodels`
**4** and the guarded proof returned **1**. This affects
[result equality](../../spack/solver/result.py#L246) and the count
printed by [spack solve](../../spack/cmd/solve.py#L62).

The [driver](../../spack/solver/asp.py#L946) counts models passed to
its callback. The [proof](../../../../share/spack/qa/check_clingo_optima.py#L84)
forwards only the first proved optimum. The QA row's `models` field
counts native enumeration instead (4 stock, 5 guarded); the outcome
does not carry `Result.nmodels`. Neither a unique successful graph nor
the native count determines the stock callback count.

The first request took **16.725 s** with a direct stock factory and
**19.773 s** with the guarded worker, charging client startup once per
alternative and including worker launch and IPC. The comparison stopped
on that first divergence, before the edit or restore. There is **no
measurement of amortization** here. Keep the production exclusion and
do not infer full API parity from packet equality.

### Comparing the actual factory paths

See the [rolling results and adoption decision](../../../../solver-improvements-status.md).
The paired factory comparison and the guarded proof experiments answer
different questions. Only a production `reuse` call avoids a new ground
on an uncached request.

In the [P342 factory measurements](../../../../dev-log-p342-inc-perf.md)
the `one_of` guard excluded both M4 and HPC100. All nine selected
requests reported `fresh` and native call 0. The complete A/B/A outcomes
matched, but median M4 API time rose from 35.328 to 38.026 s and one
HPC100 sequence from 112.190 to 124.389 s. With the [shipped cache](../../../../dev-log-p372-shipped.md),
both cold requests used fresh controls. Identical repeats hit isolated
answer caches; they did not exercise guard reassignment or avoid setup.
HPC100 took 42.066 / 10.600 s to specs vs 41.685 / 10.611 s for stock.
The 11 ms difference between the two hits is not an incremental win.

On the [same-revision HPC100 conflict](../../../../dev-log-p372-shipped.md#follow-up--three-way-hpc100-conflict-at-the-exception-boundary),
all four clingo requests missed and ran both controls. Incremental chose
`fresh` twice. Cold plus repeat totaled 78.137 s vs 77.836 s stock to the
exceptions, with byte-identical reports. Neither a new grounding nor a
warm recipe index is reuse of a live clingo session.

Start with the bootstrap 5.5.0 module and matching recipe, compiler and
store configuration in both processes. The [QA driver](../../../../share/spack/qa/clingo_incremental.py)
disables the answer cache and ordinary installed-artifact reuse. It runs
only the requested factory backend. `--edit` replaces a prefix of the
original roots; after the last edit it restores the original input.

```bash
qa=share/spack/qa/clingo_incremental.py
work=$(mktemp -d)
export PYTHONHASHSEED=0
bin/spack python "$qa" --expect 5.5.0 --factory clingo \
  'm4+sigsegv' --edit 'm4~sigsegv' > "$work/stock.json"
bin/spack python "$qa" --expect 5.5.0 --factory clingo-incremental \
  --reference "$work/stock.json" 'm4+sigsegv' --edit 'm4~sigsegv' > "$work/edits.json"
```

Use a private scratch directory for `$work`; JSON can contain local paths.
`--inventory` on both commands offers the same frozen JSON list of
`Spec.to_dict()` entries through a spec filter without installing anything.
`--reference` compares after timing; check the exit code, not just the
existence of output. `fresh` holds the stock requests and `shots` the
selected ones. Read `route`, `fallback_reason`, `call` and `phase_s` together:
a `reuse` must increment the actual native call counter without another
ground. The comparison includes the chosen `hash` attributes, not just DAG
hashes that could also be obtained by rebuilding. It visits dependencies of
reused nodes even when clingo assigns them no separate node ID.

### Two-Boolean root check (p335)

Use both factory commands above with this input instead:

```bash
'zlib@1.3.1+shared+pic' --edit 'zlib@1.3.1~pic~shared'
```

The driver restores the initial input. Both values flipped and returned
at 1.3.1, and the selected control grounded once (calls 0/1/2). All three
outcomes matched stock. The [p335 log](../../../../dev-log-p335-incremental-multi.md)
also covers all four combinations on mocks, guard values in native models,
an exact conflict comparison and the 80-fact boundary.

### Versioned root check (p334)

Use both factory commands above with these roots and edits instead:

```bash
'm4@1.4.20+sigsegv' --edit 'm4@1.4.20~sigsegv' \
  --edit 'm4@1.4.20+sigsegv' --edit 'm4@1.4.19~sigsegv'
```

With the automatic final restore, the selected routes were `initial`,
`reuse`, `reuse`, `fresh`, `initial` (native calls 0/1/2/0/0). Only the
two Boolean changes at the same version avoided grounding. All five
outcomes matched stock, including the absence and return of libsigsegv.
See the [p334 log](../../../../dev-log-p334-incremental-edits.md) for the
paired timings, version invalidation and versioned conflict checks.

### 5.5.0 factory results

**Historical p332 results. The 100-root speedup no longer applies with
the p336 tie guard.** On the same recipe revision both `hdf5+mpi` and
`hdf5~mpi` take `fresh` before grounding. Five emitted multi-member
`one_of` groups (cairo, fujitsu-mpi, intel-oneapi-mkl, libxsmm and openmpi)
each prevent a guarded session, regardless of the eventual DAG. The
[p337 preflight](../../../../dev-log-p337-incremental-scale.md) compared
both factories' full inputs and stopped before solving.

The measurements below used `8c7752ccc5e0` with `spack-packages`
`9bf2c8fb3753`, GCC 13.3.0 and an isolated empty store. To reproduce
that historical stream at that revision, use the same two commands
above, replacing the m4 arguments with:

```bash
--hpc 100 --edit 'hdf5~mpi' --edit 'hdf5+mpi' --edit 'hdf5~mpi'
```

This alternates a satisfiable A with an incompatible B (`netcdf-c+mpi`
requires `hdf5+mpi`). One stock process, then one selected process, both
low priority on the same busy host. Wall seconds include per-request setup,
optimization, reconstruction or full diagnostics. They exclude process and
factory construction, graph export and reference comparison.

| Request | Stock wall | Selected wall | Selected native call |
| --- | ---: | ---: | ---: |
| A | 44.509 | 37.884 | 0 |
| B | 44.449 | 12.978 | 1 |
| A | 37.174 | 10.393 | 2 |
| B | 43.225 | 14.382 | 3 |
| A | 39.244 | 10.500 | 4 |

Stock calls were all zero. All five outcomes matched exactly, including
both diagnostic texts, 37 costs and the SAT graph's 395 nodes, 3,102 edges
and 1,876 variant values. Each fresh B spent over 10 s grounding and 20 s
searching. The edits avoided re-grounding and spent 3.211 and 3.765 s
searching. Diagnosis still cost about 5.5 s. The
[development log](../../../../dev-log-p332-incremental.md) includes the
full phase table, mock checks and smaller real inputs, including actual
reuse of frozen m4 and libsigsegv specs. On the smaller inputs the first
call was slower. These are correlated edits, not independent benchmark
trials or a recommendation to change the default.

## Historical QA experiment (p328)

**Keep the existing production solver.** On a 100-root MPI conflict, reusing a
grounded clingo 5.5 control cut the measured wait from 52.47 to 29.83 seconds,
including Spack's explanation. This required knowing a small edit domain in
advance. Merely changing the clingo version did not consistently help. One
development build crashed on the first, unmodified 100-root solve.

The [driver](../../../../share/spack/qa/clingo_incremental.py) without `--factory` is QA only.
It does not change solver selection, caching, or `when_possible`. In that
experiment the fix was to close the backend after inserting model facts and
before loading [error_messages.lp](../../spack/solver/error_messages.lp). Otherwise
clingo 6 rejects the secondary solve with `cannot modify or solve the program
while a handle is open`. All three `test_error_messages` cases failed this way
on `.post95` before the fix; all three passed on each build below afterwards.
The pre/post 5.x conflicting `mpileaks+debug` / `mpileaks~debug` reports and
cost vectors matched.

## Builds actually exercised

[Potassco](https://potassco.org/clingo/) describes clingo as a grounder plus
solver and still labels [series 6](https://docs.potassco.org/clingo/python-api/6.0/)
work in progress. Multi-shot operation is also available in
[series 5](https://docs.potassco.org/clingo/python-api/5.8/).
In the supplied clone, `master` (`21894154b673`) was 5.8.3 and **`wip`**
(`c943c3480399`) was 5.8.4, not 6. The 6.x tree was **`wip-20`**
(`5f6132db2438`). The two tested wheels are earlier commits on that branch,
not builds of its tip. No clingo sources were changed.

| Source / required build | Native API | Control used by Spack | Revision evidence |
| --- | --- | --- | --- |
| Spack bootstrap 5.5.0 | LEGACY | `clingo.Control` | bootstrap commit `2a025667090d` |
| PyPI 5.8.3 | CFFI | `clingo.control.Control` | release `v5.8.3`, clasp 3.4.2 |
| TestPyPI 6.0.0.post93 | V6 | `spack.solver.compat._ClingoV6Control` | `5ee2996`, clasp `40c927c` |
| TestPyPI 6.0.0.post95 | V6 | `spack.solver.compat._ClingoV6Control` | `efd47ff`, clasp `2f50c84` |

Both 6.x wheels report native `6.0.0` and clasp `4.0.0`. The module has no
top-level `__version__`; check `clingo.core.version()` **and** the distribution
version. The wheel's `pyclingo --version` also prints the commit. The driver
requires `--expect`, records the module path, detected API and actual control
class, and uses [Spack's adapter](../../spack/solver/compat.py) with `tweety`,
`Domain`, `usc` throughout. Run each build in a new process: Spack caches the
module, API flavor and, on 6, a shared symbol library.

**Blocker:** `.post95` returned SIGSEGV in native `clingo_control_solve`
on the fresh 100-root A below, before any edit. GDB reproduced it in
`libclingo.so`; separate `--single-shot` and `--eq=0` probes also failed
after grounding, before the async handle returned. This is not UNSAT or a
timing result. `.post93` completed the same workload. The binaries differ in
both clingo and clasp; this does not identify the defective component or
establish behavior at the untested tip. Do not rely on an in-process Python
exception handler to recover from a native crash.

### A different build is not an incremental solver

[potassco/clingo#738](https://github.com/potassco/clingo/issues/738)
reports a preprocessing crash with `#edge` and `#minimize` in `.post94`
and `.post95`. [Spack's CI pin](https://github.com/spack/spack/pull/53554)
selects the **earlier** `.post93`, not a build of the
[clasp correction](https://github.com/potassco/clasp/commit/6563e046f52319db57576aab4f57e00f85bf9bfd).
That correction defers initial acyclicity propagation. The separate
[Spack backend lifetime change](https://github.com/spack/spack/pull/53553)
is required for explanations on newer builds. Neither change establishes
that every slow request is a crash, or that the original `.post95`
HPC100 crash had the same cause.

On 2026-12-31 the newest TestPyPI wheel was still `.post95` and `wip-20`
still pinned clasp `2f50c8433713`. For the [fixed comparison](../../../../dev-log-stock-fixed6.md)
we built clingo `5f6132db2438` with clasp `6563e046f523` instead. Native
and Python both report `6.0.0`, so those strings alone cannot identify
the fix. The 56-statement issue case returned UNSAT with both controls.
The [stock stack checks](../../../../dev-log-stock-diagnosis.md) also
exercise this build, without changing which versions can use edit sessions.

The [three-build comparison](../../../../dev-log-stock-measurements.md#clingo-6-comparison)
found no clear cold HPC100 improvement on unmodified Spack. V6 produced
more callbacks and reordered one printed cause traversal. In the
[stock series](../../../../dev-log-stock-display.md) V6 now parses the
explanation rules **before opening** the backend to avoid displaying
unrelated facts. All APIs close the backend before grounding. Neither
this change nor the clasp fix makes guarded edits safe on tied optima.
In the [uncached CLI comparison](../../../../dev-log-stock-waits.md#follow-up-clingo-550-versus-corrected-6-on-the-same-retained-stack)
on `f6a31e1c6433`, corrected 6 used less peak memory but took longer than
5.5.0 in all six pairs. All twelve commands used ordinary clingo.

Even **fresh** controls can change the selected graph when the binding
changes. [Six mock requests](../../../../dev-log-stock-version-ties.md)
changed variants between 5.5.0 and both V6 builds on the same upstream
Spack tree and identical ASP. For example, `mpileaks+debug` with the
conditional conflict selected `~shared+static` on 5.5 and `+shared~static`
on V6. Both are optimal. For edit tests compare the selected factory
against a fresh stock solve on the **same build** before attributing
differences to retained state. Keep cross-build parity a separate gate.

Use the [stock trace and replay workflow](../../../../dev-log-stock-trace.md)
before changing binaries. Compare one-shot native work in new processes,
then run stock Spack with isolated caches, identical recipes, configuration
and inventory. Report the native version **and** wheel build or source
revisions. A cache hit bypasses clingo entirely; do not attribute one to
a faster binary. No change to the 5.5-only guarded session follows from
an improvement on a fresh control.

## Experiment and correctness boundary

1. Run each request with a fresh [ASP solver](../../spack/solver/asp.py) and
   no answer cache. Capture the sorted production program sent to clingo.
   Use only the first two programs to identify changed facts by multiplicity.
   Accept Boolean `variant_set` and `variant_default_value_from_cli` constraints,
   possible Boolean values, literal reasons and effect messages. Ignore `% Spec:`
   comments. Reject other changes, including different control rules. Do not
   append a second Spack program to the first one.
2. Ground the common rules once. For each varying fact `f` put a private choice
   `{qa_bit(i)}.` and `f :- qa_bit(i).` in the base. For each request, including
   the first, ground a new named part that fixes **every** bit to membership
   in that request. Multiple identical facts count as present if any copy
   remains. This matters for a recipe and a root sharing an `effect_msg`.
3. The new part declares `#external qa_expired(n).` (initially false) and
   guards its integrity constraints with `not qa_expired(n)`. The following
   part defines that external as a fact, retiring the old pins. Never re-ground
   `base` or redefine a Spack head. A subsequent request may combine the
   known bits differently, but any change in the remaining program requires a
   rebuild. The driver fails instead of quietly timing a fresh fallback.

For this restricted transformation there is one allowed bit assignment per
step. Substituting it makes every selected rule a fact and every absent rule
inactive. Retired checks are inert and no private predicate occurs in the
objective. Projecting away the private atoms therefore gives the original
program's stable models and costs. This reasoning depends on grounding the
whole mutable domain up front: adding facts later cannot restore rules already
simplified away. It does **not** guarantee identical choices among tied optima.

The driver re-runs real setup for every shot, uses Spack's model callbacks,
spec construction, post-processing and error causation, and checks the clingo
call counter, exhausted optimization and error objective. Spack UNSAT here
means an **optimal error-bearing model** followed by `UnsatisfiableSpecError`,
not a raw clingo UNSAT result. Setup errors, timeouts, incomplete searches and
crashes are not counted as conflicts.

Every shot must match its fresh result. `--reference` also checks fresh runs
against another build. Comparison covers input order, the Spack ASP/control
fingerprint, full cost vector, ordered root hashes, unsolved inputs and every
returned node keyed by package and duplicate ID: hash, version, architecture,
external flag, **actual variant values**, and dependency hashes, flags and
virtuals. Equal cost or equal root count alone is insufficient. The complete
diagnostic is retained. Only order among sibling `required because` lines is
allowed to differ, with a notice; parentage, repetition and messages must match.
Inspect the exit status as well as JSON: the driver prints the records before
running the comparison so that a mismatch can be investigated.

## Measurements

Spack base `c7cd9715681e`, diagnosis fix `1a7f3c5a36f6`, QA driver
`67238434393d`, `spack-packages` `9bf2c8fb3753`, CPython 3.12.3,
`linux-ubuntu24.04-zen2`, GCC 13.3.0 and glibc 2.39. Empty install store,
no environment, reuse off, `minimal` duplicates, answer cache off,
`PYTHONHASHSEED=0`. Exploratory single process runs per build on a busy shared
host, not medians or a ranking of releases. Fresh controls run first, so later
calls can benefit from warm Python and filesystem caches.

All times are seconds. Wall runs from parsing the requests through return or
full diagnostic, excluding process startup, clingo import, QA graph export
and comparison. Setup is ASP generation; load parses the instance and rules;
solve includes optimization and model callbacks. Diagnosis is the remainder
of `_run_clingo` after load, ground and solve on failure, including the
secondary solve. The 120-second limit applies only to primary search. Columns
omit ordering, reconstruction, etc. and need not sum to wall.

### 100 roots: A, conflicting B, then A again

Use the [HPC roots](../../../../share/spack/qa/pubgrub/baseline.py) with
`hdf5+mpi` (A), then replace only that root by `hdf5~mpi` (B).
`netcdf-c+mpi` and other consumers require parallel HDF5. Sorted input sizes
were 32,862,256 and 32,862,258 bytes before the control files. Eight facts
were guarded. Shot 0 pays for a full ground. Return A is a real re-solve,
**not** a comparison against an answer-cache hit.

| Build | Request | Setup | Load | Ground | Solve | Diagnosis | Wall |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5.5.0 | fresh A | 12.05 | 2.44 | 11.83 | 19.56 | - | 49.87 |
| | fresh B | 4.88 | 1.77 | 11.06 | 20.94 | 13.55 | 52.47 |
| | shot 0 A | 5.58 | 2.43 | 11.00 | 23.89 | - | 48.24 |
| | shot 1 B | 5.94 | <0.01 | 0.72 | 5.66 | 16.79 | 29.83 |
| | shot 2 A | 5.91 | <0.01 | 0.49 | 5.19 | - | 16.03 |
| 5.8.3 | fresh A | 10.36 | 6.34 | 21.35 | 32.44 | - | 77.24 |
| | fresh B | 5.45 | 5.11 | 19.06 | 48.10 | 99.29 | 177.50 |
| | shot 0 A | 3.79 | 3.37 | 14.66 | 27.56 | - | 54.02 |
| | shot 1 B | 3.78 | <0.01 | 0.83 | 14.65 | 88.24 | 107.97 |
| | shot 2 A | 3.87 | <0.01 | 0.57 | 5.33 | - | 14.20 |
| 6.post93 | fresh A | 6.92 | 1.47 | 8.99 | 23.73 | - | 44.51 |
| | fresh B | 4.82 | 1.57 | 9.70 | 26.51 | 12.83 | 55.71 |
| | shot 0 A | 5.71 | 1.26 | 9.82 | 25.11 | - | 45.35 |
| | shot 1 B | 4.13 | <0.01 | 0.15 | 5.20 | 12.52 | 22.47 |
| | shot 2 A | 4.10 | <0.01 | 0.10 | 2.84 | - | 10.23 |

Factoring the two supplied programs cost another 2.08 / 1.65 / 2.00 seconds
respectively, **not** including acquiring them. Per-shot checking and edit
construction (0.20-0.38 seconds) are in wall. For B, conflicts fell from
246 to 62 on both 5.x builds and from 278 to 85 on `.post93`. Diagnosis
remained expensive even after almost eliminating grounding. The initial
ground was not uniformly faster.

All three successful builds matched across all 395 nodes, 3,102 edges,
1,876 variant entries (including `chai~mpi` in this **unified** workload),
100 root hashes and 37 objective entries. B had error cost 1000 throughout.
One `netcdf-c+mpi requested explicitly` sibling moved in `.post93`'s report;
the cause trees matched. These results do not cover a different 101-root
partial solve or establish that Chai must always have the same MPI value.

### A previously unseen combination and actual rounds

For HDF5 and NetCDF-C, calibrate with both `+mpi` and both `~mpi`. The
16-switch domain also admitted the **unseen** combination `hdf5~mpi
netcdf-c+mpi`, then restored the original request. Fresh and replayed SAT
graphs matched exactly (54 nodes / 227 variants, then 34 / 158), including
both MPI values flipping and flipping back. The mixed case matched the
fresh conflict, costs and explanation across all three builds tested here.

| Build | Both off: fresh / shot 1 wall | Mixed: fresh / shot 2 wall | Mixed ground | Mixed solve | Return shot 3 wall |
| --- | ---: | ---: | ---: | ---: | ---: |
| 5.5.0 | 13.33 / 3.55 | 16.08 / 5.40 | 5.19 / 0.19 | 6.59 / 1.97 | 3.44 |
| 5.8.3 | 19.36 / 4.26 | 29.03 / 11.75 | 6.63 / 0.33 | 13.94 / 5.55 | 4.56 |
| 6.post95 | 15.97 / 4.96 | 20.35 / 6.41 | 4.77 / 0.05 | 10.78 / 2.13 | 4.63 |

Separately, real `solve_in_rounds` with `hdf5~mpi netcdf-c+mpi axom chai
umpire` solved four roots, then `netcdf-c+mpi`. All three builds agreed on
both rounds (62 nodes / 354 variants and 38 / 196). Wall times were
22.82 + 13.11, 36.91 + 24.95 and 29.44 + 15.45 seconds respectively
(`.post95` under GDB). Each pass was call zero on a fresh control. ASP size
changed from 27,732,531 to 15,246,225 bytes. The remaining root set, IDs and
reusable specs change between passes; the fixed-domain replay is **not** a
replacement for that algorithm.

## Reproduction

Use this checkout's `bin/spack`, not a shell function pointing at a different
tree. Start without an active environment or `SPACK_SOLVER_RANDOMIZATION`.
The following assumes an already bootstrapped legacy module and local recipe
checkout; use the paths and compiler appropriate to the host. The QA script
requires Python 3.8+; these 6.x wheels require CPython 3.11+ on this platform.

```bash
qa=share/spack/qa/clingo_incremental.py
py=$(bin/spack python --path)
legacy=$(bin/spack python -c 'from pathlib import Path; from spack.solver.compat import clingo; print(Path(clingo().__file__).parent)')
work=$(mktemp -d)
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 UV_CACHE_DIR="$work/uv"
export SPACK_DATA_HOME="$work/data" SPACK_STATE_HOME="$work/state"
export SPACK_CACHE_HOME="$work/cache" SPACK_CONFIG_HOME="$work/config"
mkdir "$SPACK_CONFIG_HOME"
printf 'repos:\n  builtin: %s\n' /path/to/spack-packages/repos/spack_repo/builtin > "$SPACK_CONFIG_HOME/repos.yaml"
printf 'bootstrap:\n  enable: false\n' > "$SPACK_CONFIG_HOME/bootstrap.yaml"
cat > "$SPACK_CONFIG_HOME/packages.yaml" <<'EOF'
packages:
  gcc:
    externals:
    - spec: gcc@13.3.0 languages:='c,c++,fortran'
      prefix: /usr
      extra_attributes:
        compilers: {c: /usr/bin/gcc, cxx: /usr/bin/g++, fortran: /usr/bin/gfortran}
EOF
uv pip install --python "$py" --target "$work/v58" --only-binary :all: clingo==5.8.3
uv pip install --python "$py" --target "$work/v93" --only-binary :all: --no-deps \
  --index-url https://test.pypi.org/simple clingo==6.0.0.post93
PYTHONPATH="$work/v93" "$work/v93/bin/pyclingo" --version
```

Use one binding per process. The examples use the earlier CI pin instead
of reinstalling the affected `.post95` from the historical MPI table.
For the fast checks below, the mock conflict
printed on stderr is intentional. JSON stays local and includes module paths.

```bash
PYTHONPATH="$legacy" bin/spack -m python share/spack/qa/check_clingo_incremental.py -v
PYTHONPATH="$legacy" bin/spack python "$qa" --expect 5.5.0 --hpc 100 \
  --edit 'hdf5~mpi' > "$work/hpc55.json"
PYTHONPATH="$work/v58" bin/spack python "$qa" --expect 5.8.3 --hpc 100 \
  --reference "$work/hpc55.json" --edit 'hdf5~mpi' > "$work/hpc58.json"
PYTHONPATH="$work/v93" bin/spack python "$qa" --expect 6.0.0.post93 --hpc 100 \
  --reference "$work/hpc55.json" --edit 'hdf5~mpi' > "$work/hpc93.json"

PYTHONPATH="$legacy" bin/spack python "$qa" --expect 5.5.0 \
  'hdf5+mpi' 'netcdf-c+mpi' --edit 'hdf5~mpi' 'netcdf-c~mpi' --edit 'hdf5~mpi' \
  > "$work/mpi55.json"
PYTHONPATH="$work/v93" bin/spack python "$qa" --expect 6.0.0.post93 \
  --reference "$work/mpi55.json" 'hdf5+mpi' 'netcdf-c+mpi' \
  --edit 'hdf5~mpi' 'netcdf-c~mpi' --edit 'hdf5~mpi' > "$work/mpi93.json"
PYTHONPATH="$legacy" bin/spack python "$qa" --expect 5.5.0 --rounds \
  'hdf5~mpi' 'netcdf-c+mpi' axom chai umpire > "$work/rounds55.json"
```

Each `--edit` replaces a prefix of the **original** roots. `fresh` and `shots`
are lists of requests, each containing its rounds. Repeat the mock checks and
rounds with each desired `PYTHONPATH` and matching `--expect`. With pytest on
the same Python path, run `bin/spack python -m pytest
lib/spack/spack/test/concretization/errors.py::test_error_messages`.

## Limits of the historical replay

This is a replay experiment, not an end-to-end speedup claim. The driver first
solves the reference cases and retains input text. A real caller would need to
obtain the domain cheaply, pay for setup, bound retained solver state and retire
the control on invalidation, interruption or timeout. An identical successful
request may already hit Spack's answer cache. Before adoption, compare against
that path, test long edit streams, cold metadata, varying compilers, real reuse
inventories and changing recipes, check peak memory and require no variant or
diagnostic regressions. Resolve and retest the 6.x native failure separately.
