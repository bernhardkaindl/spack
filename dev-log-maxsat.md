# MaxSAT integration development log

Branch: `solver/first-pubgrub-PoC-for-Linux-gcc-only`. This log records
checkpoints on the integration branch. The [design](lib/spack/docs/design/pubgrub-solver.md)
has the earlier experiments and the [user guide](lib/spack/docs/build_settings.rst)
describes the opt-in boundary. Clingo remains the default. A retry is not a
native success. Any variant difference, including one on a dependency or
reused node, blocks release.

## 2026-12-30 - P3.31, integrated through `8d6986b0ca12`

* `5b69be2e718f`: bound recipe reads, configured compiler discovery and
  preferences to the injected context. Unified and partial builtin requests
  succeeded with the five context globals disabled; non-builtin requests
  still use clingo. Four focused live checks, 16 mock adapter tests and six
  MaxSAT core tests passed. The developer bootstrap could not solve for
  `python-venv`; the core tests used cached offline pytest with the bootstrap
  clingo module. Fixed a mypy annotation on compiler maps; mypy and Ruff passed
  on the production changes.
* `09b0f65cb34e`: integrated the [guarded clingo replay experiment](lib/spack/docs/solver/clingo-incremental.md).
  Three replay checks and three production diagnostic tests passed on
  clingo 5.5.0. The earlier 52.47 s fresh vs 29.83 s replayed MPI conflict
  used a known edit domain; it is not a cold-start comparison or a general
  solution for partial rounds. A separate chat is pursuing a selectable
  clingo 5.5.0 path. Work on 5.8.3 and 6.x is deferred.
* `8d6986b0ca12`: integrated fresh MPI and zlib virtual roots alongside
  named dependencies, using the request's provider policy. Seven of eight
  combined live tests passed initially. The provider-policy guard correctly
  rejected `mpi:prefer` earlier than the virtual-root guard. Updated the
  assertion to require that specific reason. All four affected retry and
  result-mapping checks passed on rerun. Mypy and Ruff passed.

### First integrated factory measurements

Linux/Ubuntu 24.04, Zen 2, Python 3.12.3, clingo 5.5.0, builtin
`9bf2c8fb3753`, `PYTHONHASHSEED=0`. Unified, minimal duplicates,
concretization cache off. Fresh Spack processes; elapsed time includes
startup and CPU includes waited-for children. Numbers below are seconds,
clingo / MaxSAT. Shared host; not a stable speedup estimate.

| HPC100 | Pairs | Process elapsed | API elapsed | Process tree CPU | Parity |
| --- | ---: | ---: | ---: | ---: | --- |
| Fresh, alternating order | 2 | 50.223 / 28.121 | 48.607 / 27.257 | 48.267 / 26.628 | 395 nodes, 3,102 edges, 1,876 variant values |
| Frozen installed inventory | 1 | 53.961 / 28.243 | 52.963 / 27.557 | 51.461 / 26.999 | 403 nodes, 3,160 edges, 1,935 variant values; 64 of 81 eligible hashes reused |

Both ordered 100-root graphs matched exactly in all three pairs with no
fallback. The fresh row is a median; the reuse row is one observation.
The first batch was interrupted before conflict results were written.
Do not count incomplete trials. Re-run those cases and retain the separate
`when_possible` Chai ambiguity as a blocker.

Reproduce with `python3 share/spack/qa/pubgrub/paired.py --factory
--duplicates minimal --case hpc-100 --pairs 2`. For the reuse check, add
`--reuse true --inventory FILE` and use one pair. Keep the snapshot and
raw JSON local.

### Conflict baseline and missing proof

* Resumed the frozen-inventory `serial-hdf5-100` case at `8d6986b0ca12`.
  Clingo / MaxSAT: 58.587 / 1.754 s elapsed, 56.990 / 1.745 s tree CPU
  in one pair. Both saw the same 81 eligible hashes and diagnosed the
  NetCDF-C MPI requirement. MaxSAT proved this before search; this is not
  an optimizer timing.
* Reproduced a gap with `libsplash~mpi netcdf-c+mpi`: neither root names
  HDF5 directly as an input. The restricted solve failed and retried
  clingo (36.31 s API, one observation). Clingo reported both conflicting
  `depends_on` edges. The proof routine also returned no evidence for
  `m4+sigsegv m4~sigsegv`. Both cases need direct regression coverage.

### Resumed P3.31 factory trials at `8d6986b0ca12`

Two alternating fresh pairs per row, same conditions as HPC100 above.
No retries. The Jupyter control matched all 101 ordered roots, 395 nodes,
3,102 edges and 1,876 variant values. This is unified, **not** the
ambiguous partial solve.

| Case | Process elapsed | API elapsed | Process tree CPU |
| --- | ---: | ---: | ---: |
| Serial HDF5 100 | 49.986 / 1.668 | 48.967 / 0.969 | 48.928 / 1.652 |
| Jupyter conflict 101 | 43.189 / 1.888 | 42.328 / 1.309 | 42.848 / 1.888 |
| Jupyter control 101 | 43.615 / 25.050 | 42.674 / 24.325 | 42.046 / 24.329 |

The conflict messages passed the P3.31 cause checks but identified one
input only through its first dependency edge. They fail P3.32's stricter
requirement that both requests be explicitly identified. Keep these
measurements separate from the new checks. The two-round `m4` Boolean
split and one independent `m4` solve also matched their reference DAGs.

## P3.32 - Conflicting requests for a shared dependency

The new regression reached the Rust worker before the change. The proof
now indexes constraints from every mandatory link/run path, including
zero-edge paths for direct requests. Six focused checks passed for
reversed input order, disjoint versions, opposite Booleans, transitive
conflicts, optional guards, historical parents and partial rounds.
Non-Boolean conflicts still retry clingo. Ruff and mypy passed.

The original two-root reproduction returned both required edges with
no worker or clingo retry (1.235 s API, one run). The proof-only HPC100
probe found no contradiction for the parallel control and found the
two expected causes for both serial-HDF5 and serial-libSplash twins.

The eight focused proof, factory evidence and process-failure tests
passed together. Fixed a Ruff line-length error in the evidence checker.
The new `--factory --duplicates minimal --case shared-hdf5 --case
shared-hdf5-100 --pairs 1` run checked both causal paths in both solvers,
not equality of diagnostic formatting. No clingo retries:

| Roots | Process elapsed | API elapsed | Process tree CPU |
| ---: | ---: | ---: | ---: |
| 2 | 21.096 / 2.218 | 20.009 / 1.274 | 19.375 / 1.905 |
| 100 | 51.677 / 2.440 | 50.533 / 1.691 | 48.550 / 2.286 |

Each row is one pair. These are mandatory-edge proof times, not Rust
optimizer times. Other unsatisfiable searches still need clingo.

### Disposable-store install check

Integrated `solver/p332-install-qa` through `f83f2cc69b21`. The
[branch log](dev-log-p332-install-qa.md) records the initial isolation
failures and fixes. One paired test passed on the integration branch
(37.633 s) with a temporary HOME, cache, stage, reports and stores.
Clingo and native MaxSAT agreed on the reloaded lockfile, fake installer
schedule, stored graphs, CLI `find` hashes, reinstall pruning and reuse
of m4 and libsigsegv. Both clingo solve paths were forbidden during
the MaxSAT run. Ruff and formatting passed. This verifies the new
installer in fake mode, not building or running installed software.

### Rechecking the stricter cause gate at `3ff9c6118d7b`

One fresh pair per row with the new explicit-input checks. No fallback.
The two conflict verdicts identified both requests and every required
edge. The compatible control still matched all 101 ordered inputs, 395
nodes, 3,102 edges and 1,876 variant values.

| Case | Process elapsed | API elapsed | Process tree CPU |
| --- | ---: | ---: | ---: |
| Serial HDF5 100 | 47.547 / 2.397 | 46.466 / 1.630 | 46.551 / 2.347 |
| Jupyter conflict 101 | 46.775 / 2.254 | 45.878 / 1.618 | 45.788 / 2.240 |
| Jupyter control 101 | 43.101 / 23.128 | 42.169 / 22.466 | 42.458 / 22.907 |

### Virtual dependency preferences

Integrated `solver/p332-provider-policy` through `4f12f97a3734`. See
the [branch log](dev-log-p332-provider-policy.md) for the initial retries
and soft-cost model. Nine combined live tests passed (99.598 s), including
exact clingo graph parity with fallback forbidden for zlib, zlib-ng,
MPICH and Open MPI, the real blocked-zlib retry, virtual-root guards,
partial rounds and mandatory conflicts. All 16 mock adapter tests passed.
Ruff and adapter mypy passed. Only a single fresh consumer with an
unambiguous, zero-penalty provider qualifies; a failed preference is
not evidence of UNSAT.

### Fresh root compiler flags

At `c5b3961ae276` the factory retried the unmodified two-root request
with `compiler flags: m4`. A clingo 5.5.0 probe showed that a repeated
`-O2` moves to its last position, an option and its argument are one
token and the group retains the original text. A separate `==` probe
propagated from readline to ncurses; this is not a local flag.

Use the shared flag ordering on literal groups and put the ordered flags
on fresh candidates before evaluating recipes. The m4/GCC and zlib-ng
pair matched the ordered root hashes and all per-node flags, provenance,
groups and variants. An independent `zlib-ng cflags="-O3 -g" %llvm@18`
probe matched clingo's hash and flags with Clang 18.1.3 without retry.
The guard probe rejected a duplicated gmake build slot as intended.

Seven focused live tests passed initially. Fixed one long test line with
Ruff and added duplicate-tool, virtual and explicit dependency controls.
Eight live checks passed in 87.694 s and 11 offline core checks passed
in 5.20 s. Targeted Ruff, formatting, whitespace and mypy checks passed.
Propagating, partial, repeated-root, non-host artifact and spliced cases
remain on clingo; see [compiler scope](lib/spack/docs/solver/maxsat-compiler-preferences.md).

### Explicit splices across partial rounds

Previously every partial request with an explicit splice retried clingo
before search. With two m4 versions, clingo built the first against
libsigsegv 2.16, deployed 2.15 and reused 2.15 for the second build.
The ordinary native control used 2.16 twice. Now the next native round
consumes the previous validated deployment. The factory recorder also
tracks that offered inventory instead of pre-splice candidates.

The first test assumed the second root would not be marked spliced. It
failed for intransitive replacement. Both solvers in fact mark it spliced
again and produce the same deployment and build hashes. The corrected
test compares both complete graphs and confirms the second **build**
already used the replacement. A foreign-platform replacement caused
the expected atomic retry without staged results or statistics.

Four rollback, propagation and split checks passed, plus three live
splice/reuse checks (both splice modes). All 14 targeted offline core
tests passed. Fixed a long assertion; targeted Ruff, formatting, mypy
and whitespace checks passed. The editor signature check timed out;
the existing inventory callers were checked in source and by execution.

One fresh pair each, `--factory --duplicates minimal --unify when_possible`.
Both rounds matched ordered inputs, graphs, variants and reuse, no retry:

| Case | Process elapsed | API elapsed | Process tree CPU | Round 2 reuse |
| --- | ---: | ---: | ---: | ---: |
| `rounds-variants` | 35.745 / 1.864 | 34.703 / 1.127 | 31.206 / 1.847 | 3 of 5 |
| `rounds-split` | 35.452 / 4.085 | 34.531 / 3.195 | 33.601 / 3.422 | 8 of 60 |

## P3.33 - Offline source installation and integration recheck

Integrated `solver/p333-offline-build` through `e19f2f3a31f5`. See the
[branch log](dev-log-p333-offline-build.md) for the prerequisites and
isolation checks. Ran `python3 -IB share/spack/qa/pubgrub/check_offline_build.py
--build` on the combined tree. The clingo 5.5.0 and native MaxSAT graphs
matched. The network-denied child built the native GNU Make 4.4.1 result
from verified cached sources, reopened the private database and ran a
Makefile with the installed executable. This checks one real source build,
not general installer coverage.

The first combined live test invocation was interrupted; all 12 selected
tests passed on rerun (174.394 s), covering splices, late rollback, compiler
flags, provider preferences, conflict proofs and factory evidence. Targeted
Ruff, formatting, mypy and whitespace checks passed. Repeated the two
`when_possible` factory pairs at `7d7965c5c0d8` with the QA additions
staged. Both matched the reference without retry. One pair each, seconds
clingo / MaxSAT, not a speedup estimate:

| Case | Process elapsed | API elapsed | Process tree CPU |
| --- | ---: | ---: | ---: |
| `rounds-variants` | 29.609 / 1.749 | 28.714 / 1.093 | 29.162 / 1.744 |
| `rounds-split` | 32.167 / 2.978 | 31.304 / 2.315 | 31.670 / 2.930 |

## P3.34 - Three solver choices in the same checkout

The 100-root incremental timings below predate the tie guard. See
[P3.37](dev-log-p337-incremental-scale.md) for current eligibility.

Integrated `solver/p332-incremental` through `b350fd16a5f0`. Clingo
is still the default. The [separate chat's log](dev-log-p332-incremental.md)
records the 5.5.0 LEGACY HPC100 A/B/A/B/A experiment: 208.600 s vs
86.138 s summed request wall time, one correlated sequence, not five
independent trials. The two MPI conflicts matched the exact messages;
the three successes matched 395 nodes, 3,102 edges and 1,876 variant
entries. Only the opt-in edit session retains a control between calls.

On the merged tree, 51 focused pytest cases passed (26.74 s), including
cache, timeout, rollback, contexts, partial rounds and error reports.
All four incremental QA tests and seven MaxSAT live tests passed. The
mock `spack solve --timers` HDF5 sequence had one ground and routes
`initial/reuse/reuse`. Ruff and formatting passed on seven Python files
and mypy on the five Spack files.

Exercised all three selected factories in one process against builtin
`m4+sigsegv`, `m4~sigsegv`, `m4+sigsegv`, one instance per backend, no
answer cache, bootstrapping or ordinary artifact reuse. All nine requests
matched on ordered hashes, typed edges and variants (9/8/9 nodes, 29/23/29
edges, 26/25/26 entries). The two clingo cost vectors matched per request;
the native counters were 0/0/0 and 0/1/2. The MaxSAT runs had worker IPC
and clingo retry forbidden. Single-process API wall seconds in test order:

| Solver | A | B | Restore A |
| --- | ---: | ---: | ---: |
| `clingo` | 10.306 | 10.084 | 10.183 |
| `clingo-incremental` | 10.183 | 2.209 | 2.186 |
| `maxsat` | 0.060 | 0.047 | 0.084 |

This tests coexistence, **not** a fair speed comparison. Later solvers
benefited from warm Python metadata. The clingo experiment still needs
a retained process and does not carry solver state across partial rounds.

### P3.34 - External compiler variant regression

`m4 %gcc` and `zlib-ng %llvm` with two C slots reproduced a blocker:
MaxSAT used Clang 20.1.2 (`+flang`), stock used 18.1.3 (`~flang`).
The two new regression cases failed before the fix, including a separate
synthetic GCC `+lto` control. This was not an arbitrary version tie.
The non-root variant penalties are 8 and 6; the version weights 33 and
38 are lower priority. Score host compilers with the concrete-node
objectives, including distro versions not declared in the recipe.

Six live tests passed in 172.121 s, including compiler filtering, partial
rounds, mixed clients, LLVM's library role and GCC runtime matching.
The no-retry two-slot round now matches both stock root hashes (`5gxbsef`,
`gywqqb2`); `architecture_only` also matched on `zlib-ng %llvm` (`avo2hj4`,
five compiler variants). Single-slot partial coverage still needs a fix.

Ruff lint, formatting of touched code, whitespace and targeted mypy 1.20.2
with `--follow-imports=silent` passed. Broad import checking reports an
unrelated error in `environment/list.py` with 1.20.2 or four in
`requirements.py` and `environment.py` with 2.5.0. The live driver has
pre-existing formatting differences outside the edits. Pylance timed out;
the checks above used the Spack runtime and locally cached tools.

### P3.34 - Fixed-version Boolean edits

Integrated `solver/p334-incremental-edits` through `3d3fb12f83a2`. The
[5.5.0 chat log](dev-log-p334-incremental-edits.md) reports all five real
m4 outcomes equal to stock, including ordered graphs, variants and all 37
costs. Two edits used the retained control; a version change did not.
Identical uncached requests no longer count as Boolean edits.

On the combined branch four independent QA checks passed in 4.981 s and
24 focused incremental, MaxSAT, result-contract and error tests passed
in 20.52 s. The system Python lacked pytest and an isolated run initially
found the local clingo source directory instead of the extension. The
passing run used cached pytest 8.4.2 and xdist 3.9.0 via offline uv with
the existing bootstrap clingo 5.5.0 site-packages on `PYTHONPATH`. Ruff,
formatting, targeted mypy and whitespace checks passed. No change to the
default solver or incremental eligibility for partial rounds.

### P3.34 - Partial compiler slot capacity

Three new subcases failed before the change. With `m4 %gcc` and
`zlib-ng %llvm`, one C slot (or one C++ slot with the inputs reversed)
incorrectly admitted both in one native round. With `duplicates: none`,
`m4` and `zlib-ng %llvm` produced an unalignable graph: the unpinned
clients did not follow Clang.

Model a shared family choice per language in the restricted partial
search, not just in post-validation. Check active compiler hashes rather
than charging historical build-only edges. Both limits now select
`zlib-ng` (`2rektku`) first, then `m4` (`phoaxgx`) with the same
Clang-built `gmake` (`sekgpqc`) reused under a fresh GCC client. The
unpinned control matches in one round. No fallback on these comparisons;
the tests check input mapping, typed variants and full ordered hashes.
An `llvm: 1` cap on simultaneous compiler/library roles is an explicit
refusal, **not** native support.

Seven live tests passed in 160.320 s, including competing families,
dual LLVM roles, partial reuse and late rollback. The intentional worker
failure exercised the retry test. Ruff lint, formatting of the adapter
and edited QA ranges, targeted mypy and whitespace checks passed.

## P3.35 - Measuring and reducing the cost of conflict explanations

Integrated the [diagnostic branch](dev-log-p335-diagnostic-qa.md) through
`142a7af3c24b`. On legacy clingo 5.5.0 the secondary error program can
omit package facts whose nested functors cannot match its rules. Inspect
the actual rules and keep the complete input for unrecognized syntax,
small models or other bindings. The primary search and model are unchanged.

Repeated `python3 -IB share/spack/qa/check_clingo_diagnostics.py` with
the mock matrix and separately with `--builtin`. Six forced mock
projections matched exactly but cost more CPU; production bypasses these
small inputs. On one fresh `hdf5~mpi netcdf-c+mpi` model, the production
gate reduced the secondary input from 249,464 to 149,213 atoms. Every
ordered output matched: 2 errors, 19,880 reasons and 1,059 causal edges,
including the formatted text, output streams and exception details.

Four alternating full/projected CPU pairs in seconds: 1.056/0.789,
0.907/0.751, 0.990/0.755 and 1.014/0.908. Median paired saving **20.4%**
for explanation only, including filtering, versus 16.5% in the branch
run. These are replays of one model, not independent solve timings.
Also passed 47 focused error and incremental tests (15.85 s), Ruff,
formatting, targeted mypy and whitespace checks.

### Configuration coverage

Integrated the [settings matrix](lib/spack/docs/solver/maxsat-settings.md)
from `a1ebb9bc5fea` and reconciled it with the new compiler tests. The
[branch audit](dev-log-p335-settings.md) checked all 14 top-level schema
properties, nested keys, links and test references. This is not a claim
that all combinations have been solved. In particular, loaded compiler
inventories, previously spliced artifacts and clingo bootstrap in
independent environment solves need separate handling. Static analysis
and answer caching are performance work, not evidence of wrong variants.

### Two Boolean edits on a single clingo root

Integrated [the 5.5.0 track](dev-log-p335-incremental-multi.md) through
`ee5b63f6d96b`. Both flags must qualify. The reason and effect describe
the whole literal; each flag's constraints follow its own value. Names,
versions and the remainder of the grounded program must stay fixed.
Stock clingo remains the default and partial rounds still use fresh solves.

The separate chat checked all four combinations, native guard assignments,
rollback and the 80-guard ceiling. One uncached real zlib A/B/A sequence
matched stock on all costs, hashes, edges and variants: 35.580 s summed
stock vs 17.280 s selected, one grounding and calls 0/1/2. This measures a
retained process, not three independent fresh solves. On the merged tree,
72 focused incremental, MaxSAT, error and contract tests passed in 38.04 s;
four factory QA checks passed in 4.976 s. Ruff, formatting, targeted mypy
and whitespace checks passed.

### Mandatory single-valued conflicts

Stock 5.5.0 rejected `ncurses abi=5` vs `abi=6`, `hdf5+cxx cxxstd=11`
vs `cxxstd=17`, and `cuda@11.3` vs `ncurses abi=6`. All three new live
checks entered search before this change. The unified factory now proves
these conflicts without the worker or a clingo retry. Check both requested
values against one applicable exclusive recipe definition and rule out
historical candidates that can satisfy both. An abstract spec intersection
alone does not know the variant's arity.

Five live tests passed in 5.508 s. Negative controls cover unpinned guards,
unlisted or multiple values, wildcards, ambiguous definitions, custom
validators, partial rounds and a formerly multi-valued ABI. Stock combined
FFTW `precision=float` and `precision=double` into one node (`ibodm2e`).
One uncached CUDA comparison with minimal duplicates and no reuse gave the
same ABI cause: 16.641 s stock and 1.063 s native API wall. These two
processes overlapped; this is a functional sample, not a speed estimate.
Ruff, scoped formatting, Python compilation, targeted mypy and whitespace
checks passed. Pylance requests timed out.

### Reuse source validation

`reuse: {from: [{}]}` passed the shared schema but raised `KeyError:
'type'` during solver construction. Require `type` on each listed source
before constructing the selector. The CLI now rejects the input as a
configuration error. Seven configuration and reuse tests passed in 4.73 s,
including standalone and environment schema rejection and existing local,
buildcache and filter cases. Ruff, formatting, targeted mypy and whitespace
checks passed. The default source list is unchanged.

### Restricted conflict retry control

An additional live test still expected the newly proved ncurses ABI
conflict to retry. It failed with the correct native exception. Changed
the control to the incompatible **exact** FFTW sets `precision:=float`
and `precision:=double`: stock rejects both extra values, unlike the
additive requests above. Six conflict tests passed in 7.430 s, including
the restricted-domain reason, original retry inputs and no redundant
PubGrub replay. Ruff and whitespace checks passed.

### Serial independent MaxSAT solves

Integrated [the isolated bootstrap checks](dev-log-p335-independent-qa.md)
through `207fcd7c2346`. With no importable clingo module the agent verified
12 live cases, including native solves, missing and lost workers, disabled
bootstrap, and the parent preparing the binding for real pools. Two tasks
can start two workers even with `jobs=1`. Only the in-process MaxSAT path
defers loading clingo until a retry.

On the combined tree 19 independent, progress and MaxSAT tests passed in
8.09 s with one Python 3.12 multi-threaded fork warning in the existing
parallel test. Ruff, formatting, targeted mypy and whitespace checks passed.

### Hash-pinned roots

Both new live tests failed before the change: unnamed `/hash` and named
`libsigsegv@2.15/hash` never reached the native solver. Resolve standalone
root hashes with the injected lookup context and handle them as retained
roots, including under `reuse: false`. Like stock, both unified and partial
results use the **resolved** spec as the mapping key. Keep the original
request objects on both retry paths. Dependency hashes still require ASP.

Six live checks passed in 47.545 s, including lookup from private external
configuration, invalid and ambiguous hashes, full graph parity and shared
dependency identity, an environment pin and intentional late worker failure.
The external libsigsegv (`d2vy2od`) and new m4 (`pagrtt4`) matched stock
without retry. The read-only local store control also mapped the anonymous
pin to `sfb3i4e` beside `ydjvsjx`. Seventeen focused pytest cases passed
in 9.81 s, as did Ruff, scoped formatting, targeted mypy and whitespace.

### Reuse of saved spliced deployments

Integrated [the saved-splice fix](dev-log-p335-reuse-splices.md) through
`c1d8bbcde330`. Before the fix both selectors offered a deployed
`grep+pcre` with `pcre2+jit`, but MaxSAT silently returned fresh
`grep~pcre`. This was a variant regression. Reuse the deployed DAG and
keep the original build as provenance only. With dependency-only reuse
or the replacement excluded by source filters, both solvers chose fresh
`grep~pcre` instead.

The isolated branch passed five live checks. On the merged tree, four
saved-deployment, partial splice, rollback and hash-root tests passed in
151.304 s. The comparisons check deployed and build hashes, typed graphs,
selected inventories and input immutability. Ruff, adapter formatting,
targeted mypy and whitespace checks passed. No automatic splice selection.

## P3.36 - Compiler versions and runtime scope

The old partial test checked two GCC versions but not their graphs. Both
new graph comparisons failed before the fix: the second `zlib-ng` and
`m4` were rebuilding tools instead of reusing the previous round's
GCC 14 builds. A single global runtime bound was more restrictive than
stock's `runtime_bound_in_set`.

Check a reused node's lower bound along the selected root and sibling
build paths. Removing the global bound fixed `zlib-ng` alone. For `m4`
the build-plus-link edge to `libsigsegv` puts that dependency in **both**
sets. Allowing the existing GCC/Clang choices on encountering a bound
conflict recovered stock's Clang-built `libsigsegv` (`xkof2fb`) alongside
reused GCC 14 tools and fresh GCC 12 `m4`.

GCC 12.4.0 and 14.2.0, minimal duplicates, installed reuse and answer
cache off, legacy 5.5.0, `PYTHONHASHSEED=0`. Ordered hashes now match
`mqegxjy` / `y34pg2e` and `5gxbsef` / `jqytvco`. Five live checks passed
in 221.826 s with no retry on the compiler comparisons; seven targeted
stock runtime tests passed in 2.41 s. Ruff, scoped formatting, targeted
mypy and whitespace checks passed. This fixes repeated requests for the
**same** root, not the two distinct clients needing different releases
in one round.

### Guarding tied incremental clingo optima

Integrated [the clingo 5.5.0 branch](dev-log-p336-incremental-ties.md)
through `cb8f02b66b0d`. Two guarded `mpileaks` sequences changed `shared`
and `static` despite identical costs. One differed even on the **initial**
grounding. The selected solver now uses fresh ASP for emitted multi-member
`one_of` groups, including configured conflicts. A new cache namespace
prevents earlier guarded answers from bypassing that check.

The two original three-shot reproductions matched on the isolated
branch. The combined tree passed 43 focused tests in 44.74 s and four
independent QA checks in 5.226 s, including the expected FFTW diagnostics.
Ruff, formatting, targeted mypy and whitespace checks passed. This
guard does not establish uniqueness for other ties. Neither the default
solver nor the `when_possible` path changed.

### Two required compiler releases in one solve

Previously `m4 %gcc@12` and `zlib-ng %gcc@14` needed clingo or got split
despite the two available compiler slots. Reserve slots only when the
fresh requests uniquely identify both installations. Route each build
through its allowed slot and cut paths that propagate an older GCC upper
bound to a newer link/run client. Build-only tools can use the newer GCC.
The single runtime matches it. Clang has no such link/run bound.

The extended version and same-client partial tests passed in 150.772 s.
After adding reversed pins and checking full ordered hashes in the shared
compiler helper, four live tests passed in 237.831 s (GCC 12.4.0/14.2.0,
Clang 18.1.3/20.1.2, clingo 5.5.0 LEGACY, `PYTHONHASHSEED=0`, cache and
installed reuse off). No retry on the unified, partial, mixed-family or
unpinned `libsigsegv` parity cases. The cap and forced-deferral checks
verified intact inputs on retry, not native success. Ruff, scoped format,
targeted mypy and whitespace passed. Pylance timed out.

Separate blocker reproduced on this tree: with `packages:gcc:prefer:
["@15"]` and `reuse: false`, either an injected selector or a temporary
store containing a non-external GCC 15.2.0 linked to the host glibc made
stock select `qcnxttz` for `zlib-ng` (`pssepq6`). Native silently chose
the configured GCC 14.2.0 `3ps6rc5` (`mqegxjy`). No compiler was built
or installed on the host. This remains a parity failure.

## P3.37 - Incremental clingo scale preflight

Integrated [the 5.5.0 preflight](dev-log-p337-incremental-scale.md)
through `8920f7113ae3`. Both 100-root MPI inputs produced the same
ordered requests, ASP and rules as stock. Five multi-member `one_of`
groups each forced a fresh control. The preflight stopped before loading
and grounding: **no new solve or timing**, and the historical speedup
does not describe the guarded backend. Keep the guard while a separate
QA investigation checks whether observable optima can be proven unique.

### Same-version compiler variant ties

Integrated [the external compiler comparisons](dev-log-p336-compiler-tie-qa.md)
through `7289b7770c28`. Fixed the demonstrated selection of different
GCC Boolean values at equal cost. The factory retries on ambiguous
variants; hard pins and unequal penalties still run natively. Four
integrated live checks passed in 318.276 s, including the two-release
and repeated-root cases. Ruff, scoped formatting, Python compilation,
targeted mypy and whitespace passed.

Two additional factory probes exposed distinct blockers:

* Same version **and variants**, different external prefixes: reversing
  the entries changed the native `gmake~guile %gcc` root between `chqtasg`
  and `vzp5kbd` while stock chose `vzp5kbd` both times. Prefixes were
  temporary; the example hashes depend on the directory.
* `m4 %llvm@18` plus unpinned `zlib-ng` yielded 11 nodes instead of
  stock's 9. The reverse client assignment also differed. For
  `zlib-ng %llvm@18` plus `py-llvmlite`, both graphs had 61 nodes, but
  native had 1 Clang and 46 GCC client edges vs stock's 46 and 1.
  All were accepted without retry. Counts alone would miss this.

## P3.38 - Environment parity

Integrated [forced re-concretization](dev-log-p336-force-qa.md) through
`92b5d8bed630` and [environment path filters](dev-log-p338-reuse-path.md)
through `5edd42069694`. Three combined tests passed in 146.224 s on
clingo 5.5.0 LEGACY with fallback forbidden. The API and CLI agreed on
retaining or replacing locked M4; an unsatisfiable `--force` left the
lock byte-identical. An explicitly empty source exclusion superseded
the global filter, and excluding the artifact restored `+sigsegv`
without changing the source environment. Ruff, scoped formatting,
compilation and whitespace passed. No production change needed.

### Compiler identity also includes the installation

Both orders of the new equal-variant, different-prefix GCC test failed
on `01fbc786e7b1`: each returned a native answer instead of identifying
the ambiguity. Compare hashes, not only variant maps, when finding peers
for the same-version guard. Preserve the active clients' constraints and
priority comparisons. Three combined checks passed in 102.915 s.
Both prefix orders retry once with the original request for unified and
partial solves. The mocked retries test routing, not stock solve time.
Distinct-price cases and disambiguating variant pins remain native.
Ruff, scoped formatting, targeted mypy and whitespace passed.

### Target domains with reusable dependencies

Integrated [target and reuse QA](dev-log-p338-target-qa.md) through
`3458023fe952`. The previous restricted domain chose `libsigsegv@2.15`
for `m4+sigsegv` despite an eligible 2.16 Haswell artifact. A satisfiable
problem never reached the conflict-triggered target expansion. Expand
when no initial consumer target can use a matching non-build dependency.
Generic mode still selects 2.15; microarchitecture mode now selects 2.16.

Four combined live checks passed in 173.140 s, including both reuse
comparisons with full graphs and fallback forbidden, target domains,
shared refinement and Linux libc compatibility. Whitespace checks passed.
The extra domain restart and 69 worker rounds in the isolated Haswell
case are correctness evidence only, not a speedup.

### Observable optimum experiment on clingo 5.5.0

Integrated [the QA-only proof](dev-log-p338-incremental-proof.md) through
`5da1f0059b85`. All four integrated mock checks passed in 4.087 s
(including the expected conflicting zlib diagnostics). Ruff, format
and whitespace checks passed. The proof rejected both known variant
ties even with the virtual MPI version fixed. Proving one assignment
unique required exhausting the remaining search, not just observing
two matching models. The isolated M4 edit stream matched in 38.219 s
stock vs 18.037 s with QA instrumentation, one sequence only. No
production eligibility change or HPC100 replay measurement.

## P3.39 - Unpinned C/C++ clients and LLVM roles

Five assertions failed on `24f406215469`. Minimal duplicates, reversed
partial inputs and a three-pin majority produced different graphs;
`duplicates: none` retried unnecessarily. The 61-node LLVM library
case even changed `binutils` variants (`%gcc+binutils` on LLVM). The
old release-inventory comparison missed that regression.

Let fresh candidates choose the active C/C++ family when GCC and Clang
compete. Share each language slot, charge a build set once per parent
and reject incompatible tools within it. A single parent cannot have
two different direct LLVM dependencies. As in ASP, Clang building LLVM
itself does not pay an extra duplicate penalty. A global Clang default
did not solve the library case; allowing two providers without pricing
build sets and the LLVM self-build still picked the wrong graph.

`m4 %llvm@18` and `zlib-ng` now match `wy6dqur` and `2rektku`. The
`zlib-ng %llvm@18`, `py-llvmlite` pair matches `2rektku`, `fzml2cv`
with 46 Clang clients and only the binding on GCC. Adding
`libsigsegv %llvm@18` to the competing `m4 %gcc`, `zlib-ng %llvm@18`
pair correctly switches the common build tools to Clang.

Clingo 5.5.0 LEGACY, `PYTHONHASHSEED=0`, installed reuse and answer
cache off. Three live checks passed in 77.732 s, seven adjacent checks
in 434.683 s (including partial reuse, two releases, mixing exceptions
and late guards), eight focused pytest cases in 4.52 s. The two new
graph comparisons passed again in 69.796 s. Native comparisons forbid
fallback and check ordered DAG hashes and typed variants. Ruff, scoped
format, Python compilation, whitespace and targeted mypy 1.20.2 passed.
Optional `--check-untyped-defs` has 55 diagnostics versus 56 on the
committed baseline. Pylance timed out. No general compiler parity claim.

### Installed compiler inventory and partial rounds

Integrated [the inventory guard](dev-log-p339-inventory.md) through
`d8ac3ba8e50b`. Both paths that silently selected GCC 14 instead of the
eligible non-external GCC 15 now retry with the original inputs, even
with reuse disabled. A compiler offered only by the previous deployment
causes a full retry without yielding that first native round. An ordinary
historical build edge alone does not make a compiler available at the
start. Library-only LLVM and filtered host externals still run natively.

Six combined live tests passed in 173.430 s on clingo 5.5.0 LEGACY,
including the shared-family regression. Ruff, changed-range formatting,
Python compilation, targeted mypy and whitespace checks passed. This
closes the observed wrong answers by delegation, not by implementing
native installed compiler closures.

### Virtual versions in clingo's successful results

Integrated [the 5.5.0 success probe](dev-log-p339-incremental-observables.md)
through `35a7b069066e`. Two raw MPI witnesses on one grounded control
gave identical concrete output. Ignoring just the verified virtual version
and satisfied range in the QA blocking clause still rejected actual
provider and variant ties. Eight integrated mock checks passed in 7.177 s
with expected zlib and mpileaks diagnostics. Ruff, formatting and
whitespace passed. This is a second search after stock, not a performance
comparison or a change to incremental solver eligibility.

## P3.40 - Large factory replay

At `b33a33da41f5`, ran two fresh-process pairs per case, reversing
backend order for the second pair. Linux Ubuntu 24.04 Zen 2, Python
3.12.3, clingo 5.5.0 LEGACY, builtin recipes `9bf2c8fb3753`, hash
seed 0, minimal duplicates, unified inputs and answer cache disabled.
The host was shared and other tests ran concurrently. Times below are
process wall seconds, including startup; each cell lists both samples
in pair order, clingo / MaxSAT.

| Workload | clingo | MaxSAT | Evidence |
| --- | --- | --- | --- |
| Fresh HPC100 | 34.656, 33.795 | 18.377, 19.193 | 395 nodes, 3,102 edges, 1,876 variants |
| Serial HDF5 conflict 100 | 36.823, 36.663 | 1.572, 1.558 | Both requests and conflicting MPI edge |
| Shared HDF5 conflict 100 | 36.777, 36.192 | 1.517, 1.524 | Both mandatory dependency paths |
| JupyterLab control 101 | 34.937, 33.948 | 21.321, 19.390 | 395 nodes, 3,102 edges, 1,876 variants |
| JupyterLab conflict 101 | 36.215, 36.511 | 1.673, 1.607 | Both requests and transitive conflict path |
| Frozen reuse HPC100 | 37.933, 39.107 | 20.722, 21.634 | 403 nodes, 3,160 edges, 1,935 variants; 64 reused |
| Frozen reuse serial HDF5 100 | 42.521, 45.071 | 1.954, 2.168 | Same 81 eligible hashes and conflicting MPI edge |

All successful pairs had identical ordered root hashes, complete node
payloads, typed edges, variant values and reuse decisions; all conflict
pairs had the same checked causes. No MaxSAT run retried clingo. These
conflicts are proved by mandatory-edge analysis before worker startup,
not expensive native UNSAT searches. The frozen inventory had 92 records
and SHA-256 `087cac8b2f36ef02ed31098c0a18d72eca73e2eabe5097b33d5596d7311403ff`.
The 120-second search timeout was enabled. This is exploratory evidence,
not proof of general parity or performance under shipped defaults: reuse
was explicitly controlled and answer caching was disabled. Parent RSS
and sampled worker RSS were recorded separately, not as simultaneous
process-tree peak memory.

The original comparison accepted a changed external/build marker under
the same hash and crashed on a missing transitive node. The strengthened
QA gate checks the complete reachable closure and compares package,
version, target, external status, typed variants and edges. The new
external-marker regression failed before that change. Five focused QA
checks passed, as did Ruff, scoped formatting, compilation, targeted
mypy and whitespace. Pylance was unavailable. Replayed all 14 recorded
pairs and earlier independent, partial and reuse records through the
stricter gate; the reported agreements remain unchanged.

### Exact multi-valued conflicts

Two incompatible exact FFTW precision sets, and an exact FFTW precision
opposed by libemos's mandatory additive constraint, both reached clingo
after restricted MaxSAT returned no solution. Stock diagnosed the extra
`float`. This is correct fallback, not a parity blocker. The proposed
additional proof and its required controls are deferred in
[maxsat-exact-conflicts.md](lib/spack/docs/solver/maxsat-exact-conflicts.md).

### Search-based failure control

On `b33a33da41f5`, replayed `fftw+mpi precision:=quad` in four fresh
processes, ordered clingo / MaxSAT / MaxSAT / clingo. All four produced
the identical complete clingo diagnostic, including the recipe conflict
and its causes. API wall times were 13.274 / 13.168 / 12.865 / 13.165 s.
Both MaxSAT attempts first failed in restricted domains and retried
clingo, so this is **not a native comparison or speedup**. The stock
search reported 1,627 choices and 45 conflicts in each run. This single
root does not replace a large search-intensive UNSAT benchmark.

### JupyterLab partial-round fallback

One fresh-process pair on the previously divergent 101-root conflict,
`unify: when_possible`, minimal duplicates, reuse and answer cache off:
stock took 67.975 s process wall and the MaxSAT factory took 69.172 s.
The MaxSAT factory explicitly retried clingo for the ambiguous
Axom/Umpire/Chai variant choice. Both returned two rounds covering
100 and 1 input, with identical ordered coverage, complete graphs,
eligible inventory and reuse decisions (117 hashes reused in round 2).
The strict gate correctly marked this **not a native comparison**.
One pair is not a performance estimate; native tie handling remains
an integration blocker for this workload.

### Guarded clingo edits with per-shot certificates

Integrated [P340 QA](dev-log-p340-incremental-guarded-proof.md) through
`5b5c313327fc`. The bounded success-only probe accepted mock A/B/A and
one builtin MPI A/B sequence without a preceding stock solve on its
control; independent stock results matched. Ties, errors, interrupted
proofs and late callbacks discard the session. On the integration tree,
all 13 guarded and optimum tests passed in 14.567 s, including the
expected zlib and mpileaks error diagnostics. Ruff, formatting, Python
compilation and whitespace checks passed.

The reported builtin pair is one observation, not a speedup estimate.
Python acceptance deadlines cannot interrupt native work. The separate
P341 investigation will test a killable worker and fresh-stock recovery.
Production eligibility and the default solver remain unchanged.

## P3.41 - Factory policy checks

The P340 settings worktree had an uncommitted test and no published tip.
Ran that probe against the integration factory: one test passed in
75.657 s, exercising real clingo retries for automatic splicing and
`duplicates: full` in both unified and partial mode. Kept the worktree
intact. The integrated regression intercepts the retry instead of paying
for four ASP runs. It checks the reason, preflight before native setup,
original inputs and a one-shot test dependency selector.

With `packages:zlib-api:require: [zlib]`, `libpng` gave identical hashes,
full node payloads and reuse choices through both factories with static
analysis on and off. No native retry. This checks the result, not that
MaxSAT implements ASP's graph pruning. Together with the existing guard
test, three checks passed in 32.644 s (clingo 5.5.0 LEGACY, hash seed 0).
Ruff, scoped formatting, compilation and whitespace passed. The Pylance
syntax request timed out. No solver behavior changed.

### Stock answer-cache isolation

Integrated [the private-cache check](dev-log-p341-cache-qa.md) through
`c7d8cfcbe3a2`. Native M4 solves did not touch stock answers. An ASP
output retry hit the existing entry, missed after the variant changed
and hit the original entry on restore. Both graphs matched stock.
The cache test and settings retry passed together in 36.228 s. Ruff,
scoped formatting, compilation, targeted mypy and whitespace passed.
This covers unified solves, not concurrency or a native answer cache.

### Guarded clingo worker recovery

Integrated [P341 Linux QA](dev-log-p341-incremental-worker.md) through
`79dffe4c5469`. On the merged tree all 22 `check_clingo_*.py` tests
passed in 23.168 s (private mock configuration, external GCC 13.3.0,
bootstrap disabled, clingo 5.5.0 LEGACY, hash seed 0). The tests cover
reaping a stalled callback and using only the remaining deadline to
recover an exact diagnosis on a new stock control. Expected conflict
messages appeared. Ruff, formatting, compilation and whitespace passed.

The isolated mock sequence took 2.852 s versus 2.502 s stock including
recovery. This is **not** a production speedup. Check the complete
builtin reply against the packet limit before scaling. No change to
the factory, the multi-member `one_of` exclusion or the default.

## P3.42 - Live diagnosis and native replay

Added [progress and opt-in input capture](lib/spack/docs/developer_guide.rst#tracing-and-replaying-slow-solves)
to `spack solve`. Verified on Linux, Python 3.12.3, clingo 5.5.0 LEGACY,
seed 0. In the private mock configuration the recorded HDF5 A/B/A calls
0/1/2 replayed all three cost vectors. Deleting assignments was rejected.
The FFTW / Quantum ESPRESSO conflict reproduced both the primary cost
and the complete ordered diagnostic symbols after replaying 1,621 facts.
The six incremental QA checks passed in 2.746 s.

Eighteen focused CLI and solver pytest cases passed in 12.93 s, including
unchanged JSON on a hit and miss, stderr-only progress, privacy, caps,
refusal to overwrite, interruption during grounding, simulated timeout,
fallback diagnostics and the tie exclusions. Fifteen MaxSAT protocol
and worker checks passed in 0.798 s, including interrupted two-frame
replay. A separate builtin M4 run replayed all five frames as optimal
with the release worker. No raw inputs are checked in. These are
correctness checks, not speed measurements or full environment replay.
Two fresh CLI replay processes independently completed the failed mock
request's optimization and its 102-symbol explanation. Ruff, targeted
formatting and mypy passed. Pylance timed out.

## P3.42-P3.44 - Factory and worker integration

2026-12-31. Integrated the [fresh MaxSAT pairs](dev-log-p342-maxsat-perf.md),
[edit sequences](dev-log-p342-inc-perf.md), [shipped-cache results](dev-log-p343-default-perf.md)
and [search-heavy pairs](dev-log-p344-search-pairs.md). Rechecked all nine
saved clingo outcomes byte for byte and completed a fresh isolated set
of HPC100 cold/repeat pairs after an interrupted run. All twelve M4 and
HPC100 cold/repeat processes matched their reference input mapping,
graph and selector inventory. The repeated HPC100 request lost 13.120 s
to stock. A [native cache](lib/spack/docs/solver/maxsat-cache.md) needs
more than the selected graph; no change to stock or its cache.

Merged [the pricing lookup](dev-log-p344-expansion.md) through `a7e1c27e0d5c`.
The integrated MaxSAT mock suite passed all 16 checks in 1.627 s.
With the same private clingo 5.5.0 LEGACY mock fixture, integrated
`check_clingo_*.py` passed 25 tests in 22.193 s after the P342 refusal
change, then 33 in 34.937 s after [the bounded codec](dev-log-p343-incremental-packet.md)
through `fb6bdae4a40c`. Expected negative-test diagnostics were printed.
Ruff, worker formatting, Python 3.8 grammar, compilation and whitespace
passed. The transport is QA only. No production guard or default changed.

## P3.45 - Pricing and real environment edits

Integrated [immutable default tuples](dev-log-p345-restart-cost.md)
through `2c86f0b0b6dc`. The merged mock suite passed 17 checks in 4.650 s;
Ruff and whitespace passed. The 53 HPC100 worker requests matched exactly
across 13 restarts; the 0.576 s post-restart pricing CPU reduction does
not account for the full wall change. The [real environment CLI
sequence](dev-log-p345-cli-edits.md) through `c3416bfcfb30` matched full
locks and exits on all three settings; the unchanged command skipped solving
and the failed edit with a retained root retried stock.

## P3.46 - Exact-set conflicts

2026-12-31. Before the change two incompatible FFTW `precision:=` sets
started the worker, and `hdf5~mpi netcdf-c+mpi m4+unknown` masked the
unknown variant with an MPI contradiction. Check all explicit variant
inputs before publishing a proof. The [exact-set rule](lib/spack/docs/solver/maxsat-exact-conflicts.md)
uses Spack intersection semantics, not string equality.

On builtin `9bf2c8fb3753` and clingo 5.5.0 LEGACY, compared
`fftw precision:=double` with `fftw precision:=float`, with
`fftw precision:=double,float`, and with `libemos`. All three now
agree on UNSAT and every extra value without search. Native wording
includes the explicit endpoints and mandatory path, not the ASP node ID.
Two compatible controls (`fftw precision:=double,float` with `libemos`
or `fftw precision=double`) matched all 53 and 46 nodes respectively,
including ordered roots, variants, edges and reuse. No timing claim.

Eight focused live tests passed in 7.911 s, including both orders,
historical packages, conditional definitions, input validation, and
the separate `fftw+mpi` and `fftw precision:=quad` requests still
retrying the original inputs. Ruff, scoped format, Python 3.8 grammar,
compilation, targeted mypy and whitespace passed. Pylance timed out.

### Unified environment tracing and incremental QA

Merged [environment tracing](dev-log-p346-env-trace.md) through
`39abf40612f1` as `859c19075f4d`. On the integrated tree 27 command,
environment and solver-context tests passed, as did Ruff and whitespace
checks. A real `concretize` can update the lock; trace completion covers
the solve, not the write. No captured inputs are checked in.

The [P344 incremental QA refusal](dev-log-p344-incremental-builtin-packet.md)
through `d0b933a7964f` delivered the initial SAT row but could not deliver
the fresh stock diagnosis. Its 15,176,962 decoded bytes far exceed the
256 KiB ceiling. No complete sequence, no parity or speedup claim. Neither
the packet bounds nor the production eligibility guard changed.

## P3.47 - Explicit recipe conflicts

2026-12-31. [P3.44](dev-log-p344-search-pairs.md) paid for restricted
search and a full stock retry on the 100-root FFTW MPI/quad conflict.
The stock single-root control shows that `fftw+mpi precision:=quad`
alone forces both `+mpi` and `precision=quad`. The [new rule](lib/spack/docs/solver/maxsat-exact-conflicts.md#local-recipe-conflicts)
reports the recipe's actual message and the explicit request, not the
redundant branches of clingo's explanation. It does not infer a verdict
from the restricted domains.

On builtin `9bf2c8fb3753`, clingo 5.5.0 LEGACY, 11 focused live tests
passed in 41.259 s. No worker startup or fallback was permitted on the
three positive cases. Covered additive and exact values, invalid inputs,
historical and nonbuildable packages, compatible values, partial ambiguity,
transitive proofs and the separate-root clingo retry. Ruff, scoped format,
Python 3.8 grammar, compilation, targeted mypy and whitespace passed;
Pylance timed out. These are behavior checks, not performance numbers.

### Reproducible FFTW controls

Added [paired factory cases](lib/spack/docs/solver/maxsat-exact-conflicts.md#large-factory-checks)
for the 100-root MPI/quad contradiction, its compatible control and a
101-root exact-set mismatch through `libemos`. Checked the two failing
native input lists against the ordered HPC prefix and the key causes
against the earlier small stock diagnostics.
Four agreement and coverage tests passed, including rejection of unrelated
errors and incomplete proofs. Three invalid comparison modes were refused.
Ruff, scoped format, compilation, Python 3.8 grammar, targeted mypy and
whitespace passed.

Verified [six large pairs](dev-log-p347-fftw-pairs.md) at `09480b68368a`
against the committed checks at `ce88a6cea211`. Both failing cases
preserved the cause without a worker or clingo retry. Median process
wall was 41.847 s stock vs 2.378 s native for MPI/quad and 41.523 vs
2.581 s for the exact-set failure. Wording and path detail differ.
The compatible control matched all 100 ordered root hashes, 395 nodes,
1,876 variant entries and 3,102 typed edges at 37.444 vs 20.059 s
(1.87x). These timings measure the factory with caching and reuse off.

Merged [P345](dev-log-p345-incremental-sat-edit.md) as `79e664db5165`.
The QA witness matched the stock graph and all 762 model symbols, but
one callback instead of four changed `Result.nmodels` and CLI output.
First request only, no edit amortization. No change to production routing.

## P3.48 - Implicit GNU Fortran with Clang

2026-12-31. The factory was treating an unqualified direct `%llvm@18`
as a requirement for LLVM to provide Fortran, even on a client that
could satisfy the pin with Clang on C or C++. Use the [active language
edges and matching compiler inventory](lib/spack/docs/solver/maxsat-compiler-preferences.md#a-direct-clang-request-with-implicit-fortran)
instead. A different installed LLVM release with Flang does not satisfy
the version pin. This is a routing change, not a new default.

With clingo 5.5.0 LEGACY and builtin `9bf2c8fb3753`, fresh OpenBLAS
with Fortran and an unpinned `zlib-ng` matched stock's ordered roots,
variants and typed compiler edges with no fallback. They shared Clang
18; the Fortran edge selected GCC and its matching runtime. The factory
also matched stock on a mixed HDF5 check. Four focused live tests passed
in 78.699 s, including explicit Fortran, Fortran-only, Flang-eligible
and partial retry controls. Ruff, scoped formatting, Python 3.8 grammar,
compilation, targeted mypy and whitespace passed. Pylance timed out.
These are solve checks, not build, ABI or timing results.

### Retained root integration

Integrated [P3.46's locked-edge check](dev-log-p346-locked-proof.md)
through `14e1c5a1f6d6`. Reused root prevalidation and the plain-variant
guard. The evidence is a retained input's direct link/run hash, not a
recipe edge or a candidate offered for reuse. Ordinary recipe proofs
still skip locked inputs.

Nine merged live cases passed in 36.234 s. An independent traced CLI
sequence with answer caching off matched stock on initial solve,
unchanged repeat, failed edit and repair. Ordered roots and complete
records matched at each step (54 reachable nodes, 374 typed edges).
Repeat and failure preserved bytes, inode and nanosecond mtime. Both
failures exited 1 with the same pinned HDF5 cause. MaxSAT traced setup,
proof and abort, with no worker or retry. Repair returned to native
search. These checks are separate from the branch's untraced timings.
Ruff, scoped formatting, Python 3.8 grammar, compilation, targeted mypy
and whitespace passed. Pylance timed out.

### Replaying virtual matches

Integrated [P3.47's restart profile](dev-log-p347-restart-profile.md)
at `bb8373cc081b`. MPI candidate IDs are shared for a given constraint
only within one domain epoch. The two measured pairs avoided 47,640
provider checks per solve, not the 13 restarts. Treat the 0.615 to
0.429 s median for replaying cached MPI parents as CPU time, not a
whole-solve or stock comparison.

The merged factory matched both archived P3.40 HPC100 stock records:
100 ordered roots, 395 reachable nodes, 1,876 variants, 3,102 typed
edges and identical inventories and reuse. Node digest `74b1e0c2a3e1c27a`,
53 exchanges, 13 restarts, no retry. Six builtin tests passed including
domain widening, Clang/Fortran and locked edits. The first run included
a mock-only provider test against builtin by mistake; all five mock
controls passed with `spack -m python` in 1.318 s. Ruff, scoped formatting,
Python 3.8 grammar, compilation, targeted mypy and whitespace passed.

### Bounded clingo callback retention

Integrated [P3.46](dev-log-p346-clingo-models.md) through `cefa45c3bd48`.
The shared driver retains the first minimum (including hidden causes),
not all losing models. Its separate callback count is per invocation.
The two ten-root conflict pairs saved about 1% of peak RSS. No consistent
latency gain or incremental eligibility change. On the merged tree,
29 tests passed in 27.06 s covering timeouts, retained symbols,
diagnostics, interrupts, incremental edits, cache and MaxSAT retries.
Ruff, format, mypy, Python 3.8 grammar, compilation and whitespace passed.

## P3.51 - Validate original requests before expansion

2026-12-31. Without another contradiction, `hdf5 mpi=neither` started
the worker and raised a generic `ValueError` rather than stock's
`InvalidVariantValueError`. `hdf5 mpi=yes,no` lost the package name.
Moved the proof-only prevalidation to the common native round boundary,
before worker startup. Invalid inputs go to clingo on the original
requests; concrete inputs are not checked against current definitions.

On `3775e3b11def` all four fresh error controls and the partial control
hit the forbidden worker startup. After the change the four fresh cases
matched stock's exception types and full messages, including the wrong
FFTW precision and unknown M4 variant. No worker in any of the five.
Ten focused live tests passed in 124.608 s including retained roots,
reuse, partial retry, propagation and virtual guards. Ruff, scoped
formatting, Python 3.8 grammar, compilation, mypy and whitespace passed.

## P3.49 - Shipped-setting repeat control

2026-12-31. Integrated [the independent report](dev-log-p349-repeat-control.md)
at `63d6f55607bc` and refreshed the [rolling comparison](solver-improvements-status.md).
All 12 ordinary results and the HPC100 replay matched their reference
graphs and actual inventory decisions. The HPC100 MaxSAT repeat took
25.220 s vs stock's 12.149 s. An oracle supplying all worker replies
on exact ordered matches still took 16.338 s. Do not ship a replay-only
cache or assume the entire repeat gap is in search. Neither incremental
request pair reused a control. Timings predate the MPI proxy optimization.

## P3.50 - Two sources for a recipe conflict

2026-12-31. Clingo reported `fftw: Quad precision is not supported in MPI`
both for two explicit FFTW requests and for an MPI constraint arriving
from PFFT. The previous native factory failed in restricted search and
retried both through clingo. The [new proof](lib/spack/docs/solver/maxsat-exact-conflicts.md#two-sources-for-the-same-build)
uses one explicit root and one other mandatory constraint in its root
unification set. Neither intersection nor a preferred variant suffices.
No synthetic merged input appears in the diagnostic.

Offline `paired.trial` controls, builtin `9bf2c8fb3753`, clingo 5.5.0
LEGACY, unified, minimal duplicates, reuse and answer cache off. Process
seconds, **single observations, not paired estimates**. The original
stock and MaxSAT controls preceded the integration of provider matching
and bounded clingo retention. Rechecked the three routes at `4caa3e23004f`
before changing the proof, including the version-pinned retry.

| Requests | Stock | Before | After | Final route |
| --- | ---: | ---: | ---: | --- |
| `fftw+mpi`, `fftw precision:=quad` | 16.633 | 15.938 | 1.395 | Proof, no worker |
| `fftw precision:=quad`, `pfft` | 15.397 | 16.255 | 1.499 | Proof, no worker |
| `fftw precision:=double,float`, `pfft` | 14.443 | 2.054 | 2.034 | Native worker |

Both failures identify the two requests, recipe message and predicates;
the PFFT case also names the build/link dependency `fftw+mpi+pfft_patches`.
The control matched both earlier ordered hashes and full typed graphs:
47 nodes, 317 edges, 162 variant entries, no eligible or reused artifacts.
These are faster explanations of forced contradictions, not faster
general UNSAT search.

Before the fix all four orderings hit forbidden worker startup. Twelve
focused live cases passed in 31.955 s, including partial pricing. Nine
cases passed in 7.097 s with the final nonbuildable guards. Three passed
in 1.176 s after adding the shared-variant-name control. Version-pinned
`fftw@3.3.10+mpi` with the quad root still exercises actual restricted
search and intact retry. Ruff, scoped formatting, Python 3.8 grammar,
compilation, targeted mypy and whitespace passed. Pylance timed out.

## P3.52 - Rechecking a direct dependency guard

2026-12-31. Integrated [the replay measurements and guard cache](dev-log-p352-replay-cpu.md)
from `705dd9cb7db5` on top of `17ccac98ed4f`. A fresh recipe candidate
can answer the same local guard more than once. Cache individual answers,
not the edge's filtered set. Discard them with the child domain. Keep
rechecking historical, proxy and transitive cases. In two HPC100 pairs
median cached-rule expansion CPU fell from 2.287 to 2.073 s; all 53
frames and ordered choices matched, but wall time did not consistently
improve.

Nine merged live checks passed in 136.632 s, including widened HDF5
and MPI domains, a NetCDF guard, target refinement, actual generic vs
microarchitecture reuse, split conflicts and a real retry. Ruff, scoped
formatting, mypy 1.20.2, Python 3.8 syntax, compilation and whitespace
passed. The separate OpenPMD hash mismatch on both base and candidate
is **not** a passing stock comparison. Investigate the factory and
standalone routes separately.

## P3.53 - Keep per-model diagnostic literal checks

2026-12-31. Reviewed [the 5.5.0 fact experiment](dev-log-p353-clingo-facts.md)
at `e36a5f6f887f`. All 11 driver and 20 factory comparisons matched,
including MaxSAT retries, hidden-only ties and guarded edits. Fact
classification must be redone after grounding. Saving less than 1% of
request CPU with no observed search speedup does not justify adding a
binding-specific path. Integrate the evidence only.

## P3.54 - Last epoch versus preloading variant choices

2026-12-31. Reviewed [the private controls](dev-log-p354-final-epoch.md)
at `b8bf5f779a2e`. On warm HPC100, 48 choices from the completed
reference removed 13 restarts (26.486 vs 16.371 s to `result.specs`).
The graph, 1,876 typed variant entries, reuse and final costs agreed.
The 34 worker messages did not reproduce the last epoch's 21, and two
cycle witnesses changed numbering. Stopped without running the optional
continuation. The original solve's 9.366 s remaining on entry to its
last epoch depended on earlier work, not a usable cache key. No solver
or cache change. Investigate discovery of simultaneous current demands.

## P3.57 - Batch active Boolean repairs

2026-12-31. On `8de4d6e71568`, discovering the conflicts of Trilinos
`~tpetra` one at a time repeatedly rebuilt its domain. After the first
conflicting predicate invalidates the domain, offer the other currently
active, plain Boolean alternatives under the **same** guard. Do not
select them, infer them from another candidate or batch partial rounds
or compiler conflicts. Try changing the guard itself first. See the
[restart design](lib/spack/docs/solver/maxsat-design-considerations.rst).

Production `maxsat-factory`, fresh processes, `baseline.measure` API
seconds including compiler discovery, not startup or reporting. Private
offline store, warm recipe indexes, Python 3.12.3, hash seed 0,
clingo 5.5.0 LEGACY, builtin `9bf2c8fb3753`, same release worker,
unified, minimal duplicates, reuse and answer cache off except for the
frozen inventory. Search cap 120 s, serialized on the P3.42 lock.
The observer recorded epoch lengths, request byte counts and SHA-256,
ordered choices, costs and SAT calls. Not a comparison to timed clingo.

| Fresh HPC100 | Base | Batched |
| --- | ---: | ---: |
| API wall s, base first | 20.918 | 18.700 |
| API wall s, batched first | 20.473 | 19.856 |
| Python CPU s, same orders | 12.978, 13.024 | 11.653, 12.588 |
| Frames / restarts | 53 / 13 | 48 / 12 |
| SAT calls / metadata expansions | 3,799 / 4,066 | 3,376 / 3,542 |
| Request bytes | 11,920,883 | 10,617,983 |

Median API wall fell 20.695 to 19.278 s (6.8%) in these two shared-host
pairs. Both repetitions of each arm matched every observed frame field.
Across arms only the first 12 frames matched at the same indices.
**All 1,204 final ordered choices**, axis ordering and costs matched.
Do not replay old replies after changing demand discovery.

* All four fresh results and the 101-root JupyterLab control (also 53
  to 48 frames) matched both respective P3.40 stock references: ordered
  roots, 395 nodes, 3,102 typed edges, 1,876 variants. Frozen HPC100
  went from 49 to 47 frames and 14 to 13 restarts, matching both stock
  graphs (403 nodes, 3,160 edges, 1,935 variants, 64 of 81 hashes
  reused). Final native costs and ordered selections matched the earlier
  native controls. No clingo retries.
* `trilinos~tpetra` went from 29 to 24 frames (7 to 5 restarts),
  `netcdf-c~shared` from 21 to 16 (4 to 2). Both matched fresh stock
  graphs including all 311 and 208 variant values respectively. M4
  preserved all five frames and the archived nine-node stock graph.
  The serial HDF5 conflict at 100 roots still took no worker calls
  and passed both archived stock cause checks.
* The one-rebuild regression failed on base. A policy control caught
  speculative sibling changes in the first implementation: preferring
  `~shared` must first offer `+shared` without disabling any plugins.
  After separating trigger and predicate discovery, 11 builtin tests
  passed in 35.959 s and four mock controls in 0.685 s. Ruff, scoped
  formatting, mypy 1.20.2, Python 3.8 grammar, compilation and whitespace
  passed. Pylance timed out.

## P3.55 - OpenPMD ties and wildcard requests

2026-12-31. Integrated [the ambiguous root guard](dev-log-p355-openpmd.md)
after P3.57. With `hdf5~mpi openpmd-api`, either of two Booleans can
remove a dependency at equal cost. The wrong choice also changed MPI
on ADIOS2. Retry the original requests with stock clingo, before
native optimization, in both unified and partial modes. A real pin
can still leave just one repair. Fresh HPC100 remained native with
48 requests, 12 restarts, the same ordered selections and cost, and
both P3.40 stock graphs.

An added `openpmd-api mpi=*` test initially raised
`MultipleValuesInExclusiveVariantError`. The parser represents this as
an empty value tuple, **not a pin**. Skip literal validation for empty
values and keep the guard open. In separate processes, the factory
matched stock's full graph for the wildcard pair via clingo and for
`m4 sigsegv=*` natively. Do not impose a conditional wildcard:
`hdf5~mpi subfiling=*` reached the same unsatisfied-input internal
error in stock and on retry, not a proof of unsatisfiability.

Four focused validation tests passed, then ten live checks including
wildcards, full OpenPMD DAGs, pinned and partial choices, and P3.57
controls (one repeat). Ruff, scoped format, mypy 1.20.2, Python 3.8
grammar, compilation and whitespace passed. Pylance timed out.

## P3.56 - Shared clingo setup

2026-12-31. Integrated `7ed36b076478` after P3.55, including the
[matched-start measurements](dev-log-p356-clingo-setup.md). Cache
ordered recipe definitions per clause generator, **not** validation
results. The change applies to stock, incremental and MaxSAT retries.
All 36 integration checks passed (11.12 s): definitions, conditional
values, cache, edits, conflicts, rollback and original-input retries.
Ruff lint/format, scoped mypy and whitespace passed. The setup-only
measurement does not establish an end-to-end improvement.

## P3.58 - Two-source failure and compatible PFFT control

2026-12-31. Integrated [the 101-root benchmarks](dev-log-p358-split-fftw.md)
at `26bbcad6dd5a` plus `fd647fff89ff`. One additional fresh-process
pair **per case**, same P3.45 fixture and lock, unified, minimal
duplicates, reuse and answer cache off. Process wall includes startup,
reporting and exit. Do not pool with the earlier pairs across revisions.

* FFTW `precision:=quad` plus PFFT, stock first: 37.462 s stock vs
  1.905 s MaxSAT (19.66x). Both explicit causes and the mandatory
  PFFT edge matched. No worker or clingo retry.
* `precision:=double,float`, MaxSAT first: 35.164 s stock vs 17.470 s
  MaxSAT (2.01x). One worker, 48 frames, 12 restarts, 12,594,229 IPC
  bytes. All 101 ordered roots, 396 nodes, 3,112 edges, 1,878 variants
  and reuse matched, including the direct build/link edge to FFTW.
  A single pair just above 2x is not a stable performance result.
* Nine factory and recipe checks, Ruff lint and changed-range formatting,
  Python 3.8 grammar, compilation, scoped mypy and whitespace passed.
  Whole-file Ruff formatting flags unrelated earlier regions.

## P3.61 - Tracing MaxSAT metadata expansion

2026-12-31, base `3a732b51b9ad`. An interrupt inside the second M4
expansion previously left `maxsat.reply` as the last visible phase,
even though Python was already evaluating recipes. Both new trace
checks failed on base. The [trace](lib/spack/docs/developer_guide.rst#tracing-and-replaying-slow-solves)
now flushes progress before each nonempty batch and separates inventory,
input checks, request preparation, reconstruction, hashing and validation.
No change to worker inputs or solver selection.

* Repeated the interruption inside `Metadata.expand`. Before raising,
  the test read the current `maxsat.expand` event and the initial
  candidate list on disk. Only the preceding frame was available for
  replay. No root strings in progress. Private mode checks passed.
* Real CLI `netcdf-c~shared`: identical 82,043 stdout bytes with and
  without capture. 80 events, 18 private lists, two restarts, all 16
  frames replayed with matching verdicts, SAT calls and cores. FFTW
  `precision:=quad` with PFFT exited 1 with both root checks and proof
  visible, no worker session or input frames.
* HPC100 factory, P3.57 fresh settings: 207 events, 41 lists (18,237
  bytes), 12 restarts, 48 frames (10,617,983 bytes). Three expansion
  batches began before the first send. Verified every frame's digest
  and length against the untraced P3.55 control. Replayed all ordered
  assignments, costs and 3,376 SAT calls. Matched both archived stock
  graphs and reuse. Captured timings are **not** benchmarks.
* Five live tests, five worker transport checks and 13 CLI/environment
  trace tests passed; the two new live tests passed again after formatting.
  Ruff initially reported two long lines. Lint, scoped format, mypy,
  Python 3.8 grammar, compilation and whitespace passed after formatting.

## P3.60 - Shipped settings after the restart and clingo setup changes

2026-12-31. Integrated `23fd19ed8a63` and updated the [rolling
comparison](solver-improvements-status.md) and [cache decision](lib/spack/docs/solver/maxsat-cache.md).
All [12 fresh-process results](dev-log-p360-shipped.md) matched the
appropriate graph and inventory. On HPC100, stock took 44.163 / 11.859 s
cold / repeat vs MaxSAT 26.602 / 19.427 s and incremental 43.425 /
11.988 s. The penalty on repeat still exceeds worker optimization and
encoding combined. No incremental control reuse, no solver change.

## P3.62 - Cost of repeated clingo failures

2026-12-31. Integrated `53fcba4f92c7`. The [HPC100 MPI conflict](dev-log-p362-clingo-failure.md)
took 37.419 s stock / 38.760 s incremental on repeat. Warm indexes
helped but diagnosis raised before any `Answer` could be cached.
All four reports matched including the printed exception. The
[design](lib/spack/docs/solver/clingo-front-end.md#repeating-a-failed-request)
separates exact primary identity from regenerating the current messages.
No production cache change.

## P3.63 - Rebuild known cycle cuts from current edges

2026-12-31, code base `6bc2579b5470` (documentation through `45703b237960`).
After a domain restart the worker was rediscovering cycles that Python
had already ruled out. [Retain paths, not IDs](lib/spack/docs/solver/maxsat-design-considerations.rst),
within one non-partial MaxSAT round. Wait for missing edges and keep
checking every selection. A first trial forgot paths not materialized
before another restart; it still needed 35 fresh / 37 frozen frames.
Keeping those paths across intervening restarts saved one more in each.

| Factory case | Frames before / after | SAT calls before / after | Restarts | Expansions | Nodes |
| --- | ---: | ---: | ---: | ---: | ---: |
| HPC100, fresh | 48 / 34 | 3,376 / 2,700 | 12 | 3,542 | 395 |
| HPC100, frozen | 47 / 36 | 6,786 / 5,812 | 13 | 3,931 | 403 |
| JupyterLab control 101 | 48 / 34 | 3,425 / 2,741 | 12 | 3,667 | 395 |
| PFFT control 101 | 48 / 34 | 3,376 / 2,700 | 12 | 3,551 | 396 |
| M4 | 5 / 5 | 84 / 84 | 0 | 12 | 9 |
| Serial HDF5 conflict 100 | 0 / 0 | 0 / 0 | 0 | 0 | - |

Same offline setup and Python return observer as P3.57, with the
P3.42 lock and a separate process per request. Minimal duplicates,
unified, answer cache off, warm index, seed 0, Python 3.12.3, builtin
`9bf2c8fb3753`, clingo 5.5.0 LEGACY and the same release worker.
The 100/101-root graphs and eligible and reused hashes matched both
archived stock results per case (P3.40 and P3.58), including **64**
reused hashes with the frozen inventory. M4 matched a new stock run.
The serial conflict kept its diagnostic without starting search.
No clingo retry. The final ordered selections, variant demands and
costs matched the pre-change adapter. Worker requests are **not**
byte-identical: fresh HPC100 sent 9,822,707 vs 10,617,983 bytes.

Two alternating fresh HPC100 pairs, A/B then B/A. Seconds before /
after, **factory API**, excluding process startup and lock wait.

| Pair | API wall | Worker encode + optimize | Expansion |
| --- | ---: | ---: | ---: |
| 1 | 18.716 / 18.134 | 6.034 / 5.049 | 5.779 / 6.622 |
| 2 | 17.881 / 15.811 | 5.400 / 3.946 | 5.981 / 5.893 |

Median API wait fell 18.299 to 16.973 s (7.2%). The four runs
reproduced their respective frame digests, selections and costs. The
34 per-frame choices and costs matched an ordered subsequence within
each original epoch. Small sample on a shared host, **not** a new
stock comparison or a cache hit. Six builtin and six mock checks passed
including renumbered candidates, wheel bootstrap and cold vs live deltas.
Ruff, changed-range formatting, mypy 1.20.2, Python 3.8 grammar,
compilation and whitespace passed.

## P3.64 - Exact release conflicts

2026-12-31. Integrated `91af42c133f8` with P3.63. The [release check](lib/spack/docs/solver/maxsat-exact-conflicts.md#one-exact-release)
admits one declared archive pin on an otherwise mandatory variant
conflict. It does not infer a conflict from the version or from a
restricted search. `@3.3.10` is a range, not `@=3.3.10`.
The [fresh FFTW trials](dev-log-p364-version-build.md) avoided a
worker and retry, preserving the direct and PFFT causes. The compatible
47-node result matched stock. Seventeen integrated builtin tests passed,
including release exclusions, input validation, retries and bootstrap.
Ruff, scoped format, mypy 1.20.2, Python 3.8 grammar, compilation and
whitespace passed.

## P3.66 - Shipped repeat and conflict after cycle rechecks

2026-12-31. Integrated [the new measurements](dev-log-p366-shipped.md)
from `f8e78c0e8e1c`, base `8397de0fc6e8`. All 12 successes matched the
stock graphs. Fresh HPC100 used the same 34 frames as P3.63. Wall
was 23.441 vs 43.029 s stock cold, **18.310 vs 11.147 s on repeat**.
M4 beat stock on both requests. The two incremental pairs reused no
control. MaxSAT diagnosed the HPC100 MPI contradiction in 7.607 /
2.408 s with the same primary cause as P3.62 but a shorter report.
Kept the default and [cache decision](lib/spack/docs/solver/maxsat-cache.md).

## P3.65 - Recomputing a clingo report from decoded causes

2026-12-31. Integrated the incremental chat's [stock-only experiment](dev-log-p365-clingo-diagnostic-replay.md)
through `997445cf12a9`. Two mock failures and the HPC100 HDF5 conflict
matched; all 15 changed identities were refused. The 7.687 s synthetic
repeat included exact input validation but did not prove a unique
diagnosis. Three messages changed cause order across seeds. Regenerate
with the current handler, not saved text. No production cache change;
see the [eligibility constraints](lib/spack/docs/solver/clingo-front-end.md#recomputing-the-report-not-replaying-text).

## P3.69 - Less work in package hashing

2026-12-31. Integrated `1b0bba0e0df6`. [Two HPC100 pairs](dev-log-p369-hash-ast.md)
saved 0.263 / 0.303 CPU seconds in canonicalization. Both total waits
increased; this is a shared local improvement, not a solver speedup.
All 9,232 builtin recipes were byte-identical in both modes. All four
395-node native results matched both stock references. Reran 37 package
hash tests on the integration tree; all passed, as did Ruff check and
formatting. No hash or cache format changes.

## P3.68 - Serial round tracing

2026-12-31. Integrated `5483ee36917a`. [The locked edit](dev-log-p368-round-trace.md)
replayed two worker streams (four then three requests), two clingo
controls and a diagnostic after a late retry. No lock changes on failure.
On the integrated tree with builtin `9bf2c8fb3753`, 25 command tests
and three native trace tests passed, including metadata expansion and
interruption. Ruff, scoped formatting, targeted mypy and whitespace
passed. Additional groups and independent solves are still excluded.

## P3.70 - Ordered clingo diagnostics

2026-12-31. Integrated the clingo chat's [measurements and cause index](dev-log-p370-clingo-diagnosis.md)
through `1b888bafcd66`. One scan of the diagnostic model preserves
parent order and string set IDs. This also applies to MaxSAT retries.
Keep the measured formatting CPU saving separate from the slightly
longer live API call. No rule, cache, eligibility or search change.

The first integration run caught a test that counted calls to the two
old decoders. It now counts model scans during formatting and still
requires both roots in each explanation. With cached pytest 8.4.2
and clingo 5.5.0 LEGACY, the two error test files, multi-conflict and
incremental edit tests had 55 passes and two existing expected failures.
The offline diagnostic checker (six forced-projection comparisons),
two replay/cause checks, Ruff and targeted mypy also passed.

## P3.67 - Reject impossible child-version guesses

2026-12-31. [Guard pruning](lib/spack/docs/solver/maxsat-design-considerations.rst)
on the P3.63 search, reference `62799b65e829`. On `py-libcst@=1.8.6`
four of the sixteen guard combinations have a version witness. Prune
only siblings of the identical fresh parent and only with an independent
link/run obligation. A new negative check caught the initial prototype
treating a build-edge predicate as a plain version test: run-only
Python 3.12 is not evidence of a build edge. Excluded edge attributes,
providers and partial rounds. Eleven focused builtin tests passed,
including disjoint and overlapping ranges, provider/domain changes,
cycles and wheel bootstrap. Ruff and targeted mypy passed.

| Factory case | Frames before / after | SAT calls before / after | Expansions before / after | Restarts | Nodes |
| --- | ---: | ---: | ---: | ---: | ---: |
| HPC100, fresh | 34 / 29 | 2,700 / 2,368 | 3,542 / 3,496 | 12 | 395 |
| HPC100, frozen | 36 / 31 | 5,812 / 5,503 | 3,931 / 3,885 | 13 | 403 |
| JupyterLab control 101 | 34 / 29 | 2,741 / 2,410 | 3,667 / 3,619 | 12 | 395 |
| PFFT control 101 | 34 / 29 | 2,700 / 2,368 | 3,551 / 3,505 | 12 | 396 |
| M4 | 5 / 5 | 84 / 84 | 12 / 12 | 0 | 9 |
| Serial HDF5 conflict 100 | 0 / 0 | 0 / 0 | 0 / 0 | 0 | - |

Same locked, offline, answer-cache-off [factory protocol](#p363---rebuild-known-cycle-cuts-from-current-edges)
and stock references as P3.63. All 100/101-root cases matched both
archived stock graphs or the expected conflict. M4 matched a new stock
solve. No fallback, 64 reused hashes on frozen HPC100. Every final
state matched the P3.63 records, including ordered selections, costs,
variant demands, typed nodes and reuse. M4 and the conflict also matched
the complete worker history. On fresh HPC100 the **second** worker
choice already changed (`py-distributed` ID 1 to 2). The final epoch
used 13 frames instead of 18. Total request bytes fell from 9,822,707
to 9,554,029. This is not a replay of an earlier search.

Fresh HPC100, **factory API** seconds before / after (excludes launch,
lock wait and QA). Initial screening pairs were 24.026 / 15.813 and
17.248 / 16.179. After tightening the proof, reran in both orders on
the integration tree with P3.70 (diagnostic-only, not exercised here).

| Order | API wall | Worker encode + optimize | Expansion |
| --- | ---: | ---: | ---: |
| Before then after | 15.932 / 14.800 | 4.223 / 3.458 | 5.791 / 5.680 |
| After then before | 16.068 / 14.484 | 4.567 / 3.457 | 5.696 / 5.565 |

The last two pairs reproduced the respective frame digests, choices
and costs from screening. Median API wall **16.000 to 14.642 s**
(-8.5%). Small sample on a shared host; neither a shipped-cache
comparison nor a claim of fewer restarts.

## P3.71 - Keep stock version errors ahead of mandatory conflicts

2026-12-31. The [explicit root check](dev-log-p371-validation.md)
from `690e61b3d28e` passed 15 initial tests with the child-guard pruning.
But with `SPACK_CONCRETIZER_REQUIRE_CHECKSUM` set to the empty string,
stock rejected `lwm2@=torus` and bare `lwm2` before search. MaxSAT
returned the same 47-node graph for both. Adding bare `lwm2` to the
FFTW quad/MPI conflict also hid the version error. Checking explicit
versions only before a proof did not cover those requests.

## P3.76 - Integrate eligibility checks before proof and search

[P3.75](dev-log-p375-stock-validation.md) applies stock's checksum
predicate to fresh releases at each depth and retries ambiguous policies
with stock. The [combined validation](dev-log-p376-validated.md) covers
the earlier failures and P3.67's version guard pruning. The default
remains clingo.

## P3.72 - Shipped factory refresh on the combined P3.76 tree

2026-12-31. [The latest shipped-settings comparison](dev-log-p372-shipped.md)
on `b4269d15b874` matched stock on all 12 graphs. The 100-root request
now needs 29 worker frames and 12 restarts, both cold and repeated.
One cold plus one repeat took 38.744 s vs 52.296 s stock. The repeat
alone regressed by 6.131 s (57.8%). Both of the incremental factory's
cold searches were fresh and both repeats were cache hits. No new
evidence for enabling either alternative by default.
