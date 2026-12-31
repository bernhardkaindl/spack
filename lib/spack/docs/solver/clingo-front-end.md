# Reducing repeated work in Spack's clingo front end

## Stock-first integration

The production series is based on Spack `c43c00b73ec7`, without either
experimental backend. [First capture the problem](../../../../dev-log-stock-trace.md)
and measure [untouched stock](../../../../dev-log-stock-measurements.md).
Keep instrumentation opt-in. A command-scoped recorder covers serial
rounds, not parallel jobs. A developer can replay a completed native
input even if the original load, grounding or search never finishes.
Replay does not substitute for a full Spack comparison: it intentionally
omits recipe expansion, Python model callbacks, reconstruction and
message formatting. Cache hits have no native program to replay.

The upstream-based series now includes [setup](../../../../dev-log-stock-setup.md),
[bounded callback retention](../../../../dev-log-stock-models.md) and
[one-pass explanation indexing](../../../../dev-log-stock-diagnosis.md),
then [V6 diagnostic display](../../../../dev-log-stock-display.md),
[native startup tracing](../../../../dev-log-stock-native-wait.md) and
[cache completion checks](../../../../dev-log-stock-timeout-cache.md).
The combined branch `solver/stock-timeout-cache` retains stock's full diagnostic
**input**. It does **not** include the research
branch's legacy-only fact projection, incremental guards or MaxSAT
fallback machinery. Separate the effect of these Python changes at fixed
clingo from the effect of a [different binary](../../../../dev-log-stock-fixed6.md)
on unmodified Spack.

`clingo.solve` precedes the asynchronous native call. `clingo.handle-ready`
marks when the driver can poll it, not the first model or the end of
search. Native preprocessing can delay the handle beyond the configured
timeout. A one-second strict timeout on HPC100 spent 5.240 s getting a
handle before the driver detected expiry. No periodic `clingo.wait` is
possible during that interval. Keep both boundaries in live traces and
primary replay; do not infer a hang or a contradiction from a timeout.

With `error_on_timeout: false`, a caller can receive a usable but
suboptimal model. A `complete` trace event means the operation returned,
not that clingo proved optimality. The program key does not include a
deadline. Before accepting **or storing** an answer, require the search
summary to show exhaustion and zero signal. A missing or incomplete
summary is a cache miss, including for older entries. Use the stored
statistics on a hit; do not load a native binding to validate them.
A completed search can replace a stale entry normally. This protects
later solves, not an environment lock already written by the caller.

The answer key describes the generated program and rules, **not** the
clingo build. In the [CLI exposure check](../../../../dev-log-p374-repeat-exposure.md)
both a build switch and `concretize --force` recovered an existing 5.5
answer without entering clingo 6. An unchanged lock skipped even that
lookup. Disable answer caching on both sides of a binary comparison and
verify a `clingo.start` event for each. A fresh process is necessary for
changing bindings but is not sufficient to force a search.

For [cross-version native replay](../../../../dev-log-stock-trace.md#replaying-the-hpc100-mpi-conflict),
compare completion, interruption, reported optima and the actual cost
vector. Keep `summary.lower` as evidence, not an equality test for the
winner. V6 can report weaker per-level bounds after an exhausted optimum.
The number of callbacks can also change across versions. Neither equal
costs nor a shorter time to enter search proves that Spack produced the
same graph or that the user waited less.

On [unmodified upstream](../../../../dev-log-stock-measurements.md#clingo-6-comparison),
the M4 and HPC100 concrete graphs, typed variants and reported criteria
matched across 5.5, post93 and the fixed V6 build. The serialized answers
were not identical. For example, HPC100 had 8, 9 and 10 models; an
internal virtual `jpeg` version changed without changing the provider.
The V6 failure report had the same lines, but one traversal ordered them
differently. Compare an optimization with its parent on the **same**
binding before attributing any difference to the optimization.

Two [uncached CLI pairs](../../../../dev-log-stock-warm-cli.md) per
large request confirmed the same graph and the changed cause order.
Neither the earlier entry to search nor the identical costs imply an
upgrade is transparent. In [deliberately tied mock requests](../../../../dev-log-stock-version-ties.md)
the two V6 builds chose the same variants as each other but different
ones from 5.5.0 in six of eight cases. The same 24 answers matched
between upstream and the stock series when the binding was held fixed.
On the [builtin openPMD control](../../../../dev-log-stock-real-ties.md),
all six searches matched on 475 typed variants, 88 nodes and 650 edges
under two duplicate policies. Neither sample estimates how often choices
change. Check the typed graph even when the model counts happen to match.

## Invariants

The inputs to clingo, their order and the optimization policy are unchanged.
The initial changes addressed three kinds of repeated work:

* In a `trilinos petsc dealii hdf5 mpich lammps` setup, 1,138 possible packages
  generated 258,938 version/constraint pairs. The candidates are already sorted
  for `version_order`. For a single ordinary range or exact version, find the
  matching indices by binary search. Keep the original contiguous-run scan for
  Git versions and unions, where order alone is not enough.
* Parsing compiler externals computes package hashes. During setup, pass one
  snapshot to both libc discovery and candidate filtering. Do not reuse it
  across solver rounds or restrict libc discovery to selected compilers.
* Two incompatible HDF5 requests with seven conflicting variants triggered
  14 explanations. Each one decoded the same 19,682 condition reasons and
  582 cause edges. Index these once per diagnostic model, in model order.
  Traversal state is still local to each explanation.

## Measurement

On the [upstream-based series through diagnosis](../../../../dev-log-stock-waits.md)
with legacy 5.5.0, two series runs bracketed one upstream run. Keep the
same observer on both sides and retain only the winner. Ordered inputs,
answers, cache routes and printed failures matched, but cold HPC100 took
43.023 and 45.965 s vs 40.652 s upstream. Both grounding and search
took longer with identical search counts. M4 cache hits and the interval
after the first conflict message improved in both runs; the large cache
hit and peak RSS were mixed. This does not establish an overall gain.

In [uninstrumented CLI pairs](../../../../dev-log-stock-waits.md#follow-up-untraced-cli-waits-with-warm-indexes-and-no-answer-cache)
through `21aa83b84497`, the complete HPC100 JSON, conflict report and
exit codes matched upstream. With warm indexes and caching off, the
successful request changed by +0.216 and -0.962 s. The conflict finished
4.900 and 4.933 s sooner, including 4.338 s less after the preview in
each pair. This measures the combined changes, not one specific layer.

Holding `f6a31e1c6433` fixed and [changing only the binding](../../../../dev-log-stock-waits.md#follow-up-clingo-550-versus-corrected-6-on-the-same-retained-stack)
gave a different result. Legacy 5.5.0 finished sooner than corrected 6
in both orders for M4, HPC100 and the MPI conflict. V6 used less peak
memory and halved the interval after the preview, but reached the
preview 4.485 s later on average. Measure the wait **to** the preview
and **to exit**, not just the faster explanation phase.

### Earlier component measurements

Python 3.12.3, bootstrapped clingo 5.5.0, Linux, builtin packages, six
configured compilers, minimal duplicates and reuse enabled. Trials shared
the machine with other work. These are process CPU samples, **not** wall
time predictions. The setup measurement includes emitting the original
ASP text but stops before ordering, cache lookup or clingo. It does not
represent an end-to-end solve.

| Workload | Pairs | Baseline median | Updated median | Median paired CPU reduction |
| --- | ---: | ---: | ---: | ---: |
| Six-package setup (571,245 lines) | 6 | 4.072 s | 3.694 s | 9.8% |
| Uncached HDF5 conflict, full solve and report | 4 | 19.472 s | 17.837 s | 8.5% |

The last column is the median of `1 - updated / baseline` within each pair,
not the ratio of the two medians. Setup savings varied from 0.3% to 24.2%;
the full conflict samples ranged from 6.2% to 10.5%.

Repeatedly formatting the same final error model with a fresh `ErrorHandler`
each time took 1.330 s before and 0.094 s after (medians of eight alternating
pairs). This times only `error_messages` with the already extracted `error`
arguments, not the secondary solve. Do not add this saving to the full solve.

Separate cache-disabled checks compared the original ASP and the exact sorted
program passed to `_run_clingo`. `hdf5+mpi zlib` matched on both, the cost
vector, all criteria, model count, per-input DAG hashes and unsolved inputs.
The incompatible pair below matched on both programs and the entire exception
message. Additional `hdf5+mpi zlib` setup checks matched the raw and sorted
programs under `none` (no reuse or tests), `minimal` (reuse, HDF5 tests) and
`full` (no reuse, all tests) duplicate strategies. Package data and local
configuration affect the problem size.

## Variant definitions during setup

Even an answer-cache hit needs the ASP program. When generating clauses,
many different specs refer to the same recipe variant. Keep the ordered
`(when, definition)` list by **package class and variant name** in the
`SpecClauseGenerator` created by each `SpackSolverSetup.setup`. This saves
rescanning the recipe and resolving overrides. A new setup starts empty,
even for an edit that reuses a clingo control.

Do not cache which definitions apply or which values passed. For example,
`v=bar` may be valid at `@2.0` and invalid at `@1.0`. Every prevalidation
still intersects the current spec with each condition and runs the
applicable validators. Callers outside clause generation do not use this
cache.

On [HPC100 with reuse enabled](../../../../dev-log-p356-clingo-setup.md),
41,926 prevalidations needed just 3,510 recipe lookups. Six alternating
pairs from matching process snapshots saved a median **0.240 process CPU
seconds (3.99%)** in setup, at about 1 MiB more peak RSS. Raw and sorted
ASP matched stock for the original roots, an MPI edit and a frozen reuse
inventory. A smaller real solve, conflict and cached restore matched on
results, model counts and diagnostics. This measures setup, not a speedup
in search or a demonstrated reduction in independent CLI launch times.

## Repeating a failed request

The answer cache does **not** remember the [HPC100 MPI conflict](../../../../dev-log-p372-shipped.md#follow-up--three-way-hpc100-conflict-at-the-exception-boundary).
With shipped defaults at `b4269d15b874`, stock took 40.723 / 37.113 s
cold / repeat and `clingo-incremental` took 41.792 / 36.345 s from
launch to catching the exception in fresh processes. The
repeats read recipe indexes and compiler output, but all four requests
missed the answer cache. The incremental guard chose `fresh` twice.
Clingo found an optimal model **with errors**. `ErrorHandler` printed the
initial conflict, derived the causes on a second control and raised before
`_run_clingo` could return an `Answer`. Neither cache published anything.

In the [earlier P3.62 check](../../../../dev-log-p362-clingo-failure.md),
primary load, ground and solve cost 26.1-26.7 s on repeat. This warrants
checking how often *identical* failures recur. It does not justify treating
an exception or an existing answer-cache key as proof of a conflict.

* **Recompute the inputs.** Resolve and validate the ordered requests,
  check compilers and reuse, generate and order ASP, and read the rules.
  The existing key uses the sorted program and primary control text. It
  does not identify the clingo build and options, hidden-atom collection,
  tie policy, diagnostic rules or Python reporting code. Check file
  boundaries and any includes. Lookup also precedes incremental eligibility:
  the same unguarded input need not describe a live control's assignments
  or call history. Preserve namespace separation and session semantics.
* **Only a completed, equivalent failure could replace primary search.**
  Start with fresh, unified, unlimited solves. Require a finished,
  exhausted, optimal primary result with actual errors and a completed
  diagnosis. Exclude partial results, timeouts (also `UnsatisfiableSpecError`),
  interrupts, native UNSAT, missing compilers and internal errors. A cost
  vector or the attributes in a successful `Answer` cannot reproduce the
  chosen error model. A missing, corrupt, untrusted or incompatible record
  must leave the real solve in place.
* **Still report the current request.** With only the ordered winning
  symbols, the secondary solve must run again. Avoiding both controls
  would also require verified initial errors and ordered secondary errors,
  reasons and cause edges under the same `error_messages.lp` and projection.
  Rebuild messages with the current input order and refused-deprecation
  table: ASP IDs and labels do not carry all the explanatory text. Preserve
  cause traversal order, preview, numbering, duplicate suppression, output
  streams and the full exception with `printed=True`. Compare against
  fresh solves under different hash seeds: `handle_error` iterates over
  `set(causes)` and this sample fixed the seed. Do not replay raw terminal
  text or invent trace events for work that did not run.

### Recomputing the report, not replaying text

In [P365's private QA check](../../../../dev-log-p365-clingo-diagnostic-replay.md),
two fresh mock FFTW failures had identical input, ASP, rules and decoded
diagnostic data. Changing `PYTHONHASHSEED` from 0 to 1 reversed the order
of two cause trees. The same 538-byte record reproduced **each** live
report by letting the current `ErrorHandler` traverse the causes. A
two-label deprecation also matched, including the no-additions stdout path.

Keep initial and secondary error arguments in order, before merging or
formatting. Follow the `startcauses` pairs transitively, retaining reasons
by condition and edges by `(condition, set_id)` in secondary model order.
Use reachability only as a filter: each traversal still needs its own
visited set. Rebuild the indexes and format with current specs and the
current deprecation table. This checks reporting for a known failure; it
does not prove that skipping either solve is generally safe.

The [HPC100 check](../../../../dev-log-p365-clingo-diagnostic-replay.md#hpc100-one-synthetic-repeat-two-live-stock-references)
retained seven error rows, 16 reasons and 13 edges in 2,167 bytes. It
matched both live seeds, including the changed cause order within three
messages. The separate byte-for-byte identity check required **33 MB**
of reference data. A fresh synthetic repeat took 7.687 s to the exception:
7.562 s through the normal cache miss, 125 ms for validation and about
1 ms to report. Warm stock took 39.622 s at the other seed. Producing the
private reference cost an additional 0.629 s on the initial cold failure.

This was a stock-only reporting experiment. Neither the small record nor
the existing cache key proves which tied model a new search will select.
In particular, do not bypass incremental eligibility or the state changes
that a guarded shot would make. No failure cache was added.

## Preserving order in live diagnosis

For clingo 6, parse `error_messages.lp` **before** inserting the model
facts. Its `#show` directives govern backend output at insertion time.
For both clingo 5 APIs keep the original facts-then-rules order. In
either case close the backend before grounding. Use the same loader
for trusted replay. On the [HPC100 failure](../../../../dev-log-stock-display.md),
this removed 564,486 unrelated symbols from the V6 result without
changing the ordered errors, reasons or cause edges. This is output
selection, not a projection of the facts used to derive explanations.
In [live fixed-V6 pairs](../../../../dev-log-stock-measurements.md#live-fixed-clingo-6-display-change--hpc100-mpi-conflict),
this shortened the interval after the first message by 0.532 and 0.561 s
with identical ordered reports. It did not consistently shorten the wait
from launch to exception.

Do not infer report equivalence from an equal set of diagnostic atoms.
On the [P370 HPC100 conflict](../../../../dev-log-p370-clingo-diagnosis.md),
factoring the dependency join preserved every atom but moved 54,730
cause edges. That changed a traversal, stderr and the printed exception.
Some variant and version rewrites also reordered error arguments even
when the final text matched.

`link_run_reaches/2` is used only to name the closest source of a
propagated compiler bound. Suppressing it for this MPI error removed
7,703 atoms but saved grounding CPU in only three of six pairs. Keep the
rules and the full ordered model.

On the first cause traversal, index `condition_reason/2` and
`condition_cause/4` together. Their arguments are scalar IDs and text,
not nested `node` or `node_flag` attributes. Use `symbol_string` so a
quoted ID has the same key as in the decoded error arguments. Keep the
last reason per condition and append all parents in model order. This
avoids two temporary lists and a second scan for the index. Each traversal
still starts with an empty visited set. Errors without causes skip this
work entirely.

[Formatting CPU](../../../../dev-log-p370-clingo-diagnosis.md#production-validation)
fell in all ten pairs on the same clingo 5.5.0 model, saving a median
0.202 s (40.6% of formatting). Total diagnosis improved in eight pairs.
The two live stock runs matched on both ordered models, progress and
report bytes, but the second took longer overall. This is a reduction in
formatting work, not faster grounding, primary search or first output.

## Memory at the model callback

`PyclingoDriver._run_clingo` needs the first minimum of **both** cost and
ordered symbols, not just the last callback or the first cheapest model.
True diagnostic atoms appended for error models participate in the same
comparison. The callback count is separately observable in progress events,
`Answer.nmodels`, `Result.nmodels` and `spack solve --show opt`. Native
optimal-model count is not a substitute.

Keep one best tuple and a callback count local to each `_run_clingo` call.
Replace the tuple only on strict improvement, so exact ties keep the first
model. The previous best and the incoming candidate can coexist during the
callback. This bounds retained model lists, not the size of any one model:
the diagnostic index is still built lazily once per search, and each error
model still pays for selecting its true atoms.

The same callback runs on ordinary clingo solves, guarded edits and MaxSAT
retries through clingo. Even on a reused control, the next call starts with
no incumbent and a zero count. A strict timeout still raises; permitting
partial optimization still warns, cancels and checks the handle result.
An unknown or unsatisfiable result cannot publish an earlier candidate.

In a private comparison against `09480b68368a` (5.5.0 LEGACY, empty store,
cache and reuse off), the first ten `ROOTS` in `share/spack/qa/pubgrub/baseline.py`
with `hdf5~mpi` in place of `hdf5+mpi` produced eight error models. Keeping
only the running minimum reduced retained symbol-list storage at search end
from 33.36 to 4.29 MiB. Process peak RSS through diagnosis fell by 21.14
and 19.39 MiB in two opposite-order pairs, about 1% of the total. The
unmodified SAT input also produced eight models but saved only 0.21 MiB
of lists. Both cases matched the ordered winning symbols, costs and search
counts; both diagnostic passes and the successful DAG matched stock.
These small samples show a retention benefit, **not** faster search.
See the [P346 measurements](../../../../dev-log-p346-clingo-models.md).

Separately, [releasing temporary buffers earlier](../../../../dev-log-stock-buffer-checks.md)
saved 1.418% and 1.417% of peak RSS on the HPC100 conflict, below the
3% target in both orders. A single successful cache hit saved 9.73%.
The candidate matched all eight requests but is **not** in the series.

## Testing hidden literals

In the [P353 experiment](../../../../dev-log-p353-clingo-facts.md) on the
same ten-root conflict, clingo 5.5.0 LEGACY marked 494,336 of 620,394
diagnostic atoms as facts. All 3,954,688 corresponding literal tests were
true across eight models. A private index replaced only these literals
with an unconditional marker, preserving every symbol's original position
in the tie-breaker. A non-fact can be true on one model and false on the
next. Neither truth values nor fact markers can be carried across solves.

Including classification, hidden collection used 0.769 / 0.612 and
0.672 / 0.568 process CPU seconds (stock / marked) in opposite-order
pairs. This is less than 1% of request CPU saved. Search wall increased
slightly in both pairs. The SAT control never built the index. These
results measure a callback opportunity, not an end-to-end speedup.

**Keep testing every diagnostic literal on each error model.** The private
filter matched stock on hidden-only ties, changing externals, timeouts,
interrupts, guarded edits and clingo retries. A new grounding on the same
control changed an external into a fact, so even its classification had to
be rebuilt. The ordinary driver accepts more bindings than the guarded
5.5.0 path. Checking for a Boolean `is_fact` does not establish its meaning
on all of them, and the measurements do not justify a special case.

## Reproduce

For the front-end CPU measurements at `6fc58bc69873`, save this as
`compare.py` at the repository root. The
baseline is the trusted local `asp.py` from `72a92d473b3b` loaded alongside
the new driver so both use the same recipes, control files and configuration.
The old driver calls the unchanged default path of `all_libcs`. Discard one
warm-up pair, alternate execution order and check the generated text and
result on every invocation.

```python
import gc
import io
import statistics
import subprocess
import sys
import time
import types

import spack.context
import spack.solver.asp as current
import spack.solver.compat
from spack.spec import Spec

print("clingo", spack.solver.compat.clingo().__version__, flush=True)
base = types.ModuleType("spack.solver._baseline")
base.__file__, base.__package__ = current.__file__, current.__package__
source = subprocess.check_output(
    ["git", "--no-pager", "show", "72a92d473b3b:lib/spack/spack/solver/asp.py"]
)
exec(compile(source, base.__file__, "exec"), base.__dict__)
roots = sys.argv[2:]
setup_only = sys.argv[1] == "setup"
context = spack.context.default()
solvers = [mod.Solver(context=context) for mod in (base, current)]
samples = [[], []]
reference = None
for pair in range(-1, 6 if setup_only else 4):
    for idx in ((1, 0) if pair % 2 else (0, 1)):
        solver = solvers[idx]
        solver.driver._conc_cache = None
        specs, out = [Spec(s) for s in roots], io.StringIO()
        gc.collect()
        start = time.process_time()
        try:
            result = solver.solve(specs, out=out, setup_only=setup_only)
            elapsed = time.process_time() - start
            answer = None if setup_only else (
                result.answers[0][0], [s.dag_hash() for s in result.specs]
            )
        except current.UnsatisfiableSpecError as exc:
            elapsed = time.process_time() - start
            assert not setup_only
            answer = str(exc)
        solver.driver.control = None
        key = out.getvalue(), answer
        if reference is None:
            reference = key
        assert key == reference
        if pair >= 0:
            samples[idx].append(elapsed)
        print("trial", pair, idx, elapsed, flush=True)
print("medians", *map(statistics.median, samples))
print("fraction saved", statistics.median(1 - y / x for x, y in zip(*samples)))
```

```sh
PYTHONHASHSEED=0 bin/spack python compare.py setup trilinos petsc dealii hdf5 mpich lammps
PYTHONHASHSEED=0 bin/spack python compare.py solve \
    'hdf5+mpi+cxx+fortran+hl+shared+tools+szip' \
    'hdf5~mpi~cxx~fortran~hl~shared~tools~szip'
```
