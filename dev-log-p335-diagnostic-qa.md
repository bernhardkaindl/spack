# P3.35 — ordered clingo diagnostics

Branch `solver/p335-diagnostic-qa`, starting at `d11e0a871176`. The earlier
single-case probe was a lead, not a safety check. The incremental QA compares
final reports, not the full secondary model. The new
[offline check](share/spack/qa/check_clingo_diagnostics.py) reuses the
offline-build driver's input lookup and no-fetch repository helper, **not**
its build or sandbox code.

## 2026-12-31 — mock equivalence and cost

From the checkout root, one process at a time:

```sh
nice -n 15 python3 -IB share/spack/qa/check_clingo_diagnostics.py
```

Python 3.12.3, cached clingo 5.5.0 LEGACY, test platform, mock packages and
their test compiler configuration. An initial Linux-platform run rejected
the fixture's dummy compiler paths; using Spack's test platform as in
`conftest.py` avoids real compiler probes for mocks. Private checkout-local
home, store and caches, no bootstrap, mirrors, upstreams, reuse or answer
cache. The driver requires a completed primary optimization with an error
and checks that it is the **intended** failure.

One primary capture per case. Fresh `ErrorHandler` and secondary control per
replay, one warm-up pair discarded, four alternating pairs. All 60 replays
matched the first full report for their case: every shown symbol **in
order**, both message lists, exception type, exact text, arguments and
attributes (including `printed`), stdout and stderr. No sorting, cause-tree
normalization or message substring matching for equivalence.

| Mock | Input → projected atoms | Errors / reasons / causes | Full / projected median CPU ms | Median paired saving |
| --- | ---: | ---: | ---: | ---: |
| `conflict-parent@0.9 ^conflict~foo` | 843 → 541 | 2 / 38 / 15 | 6.050 / 11.135 | −69.3% |
| `conditional-variant-pkg@1.0+version_based` | 660 → 369 | 1 / 35 / 1 | 5.437 / 10.451 | −83.3% |
| `requires-clang %gcc` | 732 → 462 | 1 / 33 / 9 | 7.204 / 13.651 | −83.1% |
| `quantum-espresso+invino ^fftw~mpi` | 1,626 → 1,049 | 2 / 71 / 29 | 8.454 / 14.108 | −69.0% |
| `quantum-espresso ^fftw@1.1:` | 1,532 → 956 | 2 / 71 / 21 | 12.054 / 16.516 | −37.0% |
| `mpileaks ^libelf%gcc` with `%clang` requirement and custom message | 1,651 → 1,068 | 1 / 73 / 26 | 11.793 / 18.392 | −59.3% |

`time.process_time()` covers `raise_if_errors`, including initial reporting,
parsing the actual diagnostic LP, filtering, insertion, load, ground, solve,
formatting and raising. GC before each replay and comparisons afterwards
are outside the timer. Saving is the median of `1 − projected / full` within
pairs, not the ratio of medians. This is **not** end-to-end solve time.
The fixed cost of parsing the LP outweighs the savings in all six tiny
models. Do not project these inputs in production.

At `abe3961bac4c` this was QA only. Local builtin inputs were preflighted
without a solve. No other clingo releases are in scope.

## 2026-12-31 — one shared HDF5 conflict and decision

```sh
nice -n 15 python3 -IB share/spack/qa/check_clingo_diagnostics.py --builtin
```

This mode runs **instead of** the mock matrix. Linux, same Python and
binding, local builtin recipes, private copies of the compiler and
repository configuration (six compiler entries), minimal duplicates,
empty private store. Ran once, with a 60 s search timeout and 180 s outer
limit. One primary solve of `hdf5~mpi netcdf-c+mpi`; no primary retries.
The full arm returned the original list at the new `_error_facts` hook.
The other arm ran the actual candidate production code with its normal
size gate and a fresh rule parse each time. The comparison ran after timing.

All ten reports, including warm-up, agreed exactly. Projection reduced
secondary insertions **249,464 → 149,213** (−40.2%). All **20,941** shown
symbols matched in order: 2 errors, 19,880 reasons and 1,059 cause edges.

| Pair | First | Full CPU s | Projected CPU s | Saved |
| --- | --- | ---: | ---: | ---: |
| 1 | projected | 0.990814 | 0.786697 | 20.6% |
| 2 | full | 0.991503 | 0.931192 | 6.1% |
| 3 | projected | 1.035435 | 0.884956 | 14.5% |
| 4 | full | 1.064967 | 0.868163 | 18.5% |
| Median | | 1.013469 | 0.876559 | **16.5%** |

**Decision: keep the guarded projection.** It saved CPU in every large
pair, including analysis and filtering. This is one model on one machine,
not a prediction for other graphs, wall time or overall solver speed.
The 50,000-input-atom floor is a conservative heuristic between the small
losses and the large gain, not a measured crossover.

Only `asp.py` changes in production. Keep the full primary model and
initial report untouched. Only on legacy clingo 5.5.0 and large error
models, inspect clingo's AST of the actual `error_messages.lp` before
secondary insertion. Retain all `pkg_fact/2` terms with a nested function
name used in a simple rule (including negated literals), and all other
atoms in original order. No manual functor list, regex or cached policy.
Unknown shapes, wildcards, aggregates, pools, a displayed `pkg_fact` or
missing explicit display rules leave the full model in use.

**Complete.** The six mock cases passed again with the production
projection forced below its size gate. The guard checks verified the
small-input bypass, positive and negative uses, changing a rule at the
same path, and conservative fallbacks. Separate ordinary SAT and UNSAT
mock solves passed. Two negative controls swapping the first two reasons
or causes *after* formatting failed comparison as intended despite
unchanged text. Ruff lint/format, Python 3.8 grammar and git diff checks
passed. The editor syntax service timed out and no pytest was installed;
the offline checks need neither. No installations or other solver changes.
