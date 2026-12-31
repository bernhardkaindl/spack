# P3.55 — Retry ambiguous root variant guards

2026-12-31 · `solver/p355-openpmd` · base `705dd9cb7db5`

**The [P3.52 mismatch](dev-log-p352-replay-cpu.md) is a real variant
regression between equally optimal solutions.** With `hdf5~mpi openpmd-api`,
the production MaxSAT factory and standalone MaxSAT chose the same graph
before this change. With `duplicates: none` it was not the stock graph.
With the default `minimal` strategy it matched, but the choice was still
tied. The guarded factory returns the full stock graph in both cases by
retrying with clingo. This is **not** native parity or a speedup.

## Reproduction and reference

Use `bin/spack python share/spack/qa/pubgrub/baseline.py --engine ENGINE
--duplicates STRATEGY --roots 'hdf5~mpi' openpmd-api` in fresh processes:

| Strategy | Stock `clingo` | Before: `maxsat-factory`, `maxsat`, `maxsat-cold` | After: `maxsat-factory` | After: `maxsat` |
| --- | --- | --- | --- | --- |
| `none` | `yyr7yd6` | `qz2ab37` | `yyr7yd6` via clingo | `unsupported` |
| `minimal` | `yyr7yd6` | `yyr7yd6` | `yyr7yd6` via clingo | `unsupported` |

The table shows the second root. The first is always HDF5 1.14.6
`l3jtopng5bhvselouybnqmp7x7j4fbsg`. The other two hashes and their
only differing variants are:

* `yyr7yd6tfmks64d5g5dxtx3epym6f3pp`: `openpmd-api@0.17.1~hdf5+mpi`
  and `adios2@2.13.0+mpi` (`hcwhewp`). Both have build/link edges to
  Open MPI 5.0.11 annotated with `mpi`. No openPMD → HDF5 edge.
* `qz2ab37irszhu4z22zesljoc77c5twrr`: `openpmd-api@0.17.1+hdf5~mpi`
  and `adios2@2.13.0~mpi` (`rfqebkj`). The two MPI edges disappear,
  and openPMD links to serial HDF5. The openPMD → ADIOS2 edge changes
  child hash. Conduit, MGARD and ParMETIS still require the same MPI.

Both closures have 88 nodes and 475 variant values (295 booleans, 146
strings, 34 lists). Stock has 650 edges, 219 with virtuals, versus
649 and 217. Sorted compact JSON SHA-256 prefixes for ordered hashes and
the graph restricted to `paired.NODE_FIELDS`: `45f65d837fdd551e` /
`2c31c4c9fe9b16af` versus `ed41882a22b6f529` / `72ee982fe77db81d`.
`same_dag` reported `variant regression: adios2, openpmd-api` for `none`.

`BuiltinRecipes.test_openpmd_can_disable_hdf5` originally compared
standalone results against **stock** `asp.Solver` with duplicates `none`,
not the factory default `minimal`. It also expected `~hdf5` and no direct
HDF5 edge. The historical [PubGrub profile](lib/spack/docs/design/pubgrub-solver.md#parallel-io-benchmark)
varied openPMD's `hdf5` but not its `mpi`. A separate current `pubgrub`
control chose `~hdf5+mpi` but GCC 12.4 and different hashes. Neither
that control nor a prior run's hashes substitute for stock.

## Is this a tie?

For each strategy a private probe solved the unmodified stock request,
then reused the grounded clingo 5.5.0 control. It assumed pairs of
`attr("variant_value",node(0,"openpmd-api"),NAME,VALUE)` atoms for
`hdf5` and `mpi` without introducing new CLI pins or waiving their costs.
All searches exhausted. Each single flip attained **the entire original
37-component optimum**, including zero error cost. The root
`variant_penalty` atom charged 2 for `hdf5=False` or 2 for `mpi=False`;
both false cost 4. The child MPI setting is imposed, not another
non-default penalty. Both single flips had stock build cost 84. Even
`minimal`'s final edge-version cost was identical (567).

A second probe constrained each of the two openPMD candidate IDs in the
last factory snapshot, keeping all native prices. Each attained the same
native objective within its strategy, and both closures reconstructed to
the graphs above. With `none`, the first alternate solve selected two
unexpanded choices (ADIOS2 and PRRTE); that relaxation was not evidence
of a legal graph. Excluding **all** unexpanded choices still yielded the
same optimum and the stock graph. No preference for either Boolean can
be inferred from these costs.

## Boundary and controls

The [adapter](lib/spack/docs/solver/maxsat-design.rst) detects an active
root-to-root variant requirement incompatible with a requested root,
with at least two unpinned Boolean terms in its guard. Here that is
`+hdf5+mpi` imposing `hdf5@1.8.13:+mpi`. It declines before the first
optimization request. The factory uses its existing intact clingo retry;
standalone MaxSAT reports `unsupported`, not `unsat`. No stock, worker,
pricing, graph comparison or PubGrub policy changed.

* Before the guard the strict OpenPMD test failed on the second root,
  and a no-search regression failed in both strategies. An initial
  guard missed `hdf5~mpi openpmd-api hdf5` because the last preferred
  target hid the pin. Checking every target request catches both orders.
* The guarded factory's settings, costs, ordered hashes, complete typed
  nodes, empty eligible and reused sets matched stock in both strategies.
  `factory_problem` correctly rejects these as native results. The live
  regression checks the full stock DAG, `~hdf5+mpi` and missing direct
  HDF5 edge. Mocked unified and partial retries receive the original
  sequence once, without mutation or native optimization.
* Pinning `openpmd-api+mpi` or `openpmd-api+hdf5` leaves one repair.
  With `none`, native factory and standalone matched stock exactly on
  each respective graph. `+hdf5` also passed a `minimal` control.
  Repeating openPMD with a `+mpi` pin in either order stayed native.
  Pinning both positive features still proves a conflict before search.
* **Conservative coverage loss:** `openpmd-api~adios2` still leaves
  both guard terms unpinned. Under `none`, both choices cost 2 at root
  variant priority, but keeping MPI instead of HDF5 costs 1 vs 0 at
  non-root version priority and 48 vs 21 at build priority. Native
  previously matched stock (`+hdf5~mpi`, `xlnyqhw`, 25 nodes, 133 edges).
  The guarded factory matched the same graph via clingo; standalone
  declined. The pre-search guard cannot certify lower-priority differences.
  A general native tie-break and a narrower certified test remain open.
* Twelve focused `check_live.py --maxsat` tests passed, including
  partial variant imposers, other round ties, mandatory serial HDF5
  conflicts and direct dependency guards. Ruff lint, scoped Ruff
  formatting, Python 3.8 grammar, 3.12 compilation and `git diff --check`
  passed. Whole-file formatting of `check_live.py` also reports two
  pre-existing regions outside the changes; they were left untouched.

Ubuntu 24.04 Zen 2, Python 3.12.3, hash seed 0, builtin `9bf2c8fb3753`,
cached clingo 5.5.0 LEGACY, configured GCC 12.4/13.3/14.2 and LLVM
externals. Both target engines selected GCC 14.2.0 and glibc 2.39.
Unchanged release worker `17e55e8c01a9` via private link. Offline
private HOME, configuration, cache and empty store, bootstrap, reuse
and answer cache off for the comparison. Nice 15, exclusive P342 lock,
wait outside caps, 120 s search and 180 s process limits for fresh
baseline runs. No large-workload or performance claims.
