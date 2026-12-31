# Stock clingo: capturing a slow solve

2026-12-31 | [solver/stock-trace, 5c38de481d1f](https://github.com/bernhardkaindl/spack/commit/5c38de481d1f)
on unmodified Spack `c43c00b73ec7`. First layer of the stock series.
Reports stay on the research branch; no MaxSAT, incremental solver,
benchmark harness, private trace or fork-only log is in this layer.

## What is captured

`spack solve --trace-dir DIR` and serial, ungrouped `spack concretize`
emit live phases on stderr and a flushed event log. No spec text,
arguments, environment, paths or diagnostic messages are in the log.
An existing directory is refused. `--dump-inputs` is separate and
POSIX-only: review everything before sharing. The primary program and
ordered rules are complete before loading starts. Explanations have
their own facts and rules. A missing manifest means no primary replay;
there is no invented invocation for a cache hit or a locked no-op.

The [guide](https://github.com/bernhardkaindl/spack/blob/5c38de481d1f/lib/spack/docs/developer_guide.rst#investigating-a-slow-or-stuck-solve)
uses `spack python -m spack.solver.replay DIR/clingo-0001`. This works
without Spack package recipes. Only replay trusted inputs; the utility
is not a sandbox, a recreation of Python setup, or a timeout policy.

## Verification

* CPython 3.12.3, Linux. With clingo 5.5.0 LEGACY: **22 passed** in
  the solve and concretize command files and completion freshness checks;
  a separate cache, progress and error selection gave **47 passed,
  2 existing xfails**. The 11 new tests passed on both CFFI 5.8.0 and
  the pinned 6.0.0.post93. Ruff lint/format, mypy and Git whitespace
  checks passed. No clingo bootstrap or system package changes.
* Tests cover JSON stdout, a real cache hit and miss, private permissions,
  incomplete inputs, limits, interrupt and timeout handling, nested and
  thread-local state, unchanged locks, unsupported modes and two-round
  `when_possible` problems compared with the actual control inputs.
* Actual CLI with mock packages: first-time compiler discovery emitted
  its usual stdout notice. After compiler setup, traced `solve --json zlib`
  matched the clean upstream bytes and parsed as JSON. Replaying in new
  5.5.0 and post93 processes returned the same cost vector.
* `quantum-espresso+invino fftw~mpi` exited 1 with both cause trees.
  Replaying its diagnostic facts returned 104 symbols on 5.5 and 1,776
  on post93, but both had 2 errors, 72 reasons and 30 cause edges.
  The per-version live tests compare all replayed diagnostic symbols
  in order to those seen by the handler. Counts alone are not parity.
