# Deferred work: compiler assignment preferences

## Integration boundary

Compiler correctness is not optional. A gated MaxSAT path must respect
explicit compiler versions, active language requirements, compatible targets,
runtime and libc requirements, and the distinction between a compiler and a
library built from the same package. Check the reconstructed graph, not just
the worker's assignment. Never present a failure in a restricted provider
domain as proof that Spack cannot solve the request.

Exact agreement on which compiler builds *unconstrained* dependencies is a
separate optimization. It can wait for an opt-in integration if deviations
are disclosed and users can retain clingo. Keep the following outside the
initial supported scope and route to clingo before claiming production support:

- Multiple C/C++ compiler families requested in one fully unified solve
  and Flang. Partial unification now supports direct GCC and Clang requests,
  including competing families for the same package in separate rounds.
- Compilers with flags or dependency provenance that the host detector cannot
  model. In particular, LLVM built with GCC may inject a minimum GCC runtime
  via the LLVM recipe. Do not infer it from the Clang version. The detected
  external Clang 18 and 20 specs used here had no GCC build edge.
- Policies requiring a compiler per dependency, a non-default compiler
  preference hierarchy (including propagated `%%` requests), or different
  versions of a family on different nodes.

## Compiler mixing on fresh Linux builds

`concretizer:compiler_mixing: false` and `[]` require one compiler identity
per language across all roots and their transitive link/run dependencies.
A list of package names exempts only those clients, **not their dependencies**.
Only `true` removes the restriction. A build-only tool is outside the root
set unless it is also reachable by link/run edges or requested as a root.

The adapter checks compiler hashes on the reconstructed C, C++ and Fortran
virtual edges. A package using both C and C++ needs the same compiler for
both. Clang for C/C++ with GCC for Fortran is legal even when mixing is
disabled. The GCC runtime's build dependency on GCC is not a language edge.

For restricted mixing the adapter supports fresh, fully unified solves
with standalone host compiler and libc externals. It checks the selector's
actual inventory, not just `reuse: false`. Retained roots, other externals,
historical builds and partial rounds go to clingo. No failure of this
bounded search establishes unsatisfiability.

## Observed difference

With minimal duplicates, `zlib-ng %llvm@18` plus `py-llvmlite` yielded 61
nodes in both solvers, matching package versions and external/build status.
Clingo used Clang for most unpinned C/C++ clients, while MaxSAT retained
the site default GCC. This changes hashes, reuse opportunities and potentially
build behavior. Matching release inventories do not establish equivalent
performance or ABI compatibility.

The current policy shares a common explicit family with dependencies when
all clients can use it. Otherwise unpinned clients keep site defaults. This
is not a general model of clingo's compiler preferences. Any resulting
variant mismatch is a release blocker, even on a build dependency.

## Follow-up experiment

Represent each active client's C/C++ group and Fortran provider explicitly.
Condition wrapper, runtime and conflict rules on those selections. Keep the
external compiler identity independent of the ordinary LLVM package domain.
Compare minimizing distinct compiler installations with minimizing compiler
changes along dependency edges, below hard requirements. Do not impose a
global compiler pin to improve hash agreement.

Measure paired fresh and reuse solves for the two-root case above, mixed
HDF5, and HPC 100 with and without the Clang pin. Record versions, flags,
runtime edges, build counts and wall time. Build and run mixed-language
consumers before drawing ABI conclusions. Require an explicit fallback
test for every excluded input class before enabling a production dispatcher.
