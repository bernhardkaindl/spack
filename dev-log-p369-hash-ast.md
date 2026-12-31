# P3.69 — Skip expression subtrees when removing docstrings

2026-12-31 · `solver/p369-hash-ast` · base `8397de0fc6e8`

**Keep the four-line change.** Across 412 canonical-source calls in each
fresh MaxSAT HPC100 solve, it saved 0.263 and 0.303 Python CPU seconds
(15.3% and 18.3%) in opposite orders. This is a local improvement shared
by the solvers, **not** a measured reduction in total solve time.

## Why this preserves the tree

[`RemoveDocstrings`](lib/spack/spack/util/package_hash.py) already filters
standalone strings in the parent module, class or function body and inserts
`pass` for an empty body. An `ast.Expr` contains an expression, never a
statement suite. There cannot be another `class` or `def` to visit inside
it, even in a directive's arguments. Return the statement unchanged. Keep
traversing compound statements to reach nested definitions. No directive
recognition here: `RemoveDirectives` still runs next, before multimethod
resolution. No changes to parsing, hashing, caching or solver policy.

## Canonical bytes and CPU

A = base, B = change. Private QA loaded the original module from the base
commit. Each fresh interpreter read **all 9,232** builtin `package.py` files
in sorted package order, including virtual recipes. Construct qualified
name-only specs and warm file reads before timing the unprofiled
`canonical_source` loop, including its own file reads, parsing and unparsing.
Compare each ordered stream of length-prefixed UTF-8 results byte for byte
outside the timer. No differences.

| Multimethod filtering | Order | A CPU s | B CPU s | Canonical bytes |
| --- | --- | ---: | ---: | ---: |
| On (default) | A, B | 11.016 | 7.580 | 5,942,400 |
| On | B, A | 9.567 | 7.522 | 5,942,400 |
| Off | A, B | 9.068 | 7.117 | 6,049,135 |

* For all 395 archived HPC100 nodes, used the package name and exact
  version to compare `package_ast` dumps including location attributes and
  unparsed bytes with filtering both on and off. All 790 comparisons matched.
* Also compared nested classes and functions under `if`, loop, `with`,
  `try`/`except` and `async def` suites. Checked empty-body `pass`, later
  standalone strings, assigned strings, calls with comprehensions and a
  lambda, and retention of the existing conditional and async string rules.
* `python3 -Bs -m pytest -q lib/spack/spack/test/util/package_hash.py`:
  **37 passed** with cached pytest 8.4.2 and clingo 5.5.0. Ruff 0.15.0
  check and format check passed on the changed module.

## Fresh HPC100: two native MaxSAT pairs

Used [`baseline.py`](share/spack/qa/pubgrub/baseline.py) with
`--engine maxsat-factory --duplicates minimal --size 100`, unified, reuse
and answer cache off. For A, selected only the original `RemoveDocstrings`
class. Local `sys.monitoring` start/return events measured inclusive
process CPU seconds. The first three timings nest; **do not add**. The
pass spans `visit_Module`. API runs from parsing through `result.specs`,
including observation, excluding startup and graph comparisons. Worker
CPU is outside the Python process.

| Pair | Arm | Pass | `package_ast` | `canonical_source` | API CPU | API wall |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | A | 0.521 | 1.326 | 1.719 | 12.511 | 17.041 |
| 1 | B | 0.258 | 1.043 | 1.457 | 13.177 | 18.236 |
| 2 | B | 0.224 | 0.971 | 1.355 | 12.173 | 16.761 |
| 2 | A | 0.502 | 1.258 | 1.657 | 11.990 | 16.213 |

The pass used 50.5% and 55.4% less CPU. Whole-API CPU and wall times were
higher in both B runs. Other phases varied substantially: expansion took
0.566 and 0.256 s longer and worker encoding plus optimization took 0.284
and 0.303 s longer. These shared-host samples do not establish an end-to-end
speedup or slowdown. [P3.59](dev-log-p359-postsearch.md)'s 1.495 s of
canonical hashing in a 3.872 s post-search tail and the later 1.76 s
`RemoveDocstrings` cProfile sample motivated the test; neither is the
timing control here.

All four native runs used one release worker each; clingo fallback was
blocked. Ordered canonical results (1,154,216 UTF-8 bytes each run),
serialized `to_node_dict()` maps, worker request SHA-256s, ordered choices,
costs and SAT counts matched across arms. Each took 34 frames, 12 restarts
and 2,700 SAT calls.

Checked [`paired.py`](share/spack/qa/pubgrub/paired.py)'s factory, closure
and DAG gates plus exact serialized fields against **both** archived
`p340-large-fresh.jsonl` HPC100 stock controls and their native counterparts.
Same verdict, settings, Python, architecture, clingo and recipe revision,
100 ordered inputs and root hashes, 395 nodes, 3,102 typed edges (649 with
virtuals), 1,876 variant entries, zero eligible or reused hashes. Native
costs also matched; no new stock benchmark or incremental solve.

Private copies of the offline P3.45 factory configuration with warmed
provider index and empty stores; builtin `9bf2c8fb3753`, main release worker
`17e55e8c01a9` (SHA-256 prefix), CPython 3.12.3 `-Bs`, hash seed 0, clingo
5.5.0 LEGACY, Ubuntu 24.04 Zen 2. Separate `flock -x -w 1800` on
`p342-measure.lock` per trial, then `nice -n 15 timeout -k 6s 300s`.
