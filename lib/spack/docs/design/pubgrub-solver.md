# Evaluating PubGrub as a Spack concretizer

**Status: clingo is the default and reference.** The
[solver factory](../../spack/solver/__init__.py) also offers `maxsat`
and `clingo-incremental` as experiments. PubGrub remains a QA engine, not
a configuration value. Python evaluates package metadata on demand; the
[Rust MaxSAT worker](../solver/maxsat-design.rst) optimizes finite domains,
not the full Spack search space. See [solver selection](#selecting-a-solver),
the [current settings matrix](../solver/maxsat-settings.md) and the
[rolling comparison with stock clingo](../../../../solver-improvements-status.md).
The [large factory replay](#p340-large-factory-replay) and earlier stages record
the behavior at the time, not the current support boundary.

**Release gate:** any variant difference from stock clingo is a regression,
including an extra, missing or changed value on a transitive, build-only
or reused node. This applies in both directions even at equal cost. Check
the complete graph, ordered inputs, round coverage and actual reuse. A
clingo retry can preserve behavior but cannot demonstrate native parity
or a native speedup. The [performance plan](#performance-plan-for-the-default-solver)
applies to all three unification modes.

**Production track:** the [stock clingo series](../solver/clingo-front-end.md)
starts from upstream without either experimental backend. Capture the
original workload before testing another binding. [Changing just the
clingo build](../../../../dev-log-stock-version-ties.md) can change
optimal variant choices; hold the build fixed when evaluating Spack
changes. Neither a cache hit nor a different binary demonstrates reuse
of a grounded control. [Best-effort timeout answers](../../../../dev-log-stock-timeout-cache.md)
belong to the current request only. The [experimental port](../../../../dev-log-p377-timeout-cache.md)
applies the same completion check to stock retries and incremental
cache entries; it does not cache native MaxSAT answers.

## Original PubGrub hypothesis

The experiment is feasible because, for a bounded set of configurations, a PubGrub
“version” can stand for a complete choice of package version, variants and build origin.
The question is whether we can afford to enumerate those choices **for the packages we
reach**, and whether the first valid graph is good enough. A fast solve that rebuilds many
more packages, or that ignores constraints, is not a win.

Test three claims independently:

1. Loading dependencies only for candidates tried avoids enough work to reduce end-to-end
   concretization time, especially with large binary mirrors.
2. Deciding constrained packages early reduces failed attempts without sacrificing reuse
   or preferred versions.
3. A user can trace both a selected edge and an unsatisfiable request back to the rules
   that caused them. This is worth testing even if the solver is slower.

## Original clingo baseline

In Spack `91a4d9431495`, [concretize.py](../../spack/concretize.py) constructs the ASP
solver. For a joint solve, [Solver.solve_with_stats](../../spack/solver/asp.py) gathers
concrete inputs and [reusable specs](../../spack/solver/reuse.py) **before** the driver's
setup timer starts. `SpackSolverSetup` uses the [possible dependency graph](../../spack/solver/input_analysis.py)
to limit the packages considered, registers relevant hashes and emits facts for possible
choices. It does not emit the entire repository. The driver orders the input, checks the
answer cache and, on a miss, loads, grounds and solves the program. It reconstructs and
post-processes specs even on a cache hit. This is a property of that integration,
not a claim that clingo cannot solve incrementally.

Two costs must be separated:

- [BinaryIndexCache](../../spack/binary_distribution.py) can deserialize a whole mirror
  index and associate specs by DAG hash. Filtering the resulting list by name *afterwards*
  saves solver work, not that initial read. Replacing clingo alone cannot remove it.
- [concretize.lp](../../spack/solver/concretize.lp) optimizes multiple priority levels,
  including requirement weights, version and variant preferences, compiler and provider
  choices, builds versus reuse, duplicates and targets. PubGrub finds a satisfying
  assignment, not a proven optimum. Measure time and solution quality together.

The [defaults](../../../../etc/spack/defaults/base/concretizer.yaml) enable reuse,
concretization caching and unification, but also allow some duplicate build tools. Set
`duplicates: {strategy: none}` explicitly for **both** solvers in the initial comparison.

## Engine choice and lessons from uv

The local uv checkout (`26bb5c78b06c`) describes [incremental resolution and prioritization](https://github.com/astral-sh/uv/blob/26bb5c78b06c26b55bf29f766eeb5ab703ad0f1d/docs/reference/internals/resolver.md).
Starting at a synthetic root, PubGrub propagates constraints, selects a package and tries
an allowed version. Its dependencies add constraints. On conflict, it derives an
incompatibility, jumps back to a relevant decision and avoids repeating the same failed
combination. A contradiction at the root yields a derivation explaining failure.
“Incremental” here means discovery **within one solve**, not reusing learned clauses
after a recipe, environment or mirror changes.

- **Start with upstream [pubgrub-rs `pubgrub` 0.3.0](https://docs.rs/pubgrub/0.3.0/pubgrub/).**
  Its public [DependencyProvider](https://docs.rs/pubgrub/0.3.0/pubgrub/trait.DependencyProvider.html)
  supplies priority, version choice and dependency lookup. Integer ranges and a
  [derivation tree](https://docs.rs/pubgrub/0.3.0/pubgrub/enum.DerivationTree.html) suffice
  for the first model. Pin the crate and lockfile in the experiment.
- **uv's [astral-pubgrub](https://github.com/astral-sh/uv/blob/26bb5c78b06c26b55bf29f766eeb5ab703ad0f1d/Cargo.toml).**
  uv pins 0.7.1 in its lockfile and enables `unstable-state-api`. Its
  [provider](https://github.com/astral-sh/uv/blob/26bb5c78b06c26b55bf29f766eeb5ab703ad0f1d/crates/uv-resolver/src/dependency_provider.rs)
  is a type adapter; the [resolver](https://github.com/astral-sh/uv/blob/26bb5c78b06c26b55bf29f766eeb5ab703ad0f1d/crates/uv-resolver/src/resolver/mod.rs)
  drives state directly. Try this behind the same interface only if explicit backtracking
  or instrumentation justifies maintaining an unstable API. Don't import uv's Python
  packaging model.
- **Python [Mixology](https://pypi.org/project/mixology/).** A `PackageSource` avoids a
  language boundary and is a reasonable model-only fallback. It would still need the same
  candidate encoding and a check of range, priority and reporting support. It would not
  measure the proposed Rust search path.

Adopt uv's separation of package priority from candidate preference, deterministic ties,
metadata caching and conflict feedback. Do not copy its marker forks: two Python target
environments can be solved separately, whereas two roots sharing a link dependency must
agree **in the same graph**. Nor can builds of one Spack version be assumed to have
identical dependencies. Start without speculative prefetch; local recipe imports and
mirror reads have different costs from network requests for Python metadata.

## A bounded model

Use `unify: true`, one host target and one compiler selected from a fixed pool. Include
its language capabilities and required runtime edges in the fixtures; do not erase
those edges when comparing DAGs. Start with declared release versions, finite Boolean and
single-valued variants, node-local `when` and `conflicts`, and build/link/run edges with
tests disabled. Add a single virtual with alternative providers, then exact reuse. Only
accept explicitly supported configuration and recipe constructs.

| Spack concept | PubGrub representation |
| --- | --- |
| Ordered input specs | A synthetic root at version 0 requires all roots. Intersect repeated constraints on a key, retaining each input's identity. |
| Package instance | One key per resolved namespace and package name in this unification scope. Neither version, variant, parent nor origin belongs in the key: two incompatible requests must conflict, not create different packages. |
| Candidate | A dense integer ID local to the key. Map it to `(Spack version, complete variant values, fixed context, fresh or concrete DAG hash)`. A fresh ID is a build choice, not a predicted hash. |
| Constraint | A set of allowed IDs, represented as a union of integer ranges. Evaluate version and variant predicates in Spack, not with SemVer or PEP 440. Group IDs by Spack version for locality; keep ranking separate. |
| Active dependency | The parent ID requires the child's allowed set. Intersect requirements on the same child, union edge types and retain every rule origin. A local conflict or empty intersection rules out **that parent candidate**, not the package. |
| Virtual requirement | A shared synthetic key, e.g. `virtual:mpi`. Each ID identifies an eligible provider candidate and its active `provides` capabilities. Filter by the requested virtual range; selecting the ID requires the **same exact real candidate** as any direct request for that provider. Collapse the proxy into a virtual annotation on the real edge. |

**Freeze each domain on first use.** Python enumerates the complete supported domain for
a requested key, independent of tentative parent choices. Rust only selects existing IDs.
A new incoming constraint narrows the allowed set; it must not renumber IDs, change a
candidate's dependencies or turn a temporary exclusion into a permanent one. Otherwise
learned incompatibilities become invalid after backtracking. Cache expansions by key and
ID within a frozen input snapshot. Never infer that an unexamined candidate is impossible.

This is lazy **between packages and dependency expansions**, not within a package's
Cartesian product. With 20 independent Boolean variants, even one version admits over a
million assignments. Count combinations before expanding; start with a budget of 4,096
fresh assignments per key and report overflow as `unsupported`, never truncate. Count
binary IDs and range fragmentation separately. If common recipes hit the limit, test
factoring variant choices into linked keys on small exhaustive cases before expanding
scope. Independent feature keys without constraints tying them to the selected version
and conditional edges would be unsound.

Defer general multi-valued and propagated variants, arbitrary dependency conditions such as
`when="^mpi@3:"`, arbitrary transitive input constraints, general requirements and
preferences, compiler mixing, target search, splicing, develop/git specs, duplicate
build contexts and `unify: when_possible`. A parent-only lookup cannot safely evaluate a
condition on a still-undecided descendant. A future model needs joint constraints or
explicitly linked choices. A repeated package per parent is not a solution to duplication:
it also breaks required sharing. Reject unsupported cases, including cycles outside the
DAG model, rather than silently dropping a rule or reporting no solution.

## Prototype boundary and reuse

Run a developer-only Python harness alongside the normal concretizer. No CLI switch,
installer changes, lockfile writes or Rust requirement for ordinary Spack users. Launch
one release-built Rust child per solve. Exchange versioned JSON Lines over pipes;
use request IDs, reserve stdout for the protocol and keep diagnostics on stderr.

1. **Start.** Python fixes the repository, configuration, toolchain, roots and reuse
   snapshot. It uses [RepoPath](../../spack/repo.py) for package classes and provider
   discovery, and the evaluated recipe directives, not source parsing or generated ASP.
2. **Discover.** On expanding the synthetic root or a tried candidate, Rust requests
   `expand(key, id)`. Python returns grouped child constraints, origin IDs and the
   allowed ID ranges, plus domain and ranking data for newly mentioned keys. Batch the
   children. Do not recursively expand their candidates. `prioritize` and `choose_version`
   use Rust-local data, not a Python round trip per comparison.
3. **Resolve.** Rust memoizes replies and returns selected IDs or a derivation referencing
   the original constraints. A known impossible choice can return `Unavailable(reason)`.
   Unsupported semantics, incomplete metadata, cancellation and transport failures abort
   separately from a proved conflict. Do not fall back to clingo inside a timed trial.
4. **Reconstruct.** Python walks only selected edges from the roots, preserves shared
   nodes, dependency flags and virtual labels, and maps results back to input order.
   Build fresh `Spec` objects rather than manufacturing clingo symbols for `SpecBuilder`.
   Follow the applicable [post-processing steps](../../spack/solver/asp.py), including
   freezing provided virtuals, patches and hash assignment. Verify root satisfaction,
   edge constraints, acyclicity and concrete hashes independently before accepting a DAG.

Start with `ReusableSpecsSelector` and group eligible results by name and full DAG hash.
Honor reuse off, dependencies only and roots allowed; keep source filters and deprecation
policy. Treat fixed toolchain externals separately from optional reuse. Two builds with
identical visible versions and variants but different dependency hashes are distinct.
For reused nodes, use recorded edges, not today's recipe. Pin each required link/run
child by exact hash recursively; preserve build-only history on the original spec without
requiring a new build tool for it. Keep hashes imposed only by a parent out of independent
choices. Initially restrict fixtures to independently eligible closures; reject cases
requiring more general imposition or compatibility rules. If a parent pins `lib/H1` but
another root requires `lib/H2`, try another parent build or a fresh build. Never rewrite
the reused parent to point at `H2`.

As a separate experiment, build a persistent name-to-record and hash-to-closure index
from the same mirror snapshot. Invalidate it on index digest or format change; reapply
current eligibility policy when reading. Compare candidate sets with the eager selector.
Charge index construction to cold runs and report warm lookups separately. Feed the same
filtered inventory to clingo as a control where possible. If indexing alone delivers the
gain, improve Spack's reuse path independently of PubGrub.

## Search policy and explanations

Start with stable discovery order. Then prioritize fixed hashes and singleton domains,
followed by the fewest remaining candidates, breaking ties by discovery order and key.
Test conflict-count promotion separately on graphs with repeated backtracking. uv's
[priority logic](https://github.com/astral-sh/uv/blob/26bb5c78b06c26b55bf29f766eeb5ab703ad0f1d/crates/uv-resolver/src/pubgrub/priority.rs)
also works with deliberate backtracking; changing a future priority alone does not undo
a decision. Keep candidate order constant while testing package order.

Within a domain, try an allowed prior solution first, then eligible reuse, then fresh
builds. Within each group prefer configured or recipe-preferred releases, then newer
versions, variant defaults and a stable origin/hash tie-break. Explicit pins are hard
constraints, not hints. This is a test policy, not Spack's objective function. For example,
reusing one root that pins an old library may force several other roots to rebuild.
Measure the gap against clingo rather than calling a locally preferred choice optimal.

Keep a Python origin table for each input, directive, policy and recorded hash edge.
Record the parent ID, triggering predicate and values, requested child spec, edge types
and source location when available. Retain the mapping before merging ID ranges.
PubGrub's failure tree is not a log of successful choices. For those, record the allowed
set and ranking at selection, and discard abandoned decisions when explaining the result.
To establish that a choice was unavoidable, rerun with that choice excluded; only a
proved conflict supports that stronger claim.

- **Why this edge?** Walk the final DAG, not the history of attempted decisions. Show
  the root path, all active causes, provider mapping and the preference that broke a tie.
  For example, in the [mock HDF5 recipe](../../../../var/spack/test_repos/spack_repo/builtin_mock/packages/hdf5/package.py):
  `root hdf5+mpi → +mpi activates depends_on("mpi") → mpich@3.0.4 provides mpi`.
  Label the provider as preferred if alternatives remained, not required. With `~mpi`
  there must be no such edge, even if a discarded candidate enabled it.
- **Why no solution?** Map derivation leaves back to origins, collapse synthetic keys
  and render both paths to the conflicting package. For example: `a@2 requires c@:1;
  b@2 requires c@2:; one shared c cannot satisfy both`. If `b@1` permits `c@1`, unpinning
  `b` should instead produce a valid graph. Do not claim a minimal conflict or suggest a
  relaxation as guaranteed to work without re-solving it.

## Proof-of-concept plan

Each stage produces a runnable comparison or a reason to stop. No dependency on a
production backend interface is needed.

1. **Capture a baseline.** Pin Spack, recipe and toolchain revisions. Build a fixture
   runner using the [concretization tests](../../spack/test/concretization/) and
   [mock repository](../../../../var/spack/test_repos/spack_repo/builtin_mock/). Save
   inputs, normalized DAGs or failures, reuse inventory, timings and objective values.
   Measure how much time is spent before grounding. Include a small exhaustive enumerator
   for synthetic graphs so a shared translation error is detectable.
2. **Prove the encoding offline.** Feed a hand-authored finite fixture to the Rust
   provider. Exercise the `a/b/c` diamond above, both pinned and relaxable, repeated
   constraints and disjoint ID ranges. For a forced backtrack, try `b@2` before expanding
   the pinned `a@2`; the solver must return to `b@1` and select `c@1`. Compare
   satisfiability and selected assignments with enumeration. Require a trace identifying
   both conflicting roots on failure and no stale edges on success.
3. **Connect live Python metadata.** Replace fixture replies with on-demand lookups.
   Test preferred versus latest versions, variant-dependent edges, a conditional conflict,
   two roots sharing a provider and an incompatible direct provider pin. Use mock
   `hdf5+mpi` and `hdf5~mpi`. Check a real recipe such as `m4` with `+sigsegv` and
   `~sigsegv` as a scope probe: the `libsigsegv` edge should toggle, but a full solve
   counts only if inherited build, compiler and runtime rules are supported. Record the
   first unsupported rule otherwise. Follow with the first two HPC roots, HDF5 and
   NetCDF, and require the serial-HDF5 twin to fail for the specific MPI constraint.
   Add NetCDF-Fortran, Parallel-NetCDF, H5bench and openPMD-api one at a time.
   Check shared providers on success and distinguish independent requirements for
   parallel HDF5 from additional paths to the same requirement on failure.
4. **Add exact reuse.** Replay a local store and offline mirror. Test two hashes at the
   same version, incompatible transitive hashes, a fresh fallback, excluded builds and
   dependencies-only reuse. Check that the selected reusable DAG is byte-for-byte
   unchanged under canonical spec serialization. Repeat with the optional index.
5. **Run paired trials and publish the decision.** Compare discovery order, constrained
   first and conflict-aware priority on identical inputs. Report failures and unsupported
   cases alongside timings, with one successful explanation and one conflict trace per
   fixture family. Only investigate a native Python binding if measured pipe and encoding
   overhead is material.

### Measurements and decision criteria

Use one host, fixed seeds and identical frozen inputs. Vary roots (1, 10, 100), mirror
records (0, 1,000, 10,000) and whether extra records are unrelated names or competing
builds of reachable packages. Include easy, backtracking-heavy and impossible graphs.
Run reuse off, local only and local plus mirror. Separate cold processes, warm metadata
and Spack answer-cache hits; disable the answer cache for the primary search comparison.
Run two pairs per case, alternating which engine goes first. Report median, range,
timeouts and peak memory including the Rust child. Treat these as exploratory timings.

- Time the whole call through validated DAG or diagnostic. Break out inventory/index
  loading, recipe evaluation, ASP setup/ordering/grounding, search, IPC, reconstruction
  and reporting as applicable. Measure provider wait separately to avoid double counting.
- Count recipes loaded, candidate IDs, expansions, cache hits, bytes transferred,
  decisions and conflicts/backtracks where observable. Distinguish provider calls from
  actual decisions. Include the number of fresh builds, reused hashes and departures
  from preferred versions, providers and defaults.
- Require agreement on satisfiability for every supported case, no invalid graphs or
  mutated hashes, deterministic replay and correct named causes in both explanation
  tests. Compare exact DAGs for uniquely constrained cases; report alternative valid
  answers and their costs separately. Count `unsupported` and timeouts in coverage,
  never as unsatisfiable or fast successes.

**Decision rule:** require equal policy quality, no user-visible slowdown in
any case and substantial reductions for expensive successes **and** failures.
Use the [per-workflow gates](#performance-plan-for-the-default-solver), not an
average improvement or a percentage allowance for regressions on small solves.
Synthetic results establish encoding feasibility, not a speedup for Spack.
If the solver falls short, keep clingo and evaluate improvements to indexing
and explanations independently.

## Initial experiment

### Large-solve baseline (clingo only)

**The longest repeatable wait was for a conflict: 43.74 seconds versus 35.85 seconds
for a successful solve.** Only about 17 seconds of either wait was primary search.
An alternative solver should be evaluated through the final graph or explanation, not
just the inner search loop.

Spack `91a4d9431495`, `spack-packages` `9bf2c8fb3753`, Python 3.12.3, clingo 5.5.0,
`linux-ubuntu24.04-zen2`, GCC 13.3.0 and glibc 2.39. Three serial trials per case,
100 roots, fresh processes on a shared host with warm filesystem caches. All use joint
concretization, reuse off, answer cache off and a 120-second search limit. No trial
timed out. These are exploratory medians in seconds; phase medians need not sum to the
wall median. RSS is the maximum across trials, in MiB.

| Workload | Result | Wall (min–max) | ASP setup | Ground | Search | Diagnosis | Peak RSS |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Default `minimal` duplicates | 395 nodes | 35.85 (35.82–38.23) | 5.94 | 9.31 | 16.74 | — | 1,920 |
| `minimal`, serial HDF5 | MPI conflict | 43.74 (43.15–46.92) | 6.45 | 9.18 | 17.15 | 9.18 | 2,062 |
| Same roots as first row, duplicates `none` | Wheel deprecation | 32.47 (32.03–33.23) | 5.77 | 7.78 | 13.61 | 3.12 | 1,651 |

- All three cases considered 1,266 possible package names and generated about 33 MB
  of ASP input. The successful graph had 3,102 edges and two external nodes. All 100
  root hashes, reachable nodes, edges and objective values matched across trials.
- The MPI conflict took about nine seconds **after** primary search to explain. The
  same causes appeared in different orders, including NetCDF, h5bench and openPMD.
  Compare rule origins, not rendered line order, in future explanation tests.
- Disabling duplicates alone caused Spack to reject deprecated `py-wheel@0.45.1`.
  The successful solve selected both `py-wheel@0.37.1` and `py-wheel@0.48.0`. This is a
  real limitation of the bounded model. Compare it to clingo with duplicates `none`,
  not to the successful `minimal` case. Keep the latter as a coverage target.

These runs do not establish PubGrub performance. There was no populated local mirror
index for a frozen replay. The [first paired benchmark](#first-paired-benchmark) below
covers smaller workloads, not this 100-root graph or the large-mirror decision gate.

### Reproducing the clingo baseline

The [baseline runner](../../../../share/spack/qa/pubgrub/baseline.py) uses the real
builtin repository. The 100 explicit roots combine MPI I/O, numerical libraries,
applications and Python data science packages. They are a constructed unified workload,
not a replay of a user's environment or of CI stacks that solve roots separately.
Run from the Spack checkout on Linux with a Git checkout of the recipes, configured
compilers and no active environment:

```bash
. share/spack/setup-env.sh
runner=share/spack/qa/pubgrub/baseline.py
spack python "$runner" > regular.json
spack python "$runner" --conflict > conflict.json
spack python "$runner" --duplicates none > no-duplicates.json
```

Each invocation emits one JSON record on stdout; diagnostics also go to stderr. Keep
separate records for each repetition. `--size 10` and `--size 30` select smaller prefixes.
`--conflict` changes only `hdf5+mpi` to `hdf5~mpi`. `netcdf-c+mpi` requires parallel
HDF5, so a single shared HDF5 cannot satisfy both requests. `--duplicates none` is a
separate stress case for the prototype's one-candidate-per-key assumption.

Wall time starts before parsing roots and checking compilers and ends when the Spack
API returns concrete specs or the full diagnostic. It excludes process startup, imports
and JSON export. `phase_s.solve` is only the primary search. On failure, `diagnostic_s`
is the time inside `_run_clingo` not attributed to loading, grounding or search, including
best-model inspection and the secondary error-causation solve. It is an estimate, not
an isolated timer for that second solve. `--timeout` limits only primary search; a timeout
is not an unsatisfiability result. Unexpected errors fail the command.

### Offline PubGrub check

The [Rust provider](../../spack/solver/maxsat/worker/src/main.rs) reads one complete
finite fixture from stdin. This tests the encoding, **not** live Spack resolution or
metadata loading. No Rust toolchain is needed to run the clingo baseline.

```bash
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
bin/spack python share/spack/qa/pubgrub/check_fixtures.py -v
```

`packages` maps each name to candidates in preference order. The synthetic `root` has
ID 0. A candidate's `requires` list contains pairs of child name and allowed integer IDs.
Repeated requirements intersect. The fixture's possible dependency graph must be acyclic.
For example, the following input forces a backtrack under the test provider's reverse
lexical package order:

```json
{
  "packages": {
    "root": [{"id": 0, "requires": [["a", [2]], ["b", [1, 2]]]}],
    "a": [{"id": 2, "requires": [["c", [1]]]}],
    "b": [{"id": 2, "requires": [["c", [2]], ["z", [1]]]},
          {"id": 1, "requires": [["c", [1]]]}],
    "c": [{"id": 1}, {"id": 2}],
    "z": [{"id": 1}]
  }
}
```

The [exhaustive checker](../../../../share/spack/qa/pubgrub/check_fixtures.py) verifies
that `z` is expanded but disappears from the answer when `b` changes from 2 to 1. Pinning
`b` to 2 yields a derivation naming both incompatible requirements on `c`. The checker
also exercises disjoint ID sets, empty intersections and rejection of cyclic fixtures.
The expansion trace is not a successful-edge explanation. The live adapter below tracks
rules separately so abandoned choices do not appear in the final graph.

### Stage 3: live metadata

The Stage 3 and P1 measurements below record the profiles used at each step.
For the current implementation and reproduction commands, see
[P2](#p2-generic-recipe-domains-and-duplicate-slots).

Run from the checkout root. The [Python adapter](../../spack/solver/maxsat/adapter.py)
starts the [Rust executable](../../spack/solver/maxsat/worker/src/main.rs) with `--live`.
No clingo invocation is needed for the following solves:

```bash
. share/spack/setup-env.sh
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
spack -m python "$qa/live.py" 'hdf5~mpi' python zlib
spack -m python "$qa/live.py" 'hdf5+mpi' 'conditional-virtual-dependency+mpi~stuff'
spack -m python "$qa/live.py" 'mpi@3.1' 'multi-provider-mpi@1.6.5'
spack python "$qa/live.py" 'm4+sigsegv'
spack python "$qa/live.py" 'm4~sigsegv'
```

The first command using `-m` solves three mock roots without requesting MPI metadata.
The second shares one provider between two consumers. The third is unsatisfiable **in
this provider pool**: the pinned version provides MPI 2.2, not 3.1. The mock pool is
just the mock `multi-provider-mpi`. Repeat `--mpi-provider NAME` to specify another
ordered pool. It is a hard restriction; unrestricted Spack may choose another provider.
For example, `--mpi-provider mpich2 --mpi-provider multi-provider-mpi mpi@3.1` constructs
both provider domains but never expands an `mpich2` candidate.

**Protocol.** Rust writes one JSON line per expansion, starting with
`{"protocol":1,"request":1,"expand":["root",0]}`. Python echoes the protocol version and
request number, introduces newly reached domains in preference order, and returns child
keys with allowed ID lists or an unavailability reason. Rust stores the domains and uses
PubGrub's per-candidate dependency cache. A new process starts for each solve. The final
JSON includes domain sizes, expansions, elapsed wall time and one of:

- `sat`: ordered root hashes, nodes with typed and virtual edges, selected IDs and active
  edge reasons. The adapter freezes virtuals, injects patches, assigns hashes and checks
  the roots and active requirements. This is diagnostic output, not an installable lockfile.
- `unsat`: a PubGrub derivation over IDs and `reasons` mapped to root requests, providers
  and recipe rules. The I/O profile separately checks the root recipes for forced
  `direct_conflicts` and avoidable `conditional_conflicts`. The verdict applies
  only to the specified finite model.
- `unsupported`: the first unmodeled construct and any rules already inspected, not a
  negative solver verdict. Protocol or unexpected metadata errors fail the command.

**General profile.** The adapter uses host architecture, release versions ordered by recipe
preference, unconditional finite Boolean and single-valued variants, local conditions,
build/link/run dependencies and a shared MPI virtual. The only multi-valued case is
`libs` with `shared`, `static` or both. It does not apply general site or environment
policy, reuse installed builds or implement clingo's optimization criteria. Recipes with
development versions, unsupported variant definitions or more than 4,096 assignments are
rejected rather than approximated. Domains are eager per reached key; only dependency
expansion is per tried candidate.

**Builtin Linux/GCC path.** The M4 commands above need a configured external GCC with
C and C++ support (`spack compiler list`), not a clingo-generated template. On first
toolchain demand the adapter reads host-compatible GCC externals in configuration order,
checks Spack's compiler probe and detects glibc. It considers only standalone compilers
without configured default flags, targeting one shared glibc. Missing coverage returns
`unsupported`. No compiler discovery writes to the configuration.

- `c` and `cxx` filter the same `builtin.gcc` domain by frozen capabilities. Distinct
  external hashes remain separate choices even at the same version. Direct compiler
  conflicts such as `conflicts("@1.14", when="%gcc@5:")` on `libiconv` exclude matching
  GCC choices for that candidate. General dependency predicates and `%` input pins are
  still outside the model.
- Compiled nodes require `compiler-wrapper` at build time and `gcc-runtime` and `libc`
  at link time. The adapter checks the GCC recipe's `runtime_constraints` callback and
  uses its exact version requirements to construct the otherwise versionless runtime
  domain. Each runtime candidate requires a matching GCC, so one shared compiler also
  satisfies the propagated GCC upper bound. The runtime's own build edge to GCC is not
  a language request and does not inject a dependency on itself.
- The compiler and detected glibc are concrete external leaves. The wrapper, runtime,
  `gmake`, `diffutils`, `libiconv` and optional `libsigsegv` expand through real recipes.
  The `iconv` provider is restricted to `libiconv`; `libc` is restricted to glibc.
  Only the [parallel I/O profile](#parallel-io-benchmark) supports GCC Fortran. Other
  compiler families, mixed toolchains and cross compilation are not modeled.

**Fixed mock C fixture.** On the tested Linux/GCC host, capture a mock C toolchain once using
clingo. The live solve uses only the fixed compiler, wrapper, runtime and libc closure
from that snapshot. The MPI provider and version remain Rust decisions.

```bash
template=$(mktemp)
spack -m -c concretizer:reuse:false -c concretizer:duplicates:strategy:none spec --json mpich2 > "$template"
spack -m python "$qa/live.py" --c-toolchain "$template" --mpi-provider mpich2 \
    'hdf5+mpi' 'fftw+mpi' 'mpich2@1.2'
rm -f "$template"
```

**Checks.** Run the [live differential tests](../../../../share/spack/qa/pubgrub/check_live.py)
in both repositories. The mock suite intentionally exercises two clingo errors.

```bash
spack -m python "$qa/check_live.py" -v
spack python "$qa/check_live.py" -v
```

On the baseline host, the mock C fixture matched clingo's full root and node hashes,
including the fixed runtime closure. The builtin `ca-certificates-mozilla` leaf also
matched. Both builtin M4 solves matched clingo with reuse disabled and `duplicates: none`,
including every reachable hash, dependency type and virtual annotation:

| Builtin root | Nodes | Edges | Expansion requests (including synthetic root) | Root hash prefix |
| --- | ---: | ---: | ---: | --- |
| `m4@1.4.21+sigsegv` | 9 | 29 | 10 | `ekcjc2z` |
| `m4@1.4.21~sigsegv` | 8 | 23 | 9 | `4pdkal5` |

Both used GCC 13.3.0 and glibc 2.39. Disabling `sigsegv` avoided constructing its
package domain. These are correctness checks on the baseline host.

### First paired benchmark

The [paired runner](../../../../share/spack/qa/pubgrub/paired.py) starts with `m4+sigsegv`,
then adds real packages that share the same compiler and build tools. `tools10` adds
GSL, Zip, Unzip, gzip, libffi, pkgconf, sed, grep and which. `tools20` adds patch, ed,
gawk, patchelf, tree, libmd, libcap, libaio, gperf and xxhash. These are **not** prefixes
of the HPC workload. They increase breadth and sharing, not necessarily search difficulty.
The conflict case adds `libiconv@1.14` and `gcc@5:` to `tools20`. This exercises a real
compiler-dependent conflict but does not require resolving the whole graph to reject it.

Run from the checkout root on Linux, outside a Spack environment, with the configured
GCC/glibc toolchain described above:

```bash
. share/spack/setup-env.sh
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
python3 "$qa/paired.py" --case m4 --case tools10 --case tools20 --case conflict > paired.jsonl
```

The default is two pairs per case, one in each order. Use `--case m4 --pairs 1`
for a smoke test. Each JSON line contains the two full worker
records, their execution order and the agreement check. The runner alternates which
engine runs first and never runs two solves concurrently. It stops after recording any
mismatch, unsupported case or timeout. Successful pairs must agree on ordered root
hashes and the complete map of node hashes to typed, virtual-annotated edges. Negative
pairs must identify the same recipe conflict, not merely both return `unsat`.

Both engines run in fresh `spack python` processes, with warm filesystem caches, unified
roots, `duplicates: none`, no reuse and no answer cache. The clingo search limit is
120 s; each worker has a separate 180 s wall limit. `wall_s` includes root parsing and
compiler checks through the DAG or diagnostic, including Rust process startup, IPC and
Python reconstruction for PubGrub. It excludes the Spack launcher, imports and final
JSON serialization. `process_wall_s` also includes those costs, metadata reporting and
process teardown. The runner prints the process median and range first, then the API
median and range. `rust_and_ipc` subtracts time inside Python expansion callbacks from
elapsed exchange time; it is **not** a measurement of Rust search alone.

#### Results and limits

Ten alternating pairs per case, 80 serial solves on the baseline host. Spack
`030a8f3cc414` with this instrumentation, `spack-packages` `9bf2c8fb3753`, Python 3.12.3,
clingo 5.5.0, PubGrub 0.3.0 in release mode, GCC 13.3.0 and glibc 2.39. All 30 success
pairs matched exactly and reproduced the same graph on every run. All ten negative
pairs reported the `libiconv@1.14` conflict with `%gcc@5:`. No paired solve timed out.

API times are median seconds (min–max). Ratios divide the unrounded clingo median by
the PubGrub median. The final two columns list clingo / PubGrub respectively.

| Workload | Nodes / edges | clingo API | PubGrub API | Ratio | Whole process (s) | Peak RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| M4 | 9 / 29 | 9.258 (9.111–9.771) | 0.320 (0.301–0.352) | 29.0× | 9.831 / 0.852 | 902 / 56 |
| 10 roots | 19 / 81 | 9.349 (9.025–9.522) | 0.378 (0.369–0.409) | 24.7× | 9.896 / 0.895 | 895 / 56 |
| 20 roots | 29 / 132 | 9.257 (9.135–9.411) | 0.420 (0.404–0.448) | 22.0× | 9.811 / 0.953 | 897 / 57 |
| 22 roots, conflict | — | 10.195 (9.928–10.395) | 0.310 (0.296–0.327) | 32.9× | 10.761 / 0.831 | 931 / 57 |

RSS is the maximum over trials of Python's high-water mark plus, for PubGrub, the
Rust child's maximum RSS sampled every 20 ms via Linux procfs. This estimates combined
memory: peaks need not coincide, shared pages can count twice and short peaks can be missed.

**What accounts for the difference?** These are two implementations with different
scope, not equivalent search algorithms operating on an identical encoded problem.
Clingo considered 844–849 possible package names, generated about 14 MB of ASP and
spent about 2.6 s in setup and 3.0 s grounding even for M4. For the 20-root case,
primary search took 2.29 s. In the negative case, diagnosis added about 0.64 s.

PubGrub expanded 10, 20, 30 and 16 candidates respectively (including the synthetic
root). The three successful solves needed just one expansion per selected package.
For 20 roots the adapter registered 398 candidate IDs across 29 domains. It spent
0.177 s checking compilers, 0.134 s expanding metadata, 0.104 s reconstructing and
reporting, and 0.004 s in the remaining Rust/IPC interval (13,494 bytes exchanged).
The conflict was exposed before the remaining packages needed expansion. These results
favor on-demand expansion on these inputs; they do not measure difficult backtracking,
full policy optimization, binary reuse or large mirrors.

**Distance to the HPC baseline.** Of the 29 nodes in `tools20`, 22 had identical hashes
in the archived 395-node graph. That does not make `tools20` a scaled copy of the HPC
problem. The original 10-, 30- and 100-root prefixes and 100-root conflict all returned
`unsupported` at HDF5's development versions. To reproduce a coverage check:

```bash
spack python "$qa/baseline.py" --engine pubgrub --duplicates none --size 100
```

Before adding the I/O profile, only GSL among the original 100 roots resolved when
probed individually. The first blockers for the other 99 were requirements, extensions,
splices or grouped provides (50), release-version restrictions (37), unsupported
variants (11) and a non-local constraint
(1). These counts are not independent; removing the first blocker may expose another.
No rejected workload is included in the timing table.

### Parallel I/O benchmark

The first two roots of the HPC workload exercise a shared MPI provider and the
requirement that parallel NetCDF use parallel HDF5. Use the same Linux setup and
release binary as above, with a configured GCC providing C, C++ and Fortran:

```bash
. share/spack/setup-env.sh
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
spack python "$qa/live.py" 'hdf5+mpi' 'netcdf-c+mpi'
spack python "$qa/live.py" 'hdf5~mpi' 'netcdf-c+mpi'
python3 "$qa/paired.py" --case parallel-io --case serial-hdf5 > paired-io.jsonl
```

**Scope of the comparison.** Both workers receive the same roots and benchmark
settings. Only PubGrub uses the restricted `parallel-io` profile. It activates for
any nonempty subset of the six builtin I/O roots below, optionally with `mpi`,
`openmpi` or `zlib-ng` pins.
The adapter does not read a clingo solution or a dependency snapshot. It builds
domains from the live recipes as follows:

- Omit development versions and Git releases without a recipe-pinned commit SHA.
  Preserve the commit variant for pinned releases such as H5bench 1.4. Search
  `hdf5@1.14:`, `netcdf-c@4.9.3:`, `openmpi@5` and releases of PRRTE, c-blosc2,
  mpdecimal and ZFP in recipe preference order. Other source dependencies use
  only their preferred eligible release. Admit Python for H5bench (build and
  run time) or openPMD-api (via ADIOS2 and MGARD). Otherwise PRRTE 4.1.0's Python
  dependency rules it out and the solver tries 4.0.0 next.
- Vary HDF5 `mpi`, `hl` and `shared`, NetCDF-C `mpi`, openPMD-api `hdf5`,
  Zstd `programs`, zlib-ng `new_strategies` and toml11 `cxx_std` (openPMD-api
  needs C++17). Other
  variants use active recipe defaults, including multi-valued
  defaults. Re-evaluate conditional definitions until stable, taking later matching
  definitions first in precedence. The CMake-dependent `ipo` definition uses the
  fixed CMake release. Recheck active definitions, conflicts and dependency predicates
  on the reconstructed graph. Unsupported active requirements or extensions, failed
  post-checks and individual root pins outside the profile are not solver conflicts.
- Use a shared Open MPI provider, `zlib-ng` for `zlib-api`, `libaec` for `szip` and
  `pkgconf` for `pkgconfig`. Open MPI's Fortran build edge filters the same GCC domain
  as C and C++. The GCC runtime callback supplies the required Fortran ABI. Both
  `fortran-rt` and `libgfortran` annotate the same version-matched runtime edge.

**Dependency-dependent rules.** NetCDF-C always needs `hdf5@1.8.9:+hl`. Its `+mpi`
variant additionally requires `hdf5+mpi`. A separate `when="^hdf5+mpi~shared"` rule
adds MPI even for `netcdf-c~mpi`. Each NetCDF candidate splits into two IDs for the
truth of this condition. Each ID restricts the existing HDF5 dependency to matching
or nonmatching configurations, respectively. This lets PubGrub decide before HDF5
is selected without guessing the final graph. Provider predicates on `zlib-api`
use the fixed provider; for instance, HDF5 1.14.3 requires `zlib-ng~new_strategies`.

NetCDF-Fortran has three MPI rules conditioned on static NetCDF-C. One also
tests for static parallel HDF5. The adapter checks that part against the guard
already encoded in the NetCDF-C candidate, without adding a spurious direct
HDF5 edge. It checks the predicates again on the reconstructed DAG. The profile
fixes NetCDF-C to its shared default, so those Fortran MPI edges stay inactive;
an explicit `netcdf-c~shared` is `unsupported`, not `unsat`. This does not
implement arbitrary conditions on transitive dependencies.

#### Parallel I/O results

Ten alternating pairs per case on the same host and revisions as the first paired
benchmark. All 40 solves completed. API times are median seconds (min–max); the last
two columns give clingo / PubGrub, with the same timing and RSS definitions as above.

| Roots | clingo API | PubGrub API | Ratio | Whole process (s) | Peak RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `hdf5+mpi netcdf-c+mpi` | 11.024 (10.377–11.468) | 0.829 (0.788–0.912) | 13.3× | 11.607 / 1.382 | 897 / 64 |
| `hdf5~mpi netcdf-c+mpi` | 10.951 (10.232–11.342) | 0.354 (0.334–0.379) | 30.9× | 11.493 / 0.863 | 932 / 57 |

**Successful solve.** All ten pairs matched both ordered root hashes, all 54 node
hashes and all 374 typed edges, including virtual annotations. HDF5 1.14.6 and
NetCDF-C 4.10.1 shared Open MPI 5.0.11. PubGrub registered 205 IDs across 55 domains
including the MPI proxy. There were 58 expansion requests including the synthetic
root, with two candidates tried for each of PRRTE and Zstd. The adapter spent 0.186 s
checking compilers, 0.313 s expanding metadata and 0.323 s reconstructing and checking
the graph. Rust plus IPC accounted for 0.008 s (23,007 bytes exchanged). Clingo
considered 849 possible packages, spending 2.721 s in setup, 3.288 s grounding and
3.196 s in primary search.

**Conflict.** All ten pairs identified the same cause: `netcdf-c+mpi` activates
`depends_on("hdf5+mpi")`, contradicting the explicit `hdf5~mpi` root. PubGrub needed
only seven expansions: the synthetic root and both guard branches for each of three
NetCDF releases. It did not need to expand HDF5 or Open MPI. Clingo spent 3.452 s in
primary search and approximately 0.665 s on diagnosis.

These ratios compare the bounded prototype to the production solver, not two engines
searching the same domains. Only 37 of the 54 hashes also occur in the archived
395-node graph. The two-root conflict reproduces one cause of the 43.74 s failure;
it does **not** measure the full 100-root workload, its other conflict paths or the
cost of supporting the full policy model.

#### Extended parallel I/O

Start with the two roots above and append `netcdf-fortran`, `parallel-netcdf`,
`h5bench` and `openpmd-api` in that order. The suffix is the total root count.
Each serial twin changes only `hdf5+mpi` to `hdf5~mpi`. These are subsets of
the 100-root workload, not prefixes. To repeat the eight additional cases:

```bash
python3 "$qa/paired.py" \
    --case parallel-io-3 --case serial-hdf5-3 \
    --case parallel-io-4 --case serial-hdf5-4 \
    --case parallel-io-5 --case serial-hdf5-5 \
    --case parallel-io-6 --case serial-hdf5-6 > paired-extended-io.jsonl
```

**What actually conflicts?** NetCDF-Fortran consumes NetCDF-C and Parallel-NetCDF
needs MPI, but neither independently requires parallel HDF5. With `netcdf-c~mpi`,
the four-root serial control succeeds with identical DAGs. Clingo's six-root
diagnostic names three consumers, but only two force a conflict:

| Consumer | Required HDF5 | Condition |
| --- | --- | --- |
| NetCDF-C | `hdf5+mpi` | Explicit `+mpi` |
| H5bench | `hdf5@1.12.0:1,develop-1.12:+mpi` | Unconditional |
| openPMD-api | `hdf5@1.8.13:+mpi` | `+hdf5+mpi` by default, **avoidable** |

The isolated control `hdf5~mpi openpmd-api` caught a false negative in the
initial prototype, which fixed both features to their defaults. Both solvers
now select `openpmd-api~hdf5+mpi` and agree on the entire DAG. Pinning
`openpmd-api+hdf5+mpi` makes this an independent contradiction, as does
requesting H5bench alone with serial HDF5.

PubGrub only needs one contradiction to stop. After an `unsat` verdict, the
Python adapter checks direct requirements between explicit roots. If a
preferred candidate's dependency cannot intersect the other root, the adapter
checks the rule's local condition against every candidate allowed by the
requesting root. It separates forced rules from conditional ones. This scan
is timed, does not expand another graph and cannot turn `unsupported` into
`unsat`. It is not a list of all PubGrub proofs or a minimal conflict set.
The runner checks the primary derivation, the two categories and the presence
of each expected rule, including its condition, in clingo's diagnostic.

**Results.** Spack `e1d3d988a9f6` with this instrumentation, same recipes and
host as above. The three- through five-root cases used ten pairs each before
the default changed. The six-root rows use **two pairs each** after correcting
the openPMD-api domain; the earlier fixed-default six-root timings are excluded.
All 32 success pairs matched every root hash, node hash and annotated edge.
All 32 negative pairs matched the expected conflict checks. Times are median
seconds (min–max), with clingo / PubGrub in the last two columns.

| Roots / HDF5 | Nodes / edges | clingo API | PubGrub API | Ratio | Whole process (s) | Peak RSS (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 3 / parallel | 55 / 380 | 10.157 (9.879–10.617) | 0.835 (0.820–0.933) | 12.2× | 10.712 / 1.377 | 890 / 64 |
| 3 / serial | conflict | 11.021 (10.817–11.535) | 0.384 (0.372–0.455) | 28.7× | 11.623 / 0.921 | 931 / 57 |
| 4 / parallel | 56 / 388 | 9.940 (9.736–10.107) | 0.830 (0.793–0.875) | 12.0× | 10.496 / 1.374 | 900 / 64 |
| 4 / serial | conflict | 10.888 (10.859–10.964) | 0.444 (0.408–0.457) | 24.5× | 11.448 / 0.963 | 935 / 57 |
| 5 / parallel | 65 / 458 | 10.304 (10.119–10.474) | 0.915 (0.880–0.966) | 11.3× | 10.845 / 1.458 | 892 / 65 |
| 5 / serial | conflict | 12.170 (11.580–12.369) | 0.489 (0.469–0.544) | 24.9× | 12.752 / 1.067 | 927 / 59 |
| 6 / parallel | 94 / 704 | 16.789 (16.615–16.964) | 1.238 (1.207–1.269) | 13.6× | 17.384 / 1.804 | 1283 / 68 |
| 6 / serial | conflict | 17.529 (17.476–17.583) | 0.505 (0.504–0.505) | 34.7× | 18.178 / 1.041 | 1283 / 60 |

Adding openPMD-api brought in ADIOS2, Conduit, MGARD and XRootD. On success,
PubGrub used 98 expansions and registered 277 IDs across 95 domains. Metadata
expansion took 0.469 s and reconstruction and checks took 0.578 s, compared
with 0.014 s for Rust and IPC combined. On failure, PubGrub proved the
NetCDF-C contradiction after 29 expansions. Clingo considered 1,001 possible
packages and spent about 1.89 s on diagnosis alone.

**Distance to the 43.74 s failure.** These cases reproduce three of the five
named HDF5 consumers in the original clingo diagnostic. `py-h5py` and
`py-netcdf4` are still missing. Only 49 of the 94 hashes match the 395-node
baseline, which used `duplicates: minimal` rather than `none`. The ratios
describe this bounded profile, not a speedup for the full 100-root solve.

## Production plan for PubGrub

**Decision: keep clingo as the default.** The
[PubGrub driver](../../../../share/spack/qa/pubgrub/live.py) remains a QA
program. Of the two Rust engines only MaxSAT has a solver factory bridge.
P2 removed the root-name profiles
used at Spack `3fc29705cdd4`, but still fixes providers, explores a subset of
variants and refuses more than 4,096 assignments per key. The
[Rust provider](../../spack/solver/maxsat/worker/src/main.rs) prioritizes by
name and tries the first allowed ID in domain order. MaxSAT optimizes the
bounded choices, not Spack's full policy vector.

There are two independent risks to retire **before** investing in a full port:
can we represent real recipes without enumerating their Cartesian products,
and can we optimize globally without losing the speed advantage? Build the
comparison interface and test both risks in parallel. Do not make more
package-specific profiles the path to production.

### Selecting a solver

Commit `2079b888c8b14a72bd1558af532f1befd32bcc7c` removed the old greedy
concretizer, the `config:concretizer` selector (`original` or `clingo`) and
the dependency on that solver to bootstrap clingo. Reuse the idea of selection,
not the old normalization code or bootstrap cycle. Today `concretizer` is an
object containing policy. Replacing it with a scalar would discard that policy.

The [defaults](../../../../etc/spack/defaults/base/concretizer.yaml) and
the factory's missing-key path both select `clingo`:

```yaml
concretizer:
  solver: clingo
```

For example, to opt in without changing the reuse policy:

```yaml
spack:
  concretizer:
    solver: maxsat
  specs: [m4]
```

The [schema](../../spack/schema/concretizer.py) accepts `clingo`, `maxsat`
and `clingo-incremental`. The factory reads the active context, including
environment and group overrides. [Build and usage instructions](../build_settings.rst)
cover the optional worker. Keep clingo available: on unsupported requests,
worker failures or a negative restricted search the MaxSAT factory retries
the original inputs and records `fallback_reason`. A late refusal discards
**all** buffered partial rounds. A hard timeout interrupts the solve; it is
neither a retry nor a proof of impossibility.

[Incremental clingo](../solver/clingo-incremental.md) reuses a grounded
control for eligible Boolean edits across unified calls on **one** solver
instance with clingo 5.5.0 LEGACY. It does not share sessions between CLI
processes. The multi-member `one_of` exclusion forces fresh grounding on
the historical HPC100 workload. The guarded optimum checks are QA only;
they do not make that workload eligible again.

### What the configuration requires

The [factory settings matrix](../solver/maxsat-settings.md) distinguishes
native behavior, deliberate retries and remaining gaps for each setting.
Use it instead of inferring support from a standalone adapter run.

- Unified, [independent](../solver/maxsat-independent-bootstrap.md) and
  partial solves can run natively on supported Linux builtin inputs.
  Keep explicit splice deployment separate from build provenance. Automatic
  splicing, `duplicates: full`, best-effort timeouts, `develop` and ASP output
  still require clingo. Native solves do not use the ASP answer cache.
- [Compiler selection](../solver/maxsat-compiler-preferences.md) covers
  external GCC and Clang in bounded build sets. Do not omit installed
  compilers even for `--fresh`: a non-external compiler in the store,
  selected inventory, concrete inputs or a previous deployment triggers a
  retry. Neither a matching release nor a matching root name proves that
  the compiler, its variants or its runtime closure match.
- Check the separate restrictions for [package policy](../solver/maxsat-package-preferences.md),
  [virtual roots](../solver/maxsat-virtual-roots.md) and
  [named dependency constraints](../solver/maxsat-dependency-constraints.md).
  A preference is not a hard requirement. Never narrow the inventory or
  publish a partial lockfile merely to stay on the native path.

**Reuse is not just an ordering hint.** Even `reuse: false` can include
configured externals, installed compilers and dependencies supplied by required
environment groups. Distinguish independently selectable artifacts from hashes
imposed by a selected parent. Follow the [exact closure rules](#prototype-boundary-and-reuse)
and preserve concrete inputs regardless of reuse policy. For caching, fingerprint
the effective policy, tests, input order, recipe/repository and provider universe,
platform, compiler probes, externals and available reuse inventory. A digest of
the winning DAG alone misses a newly available better candidate. Start with
conservative snapshot invalidation. Cache reconstruction inputs, not process-local
IDs or finalized mutable specs; rerun current post-processing on hits.

### Backend boundary and missing solver semantics

1. **Share the front end.** Use the [context-bound factory](../../spack/solver/__init__.py) in
   [`_solver`](../../spack/concretize.py) and [`spack solve`](../../spack/cmd/solve.py),
   rather than constructing `asp.Solver` directly. Keep compiler discovery, hash lookup,
   concrete-only fast paths, test selection and environment orchestration in Python.
   Make the separate-worker clingo bootstrap backend-specific. Pass the same
   `SpackContext` and `SpecFiltersFactory` to both engines, not process globals.
   Preserve `solve`, `solve_in_rounds` and `solve_with_stats`. Adapt to the existing
   [Result](../../spack/solver/result.py) contract: node IDs, costed answers,
   virtual-root mapping, ordered specs, `specs_by_input`, unsolved pairs and
   criteria. `_solve_one` currently reads `min(result.answers)`; returning just
   the QA JSON or a list of specs breaks callers.
2. **Translate Spack rules once.** Extract solver-independent inputs from
   [ASP setup](../../spack/solver/asp.py), not an ASP text parser. Use evaluated
   recipes, [version provenance](../../spack/solver/versions.py), hash/Git
   resolution, develop paths, namespaces, checksums and deprecation policy.
   Share [RequirementParser](../../spack/solver/requirements.py) for recipe,
   input, virtual and [packages.yaml](../../spack/schema/packages.py) rules,
   including toolchain expansion, `all` versus package precedence, `when`,
   `require`, `one_of` (exactly one), `any_of` (at least one), `prefer`,
   `conflict`, `buildable`, providers, versions, targets and variant preferences.
   Preserve rule origins, messages and weights. A preference must not eliminate
   a valid fallback. Installation permissions remain outside the solver.
3. **Replace the finite recipe profiles.** Give each permitted instance a
   stable identity. Factor version, origin, architecture and variant choices
   into linked variables with explicit activation and absence. Handle sticky,
   multi-valued, conditional and propagated variants, flags and their ordering,
   extensions, patches, direct `%` versus transitive `^` constraints, edge
   attributes and build/link/run/test selection (all, none or named packages).
   A guard must be equivalent to its predicate on the selected reachable DAG,
   not merely imply it in one direction. Test both truth branches, absent
   descendants, cycles and backtracking. A post-check that rejects the first
   DAG must lead to a sound exclusion and retry, or `unsupported`, not `unsat`.
4. **Model sharing explicitly.** Allocate bounded instance slots and let each
   dependency select a legal slot, enforcing link/run unification and permitted
   build-context separation. Break only true slot symmetries. Connect virtual
   choices to exact provider instances, including versioned and grouped
   `provides`, direct pins and multiple virtuals on one edge. Generalize
   [runtime recording](../../spack/solver/runtimes.py) for all configured
   compilers, propagated constraints, default flags, wrappers, libc and runtime
   exceptions. Do not make every parent a new unification scope.
5. **Prove policy quality.** Port the ordered [optimization criteria](../../spack/solver/concretize.lp)
   to an independently testable scorer: round coverage and requirement weights,
   built-node preferences, build/reuse and duplication costs, reused-node
   preferences, then target, runtime and edge tie-breaks. Compare named
   priority vectors, not just fresh-build counts. Try PubGrub for feasibility
   plus successive cost bounds: minimize one priority, prove no better value
   exists, fix it and proceed. Account for each active instance once, even
   with shared parents. A first solution is only an incumbent. If global
   cardinality, guarded constraints or bounds cannot be expressed efficiently
   through the provider API, trial a native constraint/optimization layer on
   the same inputs. If that fails, retain clingo; a hybrid must be identified
   and timed as such, not presented as a standalone PubGrub result.
6. **Return installable graphs and useful errors.** Extract and share
   `post_process_fresh_solve` and `post_process_concretization_result` from
   [asp.py](../../spack/solver/asp.py). Preserve flag order, automatic then
   explicit splice sequencing, frozen virtuals, patches, external paths,
   develop and commit data, hashes, runtime unification and deprecation checks.
   Validate independently, round-trip lockfiles and install from them with
   either engine. Preserve actionable root paths, policy locations, warnings,
   error categories and exit behavior. A restricted domain, missing binary,
   interrupted search or transport error is never an unsatisfiability proof.

**Parity worth requiring:** compare ordered root hashes, round membership,
all reachable nodes, typed edges and variant values, external status and
reuse decisions. Require the same policy optimum and compatible lockfiles,
installs, views and diagnostics. An explained tie does **not** excuse a
different variant. Do not reproduce clingo's internal model count, search
order, raw statistics or exact diagnostic wording. Route ASP program
requests to clingo. Provide
solutions, named costs, timers, native statistics and rule traces without
fabricating ASP data.

### Delivery order and default-switch gates

These are acceptance criteria, not a list of completed stages. Experimental
selection landed before P3 policy parity. It does not imply P4 or P5 passed.

| Milestone | Deliverable and stop condition |
| --- | --- |
| P0 — establish the contract | Extract the factory and shared result tests with clingo as the only production backend. Parameterize semantic tests that instantiate `asp.Solver` directly. Keep ASP-internal tests separate. Require unchanged clingo behavior, including parallel workers and cache hits. |
| P1 — prove feasibility | Compare factored guards, alternative providers, slot assignment and cost bounds against exhaustive enumeration on small graphs. Include a locally preferred build that loses globally. Stop if any legal solution is lost or a worse score is called optimal. |
| P2 — remove profile assumptions | Replace root-name switches with general rule handling. Reproduce the existing ladder, then add `py-h5py` and `py-netcdf4` to cover the remaining named MPI paths, including controls that can disable MPI. Require `minimal` duplicates and the two-version `py-wheel` regression before claiming 100-root coverage. |
| P3 — complete common policy | Implement exact reuse, externals, targets, toolchains, mixed compilers, test dependencies and all unification modes. Replay frozen store, mirror and environment inventories. Test the shipped defaults together, not just each option in isolation. |
| P4 — expose experimental opt-in | Add the selector, bootstrap and worker support, deadlines, answer cache, CLI reporting and lockfile/install tests. Distribute a version-matched executable with offline and source-build paths; no recursive solve to install the solver and no Rust requirement for clingo users. Publish remaining restrictions and fail explicitly on them. |
| P5 — close gaps and trial the default | Complete `full` duplicates, automatic and explicit splices, platform coverage and any remaining schema combinations. Run both backends in CI and opt-in deployments. Require the gates below before changing the default in a separate release decision. |

**Acceptance suite.** Run the shared [concretization tests](../../spack/test/concretization/)
plus configuration, CLI, environment, bootstrap, cache, serialization and
install tests on supported platforms. Add a schema-coverage check so new
settings require an explicit capability and test. Exercise interactions:
`when_possible` with kept roots, reuse with compiler mixing and OS compatibility,
duplicates with flags, splicing with hash pins, and timeout with cache enabled.
Require no unexplained verdict, objective, hash or user-visible policy differences,
no unsupported stable features, no hidden fallback and no skipped failures.
If an experimental setting remains clingo-only, document it as a parity gap;
do not claim full parity or change the default without a separate compatibility
decision.

**Rollout.** Only after both the acceptance suite and the performance plan
below pass, change the shipped default and missing-key behavior together.
Keep `solver: clingo` as an explicit rollback, preserve existing lockfiles
and revert the default if correctness or operational regressions appear.

### Performance plan for the default solver

**Gate each workflow separately.** First require the same verdict, validated
graph and optimal policy vector or a comparably actionable failure. Compare
seconds from invocation to the usable result, including startup, bootstrap,
configuration, discovery, solving, post-processing and output or lockfile.
Synthetic fixtures diagnose correctness and scaling risks. They need not
win every timing comparison; the release gate applies to real workflows.
Also record in-process API latency. No case may be slower at user-visible
precision. Report unrounded deltas as well: two subsecond commands are not
automatically equivalent. Investigate reproducible slowdowns even if both
times round to the same second. A cache hit, a failed solve or `unify: false`
cannot be offset by wins elsewhere.

For planning, **target at least 2x faster on workloads taking 10 s or more**,
including diagnosis. This is a proposed engineering target, not an observed
speedup or an exemption for shorter waits. The [100-root measurements](#large-solve-baseline-clingo-only)
illustrate why changing search alone is insufficient:

| Original joint API workload | clingo (s) | Median time outside primary search (s) | Half-time target (s) |
| --- | ---: | ---: | ---: |
| `minimal`, success | 35.85 | 19.13 | 17.93 |
| `minimal`, serial HDF5 conflict | 43.74 | 26.82 | 21.87 |

Subtract search from wall **within each original trial**, then take the
median. Even zero-cost search leaves more than the target. Reduce setup,
grounding or its replacement, and the roughly nine seconds spent explaining
the conflict. These historical API measurements exclude startup; rerun the
current clingo version alongside the candidate, including any shared speedups.

**Build the comparison around real dispatch.** The current
[baseline](../../../../share/spack/qa/pubgrub/baseline.py) defaults to joint solves
with reuse and answer caching disabled. Keep that control, but add paired
CLI, [spec-pair](../../spack/concretize.py) and [environment](../../spack/environment/environment.py)
runs. Changing a YAML value and still calling `Solver.solve` would not test
unification. Start with the [shipped configuration](../../../../etc/spack/defaults/base/concretizer.yaml)
unchanged: joint solve, reuse on, `minimal` duplicates with per-name limits,
host-compatible microarchitectures, compiler mixing, default variant completion
and answer cache on. Compare each alternative against clingo **with that
same effective configuration**, not against a different mode.

| Workload | Required controls and checks |
| --- | --- |
| Fast paths | Empty and unchanged environments, already concrete inputs, hash lookup, `m4`, small invalid requests and immediate conflicts. No solver startup for no-work paths. Record first use, fresh process and warm API separately. |
| `unify: true` | Tools, two through six I/O roots, 10/30/100-root HPC prefixes. Replay the `minimal` success, serial-HDF5 conflict and `none` deprecation with the original overrides, then with defaults. Include a difficult **single** root. |
| `unify: false` | Same roots, one worker and normal configured parallelism. Check input order and independent DAGs. Two conflicting roots can succeed separately; include an intrinsically impossible root too. Time the whole request including pool setup, transfer and shutdown, not summed root durations. |
| `unify: when_possible` | Fully compatible inputs, conflicting subsets requiring several rounds, retained roots and an individually impossible remainder. Check coverage at each round, reuse across rounds, progress and final failure. Time all rounds. |
| Reuse and cache | Empty, local, frozen mirror and included-environment inventories; 1,000 and 10,000 unrelated or competing records, transitive pins, source filters, `dependencies` and reuse off. Separate cold index, warm index, answer-cache disabled, miss, hit, invalidation and pruning. |
| Policy interactions | Cover every [schema setting](#what-the-configuration-requires) alone and in combinations: duplicate limits with guards and tests, variants with provider and package requirements, targets with compiler mixing, OS compatibility with externals, splices with reuse, static analysis and timeout policy with caching. |
| Environment edits | Add, remove or change one root, keep or force existing roots, change a group override, recipe, compiler or available hash. Check lockfile stability, no stale hits, no partial writes on failure, and successful downstream installation. |

Run success and failure controls in every applicable mode. Freeze inputs,
inventory, cache state, hardware allocation and deadlines. Use **two pairs**
per exploratory case, reversing engine order and restoring equivalent starting
state. Archive both samples, phase timings, costs and causes. Mark unsupported,
incorrect, limited, interrupted or timed-out comparisons incomplete; never
count them as speedups. Test requested timeout behavior separately. Require
repeated evidence across CI hosts and representative opt-in environments
before release. Two samples cannot establish parity, and unmeasured paths
remain gaps.

**Memory:** keep large HPC requests below 8 GB and aim for no more than
clingo on each case. Measure the peak of the entire request including
concurrent workers, e.g. with a fresh Linux cgroup per run and its
`memory.peak` counter. Record the accounting method and worker count.
Separate process high-water marks are not simultaneous usage. A per-process
address-space limit cannot enforce the tree budget. Internal workers count;
concurrent independent Spack invocations are outside this benchmark.

**Engineering order and stop conditions:**

1. **P1, optimization.** Test a general optimizer on the
   [narrow and wide reuse problems](#p1-multiple-cached-builds) before a
   broad port. Keep preprocessing only where its assumptions hold and its
   cost is bounded. A table limit needs an exact alternative, not a higher
   limit or a weaker answer.
2. **P2, front end and failure path.** Profile recipe evaluation and graph
   reconstruction separately. Cache immutable metadata with conservative
   invalidation, batch lazy requests and use compact IDs. Measure a persistent
   worker or binding against the pipe including startup. Retain rule origins
   during solving; construct and minimize explanations only on failure. Test
   early contradictions and conflicts discovered after substantial search.
3. **P2–P3, default policy and inventory.** Enable optimization and `minimal`
   duplicates on real small graphs first. Add the remaining default policies
   together with exact reuse. Index candidates by name and hash; resolve
   closures on demand without hiding better alternatives. Charge index
   creation and refresh to cold trials. Compare both engines with the same
   index access. Advance to the HPC twins only after replay and scoring pass.
4. **P3, orchestration.** For separate solves prepare shared read-only
   indexes before the pool, avoid repeated discovery and bound worker memory
   without changing root isolation. Respect configured jobs and serial
   platforms. In rounds, retain only facts valid under the new assumptions;
   invalidate decisions tied to skipped roots or changed reuse candidates.
5. **P4–P5, startup and rollout.** Ship a compatible prebuilt worker,
   avoid loading either engine on concrete fast paths, and check backend-
   specific answer caches before expensive expansion where safe. Re-run the
   full matrix as features land. Block the switch on any open parity,
   latency or memory regression; do not silently retry with clingo.

### P0 and P1 implementation

**P0.** Both production entry points now call `spack.solver.create_solver`.
Compiler discovery still runs before construction, and a caller supplying a
`SpackContext` and optional environment reuse factory need not touch global
configuration. The `Solver` protocol covers single, joint, round-based and
instrumented solves. The [contract tests](../../spack/test/concretization/core.py)
use a parameterized factory for backend-independent checks, including virtual
root aliases, input order, group-supplied reuse, costs, cache round trips and
injected contexts. Tests using the ASP driver directly stay clingo-specific.
There is no runtime selector yet. The only registered test case is clingo;
the live QA adapter does not implement this interface.

**P1.** The [offline encoder](../../spack/solver/maxsat/encoding.py)
uses the existing Rust executable without changing its protocol. Run the
[fixture checks](#offline-pubgrub-check) to reproduce these trials:

- A conjunction over `n` already-required feature keys has one alternative
  per first false predicate plus the all-true branch. Only the latter requires
  the guarded dependency. A 20-flag check uses 21 guard alternatives rather
  than 1,048,576 feature combinations. It tests all true and each single false
  input, not all combinations. Materializing the prefixes still takes quadratic
  space in the guard length. The smaller two-flag case checks both providers
  against direct package pins and exhaustive enumeration.
- Two consumers may share a tool slot or select distinct slots. Incompatible
  pins fail with one slot and succeed with two. Compatible pins can share a
  single charged instance. Even if two slots use the same input domain, their
  costs and selected IDs are independent.
- For each priority, binary search the nonnegative integer cost bound while
  retaining the proven bounds for higher priorities. Each bound adds a chain
  of remaining-budget choices linked to one payment key per priced instance.
  An absent package can pay zero without becoming reachable. A shared package
  pays once. The fixture's first answer costs `(2, 0)` in builds and preference
  penalty; the optimum is `(1, 3)`. Reversing priorities reverses the choice.
  A failed tighter bound rules out that cost, not the original problem.

### P1 differential and scaling results

**Decision: keep the explicit budget chains offline.** The encodings agreed
on the tested problems, but proving the optimum scaled poorly. This is an
experiment with two finite models, not a comparison of the full Spack
concretizers or a rerun of the 100-root HPC baseline.

The [differential runner](../../../../share/spack/qa/pubgrub/compare_p1.py)
compiles one problem independently into ASP and PubGrub fixtures. Each client
can reuse a cached build only with its recorded library hash (two synthetic
IDs), or rebuild against the unified library. Reuse omits the build edge.
Slot zero already has tool version 1. A fresh build needs version 2 or newer
if all flags are enabled and the library is static, otherwise version 1.
Clients may share a compatible slot. Minimize fresh build cost, then the
number of **used** extra slots, then the penalty for a non-static library.

Clingo uses Spack's default control and native prioritized minimization; an
interrupted or unexhausted search is not an optimum. The original PubGrub control uses a guard
per fresh client, explicit slot choices and successive bounds. Replay both
plans, including absent edges, tool versions and costs. Compare verdicts
and objective vectors, not arbitrary choices among tied optima. Up to four
clients, independently enumerate every library and reuse/slot assignment;
eligible tool versions within a slot are interchangeable for scoring.
All 11 small checks passed. For cached hashes `(1, 1, 2)`, minimizing builds
first gives one rebuild and one extra slot; minimizing duplicates first
gives two rebuilds and no extra slot. A rebuild cap of one succeeds and
zero fails.

Reproduce on Linux from the checkout root:

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
bin/spack python "$qa/compare_p1.py" --check
bin/spack python "$qa/compare_p1.py" --strategy binary > p1-scaling.jsonl
bin/spack python "$qa/compare_p1.py" --strategy binary --sizes 64 100 >> p1-scaling.jsonl
```

**Measurements.** Linux x86-64, AMD EPYC 7763, Python 3.12.3, clingo 5.5.0,
PubGrub 0.3.0 release build. Each cell is **clingo / PubGrub** median wall
milliseconds over two pairs with reversed engine order. Time in a fresh
forked host includes model construction, solving, diagnostics and decoding,
not interpreter startup, clingo bootstrap, replay or JSONL export. Clingo
runs in-process. Each PubGrub attempt includes JSON I/O and a new executable.
RSS is measured separately for the host and Rust. All 52 pairs across 26
cases agreed. Two observations are a scaling screen, not a precise ratio.

Alternate the two cached hashes, with one enabled flag, two slots and two
versions. The optimum is `(N/2, 0, 1)` for these even sizes. The slot
conflict pins the static library and removes the second slot. The cap
conflict keeps both library choices but permits only `N/2 - 1` rebuilds.
The final columns describe the successful PubGrub run: total solver calls
and the largest number of budget alternatives in **one** call.

| Clients | Optimum (ms) | Slot conflict (ms) | Cap conflict (ms) | Calls | Peak budget choices |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 1.83 / 6.97 | 1.50 / 2.43 | 2.06 / 2.82 | 4 | 7 |
| 4 | 2.97 / 11.28 | 1.85 / 3.58 | 2.07 / 3.62 | 4 | 18 |
| 8 | 2.49 / 13.58 | 1.58 / 2.55 | 2.24 / 5.20 | 5 | 58 |
| 16 | 2.78 / 31.40 | 2.06 / 3.66 | 3.99 / 9.51 | 6 | 210 |
| 32 | 2.66 / 145.52 | 2.00 / 3.95 | 4.15 / 49.67 | 7 | 802 |
| 64 | 5.43 / 898.10 | 2.77 / 5.51 | 9.29 / 251.28 | 8 | 3,138 |
| 100 | 6.24 / 3,055.07 | 3.78 / 6.93 | 5.42 / 842.39 | 8 | 7,602 |

Changing one dimension of the eight-client problem:

| Change | Optimum (ms) | Calls | Peak budget choices |
| --- | ---: | ---: | ---: |
| 16 enabled flags | 2.53 / 33.33 | 5 | 58 |
| 8 slots | 3.82 / 17.94 | 5 | 64 |
| 16 versions per slot | 2.23 / 17.90 | 5 | 58 |
| Fresh builds only | 2.02 / 10.39 | 3 | 47 |
| Fresh build weights 1 through 8 | 2.42 / 18.31 | 5 | 140 |

At 100 clients the first feasible PubGrub call took 6.91 ms. The five
failed rebuild bounds (25, 38, 44, 47, 49) consumed 2.71 s, **89%** of
total wall time, including transport and conflict reporting. Constructing
all budget graphs in Python took 97 ms. The largest graph had 8,715
candidates, 7,602 of them budget choices. Host peak RSS reached 51 MiB
for clingo and 78 MiB for the Python adapter; the largest Rust worker
reported 99 MiB (`--measure` reads Linux `VmHWM` before writing its
answer). These peaks need not coincide. The slot conflict expanded just
10 candidates at every size; it is not representative of global failure.

### P1: factoring rebuild costs and optimizing in one search

The follow-up compares three PubGrub strategies against the same native
clingo model. `binary` is the original successive-bound control. `factored`
changes only how rebuilds are priced and which dominated plans are removed.
`ordered` (the QA runner default) also replaces successive searches with
one ordered search. No live solver or production default changes.

**Rebuild lower bound.** For each allowed library hash `h`, sum the weights
of clients whose cached build requires a different hash. The minimum over
hashes is a lower bound, not necessarily attainable. A first-priority
rebuild cap below it fails in Python with the per-hash costs and no Rust
call. Otherwise subtract the floor from the rebuild prices and, only when
applicable, the cap. Restore it at the original priority in the answer.

Here all clients are mandatory, there is exactly one unified library, and
reusing a matching build only removes a tool requirement. It cannot increase
any cost. Thus an optimum exists that reuses **every** match; the remaining
rebuild cost can be charged once to the library choice instead of once per
client. This preserves the optimum, not every feasible plan. It is unsafe
to apply this reduction blindly to optional clients, multiple library slots,
or real cached DAGs with additional pins.

**Single search.** PubGrub 0.3.0 starts a new state per `resolve` call. Rather
than restarting, the [encoder](../../spack/solver/maxsat/encoding.py)
builds the payment chains once. A chain groups prefixes by accumulated cost
and drops transitions over a hard cap. Each final transition binds a mandatory
root key `@objective:<level>` to the rank of its total in ascending order.
Constant-zero levels need no key. The
[provider](../../spack/solver/maxsat/worker/src/main.rs) always prioritizes
these keys in numeric policy order before any package decision, including
after backtracking. For a fixed higher-priority prefix it tries the cheapest
remaining total first. A lower total must therefore be excluded before a
higher one wins. Learned incompatibilities stay in the same search. Check
the selected totals against the actual package charges, excluding synthetic
keys. This depends on mandatory keys and strict decision order; preferring
cheap package versions alone would not guarantee optimality.

Run after the release build above. `--strategy all` shares one clingo
reference per round and reverses the complete order in round two.

```bash
bin/spack python "$qa/compare_p1.py" --check
bin/spack python "$qa/compare_p1.py" --strategy all > p1-ordered.jsonl
bin/spack python "$qa/compare_p1.py" --strategy all --sizes 64 100 >> p1-ordered.jsonl
```

All 16 directed cases agreed with exhaustive enumeration. All four methods
agreed on verdicts and costs in 64 rounds across 32 cases. The new `blocked`
case gives the static library a majority of cache hits but only one tool
slot. At 100 clients, the 49-rebuild floor passes the cap of 49, but the
static choice cannot build the mismatches and the shared choice costs 51.
This tests an actual failed search, not just the arithmetic rejection.

| Synthetic case | clingo (ms) | Binary (ms) | Factored (ms) | Ordered (ms) |
| --- | ---: | ---: | ---: | ---: |
| 8 clients, optimum | 1.85 | 15.00 | 7.43 | 3.84 |
| 32 clients, optimum | 3.09 | 140.89 | 13.66 | 5.07 |
| 64 clients, optimum | 4.51 | 902.23 | 16.31 | 7.77 |
| 100 clients, optimum | 5.39 | 2,906.64 | 41.65 | 26.69 |
| 100, slot conflict | 4.51 | 6.13 | 7.83 | 8.39 |
| 100, cap below floor | 7.02 | 861.90 | 0.12 | 0.07 |
| 100, blocked at floor | 4.13 | 139.16 | 7.85 | 9.55 |

These are two-round wall medians from the same follow-up run. For the
100-client optimum, solving went from eight calls to three to one. Peak
budget choices fell from 7,602 to four with the ordered strategy; peak Rust
RSS fell from 93.6 to 3.4 MiB. Most of the speedup came from factoring,
not just avoiding worker restarts. The ordered strategy still took about
five times clingo's wall time and added overhead on the simple slot failure.

The new Rust phase timers separate `resolve` (including derivation
construction), diagnostic formatting and cause extraction. Across the
eight binary calls those took 1,569, 144 and 183 ms respectively. For
the ordered optimum search took 2.35 ms with no diagnostic; the full
worker time including JSON, process startup and fixture handling was
23.28 ms. The phase timers do not cover that entire interval.

### P1: conditional clients and transitive reuse

**A matching library is no longer sufficient.** The
[offline comparison](../../../../share/spack/qa/pubgrub/compare_p1.py)
can activate a client only when the solver selects a particular library.
An inactive client is absent: no action, charge, build tool or cached
closure. A reused client pins its library and can also pin an exact adapter
whose recorded edge pins a shared runtime. Fresh builds do not inherit those
cached edges. A root can independently pin the runtime. The model uses
synthetic hash IDs, not installed Spack specs or a real mirror.

For example, two clients both match the static library but their adapters
require runtimes 7 and 8. If rebuilding them costs 1 and 3 respectively,
reuse the second and rebuild the first. A root pin to runtime 7 reverses
the choice. A pin to 9 forces both to rebuild. Disabling the second client
instead permits zero rebuilds and leaves only the first adapter reachable.

**Why factoring still works here.** Consider each allowed library together
with a possible shared runtime hash (only the root pin if supplied). Count
only active clients, and charge a rebuild for each incompatible library or
runtime pin, once per client. For this fixed pair, reusing every matching
closure cannot introduce a new conflict or increase another cost. As before,
the minimum across pairs is a lower bound; the build slots can still rule
it out. The runtime constrains the chosen pair **only if reachable**. A
possible hash in the cost model must not pull a runtime into the answer.
The binary control and clingo instead choose each action directly. Replay
checks the exact active clients, adapter set, runtime (including absence),
tools and costs independently of the optimized projection.

**Size limit.** Before allocating each payment step the
[encoder](../../spack/solver/maxsat/encoding.py) counts transitions
that fit the cap. More than 32,768 cumulative choices across priorities in
one graph raises an explicit error, **not** an unsatisfiability verdict.
Fourteen independent power-of-two weights produced 32,766 choices; the
fifteenth was rejected before allocating that step. This QA limit bounds
the prefix-sum expansion, not total solver memory.

Reproduce from the checkout root on Linux:

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
bin/spack python "$qa/check_fixtures.py"
bin/spack python "$qa/compare_p1.py" --check
bin/spack python "$qa/compare_p1.py" --reuse --strategy all --sizes 4 8 16 32 64 100 > p1-reuse.jsonl
bin/spack python "$qa/compare_p1.py" --sizes 100 >> p1-reuse.jsonl
```

All 28 directed cases agreed with exhaustive search. The reuse ladder has
two unconditional clients per four, one static-only and one shared-only.
At 100 clients the optimum selects static, reuses 50 clients through two
adapters sharing runtime 7, rebuilds 25, and omits 25. A cap of 24 fails
before Rust runs in both factored strategies. With a cap of 25 and one
tool slot the static choice is blocked and shared would cost 50, so this
second failure requires search.

| Conditional clients | clingo (ms) | Binary (ms) | Factored (ms) | Ordered (ms) |
| --- | ---: | ---: | ---: | ---: |
| 4, optimum | 2.54 | 9.83 | 6.17 | 3.78 |
| 8, optimum | 2.39 | 10.94 | 6.00 | 4.95 |
| 16, optimum | 3.02 | 23.65 | 6.90 | 4.60 |
| 32, optimum | 3.87 | 79.84 | 10.14 | 7.15 |
| 64, optimum | 5.95 | 784.81 | 13.20 | 8.83 |
| 100, optimum | 6.02 | 3,897.25 | 19.53 | 13.35 |
| 100, cap below floor | 11.27 | 1,580.87 | 0.36 | 0.33 |
| 100, blocked at floor | 8.60 | 138.24 | 10.61 | 9.21 |

**Where the time went.** These are two reversed-order wall medians after
copying only the root and priced domains when building a budget graph.
Previously, even untouched domains were copied. Python GC callbacks recorded
12.81 ms of the 28.09 ms ordered reuse optimum and 17.45 ms of the 28.11 ms
blocked case at 100 clients. Neither triggered a collection after the change;
GC stayed enabled. The original 100-client mixed control went from 26.28 to
9.03 ms (clingo 5.93 ms in the latter run). The 36 reuse rounds and eight
original control rounds retained identical plans, verdicts, costs and expansion
counts before and after. Collection timing depends on the host and inherited
heap; these two samples are not a stable speedup estimate.

For the final 13.35 ms reuse optimum, Rust search took 4.44 ms. Python
request encoding and answer decoding took 1.72 and 0.27 ms, Rust parsing
and serialization 1.00 and 0.03 ms, fixture validation 0.83 ms, and Python
process launch 0.86 ms. The trace also records bytes, input read, domain
setup, result construction, reporting and cause extraction. `communicate_s`
includes Rust work and waiting for exit; `worker_s` includes Python JSON
handling. GC can overlap either. Do not add these inclusive timers together.

### P1: multiple cached builds

**Decision: keep factor elimination as a bounded optimization, not the
general solver.** It proves a difficult synthetic rebuild cap quickly when
each build pins few shared dependencies. Increasing the number of overlapping
pins reverses the result. This is a **Python optimizer plus PubGrub plan
reconstruction**, not a standalone PubGrub speedup or a solution to the
real 100-root HPC conflict.

The [reuse comparison](../../../../share/spack/qa/pubgrub/compare_reuse.py)
gives each mandatory client a choice of cached builds or an unrestricted
rebuild. Each build specifies a flattened set of exact transitive hash
pins. Choose one hash per shared dependency. Minimize total rebuild weight,
then the sum of dependency hash ranks. The capped twin allows one unit
less than clingo's optimum rebuild cost, when that cost is positive.
Clingo chooses each build and hash directly with native minimization.
The other controls are ordered budget chains (`explicit`), complete shared
assignments (`profiles`, at most 10,000), PubGrub conflicts with a Python
minimum hitting set (`cores`) and branch and bound per connected component
(`decompose`).

**How `eliminate` works.** For fixed hashes, a client must rebuild if and
only if no cached alternative matches, assuming we prefer reuse on ties.
A match imposes no other constraints in this model. Group clients by the
union of dependencies mentioned by their alternatives; never charge the
alternatives as separate clients. Tabulate the forced rebuild weight for
each local assignment. The sum of independent table minima is a lower
bound: two minima may disagree on a shared hash.

Eliminate the dependency with the fewest neighbours. Combine all tables
containing it, minimize over its hash for each assignment of the remaining
neighbours, and retain that smaller table and the minimizing hash. Charge
the hash rank once at elimination. Multiplying rebuild weights by
`1 + dependencies * (hashes - 1)` makes one unit outweigh every possible
rank penalty. Stop if the updated lower bound exceeds the cap. Otherwise
recover the optimal assignment in reverse order and ask PubGrub **once** to
select compatible build IDs. Replay every pin, rebuild and cost. Reject
an expansion before it would exceed 100,000 cumulative input and elimination
rows. This is a work limit, not a memory guarantee or an `unsat` verdict.

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
bin/spack python "$qa/compare_reuse.py" --check 128
bin/spack python "$qa/compare_reuse.py" --engines clingo eliminate --timeout 120 > p1-elimination.jsonl
bin/spack python "$qa/compare_reuse.py" --width --engines clingo eliminate --timeout 120 > p1-width.jsonl
```

All six methods agreed with exhaustive enumeration on 128 seeded small
instances and directed cases covering different pin sets, a client without
cached builds, an unpinned build, incompatible local minima, a disconnected
component and caps at and below the optimum. Both initially wide tables and
wide intermediate joins were checked for `limit`.

**Scaling.** Each client has three alternatives, each dependency three
hashes. Clients pin one dependency (independent) or two neighbours on a
ring (coupled). Cells are **clingo / hybrid** wall medians in milliseconds
from two reversed-order pairs. Timings include construction from the same
in-memory instance, optimization, any Rust process and plan decoding; they
exclude interpreter startup, clingo bootstrap, Spack metadata and real
diagnostics. All 38 pairs across 19 cases completed with matching verdicts
and costs. No cap exists for the zero-rebuild optimum.

| Clients x dependencies | Independent optimum | Independent cap | Coupled optimum | Coupled cap |
| --- | ---: | ---: | ---: | ---: |
| 8 x 2 | 3.04 / 2.56 | — | 2.91 / 3.13 | 2.42 / 0.20 |
| 32 x 4 | 4.27 / 3.48 | 4.73 / 0.29 | 4.83 / 4.34 | 8.66 / 0.84 |
| 100 x 4 | 9.02 / 5.12 | 16.66 / 0.67 | 22.84 / 7.22 | 113.25 / 1.68 |
| 100 x 8 | 9.56 / 5.95 | 36.32 / 0.56 | 24.60 / 7.69 | 2,888.42 / 1.85 |
| 100 x 16 | 10.79 / 7.12 | 151.56 / 0.67 | 13.14 / 7.22 | 47,959.52 / 2.37 |

At 100 x 16 coupled, the initial floor was 41, the cap 43 and the optimum
44 rebuilds with rank sum 12. The failure required tightening the bound
to 44, not merely comparing the initial floor. Python proved this in 495
rows with **no Rust call** (2.45 and 2.29 ms; clingo 49.89 and 46.03 s).
The optimum used 534 rows instead of enumerating all `3^16` assignments.
Of the 7.22 ms hybrid time, 2.54 ms went to optimization and 4.41 ms to
materialization, including 0.45 ms in Rust search. Across this ladder the
largest sums of host and reported worker high-water marks were 80.2 MiB
for clingo and 49.2 MiB for the hybrid. These are not simultaneous process
tree peaks and do not establish the HPC memory gate.

**Width control.** Hold clients and dependencies at 16 each. Increase only
the window of consecutive pins per build. Time units and order as above.

| Pins | Rows for optimum | Optimum (ms) | Cap conflict (ms) |
| ---: | ---: | ---: | ---: |
| 2 | 534 | 5.45 / 4.30 | 6.02 / 1.62 |
| 3 | 3,468 | 5.17 / 11.42 | 4.88 / 8.18 |
| 4 | 24,258 | 5.13 / 74.33 | 4.62 / 61.20 |
| 5 | 102,303 requested | 10.60 / limit | 6.53 / limit |

The first 12 pairs agreed; the four five-pin pairs were incomplete. Even
though each five-pin input table has just 243 entries, joining neighbours
exceeds the budget. Do not route by client count alone. Estimate intermediate
width before pricing tables, and use an exact general solver when the
estimated work is too high. Even narrow graphs need a different proof if
rebuilding introduces tool requirements, activates dependencies, changes
another priority or permits different duplicate slots.

### P1: incremental MaxSAT

**First offline comparison.** The native optimizer completed every
width case, including those rejected by factor elimination, and was faster
than clingo on all 12 width conflicts. On the 64-client, five-pin **success**
it took 1.06 s versus clingo's 0.61 s. Across the 52 timed cases it was
faster on 21 of 27 failures but only 12 of 25 successes. These are
synthetic comparisons, not a new result for the 100-root HPC environment.

**Architecture.** The optional [Rust optimizer](../../spack/solver/maxsat/worker/src/maxsat.rs)
uses the MIT-licensed `cadical` 0.1.16 binding, which builds and statically
links bundled CaDiCaL 1.9.5 (MIT) with a C++ compiler. The relocated crate
enables it by default. This is an alternative to PubGrub, not a PubGrub extension.
Python still owns recipe evaluation. Rust consumes finite candidates and
prices, not a repository. The [live follow-up](#p1-lazy-maxsat-on-real-recipes)
builds these inputs lazily in Python. Neither production dispatch nor the
configuration changes.

One Boolean represents each candidate. Assert the root, at most one
candidate per key, and a clause per dependency requiring an allowed child
when its parent is selected. Each non-root candidate also needs a selected
parent. On a validated acyclic fixture this rules out disconnected choices
and preserves absence. Guard and slot fixtures use the same candidates as
PubGrub, without its budget chains. Clingo retains its independent encoding.

For each priority assume all positive-cost literals false. On a conflict,
CaDiCaL returns a subset of failed assumptions (a core). At least one must
pay. Add the smallest weight to the lower bound and subtract it from each
member. If `k` members are true, the residual problem must still charge
`k - 1` copies of that weight. A chain of prefix ORs identifies every true
member after the first and adds those penalties. Stop when the first
lower bound exceeds its cap. A conflict without failed assumptions proves
hard infeasibility; an interrupted search proves neither. When all remaining
penalties can be zero, fix them to zero and optimize the next priority,
preserving all tied optima. One solver instance retains clauses and learned
state across these calls, not across requests.

**Validation.** All methods agreed with enumeration on the 128 seeded and
directed reuse inputs, including a weighted core with three simultaneous
penalties. Both raw and preprocessed MaxSAT passed the 28 guarded fixtures.
The 104 timed pairs used identical inputs with reversed order in the second
pair per case. Clingo and direct MaxSAT finished and agreed on every verdict
and cost; every completed control agreed too. Check reusable build IDs, all
pins and the full cost vector, not just the rebuild count. Report timeouts
and expansion limits as incomplete, never as solver victories.

**Width.** Each cell is **optimum / cap conflict**, median wall milliseconds
including Python fixture construction, any worker startup, transport and
answer decoding. All rows use 16 shared dependencies. `T` means a timeout
in at least one pair; `limit` means the table budget was exceeded.

| Clients | Pins | clingo | PubGrub explicit | PubGrub cores | Elimination + PubGrub | Native MaxSAT |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 16 | 2 | 3.76 / 4.60 | T / 313.16 | 225.86 / 154.95 | 5.60 / 2.03 | 4.32 / 4.42 |
| 16 | 3 | 4.83 / 5.62 | T / 445.23 | 1,679.87 / 933.90 | 10.27 / 7.16 | 4.07 / 4.45 |
| 16 | 4 | 5.95 / 6.08 | T / T | T / T | 67.27 / 64.59 | 7.66 / 4.39 |
| 16 | 5 | 10.02 / 8.37 | T / T | T / T | limit / limit | 7.79 / 4.09 |
| 32 | 2 | 7.03 / 18.16 | — | — | 5.81 / 2.18 | 5.31 / 5.35 |
| 32 | 3 | 9.32 / 34.86 | — | — | 13.70 / 7.97 | 6.40 / 5.52 |
| 32 | 4 | 19.41 / 38.27 | — | — | 73.91 / 66.89 | 30.69 / 10.10 |
| 32 | 5 | 48.16 / 44.88 | — | — | limit / limit | 17.61 / 8.90 |
| 64 | 2 | 8.44 / 809.56 | — | — | 6.49 / 1.93 | 6.93 / 6.01 |
| 64 | 3 | 69.27 / 6,714.89 | — | — | 27.07 / 9.58 | 81.15 / 44.45 |
| 64 | 4 | 1,076.72 / 5,119.49 | — | — | 82.10 / 71.18 | 1,140.49 / 441.67 |
| 64 | 5 | 607.28 / 1,846.22 | — | — | limit / limit | 1,060.36 / 415.28 |

The 16-client run used a three-second deadline for each of seven engines.
`profiles` exceeded its assignment limit throughout; `decompose` timed out
in both five-pin cases. Dashes indicate controls not run at higher density.
The 32- and 64-client runs used ten seconds per engine. For 64 clients and
five pins, direct MaxSAT spent 1,053 ms of 1,060 ms optimizing. It used 71
SAT calls, 69 cores (largest 43) and 1,518 variables. The capped twin stopped
after 56 cores (largest 15). Reducing process overhead alone cannot close
the success gap.

**Scaling and preprocessing controls.** The original 19-case reuse ladder
used a 120-second deadline. At 100 clients and 16 dependencies with two pins,
the optimum took 14.38 ms for clingo, 9.52 ms for elimination and 10.81 ms
for direct MaxSAT. The impossible cap took **52,524.47 / 2.32 / 8.29 ms**
respectively. MaxSAT proved the lower bound of 44 in 44 calls. This is a
rebuild-budget proof, not a Spack diagnostic. Across both reuse ladders the
largest separate host-plus-worker high-water estimates were 80.5 MiB for
clingo and 55.5 MiB for MaxSAT (worker alone up to 9.1 MiB). These are not
simultaneous peaks or evidence of a hard learned-memory bound.

The conditional reuse comparison used 8, 32 and 100 clients. At 100:

| Guarded workload (ms) | clingo | Ordered PubGrub | Direct MaxSAT | Factored MaxSAT |
| --- | ---: | ---: | ---: | ---: |
| Optimum | 10.15 | 16.28 | 14.28 | 11.04 |
| Cap below floor | 9.84 | 0.38 | 12.42 | 0.46 |
| Slot conflict at floor | 7.50 | 11.16 | 9.22 | 11.97 |

Factoring uses the same conditional library/runtime reduction as ordered
PubGrub. Both reject the below-floor cap in Python without starting Rust.
Direct MaxSAT spent just 1.35 ms optimizing the guarded optimum; here the
candidate representation and process boundary matter more than search.

Reproduce from the checkout root on Linux:

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
bin/spack python "$qa/compare_p1.py" --check --maxsat
bin/spack python "$qa/compare_reuse.py" --check 128 --engines clingo maxsat
bin/spack python "$qa/compare_reuse.py" --width --timeout 3 \
    --engines clingo explicit profiles cores decompose eliminate maxsat > p1-maxsat-width.jsonl
for n in 32 64; do
    bin/spack python "$qa/compare_reuse.py" --width "$n" --timeout 10 \
        --engines clingo eliminate maxsat > "p1-maxsat-width$n.jsonl"
done
bin/spack python "$qa/compare_reuse.py" --timeout 120 \
    --engines clingo eliminate maxsat > p1-maxsat-scaling.jsonl
bin/spack python "$qa/compare_p1.py" --reuse --sizes 8 32 100 --maxsat > p1-maxsat-guards.jsonl
```

### P1: shrinking cores and relaxing cardinality bounds

The [reuse runner](../../../../share/spack/qa/pubgrub/compare_reuse.py) can
change two things independently without changing the candidate graph:

- `trimmed` tries removing one assumption at a time from a failed core.
  Allow at most eight probes per core and 64 SAT conflicts per probe.
  Replace a core only with a proven failing subset. A satisfiable or
  interrupted probe does not justify removing anything.
- `totalizer` replaces the prefix chain by a balanced unary counter for
  each nontrivial core. After paying for the first violation, assume at
  most one. When the full weight of that bound is consumed, activate the
  next looser bound. The monotone outputs imply all looser bounds while
  a tighter one is active. Counters persist across optimization calls on
  the same fixture. `combined` shrinks before building each counter.

All four variants agreed with clingo and enumeration on 256 seeded small
instances and the directed weighted cases. All completed the 64-client,
16-dependency comparison with identical costs or valid cap proofs. Cells
are **optimum / cap conflict** in ms, two reversed-order pairs, 20 s per
engine. `Prefix` is the original `maxsat` control.

| Pins | clingo | Prefix | Shrink only | Totalizer only | Combined |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 11.93 / 871.12 | 8.90 / 6.09 | 7.66 / 6.19 | 7.47 / 7.03 | 8.86 / 6.23 |
| 3 | 64.92 / 7,065.36 | 81.12 / 41.87 | 13.91 / 12.25 | 38.66 / 16.90 | 16.75 / 11.40 |
| 4 | 1,124.00 / 5,240.87 | 1,220.63 / 475.44 | 45.80 / 22.51 | 275.60 / 130.50 | 65.18 / 38.35 |
| 5 | 635.58 / 1,922.27 | 1,101.07 / 415.61 | 85.94 / 38.20 | 269.60 / 171.91 | 40.25 / 20.52 |

At five pins, both prefix and combined needed 69 cores. Combined used 214
additional probes, removed 138 core members and reduced the largest core
from 43 to 7. Variables fell from 1,518 to 577. Rebuild optimization went
from 504 to 18 ms and rank optimization from 589 to 16 ms, including
probes. Shrinking alone was better at four pins. Do not tune a production
dispatcher to these ring sizes. The largest host-plus-worker high-water
estimates were 70.9 MiB for clingo and 52.6 MiB for combined, not a hard
limit on learned state or a simultaneous process-tree measurement.

**Process reuse.** `--maxsat-stream` reads one JSON request per line.
Only the process survives: every request gets a new CaDiCaL instance.
The guarded `--persistent` trial runs all strategies in one interpreter
without forking open pipes. The shared worker starts outside the timed
calls. All 28 differential fixtures passed, including conflicting and
successful requests in the same process. All nine timed cases improved
over launching a new worker per request, but not all beat clingo. For
example, the eight-client optimum took 5.12 ms cold and 1.09 ms warm
(clingo 1.69 ms); at 100 clients it took 10.80 and 9.98 ms (clingo 5.99 ms).
The live comparison below includes worker startup and teardown.

### P1: lazy MaxSAT on real recipes

**Use real graphs to choose the next work.** P1 added a bounded MaxSAT
comparison alongside the original [live PubGrub provider](../../spack/solver/maxsat/adapter.py).
These historical results used the bounded
[tools](#first-paired-benchmark) and [parallel I/O](#parallel-io-benchmark)
profiles, one GCC toolchain, joint roots, `duplicates: none`, reuse off and
answer cache off.
It minimizes the sum of selected candidate indices, not clingo's complete
policy vector. Domain order includes recipe preferences, default variants
and guard ordering; the MPI proxy is not charged again. This experiment
uses the prefix optimizer to isolate worker reuse from the separate core
experiments above.

**Why lazy expansion is sound here.** Each discovered key gets its complete
bounded domain and fixed nonnegative prices. Initially only the root has
known edges. Solve with unexpanded candidates as leaves, expand every
selected unknown candidate using Python metadata, and repeat. A full
solution projects to a relaxed solution by stopping at those leaves and
dropping unreachable nodes. Its cost cannot increase under projection.
Thus each optimum is a lower bound, and a fully expanded optimum is feasible
at that bound. Check that the bound never decreases, then reconstruct and
validate the DAG. Rebuild support clauses and costs each round: a new
parent can make a previously absent key reachable. No optimum or learned
clause from a smaller snapshot is imposed on a later one. This argument
does not permit adding cheaper candidates to an existing domain, negative
rewards or arbitrary global policy rules without further proof.

If the relaxation is impossible, replay the same snapshot through PubGrub
to confirm the contradiction and recover rule origins. Disagreement is an
error, not a fallback. The time includes this explanation. Unsupported
metadata remains distinct from a conflict.

**Results.** Same recipe revision `9bf2c8fb3753`, Spack `f6e4707194be`
plus the QA changes, Linux/GCC. Two fresh-process trials per engine per
case, reversed order. Values are median seconds **from process launch to
exit** for the [benchmark command](../../../../share/spack/qa/pubgrub/baseline.py),
including imports, checks, reconstruction or diagnosis and JSON export;
not `spack install` or a default environment concretization. Cold MaxSAT
starts a worker per refinement, persistent MaxSAT one per request. The
I/O rows follow the [same sequence of added roots](#extended-parallel-io).

| Real roots | clingo | PubGrub | Cold MaxSAT | Persistent MaxSAT | Rounds | Agreement |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `m4+sigsegv` | 10.908 | 0.824 | 0.798 | 0.784 | 4 | 9 nodes |
| 10 tools | 10.157 | 0.906 | 0.896 | 0.907 | 4 | 19 nodes |
| 20 tools | 10.195 | 0.927 | 0.988 | 0.963 | 4 | 29 nodes |
| 20 tools + libiconv and GCC | 11.093 | 0.833 | 0.858 | 0.844 | 4 | Compiler conflict |
| Parallel HDF5 + NetCDF-C | 11.743 | 1.233 | 1.316 | 1.270 | 19 | 54 nodes |
| Serial HDF5 + MPI NetCDF-C | 11.547 | 0.866 | 0.910 | 0.892 | 7 | MPI conflict |
| Three parallel I/O roots | 10.729 | 1.329 | 1.393 | 1.397 | 19 | 55 nodes |
| Three roots, serial HDF5 | 11.780 | 0.924 | 0.980 | 0.968 | 7 | MPI conflict |
| Four parallel I/O roots | 10.846 | 1.340 | 1.433 | 1.410 | 19 | 56 nodes |
| Four roots, serial HDF5 | 11.847 | 0.995 | 0.959 | 0.925 | 7 | MPI conflict |
| Five parallel I/O roots | 10.937 | 1.430 | 1.524 | 1.480 | 18 | 65 nodes |
| Five roots, serial HDF5 | 12.144 | 0.998 | 0.924 | 0.885 | 2 | MPI conflict |
| Six parallel I/O roots | 16.710 | 1.594 | 1.705 | 1.602 | 18 | 94 nodes |
| Six roots, serial HDF5 | 18.836 | 0.949 | 0.916 | 0.899 | 2 | MPI conflict |

Across 112 process runs the ordered root hashes and every typed,
virtual-labelled edge matched on success. Failure checks identified the
libiconv compiler conflict or the serial root, a forcing consumer and
direct versus conditional requirements. Both MaxSAT modes expanded the
same candidates and returned the same rank costs.

Persistent MaxSAT had a lower process median than clingo on all 14 cases,
than cold MaxSAT on 12 and than PubGrub on only four. The two lazy engines
share a much narrower policy than clingo. These results support on-demand
metadata, not a general speed advantage for either search algorithm. Two
samples cannot reliably distinguish small differences.

For the 94-node graph the persistent in-process call took 1.110 s:
0.164 s compiler checks, 0.406 s metadata expansion, 0.487 s reconstruction
and validation, and 0.053 s worker and transport. Only **0.005 s** was
native optimization inside that last interval. The 18 snapshots moved
about 437 kB. A faster SAT kernel alone will have little impact here.

Reproduce the follow-up on Linux from the checkout root:

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
bin/spack python "$qa/compare_reuse.py" --check 256 --engines clingo maxsat trimmed totalizer combined
bin/spack python "$qa/compare_reuse.py" --width 64 --timeout 20 \
    --engines clingo maxsat trimmed totalizer combined > p1-ablation-width64.jsonl
bin/spack python "$qa/compare_p1.py" --check --maxsat --persistent
bin/spack python "$qa/compare_p1.py" --reuse --sizes 8 32 100 --persistent > p1-persistent-guards.jsonl
bin/spack -m python "$qa/check_live.py" --maxsat
python3 "$qa/paired.py" --maxsat --pairs 2 > p1-lazy-real.jsonl
```

**P1 limit.** The mixed 100-root probes could not select the I/O profile.
Both stopped at `builtin.hdf5: expected declared release versions` before
searching the full graph.

### P2: generic recipe domains and duplicate slots

**Inputs.** The [live adapter](../../spack/solver/maxsat/adapter.py)
uses the same builtin recipe path for a single tool, the I/O roots and the
[HPC prefixes](../../../../share/spack/qa/pubgrub/baseline.py). No list of
root names, archived DAG or clingo assignment selects the domain. The mock
repository still has a separate, deliberately small fixture adapter.

- Start with declared versions in Spack preference order. Evaluate conditional
  defaults to a fixed point. Introduce alternatives requested by roots,
  dependencies and local requirements, and Boolean changes that can escape
  local conflicts or competing root edges. For example, a preferred Trilinos
  release with its default Kokkos support pins an older Kokkos than the
  preferred root. Turning that support off is a choice, not a package rule
  hard-coded into the adapter.
- Share identical nonlocal dependency predicates and ignore test-only edges.
  Constrain guard guesses against required children where possible. Check
  them, active variant definitions, recipe conflicts and requirements,
  extensions, roots and typed edges again after reconstruction. Apply the
  configured deprecation policy; resolve selected Git provenance only from a
  declared commit SHA. A missing commit or a failed post-check is
  `unsupported`, not evidence that the request has no solution.
- A newly demanded value invalidates the package's candidate IDs and any
  previous cost bound. Batch requests from one frontier and restart the
  search. Retain unaffected domains, variant definitions, rules and matching
  sets, but not a previous optimum. Reveal already-known proxy mappings
  together. The [native optimizer](../../spack/solver/maxsat/worker/src/maxsat.rs)
  uses a linear-size at-most-one encoding for domains wider than six.
- For builtins minimize release rank and changes from defaults for roots,
  then the same two costs for dependencies. With `minimal`, next minimize
  secondary slots, route indices and then build edges missing their first
  permitted release (order updated in P3.3). Break remaining ties by guard guesses. This **approximates**
  the [clingo priorities](../../spack/solver/concretize.lp); it does not
  charge a different version rank for a different guard bit. Plain streaming
  PubGrub can retry one ordering for tied root variants and expensive private
  build subtrees, retaining only an improvement. It does not prove optimality.

**Generic bootstrap.** There is no `py-wheel` branch in either solver.
[Spack's counter](../../spack/solver/input_analysis.py) uses tags and
[configured limits](../../../../etc/spack/defaults/base/concretizer.yaml).
P2 merges a parent's requirements on each child before routing a strictly
build-only edge to one of the eligible tool's slots. Each slot shares the
candidate definitions but has a separate selection and dependency graph.
Roots and ordinary link/run edges use slot zero. Within the root or a
parent's build environment, follow link/run closures and reject conflicting
slots and named package conflicts. The
[regressions](../../../../share/spack/qa/pubgrub/check_live.py) include two
independent `gmake` versions, a cap of one, and incompatible siblings from
[Spack's duplicate fixtures](../../../../var/spack/test_repos/spack_repo/duplicates_test).

A union of legal alternatives can contain cycles. The live adapter checks
**each selected graph**, including disconnected components, and learns a
constraint requiring at least one offending edge to be absent. Similarly,
a unification conflict excludes the offending paths and endpoint choices.
Repeat until acyclic, fully expanded and consistent. Offline fixtures still
reject cyclic input. In the real Python bootstrap, `py-wheel@0.48.0` needs
`py-packaging`, which itself builds with wheel. `py-packaging` and
`py-flit-core` use `0.37.1`; other clients can use `0.48.0`. In particular,
new `py-setuptools` conflicts with old wheel **in the same environment**,
not everywhere in the graph. The pinned bootstrap cannot use just one slot.

**Early contradiction.** Before expanding unrelated packages, look for a
link/run constraint between requested roots that contradicts an explicit
root. Only a condition implied by the abstract request can prove failure.
For the serial 100-root workload, `netcdf-c+mpi` and `h5bench` each force
parallel HDF5. `py-h5py`, `openpmd-api` and `py-netcdf4` do so only under
default choices. The pair checker verifies all five against clingo's
diagnostic. The proof is Python's direct contradiction, not a speedup of
MaxSAT search or a reproduction of clingo's complete explanation pass.

#### P2 paired results

Linux/GCC, Spack `58d656d2eac6` with the P2 changes, recipes `9bf2c8fb3753`.
Two fresh-process pairs per case, reversing order. Both engines use joint
roots, `duplicates: minimal`, reuse and answer cache off. Seconds are medians
of the two trials, not a performance guarantee. **Process** includes startup,
validation or diagnosis and JSON output; **API** is the timed in-process call.
The [pair checker](../../../../share/spack/qa/pubgrub/paired.py) rejects a
mismatch in inputs, ordered root hashes or any node's typed, virtual-labelled
edges. Neither the published historical clingo times nor an earlier mismatched
30-root trial enters these comparisons.

| Workload | clingo process | MaxSAT process | clingo API | MaxSAT API | Checked result |
| --- | ---: | ---: | ---: | ---: | --- |
| HPC 10 | 26.438 | 3.255 | 25.789 | 2.704 | 101 nodes, 758 edges |
| HPC 30 | 29.504 | 9.536 | 28.790 | 8.975 | 164 nodes, 1,243 edges |
| HPC 100 | 46.558 | 26.007 | 45.688 | 25.402 | 395 nodes, 3,102 edges |
| HPC 100, serial HDF5 | 43.022 | 1.497 | 42.175 | 0.976 | Two forcing and three conditional consumers |
| `py-wheel@0.48.0` | 12.989 | 1.552 | 12.360 | 1.035 | 38 nodes, 205 edges |

The last two rows are from the earlier P2 checkpoint before the wider-graph
objective and cache changes. The final adapter was checked against both
archived conflict reports and the pinned bootstrap graph. The three successful
HPC rows use the revised implementation. The 100-root process ranges were
45.912–47.204 s for clingo and 25.070–26.944 s for MaxSAT, about **44% less
elapsed time** at the median. These numbers compare a restricted prototype
with the production solver, not equivalent general-purpose solvers.

| Successful prefix | Metadata (s) | Worker and transport (s) | Reconstruct and check (s) | Domain restarts | Snapshots, total / last search | IPC (MB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 1.437 | 0.283 | 0.794 | 5 | 11 / 7 | 1.96 |
| 30 | 3.459 | 4.131 | 1.186 | 9 | 76 / 53 | 37.27 |
| 100 | 8.450 | 14.291 | 2.455 | 17 | 69 / 36 | 97.85 |

`expand` includes metadata work before restarts. `rust_and_ipc` is the
residual, including Python snapshot construction and restart overhead, not
native optimization time. Compiler checks, setup and final graph export are
outside these three phases. The last 100-root search needed four cycle cuts
and one unification cut. Optimization in its 36 snapshots took 4.59 s;
`rounds` covers only that search, while `total_rounds` and `ipc_bytes` include
abandoned searches. Separate Python and sampled child RSS are not a simultaneous
process-tree peak, so they cannot certify the memory gate.

Reproduce from the checkout root with a configured Linux GCC toolchain,
Python 3.9+ (`graphlib`), and no active environment:

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
bin/spack -m python "$qa/check_live.py" --maxsat
bin/spack python "$qa/check_live.py" --maxsat
python3 "$qa/paired.py" --maxsat-only --duplicates minimal --pairs 2 \
    --case hpc-10 --case hpc-30 --case hpc-100 --case serial-hdf5-100 \
    --case wheel-bootstrap > p2-hpc.jsonl
```

### P2.1: build conflicts and graph deltas

**Single-slot failure.** The P2 `--duplicates none --size 100` probe had no
verdict after 115 s. The [adapter](../../spack/solver/maxsat/adapter.py)
now checks for two mandatory build dependencies of a root that cannot share
one build environment. It uses the declared releases allowed by the requested
range and deprecation policy, not optional variant defaults. A single
unconditional build system can be assumed. A conflict must apply to the
required tool range. Every sibling release must be disallowed by policy,
excluded by that conflict or forced into a two-edge dependency cycle. A
remaining alternative stops the proof. This check does not apply to `minimal`
with multiple slots.

In this checkout both permitted `py-pytest` releases require
`py-setuptools@77:` and `py-wheel`. Setuptools `@71:` conflicts with wheel
`@:0.42`. The policy rejects the declared wheel releases from `0.41.2`
through `0.47.0`. Wheel `0.48.0` requires `py-packaging@24.0:`, which builds
with wheel. No single slot works. The structured `build_conflict` records the
root, releases, conflict guard, exclusions, deprecations and cycle paths.
Clingo reported the rejected `py-wheel@=0.45.1`; the pair checker requires
that diagnostic to match a version and label in the proof. Allowing
`version_deprecated` for wheel makes standalone `py-pytest` solve with
`0.45.1`. These are recipe-derived results, not package-specific solver rules.

**Incremental graph, fresh optimization.** Batch competing root variant
requests before restarting. When a candidate is rejected, share the rejection
with other candidates proved to violate the same local conflict or a
non-fixable deprecation. Do not generalize a compiler-dependent exclusion.
The [Python encoder](../../spack/solver/maxsat/encoding.py) sends
each dense domain's size and prices once, then only appended requirements,
including cycle and unification cuts on existing candidates. The
[Rust worker](../../spack/solver/maxsat/worker/src/maxsat.rs) retains the
graph, not the SAT state. New parents change support clauses and old optima
can become infeasible. Rebuild both each round. A domain change discards
the worker and all sender offsets before assigning new IDs. `maxsat-cold`
remains the full-snapshot control.

An exploratory implementation that retained SAT clauses and disabled old
optimization bounds with assumptions matched the 100-root graph but spent
about 79 s in native optimization alone. It was discarded, not included in
the paired measurements. The [delta regression](../../../../share/spack/qa/pubgrub/check_live.py)
compares each refinement with a cold solve, including a newly reachable
tool, a changed optimum with a cheaper secondary cost and a final contradiction.

#### P2.1 paired results

Spack `896dda637b20` plus these changes, recipes `9bf2c8fb3753`, Linux
Ubuntu 24.04 Zen 2, Python 3.12.3, clingo 5.5.0. Two fresh-process pairs
per case, reversing order, `unify: true`, reuse and answer cache off.
Seconds are medians. Compare within rows: clingo timings also changed
between P2 and P2.1, so cross-run wall times do not isolate the changes.

| Workload | Duplicates | clingo process | MaxSAT process | clingo API | MaxSAT API | Checked result |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| HPC 10 | `minimal` | 24.474 | 3.179 | 23.835 | 2.655 | 101 nodes, 758 edges |
| HPC 30 | `minimal` | 25.144 | 8.059 | 24.476 | 7.498 | 164 nodes, 1,243 edges |
| HPC 100 | `minimal` | 35.408 | 18.293 | 34.702 | 17.724 | 395 nodes, 3,102 edges |
| HPC 100, serial HDF5 | `minimal` | 39.816 | 1.279 | 39.069 | 0.750 | Two forcing and three conditional consumers |
| HPC 100 | `none` | 29.800 | 1.638 | 29.083 | 1.062 | Single-slot build conflict and wheel deprecation |

The successful 100-root process ranges were 35.059–35.758 s for clingo
and 18.230–18.355 s for MaxSAT, about **48% less elapsed time** at the
median. All successful trials matched clingo's ordered hashes and typed,
virtual-labelled DAGs and retained the P2 prototype's objective vectors.
Both failures are early Python proofs, not measurements of deep MaxSAT
conflict search or equivalence to clingo's entire diagnostic procedure.

| Prefix | Metadata (s) | Worker and transport (s) | Reconstruct and check (s) | Restarts | Rounds, total / last | IPC (MB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 1.396 | 0.247 | 0.814 | 5 | 11 / 7 | 0.65 |
| 30 | 3.580 | 2.479 | 1.239 | 8 | 59 / 35 | 2.65 |
| 100 | 7.949 | 7.130 | 2.440 | 11 | 47 / 23 | 10.20 |

At 100 roots the total fell from 69 to 47 rounds and from 97.85 to
10.20 MB across all searches. `worker_s` measures parts of `rust_and_ipc`
including abandoned searches: 0.151 s in Python JSON serialization, 1.228 s
encoding SAT clauses and 3.895 s optimizing. The residual includes delta
construction, transport, decoding, graph checks and restarts.

Run the P2 build and tests above, then:

```bash
python3 "$qa/paired.py" --maxsat-only --pairs 2 --duplicates none \
    --case hpc-100 > p21-none.jsonl
python3 "$qa/paired.py" --maxsat-only --pairs 2 --duplicates minimal \
    --case hpc-10 --case hpc-30 --case hpc-100 --case serial-hdf5-100 > p21-minimal.jsonl
```

### P2.2: variant evaluation and a transitive conflict

**Metadata.** Profiling the 100-root solve identified repeated fixed-point
evaluation of conditional variant definitions. The
[adapter](../../spack/solver/maxsat/adapter.py) now shares a template
within one release for combinations that agree on every choice mentioned by
a variant definition's guard. Apply other requested values only to active
definitions. Candidate values are read-only; reconstruction copies the
selected spec. Rebuilding a domain also rebuilds its templates. Cache simple
package and provider lookups only within a search, still applying each
version constraint separately. Format the parent label once per expansion.

The fixed-point call count fell from 15,473 to 6,746 in separate `cProfile`
runs. Full evaluation of the requested combinations produced the same
ordered release/variant choices in probes of Boost (1,448), HDF5 (552) and
Trilinos (304). Across the three HPC prefixes both trials retained P2.1's
domain sizes, expansion sequence, selected IDs, objective vectors and DAGs.
Hash assignment, including canonical recipe hashing, still accounts for much
of reconstruction. The prototype does not skip this work or graph validation.

**Late conflict.** The [benchmark](../../../../share/spack/qa/pubgrub/baseline.py)
pins the existing JupyterLab root to `py-jupyterlab@4.6` and adds a 101st
root, `py-jsonschema+format-nongpl` for the control or
`py-jsonschema~format-nongpl` for the conflict. The latter contradicts
this chain of recipe requirements:

```text
py-jupyterlab@4.6
  -> py-jupyter-server@2.19:2
     -> py-jupyter-events@0.11:
        -> py-jsonschema@4.18:+format-nongpl
```

Unlike the earlier failures, this one requires graph expansion. Both trials
needed 28 MaxSAT rounds across 11 restarts. The final search expanded 474
candidates in four rounds. The last round proved the hard constraints
inconsistent in one SAT call. This measures late discovery, not an expensive
final SAT refutation. PubGrub independently replayed the conflicting graph
in 0.037 s (median `worker_s.replay_s`, including transport). The
[checker](../../../../share/spack/qa/pubgrub/paired.py) requires both root
origins and all three dependencies in both explanations, not identical
diagnostic text or a minimal proof. The positive control selected the same
395 nodes and 3,102 typed edges as HPC 100.

#### P2.2 paired results

Spack `3cb68d7baf76` plus these changes, recipes `9bf2c8fb3753`, same
platform and versions as P2.1. Two reversed-order fresh-process pairs each,
`unify: true`, `duplicates: minimal`, reuse and answer cache off. Medians
in seconds, excluding profiling. All 12 pairs passed the checks.

| Workload | clingo process | MaxSAT process | clingo API | MaxSAT API | Checked result |
| --- | ---: | ---: | ---: | ---: | --- |
| M4 | 11.036 | 0.839 | 10.466 | 0.324 | 9 nodes, 29 edges |
| HPC 10 | 22.757 | 2.805 | 22.134 | 2.232 | 101 nodes, 758 edges |
| HPC 30 | 23.661 | 6.475 | 23.038 | 5.943 | 164 nodes, 1,243 edges |
| HPC 100 | 33.807 | 14.946 | 33.117 | 14.376 | 395 nodes, 3,102 edges |
| JupyterLab 101, control | 30.587 | 14.477 | 29.898 | 13.941 | 395 nodes, 3,102 edges |
| JupyterLab 101, conflict | 33.600 | 8.695 | 32.870 | 8.172 | Both roots and transitive chain |

HPC 100 took 14.608–15.283 s versus 32.478–35.135 s for clingo. Median
metadata expansion was 5.131 s (P2.1: 7.949 s), reconstruction and checks
2.216 s (2.440 s), and worker and transport 6.832 s (7.130 s). Compare
engines within rows; timings across checkpoints also reflect host variation.
The new conflict took 8.652–8.738 s versus 33.441–33.758 s. Metadata cost
4.385 s and worker and transport 3.561 s, including 1.456 s optimizing.

After the P2 build and tests:

```bash
python3 "$qa/paired.py" --maxsat-only --duplicates minimal --pairs 2 \
    --case jupyter-conflict --case jupyter-control --case hpc-100 \
    --case hpc-30 --case hpc-10 --case m4 > p22-paired.jsonl
```

This is not a completeness proof. The demand-driven axes do not enumerate
all multivalue unions or every alternative that might escape a transitive
conflict. Some conditional defaults assume the preferred tool version until
reconstruction. The adapter does not search arbitrary providers, duplicate
compiler/virtual slots, nested link/run tool assignments or the full four-set
build allocation problem. Outside direct proofs, a negative result applies
only to the modeled domains. Keep clingo as the only production backend;
complete those gaps, reuse and all unification modes before considering the
[default-switch gates](#performance-plan-for-the-default-solver).

### P3.1: exact local reuse

The [live MaxSAT adapter](../../spack/solver/maxsat/adapter.py) now
accepts `--reuse false` (still the QA default), `true` or `dependencies`.
These are **local-only experiments**, not the full production YAML modes.
Use the production selector, including its deprecation and root filters,
with the local store or a frozen replacement. Do not query mirrors.
Configured host externals are still available when reuse is off.

For each requested recipe, append concrete candidates keyed by DAG hash
to the fresh domain. A selected installed parent imposes its ordinary
link/run dependency hashes, including mixed build/link edges. A missing
or incompatible dependency rules out that candidate, not the fresh build.
Reconstruct selected binaries through `ConcreteSpecsByHash` so pure build
dependencies remain in their history but do not constrain new builds.
Check libc compatibility and require the modeled host GCC runtimes to
satisfy the installed lower bound; do not pin a historical runtime hash
on a fresh package. Mixed or incompatible runtime ranges outside this
simple host model are unsupported.

Among the modeled preferences, score fresh versions and defaults before
the number of builds, then duplicate costs and installed preferences.
The initial dependency-only M4 solve reused the right four artifacts but
picked a different GCC 13.3.0 and runtime for the new root. Following
[clingo's compiler penalty](../../spack/solver/concretize.lp), a shared
choice per historical compiler hash now permits no new builds, a matching
compiler, or a single penalty. This is a preference, not a hard pin.

The [paired checker](../../../../share/spack/qa/pubgrub/paired.py) compares
eligible and selected ordinary artifact hashes separately from root hashes
and every typed, virtual-labelled edge. It reads clingo's `hash` decisions
from the answer, not from intersections with the resulting graph. On this
store, rebuilding M4 in `dependencies` mode produced the **same root hash**
as reusing it in `true` mode. The [regression](../../../../share/spack/qa/pubgrub/check_live.py)
also supplies two concrete builds of one M4 release linked to different
libsigsegv releases, changes the requested library to force a rebuild,
and requests a different gmake alongside a reused root. No package names
are special-cased in the solver for these tests.

#### P3.1 paired results

Spack `417c7ef4d86a` with the P3.1 changes, checkpoint `4e23ede44a75`,
recipes `9bf2c8fb3753`, Linux/GCC. One snapshot of 86 installed specs;
80 eligible ordinary hashes with roots enabled, 72 for dependency-only
M4. Counts exclude externals and GCC runtimes; their actual DAG edges
and hashes are still checked. `unify: true`, `duplicates: minimal`, answer
cache disabled. Two reversed-order fresh-process pairs per row, medians
in seconds. All 14 accepted pairs agreed. A trial spanning the checkpoint
change was rejected by the input check and repeated.

| Workload | Local reuse | clingo process | MaxSAT process | clingo API | MaxSAT API | Reused / result |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| M4 | false | 11.057 | 0.860 | 10.487 | 0.342 | 0 / 9 nodes |
| M4 | dependencies | 11.527 | 1.192 | 10.944 | 0.659 | 4 / 9 nodes |
| M4 | true | 11.156 | 1.158 | 10.577 | 0.638 | 2 / 9 nodes |
| M4 + libsigsegv 2.15 | true | 11.211 | 1.183 | 10.662 | 0.666 | 3 / 9 nodes, fresh M4 |
| HPC 10 | true | 24.624 | 2.476 | 23.956 | 1.939 | 72 / 103 nodes |
| HPC 100 | true | 40.015 | 25.954 | 39.250 | 25.360 | 64 / 403 nodes, 3,160 edges |
| JupyterLab 101, conflict | true | 44.554 | 12.119 | 43.728 | 11.532 | Both roots and transitive chain |

The snapshot export is outside the trials. Loading and filtering are
inside the API time. HPC 100 inventory preparation took 0.434 s for
clingo (including solver setup before the driver) and 0.426 s for MaxSAT,
including 0.166 and 0.163 s of JSON loading respectively. MaxSAT spent
5.796 s expanding metadata, 16.999 s in the worker and transport (13.023 s
optimizing), and 1.930 s reconstructing and checking the DAG. The conflict
spent 0.391 s on inventory, 4.788 s expanding and 6.104 s in worker and
transport, including 0.039 s for independent PubGrub replay. The host
also ran regression checks during part of the large trials; these are
directional measurements, not a release gate.

After the P2 build, with `qa=share/spack/qa/pubgrub`:

```bash
bin/spack python "$qa/check_live.py" --maxsat BuiltinRecipes.test_local_reuse
inventory=$(mktemp)
bin/spack python "$qa/baseline.py" --freeze-local > "$inventory"
python3 "$qa/paired.py" --maxsat-only --duplicates minimal --pairs 2 \
    --reuse false --case m4
python3 "$qa/paired.py" --maxsat-only --duplicates minimal --pairs 2 \
    --inventory "$inventory" --reuse dependencies --case m4
python3 "$qa/paired.py" --maxsat-only --duplicates minimal --pairs 2 \
    --inventory "$inventory" --reuse true --case m4 --case m4-rebuild \
    --case hpc-10 --case hpc-100 --case jupyter-conflict
rm "$inventory"
```

This checkpoint does not cover arbitrary externals, splicing,
multiple runtime choices, full preference
parity or independent root solves. Clingo remains the production solver.

### P3.2: rechecking optimization bounds across domain changes

**Profile first.** On the P3.1 checkpoint `b077759d4bba`, HPC 100 with
local reuse needed 49 optimization rounds and 13 domain restarts. New
variant requests included Kokkos, Umpire and Boost early, then separate
Trilinos alternatives (`~amesos2`, `~ifpack2`, `~muelu`) late. Across
all rounds the build-count objective alone cost 13,598 SAT calls and
8.177 s out of 11.885 s optimizing. Root version preference was second
at 1.974 s. Even two successive rounds with identical costs could each
require over 600 SAT calls.

**Keep proofs separate from guesses.** The [adapter](../../spack/solver/maxsat/adapter.py)
now holds one MaxSAT process for the whole solve. A new declaration of
`root` replaces the accumulated graph and prices; ordinary frames still
append deltas. The [worker](../../spack/solver/maxsat/worker/src/maxsat.rs)
rebuilds the hard SAT encoding, including parent support. It retains only
disjoint cores from unit-price objectives, expressed as sets of package
keys and candidate IDs. These are proposals for the next round, **not**
unconditional constraints. No previous SAT variable, fixed optimum or
assumption is carried over. Weighted objectives and cores containing
auxiliary penalties still use ordinary optimization.

At each priority, after fixing the new higher-priority optima:

1. Drop groups with missing candidates or prices. For each remaining group,
   introduce a witness that implies all its members are false. Ask whether
   **any** witness can hold, using a temporary assumption.
2. A model disproves every group it leaves entirely false. Remove them
   and retry, up to three batch probes total. If no proof is obtained,
   discard the remaining proposals and optimize normally.
3. An unsatisfiable probe proves every remaining group must pay at least
   once. Reinstate each disjunction and charge one unit per disjoint group.
   Use the existing relaxation to charge every additional selected member.
   Optimize the residual problem; do not freeze a previous choice among ties.

This also handles an unchanged candidate ID that now denotes a different
variant. The [regressions](../../../../share/spack/qa/pubgrub/check_live.py)
cover an invalidated lower-priority optimum, two paid members of one group,
a domain replacement that preserves only one bound, and a removed price.
Per-priority `levels` in the live record totals time, calls and revalidated
units (`retained`) across all restarts, not just the last snapshot.

#### P3.2 paired results

Same Linux/GCC host and recipes as P3.1, `unify: true`, `duplicates:
minimal`, answer cache off. Two reversed-order fresh-process trials per
row, each comparing clingo, live MaxSAT and cold MaxSAT. Cold starts a
new worker with the full graph on every round; it measures more than
just disabling core replay. One trial spanning a Spack revision change
was rejected and replaced. The table reports process medians in seconds.

| Workload | Local reuse | clingo | Cold MaxSAT | Live MaxSAT | clingo / live | Live rounds / restarts |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| HPC 100 | false | 30.731 | 16.097 | 14.044 | 2.19x | 47 / 11 |
| HPC 100 | dependencies | 32.278 | 28.605 | 16.336 | 1.98x | 45 / 12 |
| HPC 100 | true | 37.841 | 26.767 | 15.757 | 2.40x | 45 / 11 |
| JupyterLab 101, conflict | false | 33.547 | 9.387 | 8.558 | 3.92x | 28 / 11 |
| JupyterLab 101, conflict | dependencies | 36.855 | 12.505 | 9.856 | 3.74x | 22 / 12 |
| JupyterLab 101, conflict | true | 38.639 | 11.594 | 8.631 | 4.48x | 22 / 11 |

All 12 comparisons matched clingo on eligible and reused hashes, ordered
roots and typed DAGs, or on the two conflicting roots and transitive
dependency chain. With reuse disabled, dependency-only and full local
reuse, respectively, HPC 100 selected 0, 37 and 64 ordinary installed
hashes and returned 395, 398 and 403 nodes. Both MaxSAT paths agreed on
objective vectors, candidate decisions and conflict reasons. In the fresh
success case one internal unification cut chose a different witness;
neither package nor slot decisions changed.

For HPC 100 with local reuse enabled, the build-count level revalidated
11,875 unit bounds across the solve, reducing its SAT calls from 13,598
to 608 and time from 8.679 to 0.549 s versus cold. Total live optimization
took 4.029 s, of which 2.099 s was the first (root version) level including
the initial SAT search. Metadata expansion took 5.113 s and reconstruction
and validation 2.049 s. For the conflict, expansion took 4.390 s versus
1.360 s optimizing. Two samples show direction, not a guarantee; these
measurements do not establish parity for other unification modes.

After the P2 build, reproduce with:

```bash
qa=share/spack/qa/pubgrub
bin/spack -m python "$qa/check_live.py" --maxsat
bin/spack python "$qa/check_live.py" --maxsat
inventory=$(mktemp)
bin/spack python "$qa/baseline.py" --freeze-local > "$inventory"
for mode in false dependencies true; do
    python3 "$qa/paired.py" --maxsat-only --check-cold --duplicates minimal \
        --pairs 2 --reuse "$mode" --inventory "$inventory" \
        --case hpc-100 --case jupyter-conflict > "p32-$mode.jsonl"
done
rm "$inventory"
```

### P3.3: Independent roots

With `--unify false`, the [baseline](../../../../share/spack/qa/pubgrub/baseline.py)
calls Spack's [spec-pair dispatcher](../../spack/concretize.py) for clingo,
not a joint solve with a different configuration value. A driver records
the eligible and actually reused hashes per root, including decisions
that cannot be inferred from the final hashes. The MaxSAT benchmark uses
the same process limit and a Linux `fork` pool. The
[live API](../../spack/solver/maxsat/adapter.py) also accepts
`resolve(roots, engine="maxsat", unify=False)` for sequential checks.
This is QA support, not a new production configuration option.

Load one frozen local inventory before forking. Within a worker reuse
release ordering, host externals and the selector, **not** its selection.
Recompute eligibility for each root. Each solve has its own filtered
variant definitions, domains, cuts, objectives and Rust worker. Restore
input order, including repeats. On failure return the failing index and
diagnostic instead of exposing partial results. With several impossible
roots the first failure observed in parallel need not be the lowest index.

The first 100-root comparison failed at two roots and was discarded:

- `adios` selected `sz@1.4.12.3` with an illegal CMake default. Check
  conditional variant values against each candidate and again on the
  reconstructed graph. Expand alternatives only when the default is
  invalid: enumerating every guarded alternative produced 2,740 LLVM
  candidates and slowed down several Python roots. Dependency-guarded
  values and invalid multi-valued defaults remain unsupported.
- `py-flask` selected the same two wheel releases as clingo but assigned
  six unconstrained clients to the wrong one. Minimize build route indices
  before per-edge release preferences. This groups those clients with the
  two bootstrap clients rather than the one requiring the newer tool.
  Neither fix switches on a package name. Route costs still approximate
  clingo's per-parent build-set IDs when several tools can split.

#### P3.3 paired results

Linux Ubuntu 24.04, Zen 2, Python 3.12.3, clingo 5.5.0, Spack base
`26fc035de8ae`, recipes `9bf2c8fb3753`, `minimal` duplicates, answer cache
off, 86 local inventory records when enabled. Two fresh-process pairs per
case, reversing order. Times are median seconds for the whole request,
including startup, compiler setup, pool work, result collection and shutdown.
Memory is the median sampled peak **process-tree PSS** in MiB, including Rust,
sampled about every 200 ms. Short peaks can be missed.

| Independent workload | Jobs | Reuse | clingo s | MaxSAT s | clingo MiB | MaxSAT MiB |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| `hdf5~mpi`, `netcdf-c+mpi` | 2 | false | 16.327 | 1.473 | 2053 | 106 |
| `m4+sigsegv`, `libiconv@1.14` (failure) | 2 | false | 25.522 | 0.932 | 2058 | 49 |
| HPC 10 | 8 | false | 75.163 | 3.200 | 7474 | 333 |
| HPC 30 | 8 | true | 126.388 | 4.237 | 8442 | 449 |
| M4 variants and `libsigsegv` | 1 | dependencies | 33.236 | 1.392 | 1202 | 92 |
| HPC 100 | 8 | true | 343.076 | 18.141 | 8191 | 620 |

The first four controls were timed before the two fixes and rechecked
against their saved clingo results afterwards. Both engines attributed the
impossible root to index 1 and the GCC conflict. The single-worker case
had 72, 75 and 80 eligible hashes in succession. On HPC 100, both pairs
matched every ordered root hash, typed edge, eligible and reused hash:
5,201 nodes, 32,616 edges and 2,672 reuse decisions summed across roots,
not unique across the request. The process ranges were 324.168–361.984 s
and 18.027–18.256 s respectively (18.9x at the medians). A separate
`unify: true` control with the same inventory still matched at 35.358 s
versus 14.867 s. These are exploratory measurements on a shared host,
not a claim of parity across configurations.

After the P2 build, reproduce with:

```bash
qa=share/spack/qa/pubgrub
inventory=$(mktemp)
bin/spack python "$qa/baseline.py" --freeze-local > "$inventory"
compare() {
    python3 "$qa/paired.py" --maxsat-only --duplicates minimal --pairs 2 \
        --inventory "$inventory" "$@"
}
compare --unify false --case serial-hdf5 --case independent-conflict --case hpc-10
compare --unify false --reuse true --case hpc-30 --case hpc-100
compare --unify false --jobs 1 --reuse dependencies --case independent-reuse
compare --unify true --reuse true --case hpc-100
rm "$inventory"
```

### P3.4: Maximum coverage rounds

The [live adapter](../../spack/solver/maxsat/adapter.py) now accepts
`unify="when_possible"` for MaxSAT. An input has a solve choice imposing
its constraints and a skip choice imposing none. Minimize skips before all
ordinary costs. Require at least one solve choice through a witness, so an
impossible remainder produces a contradiction rather than an empty round.
Only selected inputs start root unification paths. Keep the original input
indices, including when a skipped package still occurs as a dependency.

Select the initial local inventory once. Add the validated closures of
successful rounds even with local reuse off. The injected compiler wrapper
can occur in those closures but is not independently selectable for reuse.
Start a fresh optimization for remaining inputs. The Python API also pins
retained concrete inputs by hash; a regression checks a non-default
dependency survives. A failed request reports the successful passes and
remaining indices, not a successful partial root list.

The first conflicting HPC runs exposed a missing alternative: a guarded
dependency can force another root away from its defaults and trigger a
local conflict. In partial mode also consider disabling the edge. In this
case clingo selected `axom~umpire` and avoided an MPI requirement on
Umpire. The rule is generic. Joint-mode choices were checked separately.

#### P3.4 paired results

Same host and recipe revision as P3.3. Median whole-process seconds for
two reversed-order pairs per case, `minimal` duplicates, answer cache
off. The reference runs [solve_in_rounds](../../spack/solver/asp.py).
Reject mismatched input revisions, round coverage, hashes, typed edges,
inventories or reuse decisions. Two trials spanning revision changes
were discarded before collecting the local-reuse pairs.

| Workload | Local reuse | Coverage | clingo s | MaxSAT s |
| --- | --- | --- | ---: | ---: |
| HPC 100 compatible | false | 100 | 32.264 | 14.782 |
| HPC 100 serial HDF5 | false | 99 + 1 | 44.024 | 16.447 |
| HPC 100 serial HDF5 | true | 99 + 1 | 50.504 | 17.865 |
| Serial HDF5, parallel NetCDF and H5bench | false | 2 + 1 | 23.675 | 1.742 |
| M4 and impossible libiconv | false | 1 then failure | 25.732 | 0.998 |

Both 99-root rounds deferred input zero. Without local reuse the second
round selected eight of 392 offered hashes. With 86 local records the
first round selected 64 of 80 and the second eight of 407. The failure
case identified input one and its GCC conflict on both engines.

```bash
qa=share/spack/qa/pubgrub
inventory=$(mktemp)
bin/spack python "$qa/baseline.py" --freeze-local > "$inventory"
python3 "$qa/paired.py" --maxsat-only --unify when_possible --duplicates minimal \
    --pairs 2 --case serial-hdf5-100 --case hpc-100 --case rounds-split --case rounds-conflict
python3 "$qa/paired.py" --maxsat-only --unify when_possible --duplicates minimal \
    --pairs 2 --case serial-hdf5-100 --reuse true --inventory "$inventory"
rm "$inventory"
```

Coverage is optimal within the generated domains, not a proof of full
Spack policy parity. P3.4 classified root preferences from all pending
input names, even when a skipped input occurred only as a dependency.

### P3.5: Conditional root prices

The [native design](../solver/maxsat-design.rst) describes the new cost
gates. For a requested slot, charge root prices if **any** input for it
is solved, dependency prices otherwise. Charge a selected candidate only
once. The worker delays these auxiliary literals until the first priority
that needs them. Python checks both the objective vector and the active
role before removing the auxiliary choices. This works for fresh and
installed candidates. The cold and delta regression changes a slot from
two active requests to one to none while keeping the package selected.

In the three-root HDF5 split, deferring `hdf5~mpi` previously moved one
variant penalty from dependency to root. The first round now has exactly
the same costs after coverage as solving the two MPI clients alone.
Explicitly requested root variants do not incur a default penalty. Count
fresh builds even without a local inventory: clingo and MaxSAT both
choose `m4~sigsegv` before `m4+sigsegv` in either input order. Among
incompatible libsigsegv pins `2.14`, `2.16`, `2.15`, both choose `2.16`,
then `2.15`, then `2.14`. These cases have equal coverage but different
lower-priority costs, not an arbitrary tie at all priorities.

The [environment regression](../../../../share/spack/qa/pubgrub/check_live.py)
writes and reopens an environment with M4 built against libsigsegv 2.15,
then requests 2.16 separately. It passes Spack's new and kept input pairs
to the QA adapter and compares both hashes with the lockfile written by
production clingo after the edit. MaxSAT does not write the lockfile.

#### P3.5 paired results

Same host, `minimal` duplicates and answer cache off. Median process
seconds across two pairs in opposite order. All ten pairs agreed on
coverage, ordered hashes, typed edges and reuse decisions. The two
small cases also matched cold MaxSAT on costs and decisions.

| Workload | Local reuse | Coverage | clingo s | MaxSAT s |
| --- | --- | --- | ---: | ---: |
| HPC 100 compatible | false | 100 | 31.642 | 17.102 |
| HPC 100 serial HDF5 | false | 99 + 1 | 43.934 | 21.261 |
| HPC 100 serial HDF5 | true | 99 + 1 | 49.993 | 20.576 |
| Three release pins | false | 1 + 1 + 1 | 30.942 | 0.877 |
| Opposite M4 variants | false | 1 + 1 | 20.731 | 0.884 |

The large MaxSAT cases are still faster than clingo but slower than
P3.4 (14.782, 16.447 and 17.865 s respectively). These are separate
measurements, not an isolated estimate of the price gates' cost.
Rebuild the worker after the protocol change. Use the P3.4 commands for
the large cases and the following for the new controls:

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
python3 "$qa/paired.py" --maxsat-only --check-cold --unify when_possible \
    --duplicates minimal --pairs 2 --case rounds-versions --case rounds-variants
```

### P3.6: Proven root roles and reuse sources

The [decision notes](../solver/maxsat-design-considerations.rst) separate
required policy from optional optimization. If the synthetic root requires
an input and earlier objective clauses forbid every alternative to solving
it, reuse the candidate literals as root prices and suppress dependency
prices. Ambiguous roles retain both gates. Never infer a permanent role
from one optimal model.

The QA adapter accepts explicit `from` policies through Spack's selector.
A temporary included lockfile test checks inclusion, exclusion and a
retained hash independent of the exclusion. `--buildcache` on the paired
runner feeds `--inventory` records to the mirror query instead of the
local factory. This tests mirror eligibility and selection, not network
access or fetching binaries. The snapshot was taken from the local store,
not a survey of actual mirror contents.

Median process seconds, two reversed pairs each, `when_possible`, minimal
duplicates, answer cache off. All eight pairs matched on round coverage,
typed DAGs and reuse decisions. A cross-revision run was discarded.

| HPC 100 | Source | clingo | MaxSAT |
| --- | --- | ---: | ---: |
| Compatible | none | 33.611 | 17.688 |
| Serial HDF5 | none | 46.476 | 21.340 |
| Compatible | frozen mirror | 44.272 | 19.996 |
| Serial HDF5 | frozen mirror | 57.942 | 24.696 |

Mirror replay selected 64 hashes in round one. The serial case again
split 99 + 1 and reused eight hashes in round two with either source.
The no-reuse results do **not** demonstrate recovery of the P3.5 slowdown.
Next isolate gate construction and build-count optimization on identical
snapshots before changing more policy.

```bash
qa=share/spack/qa/pubgrub
inventory=$(mktemp)
bin/spack python "$qa/baseline.py" --freeze-local > "$inventory"
python3 "$qa/paired.py" --maxsat-only --unify when_possible --duplicates minimal \
    --pairs 2 --case hpc-100 --case serial-hdf5-100
python3 "$qa/paired.py" --maxsat-only --unify when_possible --duplicates minimal \
    --pairs 2 --case serial-hdf5-100 --case hpc-100 --reuse true --inventory "$inventory" --buildcache
rm "$inventory"
```

### P3.8: Configured host externals

The builtin MaxSAT adapter now runs Spack's reusable-spec selector even
with `reuse: false`: this disables installed binaries, not configured
externals. The selector uses Spack's completion parser. Normalized
`buildable: false` rules reject fresh candidates, not concrete hashes.
External targets may be ancestors of the host target on the same OS
and platform. The fixed GCC/glibc path remains separate.

`BuiltinRecipes.test_configured_externals` compares competing M4 versions
against clingo under `architecture_only` and `default_variants`, then
checks a pinned external and a missing version with builds forbidden.
This does not establish parity for arbitrary toolchains, module-only
entries, declared external dependency graphs or equal-version ties.

One `paired.py --maxsat-only --unify when_possible --duplicates minimal
--pairs 1 --case serial-hdf5-100 --case hpc-100` regression run matched
both DAGs. Process seconds (clingo / MaxSAT): 52.07 / 24.35 for the split,
36.57 / 19.54 for compatible inputs. These are host-default workloads,
not external-heavy benchmarks; tests ran concurrently.

### P3.7: Isolating optimization costs

After rebuilding the P3.6 worker, run:

```bash
bin/spack python share/spack/qa/pubgrub/profile_rounds.py
bin/spack python share/spack/qa/pubgrub/profile_rounds.py --conflict
```

The [profiler](../../../../share/spack/qa/pubgrub/profile_rounds.py)
captures each live delta and answer once. Replay the same sequence,
including domain restarts and worker boundaries, twice in opposite orders.
Full replay must match every objective vector and selected candidate.
Static pricing treats every pending slot as a root. The no-build control
empties the build priority without renumbering later levels. Neither
control is a valid replacement solver: a different selection would
normally change which edges Python learns next.

HPC 100, `when_possible`, minimal duplicates, no initial reuse. Median
seconds summed over frames; worker time includes serialization and IPC
but not capture, subprocess launch or Python graph processing.

| Inputs | Pricing | Build cost | Worker s | Encode s | Optimize s | SAT calls | New cores |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Compatible | conditional | yes | 6.817 | 1.295 | 4.659 | 6225 | 5627 |
| Compatible | static | yes | 6.518 | 1.270 | 4.477 | 6225 | 5627 |
| Compatible | conditional | no | 5.638 | 1.242 | 3.664 | 3553 | 3028 |
| Compatible | static | no | 5.607 | 1.283 | 3.621 | 3553 | 3028 |
| Serial HDF5 | conditional | yes | 9.223 | 1.706 | 6.403 | 8008 | 7146 |
| Serial HDF5 | static | yes | 8.800 | 1.709 | 6.070 | 8008 | 7146 |
| Serial HDF5 | conditional | no | 8.064 | 1.699 | 5.369 | 4751 | 3981 |
| Serial HDF5 | static | no | 7.543 | 1.700 | 4.946 | 4751 | 3981 |

Single capture expansion / reconstruction times were 5.09 / 2.18 s
compatible and 5.89 / 2.23 s split 99 + 1. Build optimization itself
used 680 calls and 565 new cores (0.660 s), or 752 and 604 (0.752 s)
on the split. More calls disappeared at later priorities than at the
build level itself. Static pricing saved 0.18–0.33 s of optimizer time
with builds enabled but no calls. These controls do not explain the
entire end-to-end gap to P3.4. Keep both policies and defer the more
complex [slot cost experiment](../solver/maxsat-build-count.md).

### P3.9: External graphs and mixed inventories

The QA scope supplies six external entries including a module-only CMake
and an M4 link to libsigsegv by ID. Spack resolves IDs before the adapter
pins concrete link/run dependencies. Compare external hashes in the DAG,
not as local binary reuse. A first mixed run missed installed Bison:
both candidates were 3.8.2, but the external targeted generic x86_64.
Rank host then ancestor targets after reuse preferences. A final external
hash rank makes otherwise tied choices independent of declaration order;
it matched the two M4 prefixes tested, not a guaranteed clingo tie rule.
This is not general target configuration or compiler mixing support.

```bash
qa=share/spack/qa/pubgrub
inventory=$(mktemp)
bin/spack python "$qa/baseline.py" --freeze-local > "$inventory"
for reuse in false true; do
    python3 "$qa/paired.py" --maxsat-only --duplicates minimal --pairs 1 \
        --config-scope "$qa/external-scope" --case m4 --case hpc-100 \
        --reuse "$reuse" --inventory "$inventory"
done
rm "$inventory"
```

Single concurrent HPC 100 pairs matched graphs: clingo / MaxSAT process
seconds 35.53 / 18.33 without local reuse and 41.13 / 18.06 with 64
reused hashes. Initial M4 inventory setup took 0.27 s with this scope
versus 0.17 s in two host-default runs. This includes selector setup,
not just external parsing; timings are exploratory.

### P3.10: Bounded target selection

The builtin adapter uses Spack's `NoStaticAnalysis.candidate_targets`
and `target_sort_key` for granularity, host compatibility and
`packages:all:target`. To avoid multiplying every recipe domain by the
whole architecture family, fresh recipes get the preferred target and
the best match for each requested root target or range. Reused nodes
retain their concrete targets. Link/run children must run on the parent
target; build-only tools can keep the preferred host target. Check GCC
optimization flag support before accepting a language edge.

`BuiltinRecipes.test_target_domains` compares ordered root hashes with
clingo. On Zen 2, a Haswell M4 with host compatibility disabled required
a shared x86_64_v3 GCC runtime for Haswell and Zen 2 clients. Runtime
candidates therefore include ancestors when targets differ. With generic
granularity, M4 and Bison selected the same external hashes as clingo
despite a frozen local inventory containing Zen 2 builds.

Single concurrent `--duplicates minimal --maxsat-only --pairs 1 --case m4
--case hpc-100` regression runs (clingo / MaxSAT process seconds): default
M4 14.71 / 1.37 and HPC 100 37.77 / 17.35; with the P3.9 scope and local
reuse M4 15.07 / 1.66 and HPC 100 42.33 / 17.43. All matched DAGs.
These are not measurements of multi-target HPC solves.

This is not full target parity. In particular, other shared libraries
may need intermediate ancestors, target mismatch penalties are not
modeled separately, and a sparse-domain failure does not prove general
infeasibility. Platform, OS and compiler family remain fixed.

### P3.11: Target refinement and mismatch costs

For explicit targets, retry a sparse contradiction or skipped input with
all configured targets before accepting the conflict or reduced coverage.
Invalidate candidate, match and rule caches together. The shared-target
regression uses Haswell libpng and Zen 2 libtiff: their shared zlib-ng
needs x86_64_v3, not either client's target. Contradictory M4 roots
remain unsatisfiable after refinement. The retry is bounded: the streamed
worker accepts up to 8192 candidates for mixed targets (Boost exceeded
4096); the single-target recipe budget stays at 4096. Larger domains
remain unsupported. A successful sparse solve does not prove optimality
over every unmaterialized target.

An auxiliary edge choice groups allowed children into matches, mismatched
builds and mismatched concrete nodes. Only a selected parent pays, once
per link/run child. Order built mismatches before target rank, then reused
mismatches and runtime target rank. Exclude GCC runtime and libc edges
from mismatch charges. With one target and no inventory, skip these levels.
Only propagating targets down from explicit parents was faster but returned
different hashes: build tools can also benefit from matching shared children.

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
python3 "$qa/paired.py" --maxsat-only --duplicates minimal --pairs 1 \
    --case target-10 --case target-100 --case hpc-100
```

Single pairs on Zen 2, run concurrently with tests, matched all DAGs.
Mixed cases pin HDF5 to x86_64 and NetCDF-C to Zen 2. Process seconds:

| Inputs | clingo | MaxSAT |
|---|---:|---:|
| Mixed 10 | 26.17 | 5.26 |
| Mixed 100 | 39.50 | 151.43 |
| Default 100 | 38.85 | 19.73 |

The mixed 100 regression blocks performance parity. Rust and IPC took
135.50 s, expansion 12.16 s and reconstruction 2.62 s. Profile the
objective levels and candidate expansion before changing policy; evaluate
factoring target choices out of version/variant candidates.

### P3.12: Factored mixed-target experiment

The optional `maxsat-factored` engine first solves without root architecture
constraints to collect candidate versions, including duplicate slots. This
seed is not an installable answer. A fresh second solve uses the original
roots and target constraints, restricting previously selected packages to
their seed versions. It still chooses variants, guards, providers and
targets, then reconstructs and validates the graph. If either attempt is
unsupported or unsatisfiable, retry normal MaxSAT before reporting a verdict.
No explicit targets means no seed pass. Scope: unified abstract roots,
installed reuse off. The existing joint optimizer remains the default.

```bash
qa=share/spack/qa/pubgrub
bin/spack python "$qa/profile_rounds.py" --mixed-targets
python3 "$qa/paired.py" --factored --duplicates minimal --pairs 2 \
    --case target-100 --case target-10
```

In the joint 100-root capture, the first preference level consumed 57.62 s
and target rank 21.58 s (29,036 SAT calls). Replaying the same frames
without mismatch charges still took 97.45 s including transport; without
all four target levels it took 89.94 s. These controls still encode edge
choices and duplicated candidates; they do not measure valid alternative
solves. Removing prices alone would not reach parity.

Two alternating pairs per case, process medians including both passes:

| Mixed roots | clingo | Factored | Nodes | Non-external nodes |
|---|---:|---:|---:|---:|
| 100 | 35.94 s | 30.89 s | 395 | 393 |
| 10 | 23.22 s | 4.10 s | 101 | 99 |

All four matched complete DAGs, versions, targets and build counts.
The 100-root seed took 13.13–13.34 s. This does not establish global
optimality: a feasible second pass may miss a better version combination.
Keep graph equality as a regression signal, not the definition of quality.
The paired JSON records selections and build counts even on a mismatch.
Before accepting a different result, check hard constraints, coverage,
configured preferences, versions, target optimizations, variants and
install/build costs. A newer release or lower elapsed time alone is not
proof of improvement. The earlier sparse propagation result remains
unclassified, not a demonstrated improvement.

### P3.13: Quality comparisons and round-safe factoring

`paired.py --factored` now accepts frozen reuse and `--unify when_possible`.
Seed and restricted attempts have private inventory lists. A restricted
round that skips inputs retries joint MaxSAT before publishing any reusable
closure. Concrete retained inputs bypass factoring. `--sparse` is a separate
unified-only experiment propagating requested targets down link/run edges.

Both experiments emit `quality` and `comparison` before the strict graph
check exits on differences. The comparator uses concrete selections, not
solver costs or elapsed time. It counts distinct non-external builds once
across rounds, excluding reused hashes, and non-runtime link/run target
mismatches. For aligned packages it compares recipe version preference
and configured target ranks. Lower is better: a strict gain with no losses
is superior, the reverse inferior, no differences equivalent, and trade-offs
incomparable. Changed variants, ambiguous duplicate alignment, different
topology, coverage, inventories or unknown changed ranks prevent a dominance
claim. This is not an independent validity proof or a complete site-policy
model. Keep strict graph checks and the default joint optimizer.

```bash
qa=share/spack/qa/pubgrub
inv=$(mktemp)
bin/spack python "$qa/baseline.py" --freeze-local > "$inv"
python3 "$qa/paired.py" --factored --duplicates minimal --pairs 1 \
    --unify when_possible --case rounds-target --case target-100
python3 "$qa/paired.py" --factored --duplicates minimal --pairs 1 \
    --reuse true --inventory "$inv" --case target-10 --case target-100
rm "$inv"
python3 "$qa/paired.py" --sparse --duplicates minimal --pairs 1 --case target-100
```

Exploratory process seconds, clingo / experiment (single pairs; concurrent
load varied). The last two 100-root experimental comparisons below are
diagnostics, not equivalent-solution speedups.

| Case | Seconds | Outcome |
|---|---:|---|
| Factored rounds, mixed 100 | 39.75 / 37.52 | Same DAG |
| Factored split M4 | 25.74 / 1.92 | Same two passes after unrestricted retry |
| Factored rounds, mixed 10 with reuse | 32.23 / 3.99 | Same DAG |
| Factored mixed 100 with reuse | 39.10 / 27.73 | 390 builds each, 129 / 130 mismatches, different variants including Axom's Umpire support |
| Sparse mixed 100 | 40.33 / 24.05 | 393 builds each, 20 / 368 Zen 2 nodes but 13 / 151 mismatches |

Neither divergence establishes superior quality. More native targets do
not measure application throughput. Next isolate the reuse variant
difference and compare duplicate slots by their consumers before considering
automatic strategy selection.

### P3.14: Architecture-aware quality

The default 100-root clingo solve selected Zen 2 for 393 builds; only
two externals were generic. `target-100` explicitly pins HDF5 to x86_64
and NetCDF-C to Zen 2. A generic parent requires compatible link/run
dependencies, but a Zen 2 parent can consume generic code. Clingo also
minimizes built-child target mismatches **before** non-preferred targets
([criteria](../../spack/solver/concretize.lp#L2398)). Shared dependencies
can therefore pull consumers toward the generic target even when they
could legally specialize. This is not evidence of a host detection issue.

`paired.py --target-first --case target-100 --pairs 1 --duplicates minimal`
reverses those two soft priorities in factored MaxSAT only. Starting at
all ordered roots, follow link/run edges to distinguish runtime-reachable
nodes from the rest. These counts include externals; reachability is not
a measure of application hotness. Match duplicates by following typed
consumer edges and virtuals, requiring a bijection preserving sharing.

| No reuse | Zen 2 runtime / 338 | Zen 2 build-only / 57 | Mismatches | Process s |
|---|---:|---:|---:|---:|
| clingo | 11 | 9 | 13 | 40.46 |
| target-first | 312 | 56 | 151 | 36.23 |

All 395 nodes aligned with identical versions and variants, and both
plans required 393 builds. The strict check intentionally exits nonzero:
the extra compatible mismatches trade against specialization. Neither
runtime speed nor a quality win has been established.

With frozen local reuse, both joint and factored MaxSAT previously kept
Axom's default `+umpire`. Its MPI guard imposes `umpire+mpi3_shmem`,
conflicting with Umpire's default `~mpi`. Mixed-target reuse now explores
boolean alternatives for such conflicts between requested roots, as
partial solves already do. This exposed `axom~umpire` without naming
either package in the solver. Enabling the expansion for all reuse also
changed the single-target answer, so it remains scoped. Clingo exempts
directive-set variants from penalties; fully modeling that exemption
remains work. Repeating P3.13's frozen `--factored --reuse true` checks
matched both complete graphs: mixed 100 clingo / MaxSAT 45.93 / 34.19 s,
ordinary 100 40.25 / 17.12 s. Single concurrent pairs, not stable medians.

### P3.15: Conditional variant costs

Group non-default values by package slot, root/dependency role and
priority. The worker charges one unit exactly when a group member is
selected and no selected source imposes that value. Sources are input
choices, contributing parents or the selected build-slot route. Multiple
sources exempt a value only once. Python independently recomputes the
cost. Live frames replace the conditional price list because discovering
new edges can remove a charge. Core replay is disabled for those levels.
Ordinary prices still use deltas. A newly revealed source can lower the
objective; the lazy search does not prove optimality over unseen sources.

Consider disabling conflicting conditional edges between roots in all
modes, not just mixed reuse. After higher priorities tie, prefer retaining
default guarded features in one solve and fewer competing edges for
closures carried into later rounds. This is a prototype tie policy, not
a clingo rule. The Axom/Umpire combinations now agree on the measured
workloads. This does not yet replicate clingo's full ordered value weights,
multi-value missing-default costs or propagated variants.

Single paired process times in seconds, minimal duplicates, matching
ordered graphs and reuse decisions (concurrent load varied):

| Case | clingo | MaxSAT |
|---|---:|---:|
| HPC 100 unified | 35.69 | 19.63 |
| HPC 100 unified, frozen reuse | 38.32 | 19.15 |
| Mixed 100 factored, frozen reuse | 40.54 | 30.71 |
| HPC 100 when possible | 40.40 | 24.46 |
| Serial HDF5 100 when possible | 49.06 | 25.20 |
| HPC 100 when possible, frozen reuse | 47.74 | 23.41 |

The small `independent-reuse` pair also matched with `--unify false
--jobs 2`. Use `check_live.py --maxsat` under both `spack python` and
`spack -m python` for explicit, imposed and changing-source tests.

### P3.16: Ordered values and bounded lazy verification

The native worker now receives a positive weight for each conditional
charge. Put default values first, then other values in declaration order
(one-based, validator fallback 100). Count omitted multi-valued defaults
at a separate lower priority for each role and build/reuse category.
Python recomputes the weighted vector. Rebuild with `cargo build --locked
--release` in `lib/spack/spack/solver/maxsat/worker` before running these tests.

Boolean propagation works for a single builtin root or identical propagation
on every root. Apply it only where the variant exists, including build
dependencies, exempt imposed values and check the reconstructed closure.
`libpng~~shared` also needs the alternative `bzip2+pic` to satisfy Perl's
conflict with `bzip2~pic~shared`. Both this case and `m4++sigsegv` match
clingo hashes. Different propagation scopes and non-boolean propagation
return unsupported rather than imposing a request on unrelated roots.

The regular lazy stopping rule can miss a cheaper choice: an unexplored
parent with a lower-priority cost can remove a higher-priority charge.
`live.py --engine maxsat-verify` tests an optimistic relaxation at
convergence: selecting any unexplored candidate can waive every conditional
charge. Expand improving witnesses and repeat. The bound applies to
current domains, not ungenerated versions, variants or targets. Limit the
probe to one million unseen-candidate / price-group pairs. The probe is
optional, not included in regular benchmarks. A three-parent-choice fixture
checks all eight possible source subsets against exhaustive enumeration.

Single paired process seconds (clingo / MaxSAT), minimal duplicates, all
matching DAGs: ordinary HPC 100 38.45 / 19.51, frozen reuse 41.42 / 22.66,
factored mixed targets with frozen reuse 42.38 / 32.57, `when_possible`
37.25 / 25.53 and its serial HDF5 split 53.55 / 27.70. Concurrent load
varied. These are not proofs of global preference equivalence.

### P3.17: scoped propagation and verification cost (experimental)

Distinct root requests use auxiliary domains that follow selected dependencies
and require the same candidate IDs as the underlying graph. Identical scopes
retain the direct filter. Reconstruction checks each requested closure.
Builtin comparisons matched clingo for mixed `libpng~~shared` and `gzip`,
and for `libiconv libs==static` and `libs==shared,static`. Conflicting
`libpng~~shared` and `zlib-ng++shared` were rejected. Conditional definitions,
overlapping multi-value requests and reuse still need broader coverage.

Single in-process measurements, normal MaxSAT first, verification second:
HPC 10 without duplicates took 2.77 / 2.73 s (5 / 8 rounds, matching root
hashes). HPC 100 without duplicates failed early in both modes (0.84 / 0.60 s,
py-pytest build conflict). With minimal duplicates HPC 100 solved in 19.00 s
normally; verification was stopped after more than 160 s without a result.
Skipping recipes without non-test edges still leaves a broad optimistic
discount for other unexplored candidates. Keep verification opt-in pending
transitive, value-specific bounds; no verified HPC 100 quality claim.

### P3.18: transitive verification bounds

The optional verifier now follows non-test recipe dependencies to a fixed
point, matching discounts by child recipe, variant and value. It checks
local guards on the witness candidate but unions downstream alternatives
and duplicate slots. Unknown children retain every possible discount;
mixed propagation scopes keep the original broad bound. This is a
relaxation over generated domains, not a global optimality certificate.

Exploratory minimal-duplicate runs (seconds, normal / verified): HPC 10
3.52 / 4.88 with matching root hashes; HPC 100 18.10 / over 166 (timed
out). Expanding up to 16 sibling candidates per witness also timed out
on HPC 100 after over 136 seconds of verification and took 4.97 seconds
on HPC 10. That experiment was removed. Neither run establishes an HPC
100 speedup. Next measure how many sources survive unknown-child fallback
and how much time goes to metadata restarts versus cold bound solves.

### P3.19: explicit GCC requests and verification decision

Defer [lazy preference verification](../solver/maxsat-verification.md), not
hard constraint checks. A timed HPC 100 sample showed repeated reachability
and cold bound computations, not repeated metadata restarts in the sampled
verification interval. Ordinary MaxSAT remains the integration candidate;
it does not certify global preference optimality.

The builtin adapter accepts one direct GCC constraint per unified root,
including `hdf5+mpi %gcc@13` and `zlib-ng %c=gcc@=13.3.0`. Fresh builds
filter the existing shared language provider; no extra compiler dependency
is invented. Concrete candidates and reconstructed roots must satisfy the
original compiler request. Missing host versions, inactive requested
languages, partial rounds with compiler constraints, transitive `^gcc`
and other compiler families remain unsupported, not proofs of UNSAT.

On this host both compiler entries report GCC 13.3.0. Direct GCC and exact
C-provider tests matched clingo root hashes. HPC 100 with minimal duplicates
took 19.51 s normally and 18.11 s with `%gcc@13` on HDF5; all 100 hashes
matched between MaxSAT runs. These single measurements do not demonstrate
a speedup or selection across distinct compiler versions. Next test multiple
compiler versions, runtime compatibility and per-language provider choices
before considering production dispatch.

### P3.20: GCC ranking, runtime compatibility and language coverage

The shared GCC domain now ranks configured `packages:gcc:version` ranges
first, newest releases next and discovery order only within a release.
Explicit compiler constraints and language capabilities still filter
candidates. The fresh runtime requires its exact compiler version, so it
does not carry a second version penalty. In reuse mode the compiler rank
remains a late tie-breaker.

A reused binary imposes a minimum version on a projection of the fresh
runtime domain. A fresh runtime must select its own projected ID. An extra
ID permits a binary-only solution without forcing a fresh runtime. This
models the existing GCC lower bound, not general ABI compatibility.

GCC 12.3.0 was synthetic metadata, not a second installation. With that
candidate first, the old solver chose it by discovery order. Tests now
select the newer host by default, GCC 12 for a configured preference or
`%c,cxx=gcc@12`, and rebuild an incompatible binary when a fresh build
requires the older runtime. A real `netcdf-fortran %fortran=gcc` solve
matched clingo even with a C/C++-only entry listed first. HPC 100 with
minimal duplicates returned identical hashes with and without a GCC 13
Fortran pin on NetCDF-Fortran (18.62 / 21.59 s under concurrent load).

There is still one GCC selection per unified solve. Distinct per-language
families and LLVM are unsupported. The LLVM recipe's `inject_gcc_runtime`
derives a minimum runtime from the compiler's own GCC build dependency,
not the LLVM version. A next step needs a real Clang fixture with that
provenance, separate provider choices per language, and comparison of
the reconstructed build and link edges against clingo. No Clang executable
was available on this host for the experiment.

### P3.21: configured Clang and mixed GNU Fortran

The live adapter now separates external Clang from the ordinary LLVM
package domain. C and C++ share a compiler family; Fortran can use GCC.
Language-qualified requests seed conditional recipe variants, and compiler
target checks are cached by family and target. GCC runtime injection follows
the active GCC languages, not the presence of any compiler. The supported
Clang externals have no build dependency requiring a GCC runtime.

Real `zlib-ng` pins for GCC 12.4.0, 13.3.0, 14.2.0 and LLVM 18.1.3,
20.1.2 matched clingo. So did `hdf5~mpi+fortran %c,cxx=llvm@18 %fortran=gcc@14`,
including the C++ variant and grouped Fortran runtime capabilities.
With `hdf5+mpi %c=llvm@20` as the first HPC 100 root and minimal duplicates,
all 100 root hashes matched: 396 nodes, including external Clang 20 and
separately built LLVM 22.1.8. Single in-process solve times were 25.19 s
MaxSAT and 34.73 s clingo under concurrent load. These are concretizations,
not installation or ABI tests.

The [compiler preference design](../solver/maxsat-compiler-preferences.md)
records a smaller graph with differing compiler assignments and the required
fallback boundaries. Production dispatch remains unchanged.

### P3.22: opt-in solver factory integration

`concretizer:solver:maxsat` selects a source-checkout adapter for fresh
solves. The default remains clingo. The adapter uses the existing solver
selector and returns reconstructed `Spec` objects directly, not parsed
benchmark JSON. Breadth-first node numbering keeps input roots at duplicate
ID zero. The shared `Result` resolves inputs in order; missing, abstract or
mismatched roots cannot be published. The explored price vector is available
to `spack solve`, with global optimality left unknown.

This is a gated integration, not a replacement for the full ASP contract.
Injected contexts, non-builtin repositories, tests, installed reuse, pinned
inputs, unsupported policies and ASP-specific output go to clingo. Partial
rounds retain the existing implementation. Negative restricted-domain results
are retried rather than presented as UNSAT. Worker process failures warn and
retry; unexpected programming errors are not silently converted to success.

Through the solver factory, fresh HPC 100 with the first root constrained to
`hdf5+mpi %c=llvm@20` took 22.59 s versus 34.67 s uncached clingo in one
paired run (minimal duplicates). All 100 ordered root hashes matched, with
396 nodes, 50 MaxSAT rounds and 15 metadata restarts. The run prohibited
clingo fallback on the experimental side. CLI and environment tests also
covered a persisted lockfile. No installation or ABI test is implied.

Before enabling more broadly, package the worker and Python adapter outside
the QA tree, version their protocol, remove process-global dependencies and
validate the full configured reuse policy rather than substituting local-only
reuse. See [solver selection](../build_settings.rst) for invocation.

### P3.23: Reuse and incremental environments

The [solver bridge](../../spack/solver/maxsat/__init__.py), [adapter](../../spack/solver/maxsat/adapter.py),
[encoder](../../spack/solver/maxsat/encoding.py) and [Rust crate](../../spack/solver/maxsat/worker/Cargo.toml)
now live together. The factory no longer loads files from the QA tree.
The release worker is optional; clingo remains the default and fallback.
Run these from a Linux checkout with Python 3.9 or newer, a C++ compiler,
Cargo and configured host compilers:

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml --locked --release
bin/spack python "$qa/check_fixtures.py"
bin/spack -m python "$qa/check_live.py" --maxsat
bin/spack python "$qa/check_live.py" --maxsat
bin/spack -d -c concretizer:solver:maxsat spec -L zlib-ng
```

**Policy.** The native path uses the solver's existing selector, not the
QA local-only override. Apply filters to the original inputs, including
compiler constraints. Intersect detected compilers with eligible external
hashes. Retained roots are hard pins, even with reuse disabled. Supply
their link/run closure but do not make historical build tools independently
selectable. Canonicalize equal hashes across reconstructed DAGs and check
store deprecations. The native `solve_with_stats` result reports the
explicitly selected concrete hashes, including retained pins, in
`reused_hashes`. A rebuilt package can otherwise have the same hash.

**Integration checks on Linux/Zen 2.** Built `zlib-ng %gcc@13` from source
in a temporary store, pushed it with build dependencies to a local file
mirror and installed with `--cache-only --include-build-deps` in an empty
store. The source and binary installs had the same six hashes including
externals. A C program linked to the relocated library compressed and
decompressed a test string. With `%gcc@14` both solvers instead chose a
new root and runtime while retaining the GCC 13 build of `gmake`.

Adding `gzip` preserved the installed `zlib-ng` root across lockfile
reloads. A separate empty store reused that environment by path. An
incompatible `zlib-ng~shared` addition failed with a clingo diagnostic
and left the lockfile byte-identical. A `needs` group supplied
`libsigsegv@2.15` to `m4+sigsegv` with ordinary reuse disabled.

**Factory timing.** One uncached pair using the 100 [HPC roots](../../../../share/spack/qa/pubgrub/baseline.py),
`reuse: true`, minimal duplicates and the six-entry source store:

| Request | MaxSAT selection | clingo |
| --- | ---: | ---: |
| `hdf5+mpi` | 29.95 s | 41.47 s |
| `hdf5~mpi` | 55.72 s including fallback | 49.94 s |

All 100 ordered root hashes matched (395 nodes). The native solve used
50 rounds and 15 restarts and selected the `zlib-ng` and `gmake` artifacts;
fallback was prohibited for that run. The conflict still pays for both
searches. The factory skips the QA-only PubGrub replay but cannot treat
a restricted-domain conflict as a proof. Tests ran concurrently, so these
are integration measurements, not a stable speedup estimate.

**Limits.** Candidate generation is still bounded to supported host targets,
recipes and compiler families. Non-default contexts, partial unification,
splicing and deadlines still require clingo. Worker distribution, protocol
compatibility checks and independent full-domain conflict proofs remain open.

### P3.24: Direct conflict proofs and worker compatibility

The factory distinguishes a contradiction established from the original
requests and recipe metadata from a negative verdict over bounded domains.
Only the former raises `UnsatisfiableSpecError` directly. The proof names
the two conflicting roots, required dependency and activating guard.
For example, `netcdf-c+mpi` requires `hdf5+mpi` in the same unification
set as `hdf5~mpi`. `netcdf-c` without an explicit MPI setting can disable
MPI instead. A configured external `netcdf-c+mpi` without the recipe edge
also makes the request satisfiable. Both counterexamples are tested.

One paired run through the solver factory on the 100 HPC roots, with an
empty temporary store, `reuse: true`, minimal duplicates, no concretization
cache and clingo fallback prohibited on the experimental side:

| Request | MaxSAT | clingo |
| --- | ---: | ---: |
| `hdf5~mpi` | 0.981 s | 46.369 s |
| `hdf5+mpi` | 19.511 s | 33.781 s |

All 100 ordered success hashes matched. The conflict time measures a
Python proof before worker startup, **not** a faster general UNSAT search.
The inventory differs from P3.23 and other tests ran concurrently.
Transitive and version-only failures still require clingo confirmation.

The worker can be [installed separately](../build_settings.rst) under
`opt/maxsat`. Both MaxSAT transports now require `protocol: 1` in each
direction. Bump the version on incompatible changes to frame semantics.
The PubGrub QA protocol remains separate.

### P3.25: Transitive proofs and partial unification

Follow a mandatory link/run path only when the incoming constraint implies
the entire guard. In the JupyterLab conflict, `py-jupyterlab@4.6` requires
`py-jupyter-server@2.19:2`, which implies the `@2.10.1:` guard requiring
`py-jupyter-events@0.11:`. That implies the `@0.7:` guard requiring
`py-jsonschema@4.18:+format-nongpl`. The Boolean variant is defined from
`@3.2:` onward, so the entire required range contradicts the explicit
`py-jsonschema~format-nongpl` root. `py-jupyter-events@:0.10` instead
gives a disjoint-version proof after two edges.

The proof does not apply to `when_possible`. In this mode the solver
maximizes coverage inside its bounded domains, checks the input mapping,
and carries reusable closures forward. It retries all inputs with clingo
if any round fails before yielding results. Direct compiler constraints
in this mode still use clingo. A real HDF5 environment split serial and
parallel requests across two rounds and retained all three root hashes
after adding `gzip` and reopening the lockfile.

Factory timings in seconds on the 101-root JupyterLab workload, with
minimal duplicates, empty store, `reuse: true`, concretization cache off
and fallback forbidden on the MaxSAT side:

| Request | MaxSAT | clingo | Result |
| --- | ---: | ---: | --- |
| Unified conflict | 1.501 | 45.686 | Both UNSAT; native proof before search |
| Unified control | 19.735 | 35.435 | 101/101 ordered hashes matched |
| Partial conflict, two trials | 27.745 / 24.136 | 58.429 / 56.947 | Both covered 100 then 1, deferring JupyterLab |

Partial results satisfied all inputs and had 397 nodes each, with the
same versions and targets but 98/101 matching root hashes. MaxSAT chose
`axom~umpire`, `chai~mpi` and `umpire~mpi~mpi3_shmem~openmp`, while
clingo enabled these features. **The lost Axom default is a release-blocking
regression**, not a performance tradeoff. See P3.26 for the fix. Some trials
ran alongside tests; timings are illustrative rather than a stable speedup.

### P3.26: Preserve default features and extend native integration

#### 101-root JupyterLab workload

Dropping a default-enabled feature that clingo retained under the same
constraints blocks adoption. Users should not have to pin defaults to
avoid losing functionality. Identical hashes are not required, but speed
and package counts alone do not establish solution quality.

The three roots `axom chai umpire` reproduced the failure. Partial rounds
rewarded fewer active dependency guards on ties, the reverse of unified
solves. Keeping preferred guards restores `axom+umpire`. With Axom's
MPI and OpenMP defaults this requires `umpire+mpi3_shmem+openmp`, and
Umpire disallows MPI shared memory without MPI. Those three Umpire flags
are **off** by default in Umpire itself.

On this host, using the P3.25 empty-store settings and no MaxSAT fallback,
the partial conflict took **22.60 s** with MaxSAT versus **58.60 s** with
clingo (individual factory timings, not medians). Both covered 100 then
one input and produced 397 nodes. **100/101** root hashes matched. Only
Chai differed: MaxSAT retained its default `~mpi`, clingo chose `+mpi`.
The P3.26 check for lost defaults missed this **release-blocking
regression**. The wider P3.27 criterion below supersedes that check.

```console
bin/spack python share/spack/qa/pubgrub/check_live.py --maxsat \
  BuiltinRecipes.test_native_partial_default_features \
  BuiltinRecipes.test_jupyter_variant_parity
```

#### Integration boundary

* Partial rounds can split different GCC versions for the same package
  and use GCC and Clang on distinct roots. Competing families for a single
  package still go to clingo.
* Package-specific `require` and `conflict` support local versions and
  Boolean variants. Alternatives, non-local constraints and virtual or
  `all` policies still require clingo.
* A hard search timeout covers one worker lifetime, including domain
  restarts. Timeout and interruption do not retry or publish buffered
  rounds. Best-effort timeouts require clingo; incomplete lazy snapshots
  are not safe answers.

### P3.27: Variant parity, competing compiler families and package policies

**Any variant value different from clingo for the same inputs, configuration
and inventory is a bug and a release blocker.** This applies in both
directions, to non-Boolean values and missing variants, and to transitive,
build-only and reused dependencies. Lower cost, a recipe default or a
faster solve cannot justify a mismatch. Paired QA follows corresponding
typed edges and reports variant regressions separately from hash or
reuse changes. Unaligned graphs are not evidence of parity.

#### 101-root JupyterLab workload

The smaller `axom chai umpire` partial solve did **not** predict the
full clingo answer. With the same empty store, clingo selected
`axom~umpire chai~mpi` on the three roots and `axom+umpire chai+mpi` on
the full workload. `chai+mpi` imposes `umpire+mpi`, which can move a
non-default penalty from one root to another. A fixed preference for
enabling more features does not reproduce clingo's decisions.

In partial mode the adapter now declines an unpinned dependency guard
whose imposed values conflict with the preferred configuration of a
second root. The factory sends the original inputs to clingo before
native optimization. The guarded run matched all **101/101** input hashes,
including Chai, with 397 nodes and rounds of 100 then one. It took
66.67 s versus 57.69 s for the direct clingo reference in individual
trials; other checks ran concurrently. This is **not native parity**,
and the earlier 22.60 s result is not acceptable for this workload.
Native resolution of the unpinned choice remains a blocker. A separate
101-root control with `axom+mpi+umpire` and `chai+mpi` matched variant
values throughout the aligned graphs with fallback forbidden.

#### Broader integration

* Fresh candidates for packages with competing partial GCC and Clang
  requests carry distinct family choices. Test both splitting one
  package across rounds and sharing a family with another input.
* Local `one_of` and `any_of` rules use exact-one and at-least-one
  semantics, respectively. Both charge the earliest matching index.
  Apply `packages:all` defaults through the requirement parser on demand.
  Support single named providers for ordinary virtuals and ordered MPI
  provider alternatives; unsupported policies go to clingo.
* Differential tests include a non-default installed artifact, a
  transitive version preference, HDF5 with MPICH and libpng with zlib.

```console
bin/spack python share/spack/qa/pubgrub/check_live.py --maxsat \
  BuiltinRecipes.test_native_competing_compiler_families \
  BuiltinRecipes.test_native_policy_parity \
  BuiltinRecipes.test_native_reused_variant_parity \
  BuiltinRecipes.test_transitive_variant_regression
```

### P3.28: Test the configured solver, not only the adapter

`spack solve --timers --stats` used to force clingo even for an otherwise
native request. It now reports native timings and worker statistics, or
identifies the retry before reporting clingo's measurements. The MaxSAT
solver's `fallback_reason` is reset on each request and set before retrying,
including on an exception from clingo. A later partial failure discards
both the staged DAGs and their statistics.

The [paired runner](../../../../share/spack/qa/pubgrub/paired.py) now has
a `--factory` gate distinct from `--maxsat-only` (the research adapter).
Each process selects the production backend in configuration. The driver
records the **actual** backend, offered inventory and reuse decisions,
including per-root traces from the independent worker pool. It checks
partial-round coverage and ordered graphs and checks the reference and
native causal chains for expensive unified conflicts. Besides the direct
HDF5 and transitive JupyterLab conflicts, `shared-hdf5-100` replaces the
HDF5 request with `libsplash~mpi`. Both that root and `netcdf-c+mpi`
must now be traced to incompatible HDF5 requirements. An identical
answer from a retry is **not** native success. The gate collects the
remaining cases, omits medians for any failed case and exits nonzero on
fallback, incomplete evidence, a timeout or a mismatch. A solver process
that crashes is recorded as a process failure with its exit status and
stderr, never as UNSAT. The gate continues to the other cases.

The `variants` field on each node is a mapping of names to Boolean,
string or list values, not display text. This distinguishes a scalar
`"x,y"` from a multi-valued `["x", "y"]`. In addition to elapsed time,
`process_cpu_s` measures the CPU time of the Spack process and its
waited-for children, including Rust workers. Do not equate CPU savings
with wall-time savings on a busy host.

```console
qa=share/spack/qa/pubgrub
python3 "$qa/paired.py" --factory --duplicates minimal \
  --case hpc-100 --case serial-hdf5-100 --case shared-hdf5-100 --case jupyter-conflict
python3 "$qa/paired.py" --factory --duplicates minimal --unify when_possible \
  --case rounds-variants --case jupyter-conflict
python3 "$qa/paired.py" --factory --duplicates minimal --unify false --jobs 2 --case tools10
```

Redirect stdout for the JSON lines; summaries and failures go to stderr.
Run from a fixed checkout and package repository with the same configured
compilers and without an active Spack environment. For local reuse, pass
`--reuse true --inventory FILE` with a snapshot made by
`bin/spack python "$qa/baseline.py" --freeze-local`. Do not publish the
inventory or paths from a real installation.

**First factory checks** (Spack `8950b6cbd089`, builtin `9bf2c8fb3753`,
clingo 5.5.0, Linux/Zen 2, no installed reuse or answer cache, minimal
duplicates, unified). One process pair per case on a shared host, with
other CPU-intensive trials running; these are functional checks with
illustrative elapsed times, not stable speedup estimates.

| Request | Clingo process | MaxSAT factory process | Evidence |
| --- | ---: | ---: | --- |
| 100 HPC roots | 60.04 s | 29.88 s | 100 ordered root hashes and 395 nodes, same typed edges and variants |
| 100 with serial HDF5 | 151.83 s | 2.47 s | `netcdf-c+mpi` requires `hdf5+mpi` against `hdf5~mpi` |
| 101 with incompatible JSON Schema | 65.63 s | 2.59 s | Mandatory JupyterLab → Server → Events → JSON Schema chain |

Neither conflict ran a native optimizer: the adapter proved a contradiction
from mandatory recipe dependencies. None of these three calls used fallback.
The last row is **unified UNSAT**, not the P3.27 partial JupyterLab solve.

### P3.29: External identity, Linux reuse and explicit replacement

The Linux reference selects `libc_compatibility.lp`, **not**
`os_compatibility.lp`. A foreign OS label on a configured external was
accepted even with the OS mapping reversed. Match this on Linux; check
libc name, prefix and version on reused edges, not a directional OS map.
Non-Linux OS closure remains a separate requirement.

Re-parsing the selected toolchain with recipe defaults lost the hashes
from `externals:completion: architecture_only`. Use the actual selected
compiler and matching implicit libc, retaining the selector's filters.
If the store supplies both historical and configured libc identities,
the single-libc model still defers to clingo.

Explicit replacement runs through Spack's own post-solve splice pass.
Accept a changed root only when its original build graph is preserved.
Test both replacement modes, serialization of build provenance and
diagnostics for a missing replacement hash. Automatic splicing changes
feasibility and costs and still uses clingo. P3.32 extends explicit
replacement to partial rounds: reuse the post-splice graph only after
validation, retaining the original build graph for provenance. Check
both graphs, since an intransitive replacement may splice a second
root even if its build already selected the replacement library.

### P3.40: Large factory replay

At `b33a33da41f5`, two alternating fresh-process pairs per unified case
used clingo 5.5.0 LEGACY, builtin `9bf2c8fb3753`, minimal duplicates, a
120-second search limit and no answer cache on a shared Linux/Zen 2 host.
The [integration log](../../../../dev-log-maxsat.md#p340---large-factory-replay)
records individual process wall times, inventory identity and controls.

| Workload | Clingo (s) | MaxSAT factory (s) | Checked outcome |
| --- | --- | --- | --- |
| Fresh HPC100 | 34.656, 33.795 | 18.377, 19.193 | Identical 395-node graph |
| Fresh JupyterLab control 101 | 34.937, 33.948 | 21.321, 19.390 | Identical 395-node graph |
| Frozen reuse HPC100 | 37.933, 39.107 | 20.722, 21.634 | Identical 403-node graph and 64 reused hashes |
| Fresh shared HDF5 conflict 100 | 36.777, 36.192 | 1.517, 1.524 | Two mandatory paths to incompatible HDF5 requirements |

No unified comparison accepted fallback. The serial HDF5 and JupyterLab
conflicts also matched their causes. All these conflicts were proved
**before** worker search. They do not establish performance on a general
UNSAT search. `fftw+mpi precision:=quad` still retried clingo. These are
not shipped-default timings or evidence that the 2x SAT target was met.

With `unify: when_possible`, the 101-root JupyterLab conflict instead
took 67.975 s stock and 69.172 s **including fallback** in one pair.
Both covered 100 then one input and matched full graphs, including 117
reused hashes in the second round. The [Axom/Umpire/Chai tie](../solver/maxsat-verification.md)
still blocks native handling. A cheaper verification of the objective
alone would not tell us which tied variant clingo selects.

### P3.42: Reproducing slow solves

The [`spack solve` trace](../developer_guide.rst#tracing-and-replaying-slow-solves)
separates a stalled setup, grounding, search, worker reply or explanation.
It is scoped to one invocation; normal solves neither create files nor
capture user inputs. A fresh optimization control or worker starts a numbered session.
Retained clingo controls keep ordered Boolean assignments, and each MaxSAT
worker keeps its own sequence of complete delta frames. A clingo retry
is a separate attempt, never a native MaxSAT success.

The second opt-in, `--dump-inputs`, saves a bounded, private prefix
before blocking. For a clingo contradiction this includes the actual
ordered facts sent to the independent diagnostic control, not just the
primary optimization problem. Replay isolates native work, not the
Python environment. Cache hits, unsupported inputs and pre-search proofs
need not produce any native inputs. An incomplete trace is not a parity
certificate. Do not use instrumented waits for release comparisons.

For [environment edits](../../../../dev-log-p368-round-trace.md), trace
the real `Environment.concretize` inside its write transaction, not a
second solve of the user specs. `unify: true` and `when_possible` run
serially; exclude independent solves and additional groups, which can
select process pools. A single recorder and input budget span all rounds.
Number native sessions across backends, not by the number of results
yielded: MaxSAT can discard validated rounds and retry the entire request
with clingo. Each worker owns its own ordered deltas and frontiers. A cache
hit has no native session. `complete` precedes the environment write and
does not certify a lockfile update.

### P3.61: Distinguishing Python work from a MaxSAT worker stall

Report selector, input checking, metadata expansion, request preparation,
reconstruction, hashing and validation boundaries. Flush **before** the
potentially slow work. Trace once per nonempty expansion batch, not once
per recipe: one fresh HPC100 solve made 3,542 expansion attempts but
needed only 41 batch events. A restart can discard a batch without
sending a frame, while a cycle cut can require another worker call with
no new lookups. Number batches separately from worker inputs.

Only `--dump-inputs` saves the ordered initial `(key, candidate ID)`
lists. Keep them in private `frontier-*.json` files under the same byte
budget, separate from the replayable `*.jsonl` stream. Candidate IDs
are local to a domain generation. Replaying the worker cannot recreate
Python-side delays or subsequent additions to the batch. See the
[capture and replay check](../../../../dev-log-maxsat.md#p361---tracing-maxsat-metadata-expansion).

### P3.42-P3.44: Check the production route, not the solver name

See the [rolling report](../../../../solver-improvements-status.md) for
the current small, large and failure controls. On fresh cache-disabled
factory runs MaxSAT cut median HPC100 process time from 40.777 to
24.038 s and single-root JupyterLab from 18.740 to 10.317 s. Neither
reached 2x. The large serial HDF5 proof finished before search. In
contrast, the large FFTW MPI/quad conflict cost 44.250 versus 38.587 s
including a clingo retry. Look for a proof from the explicit request and
the actual recipe; never promote restricted-domain UNSAT to a verdict.

The [shipped-cache experiment](../../../../dev-log-p343-default-perf.md)
showed a large repeated-solve regression hidden by cold comparisons:
24.762 s vs 11.643 s for a stock answer-cache hit. A worker-only cache
cannot recover the measured gap; see [cache constraints](../solver/maxsat-cache.md).
The [incremental factory](../solver/clingo-incremental.md) did not reuse
a control on either builtin edit sequence under the current tie guard.
Keep worker proof and transport experiments separate from production
comparisons. No change to the default or to the variant parity gate.
