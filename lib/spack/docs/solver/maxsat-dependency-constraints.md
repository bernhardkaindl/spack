# Named dependency constraints in the MaxSAT adapter

For a unified solve with `concretizer:reuse: false`, a builtin package can
request a named dependency at a declared version or range, with unconditional
Boolean variants. For example, `m4 ^libsigsegv@2.14` constrains a direct
dependency. `gdbm ^ncurses@6.4~termlib` constrains a dependency reached
through `readline`.

The adapter adds requested variant choices to the existing recipe domain.
It intersects the constraints on each shared package when matching real
edges. The request neither creates a root nor adds an edge. Before returning
the DAG, `Spec.satisfies` checks each original input separately: there must
be a matching direct dependency of any type or a path made entirely of
link/run edges. A match under another root is insufficient.

If the selected graph lacks that path, Spack retries the original request
with clingo. For example, clingo can enable an optional dependency that
the native search left disabled. This retry is not a proof of a conflict.
Partial rounds, retained or reusable artifacts, splices, propagation,
compiler constraints, virtuals and providers, duplicate-prone build tools,
and nested or conditional input edges are outside this subset.
