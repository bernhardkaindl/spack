# Solver status and P3.4 handover

Through P3.3 the QA prototype resolves bounded Linux/GCC requests jointly
or independently. Python owns lazy recipe evaluation and reconstruction;
Rust runs core-guided MaxSAT, with PubGrub replay for contradictions.
Clingo remains the only production backend. With local reuse, the last
100-root checks matched all ordered graphs and reuse choices. Joint medians
were 35.36 s clingo / 14.87 s MaxSAT; separate medians were 343.08 / 18.14 s.
The [overview](lib/spack/docs/solver/maxsat.rst) and
[design](lib/spack/docs/design/pubgrub-solver.md) explain scope and evidence.

## P3.4: `unify: when_possible`

1. Use [solve_in_rounds](lib/spack/spack/solver/asp.py) and
   [when_possible.lp](lib/spack/spack/solver/when_possible.lp) as the oracle.
   Record solved input indices, eligible and selected hashes, typed DAGs
   and the failing remainder, not just the final verdict.
2. In [live.py](share/spack/qa/pubgrub/live.py), give each remaining input
   a solve/skip choice. Minimize skipped inputs ahead of ordinary costs.
   Require progress. Do not impose a skipped constraint or use a joint
   contradiction shortcut to reject a partially solvable request.
3. Keep the initial inventory selection fixed. Offer complete concrete
   closures from successful rounds, even with local reuse off. Start fresh
   search state on the remainder; do not leak objectives, cuts or pins.
4. Check compatible, conflicting, non-greedy and impossible inputs; compare
   two reversed-order pairs including a 100-root conflict. Time the whole
   request. Do not count mismatches, unsupported cases or timeouts as wins.

Review especially same-name inputs, skipped roots still required as
dependencies, tie-breaking among maximum subsets and failure after partial
progress. Existing concrete roots are a separate input path from installed
reuse: report limitations rather than substituting an abstract request.
Keep changes in QA until policy, dispatch and lockfile contracts are met.
