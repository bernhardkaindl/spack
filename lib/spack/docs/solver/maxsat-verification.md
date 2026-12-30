# Deferred work: verifying lazy variant preferences

## Decision

Keep `maxsat-verify` opt-in. It is not a prerequisite for compiler modeling
or a gated integration prototype. It is **not** safe to skip validation of
the selected DAG. The ordinary solver must still expand selected candidates,
enforce hard constraints, cut cycles and check reconstructed specs. Unsupported
semantics need an explicit fallback before a production rollout.

What is deferred is proving preference quality. A selected non-default variant
can be free if a dependency directive requires it. A currently unselected,
unexpanded parent might supply that directive. Without verification the solver
can return a valid but more expensive solution, even within generated domains.
This matters for any future promise of exact lexicographic optimality. Neither
mode proves global optimality over absent versions, variants or targets.

## Existing experiment

At convergence, `hidden_imposers` runs a cold optimistic solve. It lets
unexplored candidates waive charges reachable through possible recipe paths.
Unknown children retain all discounts. A strictly better bound triggers
expansion of selected witnesses and reoptimization. Equal costs are useful
only if the relaxation includes every possible discount and the candidate
universe is fixed. Budget exhaustion is not a certificate.

On HPC 100 with minimal duplicates, ordinary solving took 18.10 s in P3.18;
verification exceeded 166 s. A P3.19 timed sample of the same verification
workload showed repeated calls taking 3.7-3.9 s each between seconds 24 and
61, including 2.1-2.3 s rebuilding reachability. No snapshot restart was
observed in that interval. Potential source/price pairs fell only from
239,861 to 239,270 (about 34% of the unfiltered pairs remained). This is
partial-run evidence, not a completed solve or a breakdown of Rust CPU time.

## Resume criteria and design

1. Count unknown-child fallbacks separately. Cache per-candidate direct
   directives and reverse recipe paths within a domain generation. Invalidate
   on domain changes, provider changes and new duplicate slots.
2. Update affected reachable sets incrementally; handle cycles by fixed point.
   Compare with full recomputation before enabling pruning. Keep optimistic
   prices separate from the ordinary incremental worker's learned state.
3. Test against exhaustive small graphs with guards, shared children, reuse,
   duplicate slots and conflicting variant values. Compare full objective
   vectors, not just hashes. Reject any bound above the exhaustive optimum.
4. Repeat paired HPC 10/100 and expensive unsatisfiable cases, recording
   wall time, cold solve count, restarts, peak memory and quality differences.
   Do not enable by default without a demonstrated need and bounded overhead.

## P3.28: equal prices do not imply variant parity

`maxsat-verify` cannot resolve a tie between **different** optimal variants.
To test this independently, run the production first partial round, then
optimize again on the same grounded clingo control, holding root coverage
fixed and assuming only the indicated variant values. Adding those values
to the input specs instead would also change their CLI defaults and costs.
The [QA probe](../../../../share/spack/qa/pubgrub/probe_variant_ties.py)
reports the unmodified production choice, full vectors and the actual
`variant_penalty` atoms for these three packages.

With clingo 5.5.0, `reuse: true`, an empty store, minimal duplicates and
the concretization cache off, **each of the first three rows attained
the identical 38-component optimum within each workload**:

| Axom | Chai | Root paying 2 | First-round production choice |
| --- | --- | --- | --- |
| `+mpi~umpire` | `~mpi` | Axom `~umpire` | Three roots |
| `+mpi+umpire` | `~mpi` | Umpire `+mpi` | Neither |
| `+mpi+umpire` | `+mpi` | Chai `+mpi` | JupyterLab 101 |
| `~mpi+umpire` | `~mpi` | Axom `~mpi` | Not optimal |

On three roots the last row lost at the built **non-root** variant penalty
(2 vs 0), despite needing two fewer builds. On 101 it lost at the built
**root** variant penalty (22 vs 20). All four 101 probes deferred only
`py-jupyterlab@4.6`. Adding `gsl` or `libpng` individually to the three roots
changed the build count from 58 to 59 but preserved the three-way tie and
the production choice. Adding just the two conflicting Python roots also
preserved that choice despite deferring JupyterLab: deferral alone does
not explain the 101-root selection. Pinning only `axom+mpi+umpire` left
the middle two rows tied on both workloads. On 101 pinning Axom to values
already selected **changed** production Chai to `~mpi` without changing
the optimum vector.

```console
bin/spack python share/spack/qa/pubgrub/probe_variant_ties.py
bin/spack python share/spack/qa/pubgrub/probe_variant_ties.py gsl
bin/spack python share/spack/qa/pubgrub/probe_variant_ties.py \
  py-jupyterlab@4.6 py-jsonschema~format-nongpl
bin/spack python share/spack/qa/pubgrub/probe_variant_ties.py --pin-guard
bin/spack python share/spack/qa/pubgrub/probe_variant_ties.py --jupyter
bin/spack python share/spack/qa/pubgrub/probe_variant_ties.py --jupyter --pin-guard
```

### Guarding transfers of a root variant charge

The partial adapter now inspects other root directives that could force
the Boolean needed to repair a local conflict, even if the directive is
inactive on the preferred candidate. For example, `chai+mpi` requires
`umpire+mpi`, resolving Umpire's conflict between `~mpi` and the
`+mpi3_shmem` imposed by Axom. When Chai is unpinned, changing it can
transfer the penalty without improving any objective. Both the unpinned
101 and the three-root case still go to clingo before optimization, as
does the previously missed case with only Axom's guard pinned.

For `axom chai+mpi umpire`, Chai's directive is required if all three
requests are solved. This case now runs natively without pinning Axom.
The exception requires a single Boolean repair on a mandatory link/run
or enabled test edge, no historical candidates for the three participants, full input
coverage, zero built-root variant penalty and the actual imposing source
in the selected graph. Otherwise the factory retries the original inputs
with clingo. This settles the detected charge transfer, not arbitrary
ties elsewhere in a DAG.

```console
bin/spack python share/spack/qa/pubgrub/check_live.py --maxsat \
  BuiltinRecipes.test_partial_variant_imposers \
  BuiltinRecipes.test_native_partial_default_features \
  BuiltinRecipes.test_jupyter_variant_parity
```
