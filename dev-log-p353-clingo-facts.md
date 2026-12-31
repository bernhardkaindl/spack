# P353: which hidden atom lookups can clingo avoid?

## 2026-12-31 - live facts and ten-root pairs

`solver/p353-clingo-facts` from `cefa45c3bd48`. **Private experiment, not
a production fast path.** On clingo 5.5.0 LEGACY, the shortcut saved
0.105-0.157 process CPU seconds in hidden-symbol collection on the large
conflict, including index construction. That is 0.42-0.60% of request CPU.
It did not establish faster search or an overall speedup.

### Contract and controls

The cached 5.5.0 Python stub and live docstring declare
`SymbolicAtom.is_fact: bool`. Its C API `clingo_symbolic_atoms_is_fact`
checks for a fact, **not** all cautious consequences. False is not a
truth assignment. `clingo_control_cleanup` can remove atoms and mark
others as facts between solves. Do not carry an index between invocations.

First ran a small grounded program with one explicit fact, a consequence
simplified to a fact, a rule depending on an external, a choice and another
external. Two models each on calls 0/1/2. Only the first two atoms were
facts; both were always true. The choice took both values each time.
The other two tracked false/true/false assignments, never marked as facts.

For the trial, changed only the diagnostic index and filter in memory.
At the first error callback, in signature and symbolic-atom order:

```python
literal = None if getattr(atom, "is_fact", False) is True else atom.literal
# For each error model, in the same order as the original callback:
symbols = [*shown, *(s for lit, s in index if lit is None or model.is_true(lit))]
```

The marker replaces a literal, not a symbol. No prefixing, sorting,
deduplication, per-signature assumptions or reuse across shots. The raw
`_diagnostic_atoms()` interface still supplies real literals by default;
only the private callback requested marking. No change to the strict
minimum of `(cost, ordered symbols)`, including the hidden tail.

### One instrumented search: check every skipped test

With the [P346 fixture](dev-log-p346-clingo-models.md), `ROOTS[:10]` from
[baseline.py](share/spack/qa/pubgrub/baseline.py) with `hdf5~mpi` instead
of `hdf5+mpi`, **494,336 of 620,394** diagnostic atoms were marked facts.
Checked `model.is_true` directly on all **3,954,688** proposed skips during
the eight actual callbacks. All true. Compared the full ordered lists
including shown symbols on each model. Non-fact true counts varied:
7,232, 7,293, 7,300, 11,429, 11,545, 12,366, 12,682, 12,712.
The marked filter would do 1,008,464 rather than 4,963,152 literal tests
(-79.68%).

Inside the first callback, sampled building and releasing each index four
times, alternating order. Retained one separate pair for the search.
On each live model, timed four paired selections alternating first arm by
model and pair. Direct checks and list comparisons were outside those
timers. Process CPU seconds, **stock / marked**:

| Pair | One build + release | Eight selections | Sum |
| --- | ---: | ---: | ---: |
| 1 | 0.243 / 0.205 | 0.495 / 0.269 | 0.738 / 0.474 |
| 2 | 0.250 / 0.257 | 0.519 / 0.238 | 0.769 / 0.495 |
| 3 | 0.205 / 0.249 | 0.523 / 0.246 | 0.729 / 0.495 |
| 4 | 0.441 / 0.210 | 0.500 / 0.249 | 0.941 / 0.460 |

Median paired saving on this sum: 0.269 s (35.7%). This is component
timing on shared models, **not** four fresh searches. Extra indexing,
verification and replay took the instrumented request to 31.451 CPU /
32.105 wall s. Do not add the component savings to the measurements below.

### Separate fresh production solves

Worktree `bin/spack python`, CPython 3.12.3, checked clingo 5.5.0 LEGACY,
clean builtin `9bf2c8fb37535a40d59fc22394c0647becf7ab04`, external GCC
13.3.0, private empty store, no bootstrap/network, reuse, answer cache or
static analysis. Seed 0, unified, minimal duplicates, serial nice 19, one
job, 3 GiB address space, strict 60 s search / 120 s process limit.
Exclusive `flock -w 1800` on `p342-measure.lock` per case, including the
survey, outside deadlines. No retries or timeouts.

One fresh process per arm, same `create_solver` clingo factory. Timing
hooks around the hidden branch and the lazy index, not per literal.
Index CPU is **included** in hidden CPU. Request includes setup through
reconstruction or reporting; private export and comparisons afterwards.
Seconds, **stock / marked**. First pair stock first, next two marked first.

| Case | Index CPU | Hidden CPU | Ground wall | Search wall | Request CPU | Request wall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Conflict 1 | 0.268 / 0.264 | 0.769 / 0.612 | 7.302 / 7.105 | 9.540 / 9.656 | 26.169 / 25.030 | 26.395 / 25.356 |
| SAT | none | 0 / 0 | 8.083 / 7.262 | 8.326 / 8.219 | 24.213 / 23.326 | 24.526 / 23.440 |
| Conflict 2 | 0.206 / 0.243 | 0.672 / 0.568 | 7.352 / 7.257 | 9.080 / 9.155 | 25.016 / 24.955 | 25.184 / 25.121 |

Hidden CPU fell 20.5% and 15.6%. Search-end RSS fell 15.14 and 16.46
MiB but peak through reporting fell only 100 and 1,960 KiB. Search wall
was slightly **higher** in both conflict pairs. SAT did no diagnostic
work at all and still varied by more than a second wall. Don't attribute
the request differences to the shortcut.

### Fidelity at this checkpoint

* Byte-identical sorted ASP (29,085,899 bytes conflict, 29,085,897 SAT)
  and five rules in load order. All corresponding outcomes, ordered primary
  and secondary symbol lists and trace fields matched, excluding elapsed
  time and periodic waits. One ordinary stock wait at seven models, survey
  waits at one and six, none otherwise. Every search end: finished, eight
  callbacks. Matched all 37 costs, lower bounds and search counters,
  including 10,568 / 121 choices / conflicts on failure and 10,409 / 115
  on SAT. One proven optimal model per request.
* Same 512,678 winning symbols on failure (507,048 hidden), 45,089
  secondary symbols, ordered initial/final message lists of 1/2, stdout
  and stderr (0/519 bytes), 430-byte exception, type, arguments and
  `printed`. The survey matched stock too.
* SAT: same 5,626 symbols, `Answer`, `nmodels`, 36 criteria, ordered roots,
  101 nodes, 758 typed edges with virtuals, 836 variant entries, flags
  and hashes. No unsolved inputs.

Remaining gate: hidden-only ties, retries, guard edits, timeout/interrupt
and whether every admitted binding actually guarantees the fact contract.
