# Stock clingo baseline — upstream/develop

2026-12-31 · `solver/stock-measurements` · Measured the clean, detached
**`c43c00b73ec7c206de6431e53f580432577363f9`** checkout, not the
documentation branch (`135eea9d0b58`). This is a baseline only.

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
