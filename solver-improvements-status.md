# Spack solver improvements: decision and measurements

## Can a different solver replace clingo as the default?

**No. Keep stock `clingo` as the default.** The two [selectable
alternatives](lib/spack/docs/design/pubgrub-solver.md#selecting-a-solver)
are useful experiments, but neither consistently reduces user wait while
preserving Spack's answers. A changed variant anywhere in the graph is
a regression, even at equal cost.

**Production priority: improve the existing clingo path first.**
The [stock branch series](#stock-clingo-production-series) starts from
upstream `c43c00b73ec7`, not the experimental solver branch. It begins
with a private reproducer. On 5.5.0 the series finished the HPC100 MPI
conflict about **4.9 s sooner** in both uncached CLI pairs with identical
output. Successful HPC100 waits were mixed. The newest layer fixes
[silent reuse of a suboptimal answer after a timeout](dev-log-stock-timeout-cache.md).
[Corrected clingo 6](#can-a-different-clingo-build-help-a-stuck-solve)
is worth testing on a captured native stall, not recommending as a
blanket upgrade. It used less memory but **lost all six CLI pairs**
on this series and can select different variants at equal cost.

* **MaxSAT** is the strongest candidate for a new, expensive solve. In
  the [latest factory comparison](#shipped-settings-time-to-the-answer)
  it saved **19.683 s** on the first 100-root HPC solve and won on both
  small M4 requests, but cost **6.131 s more** on the large stock cache
  hit. It still [needs clingo](lib/spack/docs/solver/maxsat-settings.md)
  for ambiguous variant choices, installed compilers, unsupported recipes
  and other policies. A late refusal can make users pay for both solvers.
  Its fast contradiction proofs apply to specific mandatory constraints,
  not arbitrary failed searches.
* **`clingo-incremental`** still uses clingo. It can reuse a grounded
  program across certain Boolean edits on **one live solver instance**,
  not across CLI processes. In the [current edit tests](#incremental-clingo-550-vs-stock)
  **0 of 9** M4 and HPC100 requests reused grounding. Removing the
  `one_of` check risks [changing tied variants](dev-log-p336-incremental-ties.md).
  An answer-cache hit is not incremental solving.
* **Other approaches:** [PubGrub](lib/spack/docs/solver/maxsat.rst#why-this-approach)
  can find feasible plans and explain conflicts, but the first feasible
  plan need not minimize rebuilds, duplicates and variant penalties.
  Explicit cost bounds and decomposition [struggled on densely shared
  graphs](lib/spack/docs/design/pubgrub-solver.md#p1-incremental-maxsat).
  None is a third selectable alternative. The lowest-risk path today is to
  [reduce setup and diagnosis work](#shared-clingo-setup-and-driver-memory)
  in stock clingo, while testing MaxSAT against both cache misses and hits.

This is the rolling summary. Replace comparisons when their code, inputs
or eligibility change; retain individual samples and failed checks in the
linked development logs. **Ratio = stock seconds / selected seconds**;
above 1 is faster. Wait change is `(selected / stock - 1) * 100`.
Times include fallback when it happened. Do not compare rows from different
timing boundaries or add speedups across workloads.

### Stock clingo production series

1. [Capture and replay](dev-log-stock-trace.md), `solver/stock-trace`
   (`5c38de481d1f`): reproduce the actual native input before changing
   solvers. No new default, solver selection or upload.
2. [Setup](dev-log-stock-setup.md), `solver/stock-setup` (`aa105f6a69ba`):
   bisect simple version ranges and share compiler and variant definition
   lookups within one setup. Validation still runs on each request.
3. [Driver memory](dev-log-stock-models.md), `solver/stock-models`
   (`7350e16f4285`): retain one incumbent, preserve the ordered tie-break
   and count every callback, including on a partial timeout.
4. [Explanations](dev-log-stock-diagnosis.md), `solver/stock-diagnosis`
   (`aeaa4854de88`): index reasons and parent links in one pass without
   changing the rules or tree order.
5. [Diagnostic display](dev-log-stock-display.md), `solver/stock-display`
   (`adf3dab68a74`): on clingo 6, return only the requested terms to
   Python without filtering the inputs to the explanation.
6. [Native startup](dev-log-stock-native-wait.md), `solver/stock-native-wait`
   (`21aa83b84497`): distinguish time inside the asynchronous solve call
   from waiting on its handle. No change to timeout policy.
7. [Safe retries](dev-log-stock-timeout-cache.md), `solver/stock-timeout-cache`
   (`f6a31e1c6433`): return an allowed best-effort answer to its caller
   without caching it as complete. Ignore incomplete entries from older
   Spack. Verified real cache replacement across 5.5 and corrected 6 in
   **both** directions. The [experimental port](dev-log-p377-timeout-cache.md)
   covers clingo retries and incremental caches too.

**Standalone cache fix:** [fork draft #5](https://github.com/bernhardkaindl/spack/pull/5)
needs none of the earlier layers. A [single-version regression test](dev-log-fix-timeout-cache.md)
reproduced the wrong graph with clingo 5.5.0 throughout. It advances a
test clock rather than relying on a slow solve. The first commit has **4 XFAIL**;
the fix passed all **35** selected cache tests, including those four.

These are separate review branches on the fork, not upstream defaults.
The combined selection passed **76 tests on each** of 5.5.0 and corrected
6, including compiler reuse and replay. The [buffer lifetime candidate](dev-log-stock-buffer-checks.md)
is **not** in the series. Its conflict peak RSS savings (1.418% and
1.417%) missed the 3% target; the 9.73% saving on a hit was one sample.

**Change Spack, hold clingo 5.5.0 fixed.** In [eight uninstrumented CLI launches](dev-log-stock-waits.md#follow-up-untraced-cli-waits-with-warm-indexes-and-no-answer-cache)
with warm indexes and the answer cache off, upstream and `21aa83b84497`
matched on every output byte and exit code. In opposite orders, the
series took **0.216 s longer and 0.962 s less** on HPC100. It took
**4.900 and 4.933 s less** on the MPI conflict, including **4.338 s less
after the preview** each time. This measures the combined changes, not
one layer or a general speedup.

In the earlier [15-request comparison](dev-log-stock-waits.md) on
clingo 5.5.0, the first four layers matched upstream on generated input,
ordered winners, complete graphs, cache routes and the full MPI report.
Seconds from launch to specs or printed exception; tracing off. The two
series runs surround **one** upstream run, not two independent pairs.

| Request | Series A | Upstream | Series C |
| --- | ---: | ---: | ---: |
| M4 cold | 18.560 | 17.825 | 17.553 |
| M4 cache hit | 4.492 | 4.604 | 4.194 |
| HPC100 cold | 43.023 | 40.652 | 45.965 |
| HPC100 cache hit | 9.837 | 10.644 | 13.133 |
| HPC100 MPI conflict | 44.804 | 49.062 | 42.000 |

Cold HPC100 took **2.371 to 5.312 s longer**, with more time in native
grounding and search despite identical inputs and search counts. On the
failure, time **after the first message** fell from 8.381 s to 3.914
and 3.725 s. Time to the first message and peak RSS were mixed. These
instrumented results use the same non-retaining observer. Do not mix
them with the [initial reference](dev-log-stock-measurements.md), which
held every model, or the [component tests](#shared-clingo-setup-and-driver-memory).

### Can a different clingo build help a stuck solve?

**Yes, as a controlled comparison, not an unqualified upgrade.** The
experimental CI pin
[spack/spack#53554](https://github.com/spack/spack/pull/53554) is
`6.0.0.post93`, which *predates* the regression in `.post94` and `.post95`.
It avoids the bug; it does not contain the fix or set a user default.
The fix for [potassco/clingo#738](https://github.com/potassco/clingo/issues/738)
is in [clasp](https://github.com/potassco/clasp/commit/6563e046f52319db57576aab4f57e00f85bf9bfd), independent of
[spack/spack#53553](https://github.com/spack/spack/pull/53553).
On 2026-12-31 the newest TestPyPI wheel was still `.post95`, and clingo
`wip-20` still pinned the older clasp. Our [fixed source build](dev-log-stock-fixed6.md)
uses clingo `5f6132db2438` with clasp `6563e046f523`. Both plain and
Spack-configured controls returned the expected **UNSAT** on the reduced
case. This verifies that case, not the cause of every stall.

[Capture first](dev-log-stock-trace.md). If the wait is in grounding or
search, replay the same input with another known build in a fresh process.
Disable the answer cache for both full solves: its key does **not**
distinguish clingo builds. Compare the entire graph and diagnostics,
not just costs. A hit, Python setup or an unchanged lock cannot benefit
from a different native solver. This is stock solving, **not** the
incremental backend.

**Change clingo, hold Spack fixed.** [Twelve uninstrumented launches](dev-log-stock-waits.md#follow-up-clingo-550-versus-corrected-6-on-the-same-retained-stack)
on `f6a31e1c6433`, two reversed pairs per workload. Means from launch to
exit, including output. Warm compiler and recipe indexes, no answer cache,
no tracing. Ratio = 5.5.0 / corrected 6. RSS change compares mean process
peaks. These are small samples, not a prediction for another machine.

| Request | 5.5.0 (s) | Corrected 6 (s) | Ratio | V6 wait | V6 peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| M4 | 13.514 | 14.613 | 0.925x | +8.1% | -9.9% |
| HPC100 | 37.442 | 41.852 | 0.895x | +11.8% | -6.5% |
| HPC100 MPI conflict | 39.237 | 41.452 | 0.947x | +5.6% | -6.5% |

5.5.0 finished sooner in every pair. V6 cut the wait **after** the first
error from 4.478 to 2.207 s, but that error arrived **4.485 s later**.
Successful JSON matched exactly. Both V6 reports moved the explicit
`netcdf-c+mpi` cause from last to first among siblings in explanation
five. Every other byte matched. These timings are not a comparison
between incremental and ordinary solving.

**[Control on unmodified Spack](dev-log-stock-measurements.md#clingo-6-comparison).**
These are cold **API seconds** from parsing to concrete specs or the
reported exception. One observation per cell; Python bytecode availability
differed, so startup is excluded here. Ratios use 5.5.0 as reference.

| Request | 5.5.0 | post93 | Ratio | Fixed 6 | Ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| M4 | 18.559 | 18.568 | 1.00x | 17.974 | 1.03x |
| HPC100 | 44.728 | 44.636 | 1.00x | 44.678 | 1.00x |
| HPC100 MPI conflict | 48.301 | 51.725 | 0.93x | 57.360 | 0.84x |

Both successful graphs matched on every build, including all 1,876
HPC100 variant values. HPC100 returned **8 / 9 / 10** models. Both V6
builds reordered the same cause in one of ten traversals, so the failure
reports were not byte-identical to 5.5. The slow fixed conflict also
spent longer in Python setup; this is not an isolated clasp effect.
All successful repeats hit the cache without importing clingo.

In [earlier traced CLI pairs](dev-log-stock-warm-cli.md) on `aeaa4854de88`,
V6 loaded and grounded faster but spent longer in search. Each build
won one HPC100 pair; 5.5.0 won both conflict pairs. Keep these timings
separate from the uninstrumented measurements above.

**Equal costs are not sufficient.** On unchanged upstream, [six of eight
targeted mock requests](dev-log-stock-version-ties.md) changed variant
values and hashes between 5.5.0 and either V6 build, despite identical
programs, rules and costs. All 24 upstream vs stock-series comparisons
at a **fixed** binding matched. Builtin `zlib+optimize` matched across
builds too. In the [builtin openPMD/HDF5 control](dev-log-stock-real-ties.md),
all six searches across three builds and two duplicate strategies matched
on 88 nodes, 650 edges and 475 variant values. Neither sample measures
how often users encounter a changed choice.

**Changing Spack, holding corrected V6 fixed:** the [display change](dev-log-stock-display.md)
reduced returned symbols from 666,101 to 101,615. In [two live pairs](dev-log-stock-measurements.md#live-fixed-clingo-6-display-change--hpc100-mpi-conflict)
the full ordered report matched, and time after the preview fell by
0.532 and 0.561 s. Total time to the exception moved in opposite
directions. This is not an end-to-end speedup.

In a [fresh-process CLI check](dev-log-p374-repeat-exposure.md), switching
from 5.5 to the corrected 6 build **without** disabling the cache returned
the existing `zlib+shared` answer. Even `concretize --force` hit a
previous entry. With caching off, both binaries actually ran on identical
ASP and returned identical JSON. The unchanged environment skipped both
the cache and search. Use the trace to distinguish these cases.

Replaying [one captured HPC100 MPI conflict](dev-log-stock-trace.md#replaying-the-hpc100-mpi-conflict)
gave native totals of **27.526 s** on 5.5.0, **28.427 s** on `.post93`
and **28.140 s** on the fixed source build. All reached the same 37
costs. Fixed 6 reached search sooner, but did not finish sooner. This
is native replay, **not** time to the printed Spack error.

### When does the MaxSAT repeat penalty matter?

**How often in real use is unknown.** The benchmarks deliberately ask
twice. In [P3.43](dev-log-p343-default-perf.md), [P3.49](dev-log-p349-repeat-control.md),
[P3.60](dev-log-p360-shipped.md), [P3.66](dev-log-p366-shipped.md) and
[P3.72](dev-log-p372-shipped.md), MaxSAT lost **all five HPC100 repeats**
and won **all five M4 repeats**.
These are the same two workloads at different revisions, not a sample
of user commands. MaxSAT itself got faster on the second HPC100 request;
stock got faster by much more.

* **A solve with a cached answer.** Stock still generates the problem
  and reconstructs the graph, but skips grounding and search. A clean
  [HPC100 repeat](dev-log-stock-measurements.md) spent **6.616 of 9.885
  API seconds** generating ASP. The
  [key](lib/spack/spack/solver/asp.py) covers the ordered ASP and rule
  text, not just the command line. A repeated `spack solve`, a forced
  reconcretization or [restoring an earlier edit](dev-log-p341-cache-qa.md)
  can hit a surviving entry, even in another process. Native MaxSAT
  starts a new worker and rediscovers the candidates. `reuse: true`
  offers installed artifacts; it does **not** cache the answer.
* **No solve.** An unchanged locked environment normally [skips
  concretization](dev-log-p345-cli-edits.md) unless forced. Neither
  solver searches. Do not count this as a hit or a MaxSAT loss.
* **A new search.** Changes to roots, recipes, policy, compilers or
  inventory that change the generated problem cause a miss. So does a
  missing or evicted entry. The [repeated MPI conflict](#shipped-settings-repeating-a-failed-request)
  stored no answer. Warm recipe indexes alone are not a solver hit.

**Scale of the trade-off:** in P3.72 one cold HPC100 request plus one
repeat took **38.744 s with MaxSAT vs 52.296 s stock**. If those times
held, stock would lead at **four repeats after one cold solve**
(`19.683 / 6.131 = 3.21` repeats, about 76% hits at break-even).
This is an illustration, not a measured hit rate, a prediction for warm
misses or permission to offset a regression with other wins.

To measure local exposure, [trace](#investigating-a-slow-or-stuck-solve)
representative **stock** commands without `--dump-inputs`. For comparable
large solves with caching enabled, count `clingo.cache-hit` divided by
hits plus `clingo.cache-miss`. Separate successful and failed requests,
count rounds separately, and report `environment.no-new-specs` outside
that denominator. Record elapsed times too: a hit on M4 is not a hit on
HPC100.

## Shipped settings: time to the answer

[P3.72 observations](dev-log-p372-shipped.md) on the experimental
integration `b4269d15b874`, including [P3.76 eligibility checks](dev-log-p376-validated.md).
These predate the [P3.77 completion check](dev-log-p377-timeout-cache.md);
none of the measured requests timed out. These are **not** timings of
the upstream-based series above.
One cold request and one identical repeat per factory, separate processes,
empty install store, configured compilers, `reuse: true`, answer cache
enabled. Wall starts before Python and ends at the concrete specs. It
includes compiler discovery but not subsequent reporting or exit. Each
backend warmed only its own caches. These are not CLI or install times.

| Workload | Stock (s) | MaxSAT (s) | Ratio | Incremental (s) | Ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| M4 cold | 17.843 | 7.623 | 2.341x | 18.886 | 0.945x |
| M4 repeat | 4.691 | 1.906 | 2.461x | 4.850 | 0.967x |
| HPC100 cold | 41.685 | 22.001 | 1.895x | 42.066 | 0.991x |
| HPC100 repeat | 10.611 | 16.743 | **0.634x** | 10.600 | 1.001x |

All six answers per workload matched, including ordered hashes, typed
variants, edges, flags and full node dictionaries. All 12 selectors
offered the same seven externals and no installed artifacts. The two
clingo paths matched every callback and winning answer. Both
missed then hit **separate** answer caches. Both incremental misses used
ordinary clingo because of `one_of`. Neither hit reused a grounded control.
MaxSAT ran a new worker every time: 5 rounds on M4, 29 rounds and 12
restarts on HPC100. The HPC100 repeat regression (+57.8%) is a blocker,
not cancelled by a cold win. The small differences between the clingo
paths do not measure a gain from incremental grounding.

The repeat gap was 13.072 s in [P3.49](dev-log-p349-repeat-control.md),
7.568 s in [P3.60](dev-log-p360-shipped.md), 7.163 s in
[P3.66](dev-log-p366-shipped.md) and 6.131 s here. All three factories
were faster than at P3.66. One sample per cell on a shared host cannot
attribute changes to a particular optimization. Worker encoding and
optimization accounted for 3.398 s on repeat, less than the 6.339 s
spent expanding recipes. An earlier
P3.49 control replayed all 53 recorded replies only after matching
the exact ordered worker requests and restart boundaries. Even with no
worker process it took **16.338 s**, 4.190 s longer than that stock hit.
This is a diagnostic experiment, not a cache implementation or a lower
bound. See the [cache decision](lib/spack/docs/solver/maxsat-cache.md).

[Giving the solver 48 previously discovered variant choices](dev-log-p354-final-epoch.md)
removed 13 restarts in a separate experiment (26.486 to 16.371 s).
It still needed 34 frames, not the original last epoch's 21. The
answer matched but the search changed. This used knowledge of a
completed solve, not a production cache or a new stock comparison.

### Shipped settings: repeating a failed request

[Same revision and settings as the success table](dev-log-p372-shipped.md#follow-up--three-way-hpc100-conflict-at-the-exception-boundary).
Changed only the HPC100 HDF5 root to `hdf5~mpi`, keeping `netcdf-c+mpi`.
One cold and one repeat per factory, from launching `spack python` to
catching the exception, **not** CLI exit. Ratios compare observed waits
for **different amounts of diagnostic information**.

| Request | Stock (s) | MaxSAT (s) | Ratio | Incremental (s) | Ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cold | 40.723 | 6.927 | 5.879x | 41.792 | 0.974x |
| Repeat | 37.113 | 2.279 | 16.285x | 36.345 | 1.021x |

**Four clingo misses, no stores.** All four requests ran primary search
and secondary diagnosis. The `one_of` guard chose fresh clingo both
times. The 609,132 ordered winning symbols, preview, causes, stderr
and full exception matched. Cold plus repeat was **77.836 s stock vs
78.137 s incremental**. Warm indexes do not avoid these searches.

**MaxSAT proved one conflict**, the mandatory NetCDF dependency on
`hdf5+mpi`. It raised a 214-byte exception without printing, starting a
worker, retrying clingo or touching the answer cache. Stock printed
six errors with additional paths and raised a 1,861-byte exception.
This is not an equivalent-report speedup or a general UNSAT result.
The [failure reuse constraints](lib/spack/docs/solver/clingo-front-end.md#repeating-a-failed-request)
exclude timeouts and incomplete solves; a success-cache key alone cannot
identify an equivalent diagnostic.

[P3.65's stock-only replay experiment](dev-log-p365-clingo-diagnostic-replay.md)
reproduced the full diagnosis at two Python hash seeds, including the
different order of causes in three messages. The synthetic repeat took
7.687 s vs 39.622 s for warm stock at the other seed. It needed 2,167
bytes of decoded arguments **plus 33 MB of reference inputs**. This
checks how to regenerate a report, not whether a new search would
select that failure. Neither solver serves cached failures.

## Fresh MaxSAT vs stock, answer cache off

[P3.42](dev-log-p342-maxsat-perf.md) at `4b06b02c8c30`,
[P3.44](dev-log-p344-search-pairs.md) at `b32e3e5b508c`,
[P3.47](dev-log-p347-fftw-pairs.md) at `09480b68368a`, and
[P3.58](dev-log-p358-split-fftw.md) at `5a51ac1c7bfd`: median process
wall, two alternating fresh-process pairs per case, including startup and
reporting. Unified, minimal duplicates, reuse off, warm provider index.
Shared Linux/Zen 2, Python 3.12.3, clingo 5.5.0 LEGACY, builtin `9bf2c8fb3753`,
hash seed 0, 120 s search limit. Exploratory, not release estimates.

| Workload | Stock (s) | MaxSAT (s) | Ratio | Wait | Actual route |
| --- | ---: | ---: | ---: | ---: | --- |
| M4 | 13.520 | 1.392 | 9.71x | -89.7% | Native, 9 nodes |
| JupyterLab alone | 18.740 | 10.317 | 1.82x | -45.0% | Native, 221 nodes |
| HPC100 | 40.777 | 24.038 | 1.70x | -41.0% | Native, 395 nodes |
| Serial HDF5 conflict, 2 roots | 16.428 | 1.548 | 10.61x | -90.6% | Mandatory edge, no worker |
| Serial HDF5 conflict, 100 roots | 47.901 | 2.163 | 22.15x | -95.5% | Mandatory edge, no worker |
| FFTW MPI/quad conflict, 100 roots | 41.847 | 2.378 | **17.60x** | -94.3% | Explicit recipe conflict, no worker |
| FFTW MPI/double,float control, 100 roots | 37.444 | 20.059 | 1.87x | -46.4% | Native, 395 nodes |
| FFTW exact set vs libemos, 101 roots | 41.523 | 2.581 | **16.09x** | -93.8% | Excluded `float`, no worker |
| FFTW quad vs PFFT, 101 roots | 41.933 | 2.534 | **16.55x** | -94.0% | MPI imposed by PFFT, no worker |
| FFTW double,float with PFFT, 101 roots | 39.113 | 21.432 | 1.82x | -45.2% | Native, 396 nodes |

On JupyterLab, sampled peak process-tree PSS fell from 1,106.7 to 92.4 MiB.
The same MPI/quad case [previously](dev-log-p344-search-pairs.md)
took **44.250 s vs 38.587 s stock** because MaxSAT retried all 100 roots
with clingo. The [new proofs](lib/spack/docs/solver/maxsat-exact-conflicts.md)
identify the actual causes, not every branch of the stock explanation.
Neither FFTW nor HDF5 proves faster general UNSAT search. The compatible
FFTW case needed 53 worker requests and 13 domain restarts. It matched
all ordered roots, 1,876 variant entries and 3,102 typed edges but
missed the 2x target. Median sampled peak tree PSS was 189.7 MiB vs
2,049.1 MiB stock. Sampling may miss short peaks.

[Two-source FFTW conflicts](dev-log-maxsat.md#p350---two-sources-for-a-recipe-conflict)
now avoid both search and retry. Single process observations, **not**
paired estimates: `fftw precision:=quad` with `fftw+mpi` took 1.395 s
vs 16.633 s stock, and with `pfft` took 1.499 s vs 15.397 s. The latter
diagnostic identifies PFFT's mandatory dependency. The compatible
double/float control still used the worker and matched all 47 nodes,
317 typed edges and 162 variant entries.

[One later integration pair per 101-root case](dev-log-maxsat.md#p358---two-source-failure-and-compatible-pfft-control)
after P3.57 and P3.56 reproduced both causes without search (37.462 vs
1.905 s) and the full compatible graph with search (35.164 vs 17.470 s,
48 requests, 12 restarts). Do not combine these single observations
with the earlier medians.

[One exact release](dev-log-p364-version-build.md) now admits the
variant-only FFTW contradiction in a fresh unified build with reuse
off. Single API observations: `fftw@=3.3.10+mpi precision:=quad`
took 0.963 s vs 14.719 s stock (15.28x), down from 21.943 s with
retry. With MPI imposed by PFFT it took 0.904 s vs 16.128 s (17.84x).
Neither started a worker. The compatible PFFT case needed search and
matched all 47 nodes. This does not cover a version prefix, unrelated
roots or the shipped `reuse: true` setting.

**Restart cost.** [P3.47's separate profile](dev-log-p347-restart-profile.md)
found 32 domain invalidations in 22 recipes. Four of the 13 restarts
sent no frame. Sharing MPI matches within each domain epoch saved
47,640 checks per HPC100 solve. Median CPU for replaying parents with
MPI edges fell from 0.615 to 0.429 s. All 53 frames and ordered choices
matched. This is not a new stock comparison or a repeat-answer cache.

[Caching direct guard tests](dev-log-p352-replay-cpu.md) avoided another
33,920 checks. Median CPU for cached-rule expansion fell from 2.287 to
2.073 s, again with the same frames and selections. Neither pair showed
fewer restarts and only one showed a shorter end-to-end wait. The
standalone `hdf5~mpi openpmd-api` comparison **failed** on both revisions.
[P3.55](dev-log-p355-openpmd.md) found two equal-cost repairs with
different MPI settings on openPMD and ADIOS2. The factory now retries
the original inputs with clingo before native optimization, including
`openpmd-api mpi=*`. This prevents the regression but is not native
parity. Pinning one repair still allowed native solves.

[Collecting simultaneous local repairs](dev-log-maxsat.md#p357---batch-active-boolean-repairs)
cut fresh HPC100 from 53 to 48 worker requests and from 13 to 12 domain
restarts. The frozen-reuse case went from 49 to 47 requests and 14 to
13 restarts. Both still matched both archived stock graphs, including
all 64 reused hashes in the frozen case. This changes intermediate
search, not just CPU per request. It is not a repeat-answer cache.

[Rechecking known cycles after restarts](dev-log-maxsat.md#p363---rebuild-known-cycle-cuts-from-current-edges)
cut requests again, from 48 to **34** on fresh HPC100 and 47 to **36**
with the frozen inventory. No change in restarts, expansions, final
selections, costs or reuse. Two fresh A/B pairs took a median 18.299 s
before vs 16.973 s after (factory API, -7.2%). Both 101-root controls
also saved 14 requests and matched stock. This is an optimization within
a solve; it does not measure performance against a stock cache hit.

[Rejecting impossible version guesses](dev-log-maxsat.md#p367---reject-impossible-child-version-guesses)
cut another five worker requests on each large control: **34 to 29**
on fresh HPC100 and both 101-root graphs, **36 to 31** with frozen
reuse. Intermediate choices changed, but final costs, typed graphs
and reuse matched, including all 64 reused hashes. Two alternating
fresh HPC100 pairs reduced median factory API wall from 16.000 to
14.642 s (-8.5%). No reduction in restarts or cross-request reuse.

**After search.** [P3.59](dev-log-p359-postsearch.md) measured 3.872 s
from final reply to validated specs in one instrumented HPC100 solve,
including 2.028 s assigning hashes. Caching duplicate labels saved some
assembly CPU but did not reduce wait in either pair. No cache adopted.

[P3.69](dev-log-p369-hash-ast.md) instead skips expression subtrees during
docstring removal, shared by all solvers. Canonical source matched for
9,232 builtin recipes with and without multimethod filtering. In two
MaxSAT HPC100 pairs, canonicalization used 15.3% and 18.3% less CPU,
but the whole solve took longer in both. No overall speedup claimed.

### Additional controls

[P3.40 samples](dev-log-maxsat.md#p340---large-factory-replay), `b33a33da41f5`:
same process boundary and settings, reuse off unless noted.

| Workload | Stock (s) | MaxSAT (s) | Ratio | Wait | Actual route and evidence |
| --- | ---: | ---: | ---: | ---: | --- |
| JupyterLab control 101 | 34.44 | 20.36 | 1.69x | -40.9% | Native, 395 nodes |
| HPC100, frozen reuse | 38.52 | 21.18 | 1.82x | -45.0% | Native, 403 nodes, 64 reused hashes |
| Shared HDF5 conflict 100 | 36.48 | 1.52 | 24.00x | -95.8% | Two mandatory paths, no worker |
| JupyterLab conflict 101 | 36.36 | 1.64 | 22.17x | -95.5% | Transitive conflict, no worker |
| Serial HDF5 conflict 100, frozen reuse | 43.80 | 2.06 | 21.25x | -95.3% | Mandatory edge, 81 eligible hashes |

All successful pairs matched the complete graph and actual reuse. No
unified row retried clingo. The frozen inventory had 92 records; its digest
is in the log. Reproduce with the [factory runner](share/spack/qa/pubgrub/paired.py)
and [workload definitions](share/spack/qa/pubgrub/baseline.py), not the
standalone adapter.

**Costs we must not hide.** For the 101-root JupyterLab conflict with
`unify: when_possible`, the factory took 69.172 s vs 67.975 s stock in
one process pair (0.98x, +1.8%). It retried all inputs for an ambiguous
Axom/Umpire/Chai variant choice. Both returned the same two rounds.
This is not a native win. No large search-intensive native UNSAT win is
established.

## Editing a locked environment from the CLI

[P3.46](dev-log-p346-locked-proof.md), `9f429b8b6a27`: one
`spack concretize` sequence per backend, shipped settings, empty store,
wall through exit. The second root stays `netcdf-c+mpi`.

| HDF5 root / action | Stock (s) | MaxSAT (s) | Ratio | What ran |
| --- | ---: | ---: | ---: | --- |
| `hdf5+mpi`, no lock | 16.549 | 4.003 | 4.13x | Native worker |
| Unchanged | 1.342 | 1.580 | - | No solve on either side |
| `hdf5~mpi`, exit 1 | 16.183 | 2.233 | 7.25x | Locked edge, no worker or retry |
| `hdf5+hl+mpi`, repaired | 14.975 | 2.599 | 5.76x | Native worker |

Both locks matched down to the bytes, including ordered roots, 54 nodes
and 374 typed edges. Failure preserved the lock's contents, inode and
mtime. The native diagnostic kept the stock cause and identified the
retained parent and pinned child by hash. In [P3.45](dev-log-p345-cli-edits.md)
the same edit needed a clingo retry. In that earlier sequence the
incremental setting took 15.566 s vs its paired 15.516 s stock on the
failure. It used fresh clingo; CLI processes do not share a control.

## Incremental clingo 5.5.0 vs stock

The [opt-in implementation](lib/spack/docs/solver/clingo-incremental.md)
requires legacy 5.5.0 and unified calls. Eligible roots can change one
or two Boolean values, not the flag names, versions, fixed program or
rules. It still rebuilds the input and result each time. `when_possible`
uses ordinary clingo. Look for `incremental.reuse` and a rising native
call count, not a `cache` or `fresh` result.

This workflow retains one solver, edits a Boolean and restores the
original request. [P3.42](dev-log-p342-inc-perf.md), `4b06b02c8c30`,
summed API seconds including the initial grounding, no answer cache.
All nine comparisons matched the complete stock outcome and every
restore matched the original, including a 1,861-byte conflict diagnostic.

| A / B / A | Pairs | Stock (s) | Incremental (s) | Ratio | Wait | Calls |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| M4, flip `sigsegv` | 2 | 35.328 | 38.026 | 0.93x | +7.6% | 0/0/0 |
| HPC100, flip HDF5 MPI into conflict | 1 | 112.190 | 124.389 | 0.90x | +10.9% | 0/0/0 |

Both workloads reached the multi-member `one_of` tie guard. The factory
used fresh clingo for **every** request. The [historical 52.47 to
29.83 s conflict](lib/spack/docs/solver/clingo-incremental.md#historical-qa-experiment-p328)
used a precomputed edit domain and an already grounded control. It is not
a current factory speedup. No current builtin edit win is established.

- [Earlier small builtin zlib](dev-log-p335-incremental-multi.md):
  one A/B/A sequence took 17.280 s vs 35.580 s summed API wall
  (2.06x, -51.4%), calls 0/1/2. This predates the current tie guard.
- [HPC100 eligibility](dev-log-p337-incremental-scale.md): five such
  groups. Removing the guard risks changing variants on tied models.
- [Guarded proof worker](dev-log-p341-incremental-worker.md), **QA only**:
  2.852 s vs 2.502 s parent wall (0.88x, +14.0%) on one mock A/B/A.
  The failed edit needed fresh stock diagnosis. Its output matched exactly;
  recovering safely did not pay for itself. This is not the factory path.
- [Builtin refusal](dev-log-p342-incremental-builtin.md), **QA only**:
  the first result exceeded 128 KiB; 17.130 s to refusal, no result.
  [Lossless opt-in](dev-log-p343-incremental-packet.md) passed small
  positive, corruption, deadline and retirement controls. It retains
  the 128 KiB wire cap and allows 256 KiB decoded, not unlimited replies.
- [Builtin conflict](dev-log-p344-incremental-builtin-packet.md): the
  first answer fit, but the fresh diagnosis needed **15,176,962 decoded
  bytes**. No complete edit sequence.
- [Builtin SAT control](dev-log-p345-incremental-sat-edit.md): first
  request 16.725 s stock vs 19.773 s guarded. The graph and all 762
  winning symbols matched, but `Result.nmodels` was **4 vs 1**. This
  changes public API equality and CLI output. Stopped before the edit;
  do not use this QA proof to bypass the production guard.

## Shared clingo setup and driver memory

[P3.56](dev-log-p356-clingo-setup.md) reuses ordered variant definitions
within one ASP setup. It reduced HPC100 lookups from 41,926 to 3,510,
without caching validation decisions. In six matched-start pairs median
setup CPU fell by 0.240 s (3.99%) at about 1 MiB extra peak RSS. Raw
and sorted ASP matched for the original, edited and frozen-reuse cases.
This helps a step common to both clingo backends and MaxSAT retries,
not native MaxSAT. Independent launches did not establish a total win.

[P3.46](dev-log-p346-clingo-models.md) now keeps the first minimum of
cost and ordered symbols, including hidden diagnostic atoms, and counts
every callback. This applies to stock, incremental clingo and MaxSAT
retries. On the ten-root HDF5 failure, the prototype reduced retained
symbol lists from 33.36 to 4.29 MiB. Peak RSS fell by 19-21 MiB (about
1%). Neither wall time nor CPU consistently improved. Counting callbacks
correctly does not make two different searches enumerate the same models.

[P3.53](dev-log-p353-clingo-facts.md) tested skipping checks of known
facts among hidden diagnostic atoms. On the same ten-root failure it
avoided 79.68% of literal lookups but saved just 0.105-0.157 s of CPU
(0.42-0.60% of request CPU). Search took slightly longer in both pairs.
Keep the literal checks. There is no demonstrated end-to-end benefit or
verified contract across all supported clingo bindings.

[P3.70](dev-log-p370-clingo-diagnosis.md#production-validation) now
[indexes reasons and parent edges together](lib/spack/docs/solver/clingo-front-end.md#preserving-order-in-live-diagnosis)
when formatting a clingo error. On the HPC100 MPI conflict, formatting
used less CPU in 10/10 pairs, saving a median **0.202 s (40.6%)**.
Total diagnosis CPU improved in 8/10 pairs, only 2/4 with the production
handler. Both live stock requests matched on the ordered models, cause
trees and report bytes, but API wall was **41.984 vs 42.300 s**. This
does not speed up the first error or establish a faster solve. A faster
ASP join changed the printed explanation and was rejected.

## Investigating a slow or stuck solve

For the upstream-based branches, start with the [stock instructions](dev-log-stock-trace.md).
Capture the original request **before** switching builds. Review the
event log first; share input dumps privately only after inspecting them.
These flags start at `solver/stock-trace`, not unmodified upstream.

```bash
spack solve --trace-dir slow-run hdf5+mpi
spack -c concretizer:concretization_cache:enable:false solve --trace-dir private-run --dump-inputs hdf5+mpi
spack python -m spack.solver.replay private-run/clingo-0001
```

Substitute the original specs and use new directories under a trusted
parent. The first command records phases only. The second captures
the native problem; a stop during Python setup leaves nothing to replay.
For a locked environment, trace `concretize` on a copy instead. Only
replay trusted inputs. To try another build, repeat the last command in
a fresh, isolated Python environment; check the versions printed by
replay. Use an external time limit for a suspected stall.

On [stock-native-wait](dev-log-stock-native-wait.md), a one-second
timeout on satisfiable HPC100 took **5.240 s** just to get a handle from
`clingo.solve`, then **0.000609 s** to report `clingo.timeout`. Both
builds finished the same captured program without the Spack timeout.
The configured timeout is not a wall-clock limit on the command.
With `error_on_timeout: false`, a `clingo.timeout` followed by `complete`
can mean a best-effort answer. On older Spack, **disable the answer cache
when retrying**, even after switching builds. [The fix](dev-log-stock-timeout-cache.md)
does not rewrite existing lockfiles.

The rest of this section describes the experimental branch.

Use `spack solve --trace-dir NEW-DIR` with the original settings and
roots. The last event distinguishes setup, grounding, search, fallback
or diagnosis, even before a result. [MaxSAT now separates](dev-log-maxsat.md#p361---tracing-maxsat-metadata-expansion)
inventory selection, Python recipe expansion, request preparation, worker
wait, reconstruction, hashing and validation. Add `--dump-inputs` only
for a **private** reproducer: it can contain paths, flags, candidate
lists and model facts. [Replay instructions and limits](lib/spack/docs/developer_guide.rst#tracing-and-replaying-slow-solves)
cover the clingo control, separate explanation and ordered MaxSAT frames.
For a [locked environment](dev-log-p346-env-trace.md), use
`spack -e myenv concretize --trace-dir NEW-DIR` on the actual edit.
This **can write the environment**. It accepts `unify: true` and
[serial `when_possible` rounds](dev-log-p368-round-trace.md) without
additional spec groups. Replay each numbered worker or control separately.
On a late retry, clingo starts over even if MaxSAT validated earlier
rounds. A `complete` event covers solving, not writing the lock.
An unchanged environment may skip the solver entirely. Capture is
opt-in and not included in timings.

## Default decision and next checks

1. **Parity first.** Any extra, missing or changed variant on any reachable
   node is a regression, even at equal cost or if matching a recipe default.
   Check ordered inputs, typed edges, hashes, coverage, actual reuse and
   failure causes. See [parity and ties](lib/spack/docs/solver/maxsat-verification.md).
2. **Measure user wait.** Target at least 2x on waits over 10 s and no
   material regressions on small, repeated or failed requests. Check
   shipped cache misses **and hits**: native MaxSAT bypasses the stock
   answer cache. Include fallback, startup and process-tree memory.
3. **Keep the scope honest.** See the [MaxSAT settings matrix](lib/spack/docs/solver/maxsat-settings.md),
   [incremental limits](lib/spack/docs/solver/clingo-incremental.md) and
   [rollout gates](lib/spack/docs/design/pubgrub-solver.md#performance-plan-for-the-default-solver).
   [Clang with implicit GNU Fortran](dev-log-maxsat.md#p348---implicit-gnu-fortran-with-clang)
   matched the tested fresh graphs. Flang, installed compilers and
   ambiguous choices still need clingo.
   [Malformed root variants](dev-log-maxsat.md#p351---validate-original-requests-before-expansion)
   now get stock validation before worker startup.
   [Version and checksum checks](dev-log-p376-validated.md) now cover
   search as well as mandatory conflicts. Uncertain version policies
   retry stock, sometimes even for unrelated packages.
   Prioritize faster, actionable contradictions and reproducible slow
   solves. Do not widen an eligibility guard just to improve a timing.
