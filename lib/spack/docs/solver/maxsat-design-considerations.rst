MaxSAT design considerations
============================

The goal is a valid Spack graph with the same policy choices as clingo,
not a reproduction of its grounding algorithm. In the decisions below,
**required** means that removing the behavior can change an observable
result. **Optional** describes an implementation technique that must earn
its cost. See :doc:`maxsat-design` for the underlying algorithm.

Correctness and policy
----------------------

* **Required: dependency support and cycle rejection.** A parent must
  select a compatible child. Conversely a selected package must be
  needed. Two otherwise unreachable packages can support one another,
  so checking incoming edges alone is insufficient. Learning a cut only
  when a cycle occurs is optional; eager acyclicity constraints would
  also work but charge every solve for potential cycles.
* **Required: separate build contexts.** A bootstrap tool may need an
  older release of itself through another build dependency. One version
  per package rejects legal builds; unrestricted copies can violate
  sibling constraints. Numbered slots are one possible representation.
* **Required: ordered objectives.** A better dependency version must not
  compensate for failing an additional input. Preserve all ties until
  lower priorities are optimized. A particular assignment among models
  tied at every priority is not proof of better policy, but different
  hashes matter to lockfile stability. Report differences separately.
* **Required: variant parity.** Any different variant value on a
  corresponding root or dependency is a release-blocking regression.
  This includes tied solutions and reused specs. A recipe default is
  not a substitute for the value clingo selected in the same solve.
* **Required for partial solves: conditional pricing.** A price is an
  optimization penalty, not money. If serial HDF5 is deferred while
  NetCDF needs parallel HDF5, HDF5 is a dependency in that round. Pricing
  it as a root gives its preferences undue priority. If two solved inputs
  request the same slot, charge once. The semantics are necessary; two
  extra Boolean variables per candidate are not. A role proven constant
  after maximizing coverage can use ordinary prices. A single feasible
  model is not proof: another equally large subset may win later.
* **Required: distinguish reuse from retention.** A mirror or environment
  offers artifacts subject to source policy. Reusing a build pins its
  dependency hashes. A retained concrete input is already a decision,
  not a preference that a source exclusion can erase. Compare actual
  reuse decisions because rebuilding can produce the same hash.

Performance trade-offs
----------------------

Lazy recipe expansion is optional but avoids evaluating much of the
repository. It requires rechecking every selected candidate and restarting
when domains change. The persistent process and delta protocol save
startup and transfer overhead; cold snapshots remain a correctness
control. Reusing old lower bounds without proof is unsafe. Revalidating
unit-cost cores reduced build-count SAT calls from 13,598 to 608 in the
P3.2 HPC experiment. That is a call count, not a wall-time ratio.

When pricing a new package domain, Python resolves the recipe's
``pkg.fullname`` once, not for every candidate. Duplicate build slots
can share this recipe key for version costs, variant changes and guards.
They still have distinct worker keys and prices. Recompute the key on
each declaration, including after a restart; do not carry candidate IDs
or decisions across domains. In two fresh HPC100 factory pairs (P3.44),
median Python CPU for snapshot assembly fell from 1.025 to 0.549 seconds
with byte-identical worker requests. These assembly times exclude recipe
expansion, worker calls, cycle and unification cuts, and compiler tie checks.

Fresh variant pricing can reuse a recipe definition's default **values**
across domain restarts. ``RecipeDomains`` keeps the immutable tuple for
one solve round, indexed by the declaration, not the variant name: two
conditional definitions can have different defaults. Determine the
active definition, preferred values and penalties for each candidate
as before. Do not cache the mutable ``VariantValue``, spec or charge here.
Historical candidates use the uncached path. In two fresh HPC100 pairs
(P3.45), median CPU in ``variant_changes`` after the first epoch fell
from 0.792 to 0.216 seconds with the same 53 worker requests.

Distinguish a **domain restart** from a worker call. A new variant
choice for an already materialized recipe invalidates its candidate
IDs. Python collects other requests in the current frontier, then
replays known rules for unchanged domains on a new ``Metadata`` object.
Replay itself can discover a new choice before sending anything. In
P3.47, four of the 13 HPC100 restarts followed no worker call in that
epoch. Earlier proposals still informed later expansion; treating all
32 calls before the final epoch as removable would be incorrect.

One kind of constraint survives a restart **by path**, not by ID. In
non-partial MaxSAT, remember each directed cycle of package or slot
keys seen in this round. Once all its edges exist again, create a new
witness for an absent edge. Each candidate requiring the next key
excludes that edge's position from the witness. Selecting every edge
would leave no witness, regardless of how the candidates were numbered.
If an edge is missing, wait for later expansion, even across another
restart. Never reuse the old witness, candidate list or price. A newly
expanded candidate may supply an edge not covered by the cut, so still
check every selection for cycles. In P3.63 this avoided 14 of 48 worker
requests on fresh HPC100 without changing any of the 12 restarts.

One rejected candidate can expose several repairs. First try changing
the recipe's ``when`` guard: one change can avoid the entire group.
If a conflicting predicate instead invalidates the domain, collect
other **currently true** Boolean conflicts under that same guard before
rebuilding. For example, Trilinos ``~tpetra`` conflicts with enabled
``amesos2``, ``ifpack2`` and ``muelu``. Only expose the opposite values
as choices; do not turn them into requirements or change the defaults.
Skip this batching for compiler conflicts and partial solves. A sibling
must be a single Boolean with an unconditional definition, not a version
range, dependency predicate or compound constraint. Changing discovery
order can change intermediate prices and choices, so compare the final
graph, costs and reuse rather than assuming identical worker traffic.

For a virtual proxy, share the matching candidate IDs for each request
only within that ``Metadata`` object. The proxy lists candidates from
its providers in order. Widening even one provider can shift the IDs,
so the longer-lived recipe match cache is not safe for these answers.
Apply target, guard and sibling restrictions per edge as before. In two
fresh HPC100 pairs this avoided 47,640 MPI candidate checks per solve
without changing any of the 53 worker requests or ordered selections.

For a fresh recipe child, a direct guard tests a candidate, not the
whole edge. Cache the Boolean for each candidate ID and ordered tuple
of conditions and required truth values alongside the recipe's request
matches. Invalidate both when that domain changes. Always apply the
current edge's target and sibling restrictions first; two edges need
not reach the same IDs. Do not reuse guard results for a proxy, an
inventory-extended domain, a virtual that may be frozen later, or a
transitive predicate. In two fresh HPC100 pairs (P3.52), median Python
CPU for all cached-rule expansions fell from 2.287 to 2.073 seconds.
Worker requests and decisions were unchanged; end-to-end wall time
did not improve in both pairs.

A failed guard check can also rule out other guesses for the **same
fresh parent node**. For example, ``py-libcst`` independently requires
Python on a link/run edge. Its tests for Python through 3.12 and Python
3.14 or later cannot both hold. Intersect the active, node-local link/run
requirements with the ranges guessed true. Reject an empty intersection,
or one wholly contained in a range guessed false. Use Spack version
lists, not the currently selected version or a list of releases observed
so far. Never use one failed child match as proof against another guess.

Apply this only in a non-partial round, to plain version predicates
on one real, non-provider child. A build-only or conditional dependency
does not establish a shared link/run child. A run edge at the right
version does not imply a build edge. Ignore tests with edge attributes,
virtuals, additional constraints or multiple dependencies. Do not reject
an installed parent, a different node, or an ID in a later domain.
P3.67 reduced fresh HPC100 from 34 to 29 worker requests. Intermediate
choices changed; final choices, costs, typed graph and reuse matched.

Keep a reconstruction reason per rule, even when several rules share
one child edge. These labels describe the graph before patch injection.
In P3.59 an **experimental** per-reconstruction label cache saved 52 and
128 ms of assembly CPU on fresh HPC100, but neither reply-to-answer nor
total wall time improved in either order. The cache was not adopted.
Hash assignment took 2.028 of 3.872 seconds after the final reply in
one instrumented solve. The 393 package content hashes covered 392
qualified package names; a name alone cannot identify the applicable
patches, source artifacts or multimethods.

Instead, shorten the shared canonical-source pass. ``RemoveDocstrings``
filters standalone strings in the containing suite. Once it reaches
an expression statement it can stop there: an expression cannot contain
a class or function definition. Keep traversing compound statements for
nested definitions and leave directive removal to its own pass. In P3.69
this saved 0.263 and 0.303 CPU seconds in canonicalization on HPC100,
not a demonstrated reduction in whole-solve time.

P3.5 improved policy fidelity but the 100-root serial HDF5 median rose
from 16.45 to 21.26 seconds without local reuse. This comparison does
not isolate pricing from other changes. Optimize the representation,
not the policy. Check compatible and conflicting cases, with and without
reuse, and reject comparisons with different coverage, edges or hashes.
Frozen inventories are optional measurement controls: they isolate
selection from network and index changes, not mirror download performance.
