# Stock clingo: separating solve startup from polling

2026-12-31 | [solver/stock-native-wait, 21aa83b84497](https://github.com/bernhardkaindl/spack/commit/21aa83b84497)
on [stock-display](dev-log-stock-display.md).

**A one-second timeout expired before Spack could poll clingo.** The
asynchronous solve call itself can block during native preprocessing.
`clingo.solve` marks entry; the new `clingo.handle-ready` marks when
Spack can start waiting on the handle and checking its deadline. The
change makes this gap visible, not shorter. Neither the timeout policy
nor the default command output changed.

## Live timeout on satisfiable HPC100

Used the [100 original roots and compiler fixture](dev-log-stock-measurements.md)
with `hdf5+mpi`, legacy 5.5.0, CPython 3.12.3 and hash seed 0.
Ran the real CLI with a fresh offline home, no bootstrap, cache disabled,
`-c concretizer:timeout:1 -c concretizer:error_on_timeout:true` and
`solve --trace-dir NEW-DIR --dump-inputs`. The earlier trace on
`aeaa4854de88` showed **6.897 s** from solve to timeout, with no way to
tell when polling became possible. Here is a new run, not a breakdown
of that earlier time:

| Event | Elapsed seconds from recorder creation |
| --- | ---: |
| `clingo.ground` | 12.380098 |
| `clingo.solve` | 20.337809 |
| `clingo.handle-ready` | 25.578004 |
| `clingo.timeout`, zero models | 25.578613 |
| `aborted` | 25.628487 |

The handle took **5.240195 s**; the timeout event followed **0.000609 s**
later. Exit 1, empty stdout, expected stop message, no cache or diagnosis
events. The private primary capture was complete before loading. Roots,
manifest, five rules in order and all 32,908,618 bytes of ASP matched the
earlier timeout capture. The program and rules also matched the successful
uncached reference on each binding.

## Replay with no Spack timeout

Ran [native replay](dev-log-stock-trace.md) of that same private control
in two fresh processes. Exclusive measurement lock, nice 15, 4 GiB
address space, core dumps off, 235 s external limit per process.
All times in seconds. The first three columns are elapsed wall markers
from the start of replay loading; the total is clingo's own statistic.

| Binding | Ground starts | Solve starts | Handle ready | Solve to handle | Native total | Models |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5.5.0 | 1.684 | 9.692 | 15.076 | 5.384 | 25.056 | 8 |
| [Fixed 6](dev-log-stock-fixed6.md) | 1.068 | 8.820 | 15.480 | 6.660 | 29.133 | 10 |

Both searches were SAT, exhausted and uninterrupted, with one reported
optimum and the same 37 costs, including zero error cost. Counts and
lower bounds matched each build's own reference. This reproduces native
work, not a Spack graph or a full CLI timing. The timeout was not proof
of a contradiction.

The focused timeout, progress and replay selection passed **22 tests
each** on legacy 5.5.0 and fixed 6. A smaller selection passed **7 each**
on 5.8.0 CFFI and 6.0.0.post93. Tests cover a deadline reached before the
first poll and five unfinished waits before timeout. Ruff lint and format,
scoped mypy and whitespace checks passed.
