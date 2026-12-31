# Package preferences in the native MaxSAT solver

`variants`, `version`, and `prefer` are different policies. For example:

```yaml
packages:
  all:
    variants: "libs=static"
  m4:
    variants: "~sigsegv"
    version: ["1.4.17:1.4.19", "1.4.20"]
    prefer:
    - spec: "+sigsegv"
      when: "@1.4.19"
```

Here `m4` prefers 1.4.19, the newest matching release in the first range.
The active `prefer` rule favors `+sigsegv` over the `~sigsegv` default.
An explicit `m4~sigsegv` still constrains the result, but the solver can
choose another release to avoid the `prefer` penalty.

- A package's nonempty `variants` setting replaces the entire `all` setting.
  Spack parses strings and lists, filtering out variants the package does not
  define. An inactive conditional definition does not introduce a variant.
  Defaults determine which values are free; the recipe still determines the
  penalty for each other value. A literal `libs=shared` replaces the default
  set, while `libs:=shared` excludes all extra values.
- A package's `version` list expands in order, newest first within each
  range, keeping the first occurrence of overlapping releases. Remaining
  releases retain recipe order. Installed candidates are priced separately
  from fresh builds; a default is not a requirement to rebuild.
- `prefer` uses Spack's requirement parser. Each entry is an independent
  `any_of` group with an unrestricted last choice, not a ranked list.
  Active groups outrank the release and variant defaults. A matching member
  imposes its variant values; its `when` clause merely activates the group.

## Version eligibility

The factory checks `version` preferences and every versioned member of a
package-specific `require` group before proof or search. Stock validates
possible packages, not just selected nodes: even `m4~sigsegv` can expose
a bad `libsigsegv` preference. If the declarations cannot witness a member,
retry stock rather than raising a configuration error. The factory checks
all configured packages conservatively; even a malformed preference may
be irrelevant to stock's possible graph. An exact `require` member may
introduce a new release and change which variant wins. This check does
not turn `prefer`, `conflict` or `all` defaults into hard pins.

When `SPACK_CONCRETIZER_REQUIRE_CHECKSUM` is set, use stock's checksum
predicate for fresh releases of packages with code **before** expanding
ranges or sorting releases. This includes dependencies. Configured compiler
versions still participate separately in compiler ranking. A recipe
`requires` directive is not a source of ad hoc releases. Retry stock for
local versioned members, even under inactive local guards: stock emits
every member. Also retry for active versioned clauses during expansion
or final graph validation. Rejecting individual candidates need not
preserve group order or the option of disabling a guard to keep a newer
release. This is not a traversal of every possible recipe.
See the [factory comparisons](../../../../dev-log-p375-stock-validation.md).

## Provider preferences

For a fresh, unified request with one ordinary root, MaxSAT also handles a
single plain provider preference on a direct `zlib-api` or `mpi` link or
run dependency:

```yaml
packages:
  zlib-api:
    prefer: [zlib]
```

For example, `libpng` can select `zlib` instead of `zlib-ng`. Similarly,
`mpi: {prefer: [mpich]}` can select MPICH for `hdf5+mpi`. Both providers
in the supported pair (`zlib-ng` and `zlib`, or `openmpi` and `mpich`)
remain candidates. The shared virtual pays one requirement penalty for
any other choice, **not** a hard constraint or a per-consumer penalty.
Only a zero-penalty selection with a common virtual version, unambiguous
provider and default root choices is accepted. Other MPI providers are
outside this bounded search and cannot improve a zero requirement cost.

If the preference cannot be met, Spack retries the original request with
clingo, which may choose another provider. The same applies to virtual
roots with preferences, additional or conditional rules, compiler virtuals,
non-host reuse candidates (including externals even with `reuse: false`),
partial rounds and explicit dependency constraints. This path requires
`unify: true`, `reuse: false`, and the usual pair of configured providers.

The native path handles node-local Boolean and version preference rules.
Strong preferences on variants whose definitions require other variants
or dependencies, unmodeled virtual preferences, sticky or ambiguous variant
defaults, Git version preferences, and unknown release ranges go to clingo.
This is bounded candidate generation, not a guarantee of full
clingo optimization over ungenerated choices. The production parity tests
in `share/spack/qa/pubgrub/check_live.py` forbid fallback for supported cases
and compare variants and hashes across the dependency graph.
