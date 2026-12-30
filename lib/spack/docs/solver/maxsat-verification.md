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
