# Stock clingo baseline — upstream/develop

2026-12-31 · `solver/stock-measurements` · Measured the clean, detached
**`c43c00b73ec7c206de6431e53f580432577363f9`** checkout, not the
documentation branch (`135eea9d0b58`). The Spack revision is fixed
throughout. The first measurement uses clingo **5.5.0 LEGACY**; the
[clingo 6 comparison](#clingo-6-comparison) reuses those observations.

Both successful repeats hit the answer cache without importing clingo.
They still spent **3.229 s** (M4) and **6.616 s** (HPC100) in ASP setup,
78.7% and 66.9% of repeat API time. The single cold conflict took
**49.367 s** to report and raise; it did not populate the answer cache.

## Time to answer or exception

Seconds except peak RSS. Each row is a distinct process. Wall starts at
parent launch; startup ends just before parsing. API includes parsing,
`ensure_compilers_in_configuration()`, `asp.Solver(context=ctx)`,
`solve_with_stats(specs)` and access to `result.specs`, or catching the
printed `UnsatisfiableSpecError`. Process CPU includes startup; API CPU
does not. Both use `process_time()`. RSS is the process high-water mark
through that boundary (`getrusage(RUSAGE_SELF)`), not a sum over children.

| Input | Request | Startup | API | Wall | API CPU | Process CPU | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `m4+sigsegv` | cold | 0.972 | 18.559 | 19.532 | 18.013 | 18.975 | 1,404,300 |
| | repeat | 0.930 | 4.106 | 5.036 | 4.104 | 5.024 | 189,076 |
| HPC100 | cold | 0.993 | 44.728 | 45.722 | 43.828 | 44.811 | 2,295,928 |
| | repeat | 1.016 | 9.885 | 10.901 | 9.882 | 10.887 | 348,308 |
| HPC100 conflict | cold | 1.066 | 48.301 | 49.367 | 47.738 | 48.791 | 2,275,504 |

Cold plus repeat wall: **24.567 s** and **56.623 s**, respectively,
before rounding individual rows. Selected wall-time components below
are not a full accounting. `Solve` includes the primary callbacks,
not error diagnosis. `Build` is the driver's `construct_specs` timer.

| Input | Compilers | Constructor | ASP setup | Order | Cache check | Load | Ground | Solve | Build |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| M4 cold | 6.382 | 0.745 | 3.019 | 0.050 | 0.025 | 0.672 | 3.896 | 3.642 | 0.002 |
| M4 repeat | 0.332 | 0.388 | 3.229 | 0.054 | 0.034 | — | — | — | 0.001 |
| HPC100 cold | 5.877 | 0.888 | 6.129 | 0.116 | 0.060 | 1.495 | 8.279 | 18.426 | 0.126 |
| HPC100 repeat | 0.334 | 0.422 | 6.616 | 0.123 | 0.544 | — | — | — | 0.079 |
| Conflict cold | 5.978 | 0.740 | 5.717 | 0.119 | 0.060 | 1.555 | 8.626 | 16.982 | — |

## Observed results

* M4 and HPC100: one miss, primary search and store each, then a hit on
  the unchanged `concretization/v2` entry (key prefixes `5pxlqbofab` and
  `qyqmis665l`). The hits reconstructed specs with no control, grounding
  or callbacks. Cached model counts and search statistics describe the
  original solves. Both streams were empty.
* Compared each repeat byte for byte with its cold result: raw and sorted
  ASP, five control files in load order, full cache input, serialized
  answer, criteria, ordered roots, node dictionaries, typed variants,
  compiler flags, dependency types and virtuals. Checked satisfaction,
  input mapping and exact graph closure. Counts below are for the cold
  searches. Graph identifiers are SHA-256 prefixes of canonical JSON.

| Input | Sorted ASP bytes | Models | Winning symbols | Choices / conflicts | Nodes / edges (with virtuals) | Graph |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| M4 | 14,081,030 | 3 | 299 | 224 / 14 | 9 / 29 (12) | `b3aae494f9aaee16` |
| HPC100 | 32,908,618 | 8 | 19,965 | 58,955 / 285 | 395 / 3,102 (649) | `c4e24f3736b23ff0` |
| Conflict | 32,908,620 | 8 | 609,132 | 60,665 / 274 | — | — |

All three primary searches finished exhausted with one reported optimum
and 37 costs equal to the lower bounds. Nonzero costs by zero-based index:

* M4: `14:5 26:7 30:4 32:1 33:4 36:42`.
* HPC100: `2:6 3:20 7:2 11:41 14:391 15:1 16:2 26:7 30:4 32:1 33:4 36:1690`.
* Conflict: same as HPC100 plus `0:1000`. **Native SAT, Spack conflict**:
  `hdf5~mpi` contradicts the requirement for `hdf5+mpi` from `netcdf-c+mpi`.
  Miss (`25ngkhbyif`), no store, no DAG. First report at 41.108 s from
  launch. Of 4,832,073 symbols over eight callbacks, the winning model
  included 589,163 hidden diagnostic symbols. The secondary solve
  produced one model, 44,645 reasons, 56,964 cause edges and six errors.
  One preview and five additions; stdout/stderr 0/1,950 bytes, exception
  text 1,861 bytes, `printed=True`.

## Reproduction and limits

* Run in table order. HPC100 uses all 100 ordered
  [baseline roots](share/spack/qa/pubgrub/baseline.py) from `135eea9d0b58`;
  only the conflict replaces root zero with `hdf5~mpi`. No experimental
  solver code, factory or worker. Direct CPython 3.12.3 `-Bs`, `PYTHONHASHSEED=0`,
  cached clingo **5.5.0 LEGACY** ahead of the measured tree's `lib/spack`
  on the Python path. Verified module origins. Ubuntu 24.04.5, x86-64,
  Spack target `zen2`, local builtin `9bf2c8fb37535a40d59fc22394c0647becf7ab04`.
* Private empty store and caches per workload; only its repeat shares
  the home. Identical `packages.yaml` (SHA-256 prefix `40f15611c6ac8049`),
  seven external candidates, external GCC 14.2.0 and glibc 2.39 chosen,
  no installed artifacts. Shipped unified solve, reuse and answer cache
  enabled, minimal duplicates, solver timeout 0. No active environment,
  upstreams, mirrors, network, bootstrap, downloads or installs.
* Separate exclusive `flock -x -w 1800` on `p342-measure.lock` per pair
  and once for the singleton conflict. Nice 15, 4 GiB address space,
  core dumps off, 235 s per child with 4 s kill grace. All five harness
  processes exited 0, including the expected exception catch. No retries.
* Local `sys.monitoring` return events retained the callback lists Spack
  already built, including true diagnostic atoms on error models, not all
  internal clingo atoms. No second symbol extraction during search. This
  extends list lifetimes and is not a test of earlier model release.
  Saved ordered callbacks and costs, secondary symbols, messages, exception
  attributes, streams and graph evidence privately. Excluded fixture prep,
  lock wait, post-answer verification, export and shutdown. One observation
  per condition on a shared host, no page-cache flush or variance estimate.

## Clingo 6 comparison

**Same concrete graphs and winning costs; different searches and
diagnostic ordering.** Cold HPC100 API times were 44.728 / 44.636 /
44.678 s (legacy / post93 / fixed). The conflict took 48.301 / 51.725 /
57.360 s of API time. This is not enough evidence to rank the builds.

The two additional arms use the same stock Spack code and the same
`asp.Solver` entry point. **Post93 predates the regression; it is not
the fixed build.** This compares complete builds, not the isolated effect
of one clasp change. No affected wheel or revised Spack code was tested.

| Arm | Distribution metadata | Native version | Identification |
| --- | --- | --- | --- |
| Legacy | cached extension | 5.5.0 | LEGACY, original measurements above |
| Post93 | `6.0.0.post93` | 6.0.0 | TestPyPI pin from the measured revision's `unit_tests.yaml` |
| Fixed | `6.0.0` | 6.0.0 | Release clingo `5f6132db24381fcda55119539709ee7d6782adf6` with clasp `6563e046f52319db57576aab4f57e00f85bf9bfd` |

For each V6 miss verified the imported extension, `importlib.metadata.version("clingo")`,
`clingo.core.version()` and both mapped objects. SHA-256 prefixes for
`clingo.abi3.so` / `libclingo.so`: `62800ea2c577` / `1710cc9daf75`
(post93), `0ac5678463c2` / `880cb353a8ba` (fixed). Confirmed the two
source pins and loaded the smoke-tested build via its own RUNPATH.
Neither V6 arm exposed the legacy binding.

Kept the same limits, lock, request order and timing boundaries. Each
arm and workload started with a separate empty home, cache and store.
`-B` prevents bytecode **writes**, not reads: the legacy checkout began
without Spack bytecode; by the V6 runs it had 278 ignored CPython 3.12
cache files. Their code objects matched fresh compilation of the sources.
Do **not** attribute the shorter startup to clingo. Compare API and
phase times separately; these are still unreplicated shared-host samples.

The V6 observer counted each callback without extracting more symbols.
It kept the small successful lists and recovered the stock conflict
lists from the caught traceback, rather than pinning additional losing
models. All ordered callback lists were available for export after timing.
All 15 measured children exited 0, including the three expected exception
catches. None needed a retry or hit a time or memory limit. The longest
child including export and shutdown took 68.592 s, excluding lock wait.

### Fresh processes

Seconds, **cold / identical repeat**. The conflict has one cold request
per arm. Every successful cold request missed, ran native clingo and
stored an answer. Every repeat hit its own unchanged entry, rebuilt
specs, and ran **no** clingo import, control or search. A repeat is not
a second measurement of native performance.

| Arm | Input | Startup | API | Wall | API CPU | Process CPU | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Post93 | M4 | 0.344 / 0.368 | 18.568 / 4.333 | 18.912 / 4.701 | 18.174 / 4.295 | 18.508 / 4.653 | 1,293,140 / 188,188 |
| Fixed | M4 | 0.352 / 0.340 | 17.974 / 4.150 | 18.326 / 4.490 | 17.661 / 4.149 | 18.001 / 4.479 | 1,284,752 / 188,864 |
| Post93 | HPC100 | 0.335 / 0.342 | 44.636 / 10.075 | 44.971 / 10.418 | 44.035 / 10.017 | 44.359 / 10.350 | 2,195,184 / 348,708 |
| Fixed | HPC100 | 0.343 / 0.336 | 44.678 / 10.378 | 45.022 / 10.715 | 44.184 / 10.328 | 44.517 / 10.653 | 2,190,460 / 348,872 |
| Post93 | Conflict | 0.390 | 51.725 | 52.115 | 51.181 | 51.553 | 2,240,636 |
| Fixed | Conflict | 0.342 | 57.360 | 57.702 | 56.144 | 56.475 | 2,241,304 |

Load, ground and solve appear only on misses. Dashes mean no spec build.

| Arm | Input | Compilers | Constructor | ASP setup | Order | Cache check | Load | Ground | Solve | Build |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Post93 | M4 | 5.995 / 0.349 | 0.679 / 0.416 | 2.994 / 3.410 | 0.049 / 0.053 | 0.025 / 0.035 | 0.378 | 4.000 | 4.339 | 0.001 / 0.001 |
| Fixed | M4 | 5.643 / 0.341 | 0.646 / 0.390 | 3.003 / 3.250 | 0.050 / 0.053 | 0.027 / 0.039 | 0.381 | 3.753 | 4.363 | 0.001 / 0.002 |
| Post93 | HPC100 | 5.970 / 0.346 | 0.684 / 0.413 | 6.340 / 6.788 | 0.120 / 0.123 | 0.066 / 0.541 | 0.836 | 7.487 | 20.758 | 0.081 / 0.076 |
| Fixed | HPC100 | 5.700 / 0.443 | 0.767 / 0.403 | 6.289 / 6.791 | 0.124 / 0.134 | 0.062 / 0.593 | 0.912 | 7.703 | 20.583 | 0.080 / 0.084 |
| Post93 | Conflict | 5.789 | 0.684 | 6.305 | 0.114 | 0.060 | 0.851 | 7.673 | 21.033 | — |
| Fixed | Conflict | 6.672 | 0.914 | 8.510 | 0.132 | 0.062 | 0.982 | 8.976 | 21.180 | — |

### Inputs and optimization

Compared bytes, not just lengths or digests. For each workload, raw
and sorted primary ASP, the five ordered rule files, full key input,
effective settings and external inventory matched across **all** requests.
Cache keys were identical across bindings, but entries were never shared.
Models below are native enumerations on misses, in legacy / post93 /
fixed order; each search column gives choices / conflicts.

| Input | Raw / sorted ASP bytes | Models | Legacy | Post93 | Fixed |
| --- | ---: | ---: | ---: | ---: | ---: |
| M4 | 14,128,704 / 14,081,030 | 3 / 3 / 3 | 224 / 14 | 166 / 7 | 166 / 7 |
| HPC100 | 33,014,549 / 32,908,618 | 8 / 9 / 10 | 58,955 / 285 | 110,086 / 251 | 115,421 / 245 |
| Conflict | 33,014,551 / 32,908,620 | 8 / 10 / 10 | 60,665 / 274 | 112,310 / 246 | 110,604 / 248 |

All nine primary searches reported exhausted and one optimal model.
Each 37-element winning cost vector matched its legacy counterpart above.
The sequence of callback costs matched only for M4. The native
`summary.lower` statistics were **not** equivalent: both V6 builds
reported zero where the winning cost was positive at indices
`30,32,33,36` on M4 and `15,30,32,33` on HPC100 and its conflict.
This compares reported objectives, not independent proofs of optimality.

### Successful answers across all three arms

**No DAG or typed variant changes.** All six results per workload
matched byte for byte on ordered roots, the complete graph including
edge masks and virtuals, `to_node_dict()` and compiler flags. M4 had
13 Boolean, 10 string and 3 list-valued variants; HPC100 had 1,197,
607 and 72. Both `py-wheel` versions (`0.37.1` and `0.48.0`) matched
individually. All 36 ordered criteria matched exactly. No stdout or
stderr on success.

The serialized `Answer` is a different comparison:

* M4: the 263 attributes matched as a multiset, not in legacy order.
  The two V6 answers matched byte for byte. Even so, the native symbol
  lists differed in order on all three callbacks between the V6 builds.
* HPC100: model counts were 8 / 9 / 10 (legacy / post93 / fixed).
  Of 19,929 attributes, only the virtual `jpeg` version changed in the
  multiset: `infinity` / `5` / `infinity`. Both `libtiff` and `py-pillow`
  still depended on `libjpeg-turbo@3.2.1` via `jpeg`.
* For both inputs, 12 of the 36 decoded `opt_priority` rows contained
  two quote characters on legacy versus an empty string on V6. The
  ordered native `opt_priority` symbols matched. This decoding difference
  did not change the reported criteria.

### Full HPC100 MPI conflict

Each arm missed, ran fresh primary and secondary controls, printed and
raised without storing an answer. No DAG. From launch, the first print
completed at **41.108 / 43.268 / 48.181 s**. The interval from the
return of `ErrorHandler.__init__` to the exception catch was
8.378 / 9.006 / 9.704 s. The longer fixed run also spent more time
in compiler checks, ASP setup and grounding, not just search.

* Each winning primary list had 609,132 symbols, including the same
  multiset of 589,163 hidden diagnostic symbols. The only multiset
  change was again virtual `jpeg`, here `5` / `infinity` / `infinity`.
* Each secondary solve returned one model. Spack received 101,615
  symbols on legacy and 666,101 on each V6 build. Comparing the diagnostic
  predicates separately, the 44,645 reasons and six errors matched in
  order. The 56,964 cause edges matched as a multiset; V6 reordered them
  relative to legacy. The two V6 secondary lists also differed in overall
  order, but all three diagnostic predicates matched in order between them.
* The V6 builds matched each other byte for byte on ordered reports,
  cause traversals, stdout, stderr and exception. Compared to legacy,
  one of ten traversals changed: in message five, the explicit
  `netcdf-c+mpi` request came **before** the transitive paths instead of
  after them. Every message retained the same lines with multiplicity.
  Thus stdout was always empty, but stderr (1,950 bytes) and printed
  exception text (1,861 bytes) were **not** byte-identical to legacy.

## Live fixed-clingo 6 display change — HPC100 MPI conflict

**The live report matched byte for byte.** Loading `error_messages.lp`
before adding the backend facts reduced the symbols returned to Python
from **666,101 to 101,615**. After the preview, the time to the exception
fell by **0.532 s** and **0.561 s** in the two pairs. Total wall time
moved in opposite directions, so these runs do not establish an
end-to-end speedup.

This separate comparison changes **Spack**, not clingo. Parent
`aeaa4854de88087243694e5ea4afd1a3533258e7` already indexes reasons and
causes in one pass. Display `adf3dab68a74d29284b0c19f44b975e3901da365`
loads the rules first so clingo 6 honors `#show` when inserting facts.
Both used the verified fixed build above (clingo `5f6132db2438`, clasp
`6563e046f523`), not post93. This is a live `asp.Solver` measurement,
not the unmodified upstream benchmark, a diagnostic replay or a warm CLI.

### Four cold requests in execution order

Seconds except peak RSS. First and total run from process launch to
the return of the first `tty.error` (257 stderr bytes) and the catch of
`UnsatisfiableSpecError`, respectively. After first is the interval
between them. API starts before parsing. CPU includes startup.

| Pair | Arm | Startup | First | After first | API | Total | CPU | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | Parent | 1.507 | 48.661 | 2.583 | 49.737 | 51.244 | 50.714 | 2,206,404 |
| 1 | Display | 1.458 | 48.150 | 2.051 | 48.743 | 50.201 | 49.841 | 2,192,348 |
| 2 | Display | 1.434 | 50.220 | 2.036 | 50.822 | 52.256 | 50.502 | 2,192,228 |
| 2 | Parent | 1.455 | 47.311 | 2.598 | 48.454 | 49.909 | 49.374 | 2,211,640 |

The change acts **after** the first message. Display reached it 0.511 s
earlier in pair 1 but 2.908 s later in pair 2. Display minus parent for
total wall was −1.043 s and +2.347 s, calculated before rounding.
Peak RSS through the catch was lower by 14,056 and 19,412 KiB. The
parent's high-water mark rose by 14,412 and 18,956 KiB after the preview;
neither display request exceeded its pre-diagnosis peak.

### Secondary work

Secondary spans the existing `clingo.diagnostic-facts` through
`clingo.diagnostic-format` markers: rules and facts, grounding, then
solve including Python symbol extraction. Format to catch includes
decoding, tree traversal, printing and raising. After-first CPU covers
the whole interval after the preview, including control creation.

| Pair | Arm | Rules + facts | Ground | Solve + symbols | Secondary | Format to catch | After-first CPU |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | Parent | 0.762 | 1.065 | 0.154 | 1.981 | 0.602 | 2.582 |
| 1 | Display | 0.605 | 1.104 | 0.074 | 1.783 | 0.268 | 2.051 |
| 2 | Display | 0.577 | 1.123 | 0.073 | 1.772 | 0.264 | 2.035 |
| 2 | Parent | 0.715 | 1.019 | 0.157 | 1.891 | 0.706 | 2.596 |

### Parity and controls

* All four had identical raw and sorted ASP (33,014,551 and 32,908,620
  bytes), five ordered primary rule files, full cache input, diagnostic
  rules, settings and external inventory. Each primary search returned
  ten models, one reported optimum and the same 37 costs. The complete
  ordered winner matched, including 589,163 hidden symbols out of 609,132.
* Each secondary solve produced one model. Filtering **without sorting**
  gave the same combined sequence: one `error`, 44,645 `condition_reason`,
  56,964 `condition_cause`, then five `error` symbols. Display omitted
  564,486 unrelated symbols; they were not part of the equality test.
* Ordered preview and final arguments and messages, five additions, ten
  cause traversals, stdout (empty), stderr (1,950 bytes), exception type,
  arguments, attributes (`printed=True`) and text (1,861 bytes) matched
  exactly. Each request missed the cache, ran both controls and raised
  without storing an answer.
* Same 100 roots with `hdf5~mpi` first, Python 3.12.3, seed 0, builtin,
  offline configuration and timing boundaries as above. Fresh private
  home, cache and store per child. Parent had 427 ignored CPython cache
  files and display had none, so both used a fresh empty bytecode prefix
  with writes disabled. One exclusive lock per pair, nice 15, 4 GiB
  address space, core dumps off and 235 s per child. No retries or limits
  hit; lock wait and export excluded.
* Local `sys.monitoring` return events timed the existing phase markers
  and prints and recorded the small tree outputs. No trace recorder,
  model callback hook or observer-held models. Read the original winner,
  secondary symbols and reports from the exception traceback **after**
  sampling the catch time, CPU and peak RSS. No extra solves.
