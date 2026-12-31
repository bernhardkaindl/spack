# Stock clingo: generating the same ASP with less work

2026-12-31 | `solver/stock-setup`, after [capture and replay](dev-log-stock-trace.md).
Three changes to the stock Python setup, not to the logic program, search
settings or answer cache. All three apply even when the answer is cached.

* [caefa09a4b86](https://github.com/bernhardkaindl/spack/commit/caefa09a4b86):
  bisect sorted ordinary candidates for a single range or exact version.
  Keep scanning Git versions and unions. Adjacent matches must emit **one**
  maximal, inclusive interval, even for disjoint constraints.
* [ba96ac71e9de](https://github.com/bernhardkaindl/spack/commit/ba96ac71e9de):
  share the configured compiler specs between libc detection and candidate
  selection. Collect all libc targets **before** filtering out compilers.
  Re-read configuration on every setup, including successive rounds.
* [aa105f6a69ba](https://github.com/bernhardkaindl/spack/commit/aa105f6a69ba):
  reuse the ordered recipe definitions per package class and variant name.
  Still test each request against its own conditions and allowed values;
  a previous success is not a validation result for the next spec.

## Verification

On CPython 3.12.3 with clingo 5.5.0, the separate version, compiler and
variant selections passed **10**, **13** and **44** tests respectively.
The range generator matched the old scan in 8,192 differential cases
including empty inventories, pre-releases, ranges and disjoint unions.
Regression tests cover Git aliases, a changed compiler inventory on the
next round, recipe overrides, and a value valid only for one version.
Ruff, mypy and whitespace checks passed. These are focused selections,
not disjoint suite totals or timings.

The [front-end design](lib/spack/docs/solver/clingo-front-end.md)
records earlier setup-only measurements. Compare the new series with
[unchanged upstream](dev-log-stock-measurements.md) using identical
generated programs, recipes and inventory, not a faster cached answer
from a different build.

## Remaining cold setup work

On `21aa83b84497` profiled the [HPC100 fixture](dev-log-stock-measurements.md)
offline on CPython 3.12.3. Stopped at the actual cache lookup, before
loading clingo. Both completed profiles matched the reference: 33,014,549
bytes raw ASP, 32,908,618 ordered and 33,051,484 including the five
ordered rule files. The first QA comparison incorrectly sorted physical
lines of raw output. Statements can span lines; this failed on the
reference itself. Compared against the saved ordered program and entire
key instead.

Building cold provider and tag indexes during compiler configuration
imported 9,232 builtin recipes. The later setup cost was spread over
package rules, condition and spec clauses, and dependency traversal.
Profiler overhead and generation-2 collections affected individual
timings. No additional production change or speedup inferred.
