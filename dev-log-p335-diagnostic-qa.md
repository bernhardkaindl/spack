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

Status: QA only. Local builtin inputs preflighted without a solve. Next:
one shared HDF5 conflict and a decision on whether a guarded large-model
path is justified. No other clingo releases in scope.
