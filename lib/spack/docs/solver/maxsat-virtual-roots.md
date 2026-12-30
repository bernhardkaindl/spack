# Virtual roots in the experimental MaxSAT solver

The Linux factory can solve fresh `zlib-api` and `mpi` requests, including
version ranges, repeated inputs and shared consumers. It uses the configured
first provider (`zlib-ng` or `zlib`, `openmpi` or `mpich`) or a single
unconditional provider requirement. The virtual stays in the input: `mpi@3:`
constrains the provided MPI interface, **not** the Open MPI package version.
Root preferences apply to the real provider, including in `when_possible`.

Spack retries the original request with clingo if the provider is ambiguous,
the roots and selected consumers lack a common virtual version, or a partial
round would omit an input. A second explicit provider, non-toolchain reuse
candidates (including externals), pinned or targeted roots, explicit input
edges, splices and unmodeled package policies also require clingo. Without
a hard provider requirement, a non-default root version or variant needs a
retry: another provider might allow the preferred root selections.

With the release worker available, run from the checkout:

```console
bin/spack python share/spack/qa/pubgrub/check_live.py --maxsat \
  BuiltinRecipes.test_native_virtual_roots BuiltinRecipes.test_native_virtual_root_guards \
  BuiltinRecipes.test_native_virtual_root_retry BuiltinRecipes.test_virtual_root_result_mapping
```

The parity cases forbid fallback and compare ordered root hashes, the input
mapping and every typed edge and variant in the concrete graphs.
