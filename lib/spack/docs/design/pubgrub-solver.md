# Evaluating PubGrub as a Spack concretizer

**Status: [P0 solver interface and P1 offline feasibility trials](#p0-and-p1-implementation).
The latest live comparison is the [six-root parallel I/O benchmark](#extended-parallel-io);
only clingo is currently available through Spack.**
The experiment targets one unified environment with a shared toolchain.
Use Python for Spack semantics and a small Rust process for PubGrub. Keep
clingo as the production solver and comparison baseline.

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

## Where the work happens today

In Spack `91a4d9431495`, [concretize.py](../../spack/concretize.py) constructs the ASP
solver. For a joint solve, [Solver.solve_with_stats](../../spack/solver/asp.py) gathers
concrete inputs and [reusable specs](../../spack/solver/reuse.py) **before** the driver's
setup timer starts. `SpackSolverSetup` uses the [possible dependency graph](../../spack/solver/input_analysis.py)
to limit the packages considered, registers relevant hashes and emits facts for possible
choices. It does not emit the entire repository. The driver orders the input, checks the
answer cache and, on a miss, loads, grounds and solves the program. It reconstructs and
post-processes specs even on a cache hit. This is a property of the current integration,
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

**Proposed gate, not a measured result:** proceed to a broader trial if correctness passes,
at least one real multi-root workload is supported, and median end-to-end time falls by
at least 25% on the large-mirror workload at equal indexing and no extra fresh builds,
without a regression above 10% on the small workload. If only synthetic cases fit, the
result establishes encoding feasibility, not a speedup for Spack. If candidate growth or
solution quality dominates, keep clingo and evaluate the index and edge explanations on
their own. A production proposal would still need duplicate and runtime semantics,
optimization policy, bootstrap/distribution support and substantially wider parity tests.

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

The [Rust provider](../../../../share/spack/qa/pubgrub/src/main.rs) reads one complete
finite fixture from stdin. This tests the encoding, **not** live Spack resolution or
metadata loading. No Rust toolchain is needed to run the clingo baseline.

```bash
cd share/spack/qa/pubgrub
cargo build --locked --release
python3 check_fixtures.py -v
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

Run from the checkout root. The [Python adapter](../../../../share/spack/qa/pubgrub/live.py)
starts the [Rust executable](../../../../share/spack/qa/pubgrub/src/main.rs) with `--live`.
No clingo invocation is needed for the following solves:

```bash
. share/spack/setup-env.sh
qa=share/spack/qa/pubgrub
cargo build --manifest-path "$qa/Cargo.toml" --locked --release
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
cargo build --manifest-path "$qa/Cargo.toml" --locked --release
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
process teardown. `rust_and_ipc` subtracts time inside Python expansion callbacks from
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
cargo build --manifest-path "$qa/Cargo.toml" --locked --release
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

**Decision: keep clingo as the default.** At Spack `3fc29705cdd4` the
[adapter](../../../../share/spack/qa/pubgrub/live.py) is a QA program, not a
second implementation of the solver API. The 94-node match is good evidence
for on-demand recipe evaluation, not for unrestricted search. The program
chooses domains by root name, fixes many defaults and providers, and refuses
more than 4,096 assignments per key. The [Rust provider](../../../../share/spack/qa/pubgrub/src/main.rs)
prioritizes by name and tries the first allowed ID in domain order. Neither
searches all legal Spack choices nor proves the best policy score.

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

**Proposed configuration, not accepted yet:** add `solver` alongside `unify`
in [the defaults](../../../../etc/spack/defaults/base/concretizer.yaml):

```yaml
concretizer:
  solver: clingo
```

An opt-in environment would use:

```yaml
spack:
  concretizer:
    solver: pubgrub
  specs: [m4]
```

Add a string enum `clingo | pubgrub` to the [concretizer schema](../../spack/schema/concretizer.py).
It rejects unknown keys today. The [merged schema](../../spack/schema/merged.py)
already supplies this section to [environments and group overrides](../../spack/schema/env.py).
Read `context.config.get("concretizer:solver", "clingo")` **inside** the
active scope, including each group override; preserve site, user, environment
and command-line precedence. Test omission, both values, invalid values,
`spack -c concretizer:solver:pubgrub spec m4`, and switching back. Do not
resurrect `original` or introduce a second selector in `config.yaml`.

Ship the key with a working opt-in path, not as an ignored setting. Selecting
PubGrub must not change other defaults. Initially reject unsupported effective
settings with the offending path, value, reason and an explicit clingo retry
command. List any required opt-in overrides in the release documentation.
Never silently disable reuse, narrow a domain, switch engines or write a partial
lockfile. Changing engines alone must not invalidate existing concrete roots.

### What the configuration requires

This inventory covers all 13 current top-level options in the schema, including
ones absent from the defaults file. **Partial** means the QA model can express
some behavior; it does not mean the YAML setting is honored. **Shared** means
Spack already owns much of the behavior outside search. **Missing** means the
backend still needs the capability. All rows are required for full user-facing
parity unless explicitly identified as implementation-specific.

| Setting and shipped behavior | Today | Implementation and parity check |
| --- | --- | --- |
| `force` (normally off) | Shared | Keep [environment preparation](../../spack/environment/environment.py) in charge of clearing or retaining concrete roots. Test incremental additions, included environments, group `needs`, forced re-solves and unchanged lockfiles on failure. This is not `reuse: false`. |
| `unify: true` or `false` | Partial | Joint QA solve only. Reuse Spack's joint and separate dispatch, preserving concrete inputs, duplicates in the input list, order, worker configuration and UI events. Conflicting root pins must fail together but succeed separately. |
| `unify: when_possible` | Missing | Implement [rounds](../../spack/solver/when_possible.lp): maximize the number of jointly solved inputs per round, then apply policy; disable skipped inputs' conditions, offer solved closures for reuse, retry the remainder and require progress. A greedy split is not equivalent. |
| `reuse: true`, `false`, `dependencies` or mapping | Partial | Fresh QA builds plus a fixed toolchain only. Share [ReusableSpecsSelector](../../spack/solver/reuse.py) and the environment factory. Preserve `roots`, `include`, `exclude`, `from` (`local`, `buildcache`, `external`, `environment`), source overrides and environment `path`. Test installed, mirror and included-environment hashes, including exclusions and two builds of one version. |
| `duplicates.strategy: minimal`, `none`, `full`; `max_dupes` | Partial | One key per name approximates `none`. Extract [counter policy](../../spack/solver/input_analysis.py) before ASP emission. `minimal` needs eligible build tools, compilers and virtual limits, including `default` and per-name overrides. Experimental `full` derives bounds from link/run and build reachability, not simply the same limits. Test all three on the same graph. |
| `targets.granularity: microarchitectures` or `generic`; `host_compatible: true` or `false` | Partial | One host architecture. Share `candidate_targets`, apply target ranges, compiler support, package preferences and edge compatibility. Test generic-only, ancestor downgrade and a non-host target in the same family. |
| `os_compatible: {}` | Missing | Model directional target-to-source OS compatibility for compiler and artifact reuse. Check the reverse direction fails unless configured; apply [libc rules](../../spack/solver/libc_compatibility.lp) separately. |
| `compiler_mixing: true`, `false` or allow-list | Partial | One external GCC is not a mixing policy. Represent language-specific compiler edges, link/run restrictions and allowed exceptions across fresh and reused nodes. Test mixed C/C++/Fortran, runtime ABI and wrapper selection. |
| `externals.completion: default_variants` or `architecture_only` | Partial | Share [external parsing and completion](../../spack/externals_config.py), including implicit externals, modules, prefixes, IDs, declared dependencies and compiler attributes. Check both modes with missing variants and non-buildable packages. |
| `splice.explicit: []` | Missing | Share post-solve target matching, replacement hash resolution and `transitive` handling. Check virtual replacements, invalid hashes, build provenance and the existing warning when only the build spec satisfies the input. |
| `splice.automatic: false` | Missing | Opt-in ABI substitution changes the search space. Encode [eligibility and costs](../../spack/solver/splices.lp), then share [splice reconstruction](../../spack/solver/splicing.py). Test nested replacements and preserve original build graphs. Explicit splicing alone cannot implement it. |
| `timeout: 0`; `error_on_timeout: true` | Missing | Zero means unlimited. Define the solve interval for interleaved callbacks, use a monotonic deadline and interruptible child protocol. On expiry raise if requested or if no valid incumbent exists; otherwise warn and return the best validated incumbent, never a proof of optimality or unsatisfiability. The QA process watchdog is not this feature. |
| `static_analysis: false` | Missing | Reuse sound reachability and impossibility checks where useful. Test on/off for identical feasible choices and scores. Matching ASP fact counts or grounding behavior has no value; document any redundant optimization rather than silently accepting an unimplemented switch. |
| `concretization_cache.enable: true`, `url`, `entry_limit` | Missing | Share storage, location and pruning semantics (`0` disables pruning), not clingo's serialized answer. Namespace by backend, model and protocol version. Test cold/warm equivalence, invalidation, concurrent writers and safe misses on incompatible entries. |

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

**Parity worth requiring:** the same legal choices and policy optimum, stable
results on replay, exact hashes for pinned/reused or uniquely selected DAGs,
and compatible lockfiles, installs, views and diagnostics. Different equally
optimal DAGs require an explained tie and downstream checks, not automatic
acceptance. Do not reproduce ASP text, clingo's internal model count, search
order, raw statistics or exact diagnostic wording. Keep `spack solve --show=asp`
and raw clingo output clingo-only with an actionable error on PubGrub. Provide
solutions, named costs, timers, native statistics and rule traces without
fabricating ASP data.

### Delivery order and default-switch gates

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

**Performance and rollout.** Use two alternating pairs per case for exploratory
comparisons. Repeat the [100-root baseline](#large-solve-baseline-clingo-only)
with the original settings, including `minimal` success, serial-HDF5 failure
and `none` deprecation, then test shipped defaults and frozen large mirrors.
Measure through the final DAG or explanation, including discovery, bootstrap,
cache and peak memory. Report unsupported cases, timeouts and solution quality.
Apply the [existing performance gate](#measurements-and-decision-criteria);
also require no regression on expensive failures. Two samples are a screening
tool, not release evidence: review CI and opt-in workload results across hosts.
Only then change the shipped default and missing-key behavior together. Keep
`solver: clingo` as an explicit rollback, preserve existing lockfiles and
revert the default if correctness or operational regressions appear.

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

**P1.** The [offline encoder](../../../../share/spack/qa/pubgrub/encoding.py)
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

These checks establish feasibility for small acyclic fixtures, not global
optimization of live Spack recipes. Each bound starts a fresh Rust process,
and the number of reachable budget states can grow with the numerical bound.
Next, compare combined guards, slots and reuse against small clingo problems
with the same named criteria. Measure state growth and repeated work before
moving the encoding into live solves. General descendant absence, automatic
slot placement and Spack's full objective remain open.
