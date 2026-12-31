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

## Replaying the HPC100 MPI conflict

On the combined `aeaa4854de88` series, ran the [reference](dev-log-stock-measurements.md)
100 roots with `hdf5~mpi` against `netcdf-c+mpi` using the real CLI,
5.5.0, `--trace-dir`, `--dump-inputs` and **answer cache off**. The
private dump was 71,510,834 bytes. Checked permissions, roots in order,
32,908,620 bytes of primary ASP, five rule files in load order, all
609,132 ordered winning symbols, the diagnostic rules and all 1,950
bytes of ordinary stderr against the reference. No package names from
the leading roots in the event log. The search reported unfinished
waits at zero and five callbacks, then finished with eight. The final
event was `aborted`: the expected Spack exception, **not** a crash.

One `spack python -m spack.solver.replay` process per control and
binding, all using the **same 5.5.0 capture**. CPython 3.12.3, seed 0,
private homes, no bootstrap, exclusive measurement lock, nice 15,
4 GiB address space and 235 s child limit. No Spack callback or graph
construction in the primary replay. Times in seconds.

| Build | Load | Ground | Native solve | Native total | Models | Diagnostic symbols |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5.5.0 | 1.567 | 8.884 | 10.591 | 27.526 | 8 | 101,615 |
| 6.0.0.post93 | 1.024 | 8.032 | 12.762 | 28.427 | 10 | 666,101 |
| [Fixed source](dev-log-stock-fixed6.md) | 0.972 | 7.632 | 12.803 | 28.140 | 10 | 666,101 |

Load and ground are differences between replay's elapsed phase markers.
Solve and total are clingo's own `summary.times` fields; they have
different boundaries and **do not add** to the other columns. Native
total excludes the separately replayed diagnosis. The fixed build
reached the solve call sooner, but its native total was 2.2% longer
than 5.5 in this single observation. No full-command speedup follows.

Each primary was SAT, exhausted, uninterrupted, with one reported
optimum and the same 37 costs including the 1,000 error penalty. The
first QA check stopped **after** each V6 primary completed: it also
required `lower == costs`. The V6 lower-bound statistic was zero at
indices 15, 30, 32 and 33 where costs were 1, 4, 1 and 4. The [clasp
statistics implementation](https://github.com/potassco/clasp/blob/6563e046f52319db57576aab4f57e00f85bf9bfd/src/clasp_facade.cpp#L673)
exposes per-level bounds separately from [optimum status](https://github.com/potassco/clasp/blob/6563e046f52319db57576aab4f57e00f85bf9bfd/clasp/clasp_facade.h#L251).
Verified the saved results against the V6 live reference and the 5.5
costs, then ran the two outstanding diagnostic replays. No primary
reruns or discarded timings. The counts above describe `aeaa4854de88`.
The [V6 display change](dev-log-stock-display.md) removed unrelated
backend facts from the returned model without changing the inputs or
any ordered explanation term within a build.

## When the asynchronous call itself takes seconds

On [stock-native-wait](dev-log-stock-native-wait.md), `clingo.handle-ready`
separates native startup from handle polling. With a one-second strict
timeout, a satisfiable HPC100 request took **5.240 s** to return a handle
and timed out immediately afterwards. Both legacy and corrected clingo 6
completed the captured primary problem without the Spack timeout.
