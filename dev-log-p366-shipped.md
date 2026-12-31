# P3.66 — Shipped solver waits after P3.63 and P3.64

2026-12-31 · `solver/p366-shipped` · clean base
`8397de0fc6e82c0bdcf6762ddc489348f812cd9e`. **All 12 concrete answers
matched stock.** On HPC100, MaxSAT saved 19.588 s cold but took 7.163 s
longer than the stock cache hit (64.3% more wait). One cold plus one
repeat saved 12.425 s. MaxSAT beat stock on both M4 requests. Neither
incremental pair reused a control.

## Time to `result.specs`

Seconds, **cold / identical repeat** in separate fresh Python processes.
HPC100 is all 100 [baseline roots](share/spack/qa/pubgrub/baseline.py)
in order. Ratio = **stock wall / selected wall**; pair ratios divide sums.
Calculations precede rounding.

| Input | Factory | Startup | API | Wall | Ratio | Pair wall (ratio) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `m4+sigsegv` | clingo | 1.109 / 1.151 | 18.302 / 4.485 | 19.410 / 5.636 | 1 / 1 | 25.046 (1) |
| | maxsat | 1.055 / 1.044 | 7.176 / 1.202 | 8.231 / 2.246 | 2.358 / 2.509 | 10.478 (2.390) |
| | clingo-incremental | 1.121 / 1.151 | 19.023 / 4.171 | 20.144 / 5.322 | 0.964 / 1.059 | 25.466 (0.984) |
| HPC100 | clingo | 1.061 / 1.036 | 41.968 / 10.111 | 43.029 / 11.147 | 1 / 1 | 54.176 (1) |
| | maxsat | 1.074 / 1.009 | 22.367 / 17.301 | 23.441 / 18.310 | 1.836 / 0.609 | 41.751 (1.298) |
| | clingo-incremental | 1.028 / 1.054 | 43.226 / 9.950 | 44.254 / 11.005 | 0.972 / 1.013 | 55.258 (0.980) |

Parent launch to child answer on the monotonic clock. Startup ends
before parsing; API includes parsing, compiler check, `create_solver`,
`solve_with_stats`, guards, worker, reconstruction and validation. Selected
components below, not additive. Incremental defers inner solver creation.

| Input | Factory | Compiler check | `create_solver` | ASP setup | Cache check | Cold ground / solve |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| M4 | clingo | 6.281 / 0.384 | 0.785 / 0.473 | 2.760 / 3.414 | 0.026 / 0.042 | 3.986 / 3.570 |
| | maxsat | 6.213 / 0.448 | 0.791 / 0.567 | — | — | — |
| | clingo-incremental | 6.202 / 0.392 | 0.004 / 0.004 | 2.865 / 3.137 | 0.026 / 0.038 | 4.107 / 3.827 |
| HPC100 | clingo | 6.227 / 0.413 | 0.764 / 0.440 | 5.602 / 6.521 | 0.063 / 0.593 | 8.752 / 15.641 |
| | maxsat | 6.120 / 0.382 | 0.760 / 0.453 | — | — | — |
| | clingo-incremental | 6.109 / 0.383 | 0.007 / 0.004 | 5.892 / 6.312 | 0.064 / 0.558 | 8.714 / 16.289 |

## Observed routes and parity

**Clingo.** Actual miss → search → store, then hit in separate stock and
incremental namespaces (`5pxlqbofab…` M4, `qyqmis665l…` HPC100). Both
incremental misses took `fresh` for `multi-member one_of requirement`
(checks 0.092 and 0.274 s); repeats took `cache`. One ordinary control
per miss; no supplied or retained session. Hits reconstructed from the
unchanged entry with no control, ground, search or callbacks. Matched
key inputs, all ordered callbacks (3 / 8 by workload), winning costs,
criteria, search counters and serialized answers across clingo paths and
against [P3.60](dev-log-p360-shipped.md).

**MaxSAT.** Four native answers, each with a distinct verified release
worker, no retry or answer-cache access. Expansion and stream I/O are
inside `maxsat`; encode + optimize is inside I/O. Validation is separate.

| Input | `maxsat` | Expansion | Stream I/O | Encode + optimize | Validate | IPC bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| M4 | 0.159 / 0.168 | 0.012 / 0.018 | 0.002 / 0.003 | 0.001 / 0.002 | 0.001 / 0.001 | 14,086 / 14,095 |
| HPC100 | 15.426 / 16.389 | 5.931 / 5.757 | 4.288 / 4.610 | 3.870 / 4.168 | 0.048 / 0.055 | 11,208,565 / 11,208,598 |

Cold and repeat matched on raw requests, epochs, replies excluding clocks
and peak RSS, ordered choices, costs, solved indices and reasons. SHA-256
prefixes identify bytes compared directly.

* M4: 5 requests, 0 restarts, 5,652 bytes (`73812f58411ed43c`), 84 SAT calls.
* HPC100: **34 requests, 12 restarts**, 9,822,707 bytes (`0cd34d44e6b49c91`),
  2,700 SAT calls. Frames per epoch: `0,0,1,0,0,1,2,2,3,1,3,3,18`.
  This reproduces [P3.63](dev-log-maxsat.md#p363---rebuild-known-cycle-cuts-from-current-edges)
  under shipped settings. P3.60 had 48 requests, 12 restarts and 3,376
  calls. Request bytes changed; choices and costs formed an ordered
  subsequence in each prior epoch. Final choices, costs and reasons matched.

**Graphs and reuse.** All six results per input also reproduced P3.60
byte for byte: ordered inputs and root hashes, complete DAGs, every
`to_node_dict()`, typed variants, compiler flags, edge types and virtuals.
Checked root mapping, satisfaction and exact closure.

| Input | Root hash or ordered-list digest | Nodes / edges | Variants: bool / string / list | Payload digest |
| --- | --- | ---: | ---: | --- |
| M4 (`sigsegv=true`) | `5gxbsefa7amjkmtheyh36cgyjy2bs5lh` | 9 / 29 | 13 / 10 / 3 | `b3aae494f9aaee16` |
| HPC100 | `4893e642ef9b80bb` | 395 / 3,102 | 1,197 / 607 / 72 | `c4e24f3736b23ff0` |

One selector call in each of **14** requests, identical seven externals
(`a803ab39edfaf985`). Successful DAGs and clingo hash choices used external
GCC 14.2.0 and glibc 2.39. No eligible or reused installed artifacts;
native `reused_hashes` empty.

## HPC100 conflict — MaxSAT only

Changed only root 0 to `hdf5~mpi`. Two more fresh `bin/spack python`
processes at [P3.62's exception boundary](dev-log-p362-clingo-failure.md#reproduction-boundary),
through catching `UnsatisfiableSpecError`, not CLI display or exit.

| Request | Startup | Compiler check | Factory | Solve to catch | API wall | API CPU | Launch to catch | Peak MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Cold | 1.177 | 5.270 | 0.763 | 0.396 | 6.430 | 5.989 | **7.607** | 291 |
| Repeat | 1.141 | 0.313 | 0.427 | 0.527 | 1.267 | 1.265 | **2.408** | 80 |

Both returned `proven_conflict` before search. Verified the explicit
`hdf5~mpi` and `netcdf-c+mpi` roots, the latter's active `+mpi` build/link
edge requiring `hdf5+mpi`, and the contradictory Boolean values. Same
214-byte exception text and attributes, `printed=False`. Zero worker
starts, frames, restarts, cache reads/writes for answers or clingo retries.
Repeat read three recipe indexes and avoided six compiler probes; it
did not retrieve a stored failure.

**Nonconcurrent** P3.62 stock at `3a732b51b9ad`: 42.089 / 37.419 s to
catch (historical stock / current MaxSAT: 5.533 / 15.538). Same primary
cause, not diagnostic parity: stock printed six errors and additional
paths; native proved one conflict. No speed claim for unequal reporting.

## Controls and limits

Used [P3.60's protocol and order](dev-log-p360-shipped.md#reproduction-and-limits)
with private, ignored worktree directories. Ubuntu 24.04 Zen 2, CPython 3.12.3,
seed 0, no bytecode writes, legacy clingo 5.5.0, builtin `9bf2c8fb3753`,
`packages.yaml` `40f15611c6ac8049`, existing main release worker
`17e55e8c01a91a5f`. Verified module paths and effective shipped settings
except solver choice: unified, reuse and cache on, minimal duplicates,
timeout 0. Each offline pair started with a private empty store and caches;
only its repeat shared the home. No bootstrap, downloads or installs.

Separate `flock -x -w 1800` on `p342-measure.lock` per pair, nice 15;
240 s per success child, P3.62 limits for the conflict (180 s per child,
420 s per pair). All children exited 0 with empty output, no retries,
timeouts or exclusions. Excluded fixture prep, lock wait, post-answer QA,
evidence export and shutdown. One instrumented observation per condition
on a shared host, no page-cache flush. No variance or hit-rate estimate,
proof of global optimality or isolated timing effect of either change.
