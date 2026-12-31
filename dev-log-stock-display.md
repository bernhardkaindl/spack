# Stock clingo 6: return only the requested explanation

2026-12-31 | [solver/stock-display, adf3dab68a74](https://github.com/bernhardkaindl/spack/commit/adf3dab68a74)
on [one-pass explanation indexing](dev-log-stock-diagnosis.md).

The clingo 6 explanation control returned **666,101** symbols for a
report using **101,615**. This was not a larger explanation. Clingo 6
decides which backend facts to display when they are inserted. Parsing
the `#show` directives afterwards also exposed unrelated input facts
such as `pkg_fact/2` to Python.

Load the rules **first on V6 only**, insert the same facts in order and
close the backend before grounding. Live reporting and diagnostic replay
use the same loader. No change to the primary search, any input facts,
the explanation rules or the traversal order. This does not change the
clasp fix for [potassco/clingo#738](https://github.com/potassco/clingo/issues/738).

## Correctness

* The new assertion on the real handler failed on `6.0.0.post93` before
  the change. It now sees only `error`, `condition_reason` and
  `condition_cause`, and replay returns the same ordered symbols. On the
  mock FFTW conflict, these account for 2 errors, 72 reasons and 30 edges.
  Reversing and shuffling the backend input also preserved the relevant
  sequence within each V6 build.
* Do **not** reorder both API families. On clingo 5 the reversed load
  order can produce missing-signature warnings or change the order of
  the returned symbols. Keep facts first on LEGACY and CFFI.
* With CPython 3.12.3, 50 targeted tests passed on **each** of 5.5.0
  and the [fixed V6 source build](dev-log-stock-fixed6.md). These covered
  tracing, replay, errors, conflicts, requirements and a partial timeout.
  Seven focused cases also passed on each of `6.0.0.post93` and 5.8.0
  CFFI. Ruff lint and format, mypy and whitespace checks passed.

## Same-model HPC100 comparison

Reconstructed each build's [own winning model](dev-log-stock-measurements.md#full-hpc100-mpi-conflict)
from the private stock capture. Verified the round trip for every symbol
and the exact rules. Drove the real `ErrorHandler` with the same 609,132
input facts. On 5.5, post93 and fixed V6, **all 101,615** relevant symbols
matched the corresponding original in order: 44,645 reasons, 56,964 edges
and six errors. Both reporting passes, all ten traversals, stdout, stderr
and the exception type, text, arguments and attributes matched. This is
per-build parity. The different ordering of causes in message five
**between** legacy and V6 is still present.

In a separate component timing, varied only load order on the parent
branch. Each row is one pair in a single process per build. `F` = facts
first, `R` = rules first. Wall seconds from entering `raise_if_errors`
through catching the printed exception, with the parsed model ready.
Excluded model reconstruction, garbage collection and comparison.
Checked all the same outputs on each invocation. CPython 3.12.3, seed 0,
private offline homes, serialized under `p342-measure.lock`, nice 15,
4 GiB address-space limit.

| V6 | Order | Facts first | Rules first |
| --- | --- | ---: | ---: |
| post93 | FR | 2.4219 | 1.8912 |
| post93 | RF | 2.6623 | 1.9297 |
| Fixed | FR | 2.6757 | 2.1011 |
| Fixed | RF | 2.5869 | 2.0172 |
| Fixed | FR | 2.7641 | 2.1169 |
| Fixed | RF | 2.5656 | 2.3781 |

On fixed V6 this reduced the median paired wait by **0.572 s** (median
paired reduction 21.7%) and CPU by 0.577 s. Python received 84.7% fewer
symbols. This does not measure process peak memory, the time to the
first error or a complete Spack command. It is not a reason to switch
clingo versions.

The [four live cold solves](dev-log-stock-measurements.md#live-fixed-clingo-6-display-change--hpc100-mpi-conflict)
then confirmed fixed-V6 parity through the printed exception. In the two
reversed pairs the interval after the preview fell by 0.532 and 0.561 s,
peak RSS by 14,056 and 19,412 KiB. Launch to exception changed by
-1.043 and +2.347 s. This change cannot speed up the first message.
