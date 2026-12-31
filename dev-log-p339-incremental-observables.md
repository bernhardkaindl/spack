# p339: virtual version choices and successful Spack results

## 2026-12-31 - scope

`solver/p339-incremental-observables` starts at verified `5da1f0059b85`.
The [p338 experiment](dev-log-p338-incremental-proof.md) found eight
different shown answers for a single mock mpileaks DAG. A version on
the virtual MPI node and its satisfied ranges changed, not the real MPI
provider's version.

Audit which consumers can see these differences. Keep p338's strict
full-answer test and the production pre-ground exclusion. Only consider
a separate QA proof of a narrower, successful-result contract, and only
on 5.5.0 LEGACY. Reject errors and unsupported cases. No large run.

## 2026-12-31 - consumer audit

**Not equivalent as raw answers.** A narrower QA question is justified:
for a fixed program, repository, inputs and reuse lookup, does every
optimum reconstruct the same successful concrete result? Keep the
full stock answer for all consumers. Never edit, cache or return a
projected answer.

* [ASP](lib/spack/spack/solver/concretize.lp#L400) may choose one
  version (or none) for a `virtual_node`. The same
  [satisfaction rules](lib/spack/spack/solver/concretize.lp#L432)
  can derive several `node_version_satisfies` facts. These facts have
  meaning **during search**. Do not remove rules, requirements, facts
  or constraints from the program or the optimization. Keep provider
  selection, virtual root and [virtual edge](lib/spack/spack/solver/concretize.lp#L1155)
  information, and every cost and priority.
* [The stock callback](lib/spack/spack/solver/asp.py#L798) keeps all
  shown atoms. With errors it adds unshown diagnostic inputs.
  [ErrorHandler](lib/spack/spack/solver/asp.py#L621) returns immediately
  only if there are no errors. [Error causation](lib/spack/spack/solver/error_messages.lp#L91)
  reads **both** version and satisfied constraint and can name the
  selected version. Reject every error, even a zero-weight one.
* [Answer](lib/spack/spack/solver/result.py#L119) retains every
  `attr`, plus priorities, costs and model count. The
  [cache](lib/spack/spack/solver/asp.py#L398) stores this object and
  statistics under the full program/rules key. A cache hit reconstructs
  from it, not from a DAG snapshot. Changing a virtual version can
  change these bytes. No cache compatibility claim.
* [Result construction](lib/spack/spack/solver/asp.py#L853) passes a
  copy of the attributes to `SpecBuilder`, not to the criteria builder.
  [SpecBuilder](lib/spack/spack/solver/asp.py#L3206) skips `*_satisfies`
  and skips actions on a node whose name the **same repository** calls
  virtual. `version` on a real provider, `hash`, `variant_selected`,
  `node_flag`, `depends_on` and `virtual_on_edge` can change the result.
  Keep even otherwise ignored attributes except the two exact
  virtual-version cases. [Criteria](lib/spack/spack/solver/result.py#L53)
  use the cost vector and `opt_priority`, not these attributes.
* [Postprocessing](lib/spack/spack/solver/asp.py#L3406) rebuilds
  [provided virtual ranges](lib/spack/spack/repo.py#L2177) from matching
  recipe clauses on the concrete provider, not the chosen virtual
  version. [Root matching](lib/spack/spack/solver/result.py#L213) and
  [single-spec concretization](lib/spack/spack/concretize.py#L329)
  take the first providing package name and its minimum duplicate ID.
  `Result` also checks [satisfaction](lib/spack/spack/spec.py#L3511)
  against the frozen ranges. An ambiguous provider order is not proof
  of an unambiguous virtual-root mapping.
* [Graph](lib/spack/spack/cmd/graph.py#L82), [spec](lib/spack/spack/cmd/spec.py#L111)
  and [solve solutions](lib/spack/spack/cmd/solve.py#L109) consume
  concrete specs, including flags, virtual edges and provided ranges.
  `solve --show asp` prints input; `output` is accepted in the option
  list but has no raw-model printing branch here. `solve --show opt`
  also prints `nmodels`, which [Result equality](lib/spack/spack/solver/result.py#L241)
  compares. Counts, statistics and timers are search observations, not
  implied by uniqueness. Do not equate two solver invocations merely
  because their concrete graphs agree.

Verified the worktree's stock factory, 5.5.0 LEGACY `clingo.Control`,
`domain,0`, `usc,oll`, `opt`, `auto`, enumeration assumptions enabled.
Private empty store, cache and config, bootstrap disabled, GCC 13.3.0,
`PYTHONHASHSEED=0`, builtin recipes `9bf2c8fb3753`. Mock repo classifies
`mpi` as virtual and `mpich`, `zmpi`, `mpileaks` as real. The decoder
returns `NodeId(id='0', pkg='mpi')`. Serial nice 19, 6 GiB address-space
cap, per-process timeouts. No builtin solve yet.
