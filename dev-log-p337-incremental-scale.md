# p337: eligibility of the 100-root MPI edit after the tie guard

## 2026-12-31 - scope and baseline

`solver/p337-incremental-scale` starts at verified `cb8f02b66b0d`.
The [p336 guard](dev-log-p336-incremental-ties.md) rejects an emitted
multi-member `one_of` **before** the first guarded grounding. It applies
to the possible input graph, not just the returned DAG.

The [p332 measurement](dev-log-p332-incremental.md) was one uncached
**five**-request A/B/A/B/A stream (208.600 s stock, 86.138 s selected).
Check whether that route is still available, not whether two fresh
solves have different timings. Same [100 roots](share/spack/qa/pubgrub/baseline.py),
`spack-packages` `9bf2c8fb3753`, GCC 13.3.0 and legacy 5.5.0. A starts
with `hdf5+mpi netcdf-c+mpi`; B replaces only the first root with
`hdf5~mpi`. The QA driver, roots, stock ASP generator and main rules have
no changes from the p332 measurement at `8c7752ccc5e0`.

Check the real factory decision before loading or grounding. If eligible,
run only one serial, low-priority pair of **three**-request A/B/A streams,
with no answer cache or installed-spec reuse, and compare full outcomes.
If excluded, identify the emitted group(s) and stop without benchmarking.

* Verified the worktree `bin/spack python` at nice 15: `clingo.Control`
  **5.5.0 LEGACY**, `domain,0`, `usc,oll`, `opt`. Verified the actual
  stock and `clingo-incremental` factory classes, clean recipe revision,
  local compiler definition, disabled bootstrap, private empty install
  tree and private cache. The 100-root prefix ends with `papi libceed heffte`.
  No solve yet.

## 2026-12-31 - ineligible at `fb33221b2959`

**The p332 speedup no longer applies to this workload.** Both distinct
inputs reached the stock load boundary with `fresh` and reason
`multi-member one_of requirement` on the selected factory. Neither can
start a guarded session. Restoring A cannot reuse a control. Stopped at
preflight: no timed pair, repeated A, grounding, optimization or diagnosis.

### What was compared

* Used the [factory QA](share/spack/qa/clingo_incremental.py) workload
  `--hpc 100 --edit 'hdf5~mpi'`, `PYTHONHASHSEED=0`, `unify: true`,
  `duplicates:strategy: minimal`, reuse and answer cache disabled,
  timeout 120 s with `error_on_timeout: true`. One serial preflight
  process at nice 15, capped at 180 s and 8 GiB address space.
* For each backend, select `concretizer:solver` in the private context,
  call `spack.solver.create_solver` once, then `solve` on A and B.
  The probe captured the ordered specs, sorted ASP and control file
  paths at [PyclingoDriver._run_clingo](lib/spack/spack/solver/asp.py#L775).
  It stopped with a sentinel at the entry to **the base**
  [PyclingoDriver._load_and_ground](lib/spack/spack/solver/asp.py#L751),
  leaving the [selected override and decision](lib/spack/spack/solver/incremental.py#L161)
  intact. `setup_only=True` would stop too early to test the guard.
* For each input, all 100 specs in order, the entire raw program, rule
  paths and contents matched stock exactly. The selected driver passed
  that same unguarded program and the same paths to the base loader.
  The IDs below use the QA driver's hash of ASP plus rules. Equality
  was checked on the actual inputs, not inferred from the hashes.

| Input | Sorted ASP bytes | ASP ID | Stock / selected route |
| --- | ---: | --- | --- |
| A `hdf5+mpi` | 32,862,256 | `am4xlcl2ge2bb4gpm3w75noc6wj3lm4v` | fresh / fresh |
| B `hdf5~mpi` | 32,862,258 | `7rjqmqgmkzva226lqxadbmha3ikjgpxg` | fresh / fresh |

Both drivers recorded `setup`, `ordering`, `cache-check`. Only the
selected driver also recorded `incremental`. Neither had a control at
the stop point, so the native call index is **absent**, not call 0.
No `load`, `ground`, `assign` or `solve` phase ran. No cache hit, retry
or retained session. This verifies routing, **not** new SAT/UNSAT,
variant, hash, cost, diagnostic or performance results.

The fixed ASP and rules matched across A and B after partitioning out
the same 20 possible edit facts and the `% Spec:` comments. Each input
enabled 14 of those facts, with six membership changes. Requested facts
were present and forbidden facts absent. The Boolean edit budget and
unchanged-request check were not the obstacle.

### Five independent blockers on both inputs

Each program covered 1,266 possible packages. Grouping the emitted
`requirement_group_member` facts by **(package, group ID)** and joining
`requirement_policy` gave 707 `one_of` groups (702 singletons) and one
`any_of`. The same five multi-member `one_of` groups, all ID 0, accounted
for 13 members. Their conditions and member reasons matched on A and B.
All came from builtin `requires` directives, not a local conflict policy.
Locations below are lines in the corresponding builtin `package.py` at
the pinned recipe revision. Alternatives are in weight order from zero.

| Package | Line | When | Emitted alternatives |
| --- | ---: | --- | --- |
| `cairo` | 94 | `build_system=meson` | `+fc+ft+pdf+png+zlib` or `~fc~ft~pdf~png~zlib` |
| `fujitsu-mpi` | 18 | no condition | `%fj@4:`, `%clang@11:` or `%gcc@8:` |
| `intel-oneapi-mkl` | 215 | `threads=openmp` | `%clang`, `%gcc`, `%intel` or `%oneapi` |
| `libxsmm` | 137 | no condition | `target=x86_64:` or `target=aarch64:` |
| `openmpi` | 762 | `+rocm` | `fabrics=ucx ^ucx+rocm` or `^libfabric` |

Any one is sufficient. Even ignoring conditional groups would leave
two. Emission does not show that a package will be selected, a condition
will hold or an optimal variant tie exists. Conversely, guessing that a
group is inactive is not a proof of stock tie-breaking. The p336 guard
and solver code are unchanged.
