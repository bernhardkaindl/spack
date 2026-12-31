# End-to-end waits on the stock review stack — clingo 5.5.0

2026-12-31 · `solver/stock-waits` · Compared clean, detached upstream
`c43c00b73ec7` with the six changes through `aeaa4854de88` (trace support,
version ranges, compiler and variant setup, running best model and indexed
diagnosis). Both ran Spack's `asp.Solver` directly, with tracing off and
the same **LEGACY 5.5.0** binding. The documentation branch was not tested
as either implementation. This is not a comparison across clingo versions.

**Same answers and diagnostics; mixed waits.** Both stack runs finished
the conflict sooner, but both took longer on cold HPC100. M4 cold and
HPC100 repeat changed direction. With one matched upstream sample and two
stack samples on a shared host, these waits do not establish a general
speedup or identify the cause of a slowdown.

## Time to specs or printed exception

Run order: **A** stack, **B** fresh upstream, **C** stack. Each used the
same winner-only observer. Seconds except peak RSS; CPU is API CPU.
Setup, ground and primary solve (including callbacks) are selected
components of API time, not an exhaustive breakdown.

| Request | Run | Wall | API | CPU | ASP setup | Ground | Solve | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| M4 cold | A | 18.560 | 18.170 | 17.772 | 2.591 | 3.911 | 4.240 | 1,382,508 |
| | B | 17.825 | 17.434 | 17.068 | 2.999 | 3.719 | 3.368 | 1,405,564 |
| | C | 17.553 | 17.162 | 16.820 | 2.810 | 3.691 | 3.358 | 1,407,788 |
| M4 repeat | A | 4.492 | 4.093 | 4.089 | 3.032 | — | — | 189,508 |
| | B | 4.604 | 4.198 | 4.195 | 3.271 | — | — | 188,520 |
| | C | 4.194 | 3.745 | 3.744 | 2.847 | — | — | 189,548 |
| HPC100 cold | A | 43.023 | 42.597 | 42.205 | 5.330 | 9.042 | 16.971 | 2,256,448 |
| | B | 40.652 | 40.275 | 39.808 | 6.116 | 7.845 | 15.831 | 2,295,716 |
| | C | 45.965 | 45.462 | 44.769 | 6.245 | 9.586 | 17.531 | 2,294,024 |
| HPC100 repeat | A | 9.837 | 9.452 | 9.410 | 6.229 | — | — | 349,760 |
| | B | 10.644 | 10.304 | 10.072 | 7.042 | — | — | 348,796 |
| | C | 13.133 | 12.710 | 12.403 | 7.855 | — | — | 349,984 |
| MPI conflict | A | 44.804 | 44.382 | 43.872 | 5.277 | 8.734 | 18.148 | 2,256,864 |
| | B | 49.062 | 48.715 | 48.234 | 6.755 | 8.283 | 16.535 | 2,306,264 |
| | C | 42.000 | 41.521 | 41.135 | 5.453 | 7.835 | 15.826 | 2,321,132 |

* **HPC100:** A and C took 2.371 and 5.312 s longer than B cold. Both
  grounding and primary solve took longer despite identical inputs and
  search counts. Repeat wall changed by −0.807 and +2.489 s. Cold plus
  repeat totaled **52.860 / 51.296 / 59.097 s** (A/B/C, before rounding).
* **M4:** setup took less time in both stack runs, but A spent longer in
  primary solve. Repeat wall was 0.112 and 0.409 s lower. Cold plus repeat
  totaled **23.053 / 22.429 / 21.747 s**.
* **Conflict:** the first error print returned at **40.890 / 40.681 /
  38.275 s** from launch. Only the wait after that first print was
  consistently shorter: **3.914 / 8.381 / 3.725 s** to the exception.
  The overlapping interval from error-handler
  construction to catch was 4.015 / 8.547 / 3.826 s; it includes secondary
  solving, not just formatting.

## What matched

Both stack runs passed strict comparison against B on all five requests:

* Identical ordered requests, settings, inventory and selections, raw and
  sorted ASP, five rule files in order, cache-key bytes, digests and
  cache routes. The primary control reported `tweety`, `domain,0`,
  `usc,oll`, `opt` throughout. All primary searches exhausted; all 37
  costs matched their lower bounds. Full primary and secondary statistics
  and decoded cache entries matched after excluding only `summary.times`
  in the statistics.
* Identical callback counts, ordered costs and symbol counts, and byte-exact
  ordered winners (zero-based indices 2, 7, 7). Stock retained 3, 8 and 8
  model lists until selection. The stack kept one running best between
  callbacks, in addition to the current candidate during comparison.
  The observer did not pin losers: it exported only each winner after the
  timed boundary. Losing symbol contents were **not** compared. The
  conflict callbacks still processed 4,832,073 symbols in total. Peak
  conflict RSS moved in both directions.
* Identical serialized answers, criteria, ordered root hashes, node
  dictionaries, typed variants, compiler flags, dependency types and
  virtuals. Verified graph closure, input mapping and satisfaction.

| Cold input | Raw / sorted ASP bytes | Models | Winning symbols | Choices / conflicts | Nodes / edges (virtual) |
| --- | ---: | ---: | ---: | ---: | ---: |
| M4 | 14,128,704 / 14,081,030 | 3 | 299 | 224 / 14 | 9 / 29 (12) |
| HPC100 | 33,014,549 / 32,908,618 | 8 | 19,965 | 58,955 / 285 | 395 / 3,102 (649) |
| MPI conflict | 33,014,551 / 32,908,620 | 8 | 609,132 | 60,665 / 274 | — |

* Successful cold requests missed, solved and stored; repeats hit the same
  entries without importing clingo, creating a control or invoking a
  callback. The model counts on hits belong to the cold solves. No
  stdout or stderr. Both selected GCC 14.2.0 and glibc 2.39 from seven
  configured externals.
* The conflict was a native optimum with a Spack error, not native UNSAT.
  It missed and never stored or built a DAG. Its winner had 589,163 hidden
  diagnostic symbols. The plain second control returned one ordered model
  (44,645 reasons, 56,964 cause edges, six errors). That ordered diagnostic
  model and its rules matched byte for byte, as did all ten
  cause trees, both report passes (one preview, six final), stdout/stderr
  (0/1,950 bytes) and the complete `UnsatisfiableSpecError` including
  its 1,861-byte text, arguments and `printed=True`.

The first stack run also matched the [earlier stock capture](dev-log-stock-measurements.md)
on the shared proof data. We verified its seal before and after comparison.
Its extra data were nonwinning symbol sequences and their predicate and
hidden-symbol counts in the three cold manifests. That observer kept
every callback list alive. Its startup took 0.930–1.066 s versus
0.340–0.503 s here. It is not a matched timing or memory control.

## What was timed

* Ubuntu 24.04.5 x86-64, `zen2`, separate CPython 3.12.3 `-Bs` processes,
  hash seed 0. All 15 exited 0 including the expected conflict catches.
  Preexisting bytecode was not cleared (427 files on the stack, 278 on
  upstream; both had `asp` bytecode). Each workload
  started with a private empty store and caches. Only the repeat reused
  that workload's home. Cold refers to Spack state, not OS page caches.
* `m4+sigsegv`, then the 100 ordered [HPC100 roots](share/spack/qa/pubgrub/baseline.py),
  then a cold conflict changing only root zero from `hdf5+mpi` to
  `hdf5~mpi` against `netcdf-c+mpi`. Local builtin `9bf2c8fb3753`,
  packages fixture SHA-256 prefix `40f15611c6ac8049`. Unified solve,
  reuse and answer cache on; minimal duplicates, solver timeout 0. No
  network, bootstrap, active environment, installed specs or upstreams.
* Wall starts at process launch. API starts before parsing and includes
  compiler checks, solver construction, `solve_with_stats` and obtaining
  the specs or catching the printed exception. API CPU uses process time.
  Peak RSS is the process high-water mark through that same answer boundary.
  Local `sys.monitoring` return hooks were installed during startup,
  before API timing; event handling is included. Lock wait, post-answer
  verification, proof export and teardown are outside both timings.
* The shared `p342-measure.lock` serialized each cold/repeat pair and the
  singleton conflict. Nice 15, 4 GiB address space, no core dumps, 235 s
  per child with a 4 s kill grace. Private runs and captures only.

### Binding check

The first preflight rejected the bootstrap installation's native library
outside `site-packages`, before launching any workload. A private copy of
the harness changed **only** that legacy check: the actual mapped clingo
objects had to be exactly the fixture's Python extension (SHA-256 prefix
`1986379cf68fa121`) and its same-prefix `lib64/libclingo.so.4.0` (resolved
path and SHA-256
`1aae65fc1f32643465422d4133e348009e9cb2a9409f647505e3c413e4abb17e`).
We held the private runner and audit scripts fixed across A/B/C. This
comparison did not change the shared harness or sealed reference.

## Follow-up: untraced CLI waits with warm indexes and no answer cache

2026-12-31 · **U** = unmodified `c43c00b73ec7`; **S** = combined
pre-buffer stack `21aa83b84497`, not the earlier A/C tip. Same LEGACY
clingo 5.5.0, builtin, packages and ordered HPC100 inputs as above.

**The shorter wait after the conflict preview carried over; the HPC100
slowdown did not repeat consistently.** With upstream first, successful
HPC100 took 0.216 s longer on the stack. With the order reversed it took
0.962 s less. Conflict wall time fell by 4.900 and 4.933 s respectively,
including **4.338 s less after the preview in each pair**. Deltas use
unrounded times. Two pairs per workload do not establish a general
speedup, and this warm CLI test cannot rule out a cold-start regression.

Rows in launch order. Seconds except peak RSS. Preview is elapsed time
to receipt of the complete initial error and “Analyzing the cause” line
on the launcher's stderr pipe. The remaining wait includes diagnosis,
output and teardown; it is not an internal solver timer.

| Pair | Run | Wall to exit | CPU | Peak KiB | To preview | Preview to exit |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| HPC100 U→S | U | 36.585 | 36.539 | 2,114,028 | — | — |
| | S | 36.801 | 36.771 | 2,112,780 | — | — |
| Conflict U→S | U | 42.928 | 42.835 | 2,146,552 | 34.445 | 8.483 |
| | S | 38.029 | 37.854 | 2,119,380 | 33.884 | 4.145 |
| HPC100 S→U | S | 34.958 | 34.917 | 2,115,568 | — | — |
| | U | 35.921 | 35.888 | 2,114,404 | — | — |
| Conflict S→U | S | 37.662 | 37.502 | 2,119,896 | 33.566 | 4.096 |
| | U | 42.595 | 42.530 | 2,151,312 | 34.161 | 8.434 |

**Parity.** All four successes exited 0 with empty stderr and identical
8,085,269-byte JSON stdout. Checked all 100 ordered root hashes against
the upstream API result, per-root traversal closure, 5,057 printed node
occurrences, 395 distinct node dictionaries, 3,102 edges (649 virtual)
and typed variants (1,197 booleans, 607 strings, 72 lists). All four
`hdf5~mpi` conflicts exited 1 with empty stdout and identical 1,950-byte
stderr matching upstream's preview and five additions, including the
`netcdf-c+mpi` cause chain. Compared every raw stream without filtering.
This checks visible results, not internal callback or search counts.

**Protocol.** Each launch used the checkout's `bin/spack` with
`--color=never -c bootstrap:enable:false`,
`-c concretizer:concretization_cache:enable:false`, then `solve -j` and
the 100 roots. No tracing, solver timers, injected code or in-process
observers. Separate, untimed preflights confirmed matching
effective settings, expected module origins and both pinned clingo objects.
Fresh CPython 3.12.3 per arm, hash seed 0, user site off, bytecode writes
disabled and `PYTHONPYCACHEPREFIX` pointed at an absent private path to
avoid reading checkout bytecode.

One untimed upstream `zlib` solve warmed the shared private compiler,
provider, patch and tag caches. Their contents and mtimes stayed fixed;
only the empty binary index's mtime changed. No answer-cache entries.
One exclusive `p342-measure.lock` per pair with the same nice level and
limits as above. The parent measured monotonic launch-to-exit wall time
and collected child user plus system CPU and peak RSS via `getrusage`
in a fresh launcher for each command. Lock waits, preflights and parity
checks were outside the timings. Exactly eight measured commands, no retries.

## Follow-up: clingo 5.5.0 versus corrected 6 on the same retained stack

2026-12-31 · Both arms ran clean Spack `f6a31e1c6433`. **Legacy 5.5.0
finished sooner in all six pairs.** Corrected 6 used less peak memory
in every pair and shortened the wait *after* the MPI conflict preview,
but users waited longer for that preview and for the command to exit.
These are two pairs per workload on a shared host, not a general ranking.

### Launch to exit

Order indicates which binding ran first. Times are seconds, with 5.5
always listed first in the value columns. The ratio is **5.5 time /
fixed-6 time** from unrounded measurements; below 1 means 5.5 was faster.
CPU and peak RSS are external child measurements as above.

| Request | Order | 5.5 wall | Fixed 6 wall | Ratio | CPU (5.5 / 6) | Peak KiB (5.5 / 6) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `m4+sigsegv` | 5→6 | 13.943 | 14.540 | 0.9589 | 13.895 / 14.535 | 1,204,184 / 1,083,496 |
| HPC100 | 5→6 | 38.620 | 42.135 | 0.9166 | 38.525 / 42.107 | 2,116,420 / 1,977,804 |
| MPI conflict | 5→6 | 38.940 | 40.682 | 0.9572 | 38.686 / 40.592 | 2,115,856 / 1,977,824 |
| `m4+sigsegv` | 6→5 | 13.085 | 14.685 | 0.8910 | 13.083 / 14.479 | 1,200,716 / 1,082,284 |
| HPC100 | 6→5 | 36.264 | 41.569 | 0.8724 | 36.224 / 41.429 | 2,115,196 / 1,977,832 |
| MPI conflict | 6→5 | 39.535 | 42.221 | 0.9364 | 39.441 / 42.141 | 2,115,240 / 1,977,716 |

Ratios of mean wall times: **0.9248** for M4 (13.514 / 14.613 s),
**0.8946** for HPC100 (37.442 / 41.852 s) and **0.9466** for the
conflict (39.237 / 41.452 s).

### Conflict preview to exit

Same external stderr receipt boundary as above. On average, fixed 6
reached the preview 4.485 s later and then took 2.271 s less to exit,
leaving 2.214 s more total wait.

| Order | To preview (5.5 / 6) | Ratio | After preview (5.5 / 6) | Ratio |
| --- | ---: | ---: | ---: | ---: |
| 5→6 | 34.264 / 38.556 | 0.8887 | 4.675 / 2.127 | 2.1985 |
| 6→5 | 35.253 / 39.933 | 0.8828 | 4.282 / 2.288 | 1.8712 |
| Mean | 34.759 / 39.244 | 0.8857 | 4.478 / 2.207 | 2.0289 |

### Output and controls

* Checked all 24 raw streams and 12 exit codes. The eight successes exited
  0 with empty stderr. Ordered JSON stdout matched byte for byte per
  workload: 10,405 bytes for M4 and 8,085,269 for HPC100. Checked ordered
  root hashes, node records, graph closure, flags, dependency types,
  virtuals and typed variants against the upstream API graphs. M4 had
  9 nodes and 29 edges, HPC100 had 395 and 3,102.
* **Conflict stderr was not byte-identical across bindings.** All four
  conflicts exited 1 with empty stdout and a 1,950-byte report, identical
  within each binding. Both fixed-6 runs reproduced the difference in
  `dev-log-stock-warm-cli.md` at `6ffd06407ace`: in explanation 5,
  `required because netcdf-c+mpi requested explicitly` moved from line 25
  to 19, last to first among sibling causes. Every other byte matched.
  No lines were filtered or sorted.
* Only `PYTHONPATH` changed between arms. Separate preflights checked
  the actual modules, mapped objects, versions and effective settings.
  Fixed 6.0.0 used clingo `5f6132db2438` with clasp `6563e046f523`;
  checked build IDs and SHA-256 (prefixes `0ac5678463c21c22` for the
  extension and `880cb353a8ba78df` for `libclingo.so`), not just the
  version string. Legacy used the pinned 5.5.0 objects above.
* Same `solve -j` launcher, fixture, per-pair lock and resource limits.
  One excluded legacy `zlib` warm-up. Compiler and recipe indexes kept
  their hashes and mtimes. Each run used a fresh source-only CPython
  3.12.3 process with no bootstrap, answer cache, trace, solver timers
  or in-process observers. No retries.
