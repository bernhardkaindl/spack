Native MaxSAT solver design
===========================

The :doc:`MaxSAT prototype <maxsat>` separates package semantics from
Boolean optimization. Python knows how to interpret a Spack package,
which installed artifacts are eligible and how to construct a concrete
spec. The native worker knows only finite alternatives, implications and
ordered costs. Changing a recipe does not require recompiling Rust.

From a request to a graph
-------------------------

The implementation lives under ``share/spack/qa/pubgrub``. The name is
historical: the two engines share an adapter, not a search algorithm.

1. ``live.py`` creates domains from requested specs, repository metadata
   and the configured inventory. A key identifies a package slot or an
   auxiliary decision. Each candidate has an integer ID local to the key.
   The same version can have multiple candidates for different variants,
   guard outcomes or installed hashes.
2. ``encoding.py`` sends a finite snapshot or a delta to the worker.
   The initial snapshot can omit constraints on unexpanded candidates.
   It is a relaxation, not yet a legal installation plan.
3. ``src/maxsat.rs`` optimizes that snapshot and returns candidate IDs,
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
Independent solves share no such decisions.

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

Validation boundary
-------------------

Optimality applies to the encoded domains, not to all Spack configurations.
The adapter replays hard contradictions through PubGrub for explanations
when it has no direct proof. Unsupported metadata and interrupted searches
are not proofs of impossibility. ``paired.py`` compares against clingo on
identical inputs, including coverage, typed edges, root hashes and actual
reuse decisions. The same hash can arise from a rebuild or from reuse.
