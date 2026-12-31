Native MaxSAT solver design
===========================

The :doc:`MaxSAT prototype <maxsat>` separates package semantics from
Boolean optimization. Python knows how to interpret a Spack package,
which installed artifacts are eligible and how to construct a concrete
spec. The native worker knows only finite alternatives, implications and
ordered costs. Changing a recipe does not require recompiling Rust.

From a request to a graph
-------------------------

The implementation lives under ``lib/spack/spack/solver/maxsat``.
The solver factory selects the Python bridge in ``__init__.py``. The
PubGrub and MaxSAT QA drivers share the adapter, not a search algorithm.

The factory binds the request's ``SpackContext`` to its recipe cache.
All rounds use that context's configuration, repository, compiler cache
and reuse selector, including when callers supply their own context.
The standalone QA adapter defaults to the process context only when
creating a cache without an explicit context. Repositories other than
``builtin`` still require clingo.

1. ``adapter.py`` creates domains from requested specs, repository metadata
   and the configured inventory. A key identifies a package slot or an
   auxiliary decision. Each candidate has an integer ID local to the key.
   The same version can have multiple candidates for different variants,
   guard outcomes or installed hashes.
2. ``encoding.py`` sends a finite snapshot or a delta to the worker.
   The initial snapshot can omit constraints on unexpanded candidates.
   It is a relaxation, not yet a legal installation plan.
3. ``worker/src/maxsat.rs`` optimizes that snapshot and returns candidate IDs,
   costs and per-priority statistics. Python expands newly selected
   candidates and repeats until no selected rule is missing. If expansion
   introduces new variants, restart with new domains rather than changing
   the meaning of an ID in place.
4. Python reconstructs the selected specs, verifies dependency edges,
   guard outcomes and concrete pins, and assigns DAG hashes. A discrepancy
   is not an acceptable solution.

Hard constraints
----------------

The worker allocates one SAT literal per candidate and asserts candidate
zero of the synthetic root. It encodes at most one choice per key with
pairwise exclusions for small domains and a linear prefix encoding for
wider ones. An absent package has no selected candidate.

For example, if candidate A requires either B1 or B3, emit the clause
``not A or B1 or B3``. An empty allowed set rules out A. Conversely,
every selected non-root candidate needs at least one selected parent
requiring that key. This prevents extraneous choices on acyclic graphs.
Support alone does not establish reachability: two disconnected nodes
could support each other. The live adapter checks all selected components
for cycles and adds a constraint that breaks at least one offending edge.

Build-only dependencies can route to separate slots. The adapter merges
one parent's requirements before choosing a slot. It rejects incompatible
choices in a common build environment, including link and run closures.
Installed candidates preserve dependency hashes rather than merely
selecting another build with the same version.

Reuse and retained roots
------------------------

The native bridge passes the original inputs to Spack's
``ReusableSpecsSelector``, including the environment's source factory.
Detected host compilers must also be eligible under the external filters.
An external Clang compiler occupies a different slot from a built LLVM
library. Reusing a package preserves its historical build dependencies
without forcing a new client to use those same build tools.

The selector can offer an already spliced artifact even when no new
splicing is requested. Reuse the deployment hash and check its non-build
dependencies against the selected inventory. Do not substitute the old
build graph or add its nodes as extra candidates.

An existing concrete root is mandatory, not just a reuse preference.
For a root-only ``/hash`` reference, use the shared Spack lookup with the
solver's context. Match all constraints in the request and key the result
by the resolved spec, as in clingo. Leave dependency hashes to clingo
and keep the original requests for a retry, including in partial rounds.
Pin its exact hash and supply its link/run closure even when ordinary
reuse is off. After reconstruction, use ``ConcreteSpecsByHash`` to give
shared dependencies a single identity across fresh and retained graphs.
Check store deprecations and the ordered input-to-root mapping before
returning a Spack ``Result``. The solver retries restricted-domain
failures with clingo instead of publishing a partial graph.

There is a separate pre-search check for a unified pair: one retained
concrete root and one explicit Boolean edit of its direct link/run
dependency. The concrete input literal imposes the child's exact hash,
even for a build/link edge. With one slot for that real package, the
opposite Boolean cannot satisfy the edit. Report the explicit request,
retained root and actual pinned child with their hashes and edge type.
Neither an offered reuse candidate nor today's recipe can supply this
edge. Check input validity before reporting a conflict. Leave malformed
variants to clingo, and skip this proof for ambiguous or conditional
variants, additional constraints, duplicate slots, providers, toolchains,
splices and partial rounds.

The adapter uses Spack's requirement parser for local version and Boolean
constraints. It loads ``all`` defaults on demand, respecting per-package
overrides. An active ``one_of`` group requires exactly one match and
``any_of`` at least one. The index of the first match contributes to the
requirement cost, after coverage and before version preferences. A conflict
with X is ``one_of: [X, "@:"]``. The adapter generates Boolean alternatives,
rejects violating candidates including artifacts and rechecks the closure.
An unconditional named provider can replace a default virtual provider.
MPI provider alternatives use the existing provider choices and their
configured order. For a supported soft preference on MPI or zlib-api,
the virtual choice links to candidates from both providers. Charge the
nonpreferred choice once at requirement priority. Require a zero-cost
witness with a common virtual version and no competing requirements;
otherwise retry with clingo. See ``maxsat-package-preferences.md`` for
the restrictions on consumers, configuration and reuse.

Lexicographic optimization
--------------------------

An objective is an ordered list of weighted penalties. A lower-priority
saving can never compensate for a higher-priority loss. The Rust worker
uses CaDiCaL incrementally within a snapshot:

* Assume all remaining positive-cost literals at this priority are false.
  If the assumptions fail, extract a conflicting subset (a core).
* At least one core member must be true. Add the smallest weight to the
  lower bound, subtract it from each member, and require at least one
  member. Auxiliary penalties charge for additional true members.
  For example, if two choices each cost three and both must be true,
  paying three for the core still leaves three to charge.
* When the residual penalties can all be false, fix that optimum, not
  the entire assignment. Lower priorities can still distinguish tied
  models. A conflict without any failed assumptions means the hard
  constraints are inconsistent.

Worker lifetime and correctness
-------------------------------

Both ``--maxsat`` and ``--maxsat-stream`` use protocol version 1. Each
request and reply carries the version. Rust checks it before applying
deltas, and Python checks it before interpreting a verdict. Incompatible
workers cause a warning and clingo fallback through the solver factory.

A positive hard timeout starts with the streaming worker for each solve
round, after inventory selection. Domain restarts do not reset it. A timer
kills the worker even during blocking pipe I/O. Python recipe evaluation
is not preempted; it can delay reporting expiration. On interruption the
context manager kills and reaps the worker rather than waiting for a reply.
Neither event launches a second solver. An intermediate snapshot is not
a validated incumbent, so best-effort timeouts go directly to clingo.

``--maxsat-stream`` reads newline-delimited JSON. A live frame declares
new dense domains and their prices, and appends requirements to existing
candidates. A new declaration of the root starts another domain epoch.
The worker process persists, but each accumulated snapshot gets a fresh
SAT instance. In particular, adding new parents can weaken a support
clause, so retaining the old clause would be unsound.

For unit costs, the worker can propose previously disjoint cores using
key and candidate ID pairs. After fixing the current higher priorities,
it checks whether any proposed group can be entirely false. Only proven
groups contribute to the new lower bound. A matching ID alone never
justifies copying an old optimum.

With ``unify: when_possible`` each input can be solved or skipped.
Minimize skips first and require at least one solved input. Each next
round gets fresh search state and may reuse the concrete closures of
previous rounds. This is different from refining one lazy snapshot.
Independent solves share no such decisions. The factory filters reusable
artifacts once against the original inputs and retains that inventory
across rounds. It checks each ``Result`` against the chosen input indices,
including which requests remain unsolved. It buffers the rounds until all
inputs are covered, so a late failure can retry the entire request with
clingo without publishing two different answers for an input.

Explicit splices run during result construction. Offer the **validated**
roots to the next round, including any replacement dependencies, never
the worker's pre-splice graph. Keep the original build graph attached
for provenance, not as an extra source of reuse candidates. If a carried
deployment lies outside the next round's architecture domain, abandon
the staged plan. Automatic splicing still requires clingo.

For direct compiler constraints, check selected inputs against active
language edges. Forbid the combination of a solved input, a fresh build
and an incompatible compiler version. The same cut must allow skipping
that input or using a matching historical artifact. For competing GCC
and Clang requests on one package, give each fresh candidate a separate
ID per family. The solved input selects compatible IDs, and the selected
family determines the language edges and runtime dependencies. Reused
artifacts keep their historical compilers. A family common to all clients
is preferred for unpinned dependencies.

On a fresh unified build a direct ``%llvm`` pin can be satisfied by an
active C or C++ edge. If no matching Clang provides Fortran, leave that
language to the configured GCC and include its runtime. Never reinterpret
an explicit ``%fortran=llvm`` request this way.

Conditional root preferences
----------------------------

An input requesting serial HDF5 can be deferred while parallel HDF5 is
still required by two selected clients. In that round HDF5 is a dependency,
not a root. For each requested slot, the worker takes the logical OR of
its solved input literals. Each candidate then has two price literals:
selected and active as a root, or selected and not active as a root.
Only one can be charged, even when several inputs name the same slot.
The same split applies to fresh and installed candidates.

These literals affect costs only. They do not support an otherwise
unreachable package. The worker adds them after coverage optimization
and the adapter verifies their values against the selected inputs before
discarding them. An explicitly requested root variant does not incur a
default preference penalty. If preferences tie, minimizing fresh builds
can distinguish the alternatives even without installed packages.
The final dependency-guard tie-break favors guards active on the preferred
root. In partial solves an unpinned guard can impose a value that conflicts
with another root's preferred configuration. Disabling the guard or
changing the other root can have the same cost. In this case defer to
clingo before optimizing rather than guess how it will break the tie.

In both unified and partial solves, a preferred root's link or run
requirement can conflict with an explicit request for another root.
If the requirement specifies variants and two unpinned Booleans in its
guard can each disable the edge, the factory retries the original inputs
with clingo. For example, with serial HDF5, openPMD can keep MPI or keep
HDF5. Either change can cost the same even if it imposes different
variants on ADIOS2. This is a conservative check before optimization,
not a proof that all lower priorities tie. The standalone MaxSAT adapter
reports ``unsupported`` rather than choosing one graph.

Check every request for the package. A wildcard such as ``mpi=*``
does not pin a guard or supply a value to validate. On an unconditional
variant it leaves the choice open. For a conditional variant, defer to
stock: matching a spec requires the variant to exist, but clingo's input
clauses omit the wildcard.

Any variant mismatch against clingo blocks adoption, even for tied
solutions. Compare the complete variant values on corresponding nodes,
including build-only and reused dependencies. Matching roots by name
alone can hide different copies of the same package. The paired checks
follow typed dependency edges from corresponding inputs and flag variant
changes before comparing build counts or targets. Ambiguous mappings
cannot establish parity.

Validation boundary
-------------------

Before a proof or worker startup, check names and prevalidate nonempty
variant values on every original abstract root, including in partial
rounds. If no definition accepts a value, let clingo handle the original
inputs. Otherwise candidate construction can turn a malformed Boolean
into a generic value error or omit its package name. Do not revalidate
concrete inputs against current variant declarations.

Apply the same boundary to version availability. The original abstract
inputs (including named dependencies) and configured version policies
must have witnesses before either a proof or a search. A declared release
is sufficient, not necessary: stock can also see reusable, external or
ad hoc versions. Retry the original inputs with stock if eligibility is
unclear; never diagnose missing versions from the bounded domains.
Without a checksum requirement stock accepts an exact input as ad hoc.
With ``SPACK_CONCRETIZER_REQUIRE_CHECKSUM`` present, even if empty,
filter declarations for packages with code using ASP's predicate before
ranking or constructing fresh candidates at **every** dependency depth.
Do not filter the concrete inventory as if it were source metadata.
See ``maxsat-package-preferences.md`` for the policy and recipe guards.

Before a unified search, follow mandatory link/run edges breadth-first
from explicit roots. Each incoming constraint must imply the next recipe
guard, not merely intersect it or match the preferred release. Compare
constraints on the same real package in this unification set. Disjoint
version ranges or different values of an exclusive variant with a single
active definition prove a conflict. Each side must specify exactly one
listed value. Do not infer exclusivity from abstract variant intersection,
or from a current recipe if a historical candidate satisfies both requests.
For a fresh unconditional multi-valued variant, an exact request can
exclude a required extra value. Two different additive requests alone
do not prove a conflict. Skip wildcards and custom validators. Report
both explicit requests and each mandatory edge leading to that package.
Either path can be empty when the user requested the package directly.

A fresh root can also force a local recipe conflict. Check that both
predicates are implied without defaults, either by that root alone or
one each by the root and a second constraint on the same build. The
second can be another root or a mandatory link/run path. Require
disjoint variant names in the two-source case; do not merge partial
value sets. Report the recipe message, explicit inputs and actual path.
Do not apply today's recipe conflicts to historical candidates or
follow recipe edges of nonbuildable parents.

Stop after three edges per path or 512 distinct constraints. These bounds
limit proof discovery, not the solver's search. Do not follow build-only
edges, virtual choices or historical parents from the reuse inventory.
Skip these recipe proofs for retained inputs and partial rounds:
conflicting roots in different rounds need not share a dependency.
Only the separate locked-edge check above uses a retained root as evidence.

Optimality applies to the encoded domains, not to all Spack configurations.
The QA driver replays hard contradictions through PubGrub for explanations.
The factory sends restricted-search failures to clingo for a full verdict.
Unsupported metadata and interrupted searches are not proofs of impossibility.
``paired.py`` compares against clingo on
identical inputs, including coverage, typed edges, root hashes and actual
reuse decisions. The same hash can arise from a rebuild or from reuse.
