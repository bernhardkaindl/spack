# MaxSAT compiler assignments and remaining preferences

## Integration boundary

Compiler correctness is not optional. A gated MaxSAT path must respect
explicit compiler versions, active language requirements, compatible targets,
runtime and libc requirements, and the distinction between a compiler and a
library built from the same package. Check the reconstructed graph, not just
the worker's assignment. Never present a failure in a restricted provider
domain as proof that Spack cannot solve the request.

An unexpected variant or hash on an *unconstrained* tool is also a
regression. Check choices throughout the DAG, not just on the requested
packages. Keep the following outside the supported scope and route to
clingo before claiming production support:

- Flang or competing C/C++ compiler families on **one** unified package.
  Partial unification with mixing enabled supports direct GCC and Clang
  requests, including competing families for the same package in separate rounds.
- Compilers with flags or dependency provenance that the host detector cannot
  model. In particular, LLVM built with GCC may inject a minimum GCC runtime
  via the LLVM recipe. Do not infer it from the Clang version. The detected
  external Clang 18 and 20 specs used here had no GCC build edge.
- Policies requiring a compiler per dependency, a non-default compiler
  preference hierarchy (including propagated `%%` requests), or more
  than two installations of a family on different nodes.

## Choosing an external within a compiler family

Even with `reuse: false`, the eligible compiler installations are concrete
nodes. Score them as such, not as versions of the fresh root. For a compiler
dependency, minimize non-default variant penalties before release weight,
then missing defaults of multi-valued variants. Integrate the detected
versions into the recipe's preference order for this calculation only.
A distribution release missing from the recipe is not a new build option.

For example, the test host's Clang 18 and 20 externals both disable three
default features. Clang 20 additionally enables `flang`, which defaults to
false. With `zlib-ng %llvm`, the penalty of 6 beats 8, so Clang 18 wins
despite its higher version weight. An explicit `%llvm@20` still restricts
eligibility before scoring. Check `test_native_unified_mixed_compilers` and
`test_gcc_version_and_runtime_selection` in the live driver.

Do not use configuration order to break a tie between distinct compiler
hashes, even when only their installation prefixes differ. Intersect
same-release alternatives with the active clients'
hard requirements and compare the effective variant and policy charges.
If distinct installations still tie, retry the original request with clingo.
A direct variant pin can disambiguate the choice. See the
[reordered GCC and LLVM cases](../../../../dev-log-p336-compiler-tie-qa.md).

## Installed compilers and historical build tools

The production factory cannot restrict compiler selection to configured
externals just because `reuse: false`. Stock also offers Spack-installed
compilers and can impose their link/run dependencies without offering
those dependencies for independent reuse.

Until that distinction is modeled, retry the original request on a
non-external language provider in the store, selector output, concrete
input closure or previous round's deployment. Check the actual frozen
virtuals: `llvm~clang~flang` can be a library only. Do not walk every
artifact's historical build edges in advance. If an earlier round
brings an installed compiler into scope, discard the buffered results
and retry **all** inputs. See the [GCC 15 and library-only controls](../../../../dev-log-p339-inventory.md).

## Compiler mixing on fresh Linux builds

`concretizer:compiler_mixing: false` and `[]` require one compiler identity
per language across all roots and their transitive link/run/test dependencies.
A list of package names exempts only those clients, **not their dependencies**.
Only `true` removes the restriction. A build-only tool is outside the root
set unless it is also reachable by non-build edges or requested as a root.

The adapter checks compiler hashes on the reconstructed C, C++ and Fortran
virtual edges. A package using both C and C++ needs the same compiler for
both. Clang for C/C++ with GCC for Fortran is legal even when mixing is
disabled. The GCC runtime's build dependency on GCC is not a language edge.

Different roots in a unified solve can explicitly request GCC and Clang.
With both families requested, select one eligible external per family.
Using both for C requires two `c` virtual slots, and likewise for C++.
The default `minimal` duplicate policy provides two of each; `none`
provides one. An allow-list
does not override a duplicate limit.

With mixing enabled, if the requested families and site defaults differ,
represent either family on fresh C/C++ clients, including build tools.
One shared choice per active language admits either family or, only
when the limit permits, both. Using both costs an extra virtual slot.
This constraint belongs in the coverage optimization: rejecting a
complete plan after the fact cannot identify which requests to defer
in `when_possible`.

Even with two slots, `m4 %llvm@18` and unpinned `zlib-ng` can avoid a
duplicate by sharing Clang. When both families are required, group
compatible clients using the four build-set IDs in `concretize.lp`.
Minimize the sum of IDs, once per parent, before preferring the site's
compiler on otherwise free edges. A set has a single provider for each
language. Check all of its selected tools and non-build closures for
slot collisions. For example, with `m4 %gcc`, `zlib-ng %llvm@18` and
`libsigsegv %llvm@18`, the shared `gmake` uses Clang. Without the third
pin, the two groups can tie on size and GCC wins the edge preference.

The next round can reuse a Clang-built `gmake` while selecting GCC for
all fresh clients. Historical build-only edges stay in the deployed DAG
but do not consume the new round's compiler slots. Check the hashes of
active providers again after reconstruction. A separate `llvm` package
limit below two rules out the adapter's simultaneous external compiler
and built library roles; retry that case with clingo.

A reused node's `gcc-runtime` imposes a lower bound only on a fresh
runtime in the **same unification set**. Check both the root closure
and each set of sibling build dependencies with its non-build closure.
For example, a GCC 12 build of `zlib-ng` can use a GCC 14 `gmake` from a
previous round without changing either runtime. An edge that is both
build and link, such as `m4` to `libsigsegv`, puts the child in both
sets. When a bound conflicts in a compiler-constrained partial round,
allow a fresh C/C++ sibling to choose Clang if available. This can keep
the old tools without linking a too-old runtime in their build set.

For example, with `compiler_mixing: [libsigsegv]`, `m4 %llvm` and
`libsigsegv %gcc` can share the same GCC-built `libsigsegv`. With
`compiler_mixing: [zlib-ng]`, `m4 %llvm` and `zlib-ng %gcc` instead
require `m4`'s non-exempt link dependency `libsigsegv` to use Clang.
When the selected root unification set exposes such a mismatch, the adapter
can retry once with the non-exempt clients' common compiler family as
the default. This recomputes the wrappers, runtimes and conflicts. The
default also guides build-only clients; it is not a restriction on them.

Both restricted mixing and explicitly mixed unified solves require fresh
builds with standalone host compiler and libc externals. The adapter checks
the selector's actual inventory, not just `reuse: false`. Retained roots,
other externals, historical builds and simultaneous library and compiler
roles for LLVM go to clingo in these modes. Partial rounds with restricted
mixing also use clingo. No failure of this bounded search establishes
unsatisfiability.

### A direct Clang request with implicit Fortran

`openblas+fortran %llvm@18` requests a direct LLVM dependency, not a
provider for every language. A fresh unified candidate with an active C
or C++ build edge can satisfy the pin on that edge. If at least one
eligible Clang external matches and **none** of the matches provides
Fortran, use the configured Fortran default (currently only GCC is
modeled). Resolve the GCC runtime and its `fortran-rt` and `libgfortran`
virtuals exactly as for an explicit GNU Fortran request. Use the same
active rules during expansion and reconstruction.

This inference requires one unqualified compiler edge on the client,
no retained roots and no additional reuse inventory. A Fortran-only
client, an explicit `%fortran=llvm`, a possible Flang provider or a
partial round still needs clingo. A different installed LLVM version
outside the request does not make Flang eligible. Compare the
[mixed-language factory checks](../../../../dev-log-maxsat.md#p348---implicit-gnu-fortran-with-clang).

These Linux checks compare typed compiler, wrapper, runtime and libc edges
and variant values throughout aligned DAGs, with clingo fallback forbidden
on the native parity cases:

```console
bin/spack python share/spack/qa/pubgrub/check_live.py --maxsat \
  BuiltinRecipes.test_native_compiler_unmixing \
  BuiltinRecipes.test_native_unified_mixed_compilers \
  BuiltinRecipes.test_native_clang_with_implicit_fortran \
  BuiltinRecipes.test_native_shared_compiler_families \
  BuiltinRecipes.test_distinct_llvm_compiler_and_library \
  BuiltinRecipes.test_native_partial_compilers \
  BuiltinRecipes.test_native_separate_compiler_versions \
  BuiltinRecipes.test_native_same_version_compiler_variants \
  BuiltinRecipes.test_native_same_version_compiler_tie_retry \
  BuiltinRecipes.test_native_same_version_compiler_prefixes \
  BuiltinRecipes.test_native_partial_compiler_limits \
  BuiltinRecipes.test_native_compiler_policy_guards \
  BuiltinRecipes.test_native_mixed_compiler_guards
```

## Two required releases of one compiler family

For fresh C/C++ clients the factory can reserve two build slots when each
direct compiler request identifies a single configured installation, and
both releases must be active. For example, `m4 %gcc@12` and `zlib-ng
%gcc@14` must not be split across two `when_possible` rounds just because
they both use GCC. Other clients may be unpinned. On otherwise free edges
the newer installation wins once both compiler variant costs are paid.

The shared `gcc-runtime` must match the newer active GCC. The older GCC
client also propagates a compiler upper bound through **link and run**
edges, not through pure build edges or to the runtime itself. Cut a
violating selected path and let the worker reconsider the build slots.
In the example, `libsigsegv` stays on GCC 12 but `gmake` can use GCC 14.
For Clang there is no such GCC propagation: `m4 %llvm@18` and `zlib-ng
%llvm@20` can both use Clang 20 tools and libraries.

Check the package slot cap and active language caps separately. Retry
with stock clingo on ambiguous installations, unsupported policy or
inventory combinations, Fortran, or if a request must actually be
deferred: the reserved slots rely on **both** pins being mandatory.
Competing requests on the same package still use ordinary partial
selection. A restricted slot failure is never a proof of unsatisfiability.

## Literal compiler flags

For a fresh, unspliced solve, a unique real root can carry
non-propagating flags alongside a direct compiler constraint. As in
clingo, each flag type on that input is one literal group. Use Spack's
flag ordering before generating candidates, so repeated flags keep their
last position and an option with an argument remains one token. Apply
the flags to each fresh candidate before evaluating conditional metadata
and assigning hashes. Check the reconstructed graph against the original
request, not the flag-free lookup key.

Do not copy a root flag to a second build slot, an external compiler or
a reused spec. The factory also retries on repeated flagged roots, flags
on dependencies, partial rounds and combinations with explicit splices,
named dependencies, virtual preferences or variant propagation. Check
`test_native_literal_root_flags` and `test_native_literal_flag_retry` in
the live driver with `--maxsat`.

Propagating `==` is a different problem. It needs the selected link/run
closure and an exact match of the source's language-specific compiler
edges. A literal on the recipient overrides the propagated group;
runtime packages are excluded. Competing sources, reused nodes and
per-round activation must constrain selection rather than modifying
an already selected graph. Keep these requests on clingo until tests
compare group provenance, ordering, build-only exclusions and hashes.

## Clang as a compiler and LLVM as a library

With minimal duplicates, `zlib-ng %llvm@18` plus `py-llvmlite` yielded 61
nodes in both solvers, matching package versions and external/build status.
Before P3.39 MaxSAT used GCC on 46 client edges instead of one. That
also changed the `binutils` variants selected by LLVM's `%gcc+binutils`
condition. Matching release inventories did not establish parity.

Keep the external compiler separate from the built library, but never
give a single client two direct dependencies named `llvm`. In this
case `py-llvmlite` requires `libllvm` and must use GCC. When Clang
builds LLVM itself, stock excludes the compiler from its duplicate
penalty as a self-build requirement. The package limit still applies.
The resulting 46 Clang clients and one GCC client now match the
reference on complete hashes, variants and compiler edges.

## Follow-up experiment

The shared model handles two C/C++ families with one common site
preference, not arbitrary per-language rankings, Flang or independently
selected compiler builds. Do not impose a global compiler pin to improve
hash agreement. Compare choices with site overrides and compiler-specific
runtime and variant rules before widening that scope.

Measure paired fresh and reuse solves for the two-root case above, mixed
HDF5, and HPC 100 with and without the Clang pin. Record versions, flags,
runtime edges, build counts and wall time. Build and run mixed-language
consumers before drawing ABI conclusions. Require an explicit fallback
test for every excluded input class before enabling a production dispatcher.
