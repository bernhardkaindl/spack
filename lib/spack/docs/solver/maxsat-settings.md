# MaxSAT settings and remaining clingo requirements

This is the **production factory** path, not the
standalone QA adapter. Keep clingo available. Selecting `maxsat` changes no
other default. **Any variant value difference from stock clingo is a bug**,
including a missing or extra value on a reused node, compiler or build tool.
An equal objective, valid DAG or faster solve is not an exception.

## Which settings reach the solver?

- The [schema](../../spack/schema/concretizer.py) also applies to `spack.yaml`
  and group `override`. In increasing [priority](../../spack/enums.py):
  builtins and [shipped defaults](../../../../etc/spack/defaults/base/concretizer.yaml),
  configuration files (including system, site and user), active environment,
  custom `-C`, command line `-c`, then the active spec group's override.
  Read the merged `concretizer:` section. [Environment preparation](../../spack/environment/environment.py)
  reads `force` **before** entering the groups.
- `spec` and `install` use [spec pairs](../../spack/concretize.py) or the
  environment path used by `concretize`. Before solving, these paths and
  [`spack solve`](../../spack/cmd/solve.py) ensure compilers are configured
  and call [`create_solver`](../../spack/solver/__init__.py) with the current
  context. Direct `asp.Solver` callers bypass the switch. `concretize_one`
  takes one solve regardless of `unify`; concrete inputs can bypass search.
- [MaxSAT](../../spack/solver/maxsat/__init__.py) inherits the ASP selector
  and calls [`solve_round(native=True)`](../../spack/solver/maxsat/adapter.py)
  on copies. It requires Linux, Python 3.9+, only `builtin` repositories,
  an executable release worker and a supported host toolchain. ASP output
  or setup-only requests, `develop`, unsupported inputs or metadata, worker
  failures, restricted UNSAT and rejected result mappings retry the **original**
  request through stock ASP. A proven [root conflict](maxsat-exact-conflicts.md), hard
  timeout or internal error raises instead. Setup-only and ASP cache hits
  need not run clingo.
  Malformed root variants go to stock validation before worker startup,
  even if there is no other contradiction (`test_native_invalid_variants_before_search`,
  `test_proof_preserves_input_validation`).
  An unpinned Boolean guard with [competing repairs](../../../../dev-log-p355-openpmd.md)
  can also require stock, even for unified solves. A wildcard does not
  pin a Boolean. Wildcards on conditional definitions defer to stock.
  Check `fallback_reason`, `-d` or `solve --timers --stats`, not just SAT.

## Coverage by effective setting

**Support** means shared or native behavior in the admitted subset.
**Guard** means an explicit ASP route. **GAP** means no corresponding guard;
distinguish choice differences from ASP-only optimizations. Defaults below
are shipped values, not an assertion that schema validation inserts them.

Evidence names are inspected tests, not new pass claims. Unmarked methods are
`BuiltinRecipes` in [`check_live.py`](../../../../share/spack/qa/pubgrub/check_live.py)
(`--maxsat`); **A** is adapter-only, **M** is `MockRecipes`, **C** is
[`test/concretization/core.py`](../../spack/test/concretization/core.py),
**E** is [`test/env.py`](../../spack/test/env.py). Stock tests specify the
reference behavior; neither those nor adapter tests prove native routing.

| Setting and default | Support, guard or gap | Evidence / missing check |
| --- | --- | --- |
| `solver: clingo` | **Support**: `maxsat` opts in. `clingo-incremental` is a separate clingo backend: legacy 5.5.0 for session reuse, stock rounds. | `test_native_injected_context`, `test_native_solver_guards`; C `test_incremental_changed_inputs_and_rounds`, `test_maxsat_fallback_preserves_inputs` |
| `force: false` (schema; absent from YAML) | **Support**: off when omitted. `true`/`--force` clears environment pins instead of syncing; it does not disable reuse. An explicit API argument wins. One retained input's direct link/run hash can contradict a Boolean edit of the other root. | `test_native_incremental_environment`, `test_native_force_environment`, `test_native_retained_edge_conflict` ([lock preservation and recovery](../../../../dev-log-p346-locked-proof.md)) |
| `unify: true` | **Support**: joint solve. `false` solves per root. Serial MaxSAT defers clingo loading until fallback. **Guard**: [actual process pools](maxsat-independent-bootstrap.md) still prepare clingo in the parent, even with `jobs=1`. | `test_native_solver_and_environment`; A `test_independent_roots`; E `test_environment_concretizer_scheme_used`; [independent dispatch tests](../../spack/test/concretization/independent.py) |
| `unify: when_possible` | **Support**: maximize coverage per round in bounded domains; carry validated deployments. **Guard**: buffer all rounds and retry from scratch on a late refusal, including ambiguous partial variant choices. | `test_native_partial_rounds`, `test_native_late_round_fallback`, `test_partial_variant_imposers`, `test_jupyter_variant_parity` |
| `reuse: true` | **Support**: [selector](../../spack/solver/reuse.py) includes local and buildcache candidates. `false`/`--fresh` still allows configured externals, group `needs` and retained pins. `dependencies`/`--reuse-deps` filters out root matches. **Guard**: named `^` constraints require `false`. Non-external compilers can be eligible even with `false`; see the inventory guard below. | `test_native_reuse_sources` (mocked store/mirror), `test_native_group_needs`, `test_native_reused_variant_parity`, `test_native_non_external_compiler_inventory` |
| `reuse` mapping: `roots: true`, `include: []`, `exclude: []`, `from` defaults to local + buildcache | **Support**: `roots: false` is dependency-only. `from[].type` selects `local`, `buildcache`, `external` or `environment` (optional `path`; without it use the environment factory). Per-source `include`/`exclude` replace global filters. A selected splice is a candidate as deployed, not as built. Omitted external source adds unfiltered externals; explicit includes also admit implicit libcs. | `test_native_reuse_environment_path_filters`, `test_native_reuse_spliced_environment`, `test_native_external_compiler_filter`; A `test_included_environment_filters_and_pins`; C `test_selecting_reused_sources` |
| `targets.granularity: microarchitectures`, `targets.host_compatible: true` | **Support**: shared [`candidate_targets`](../../spack/solver/input_analysis.py); `generic` filters by vendor, `false` widens the host family. Expand the configured targets when none of the initial choices can use a matching non-build dependency. Check compiler and edge compatibility. **Guard**: no matching target or domain budget exceeded. | `test_native_target_reuse`; A `test_target_domains`, `test_shared_target_refinement` |
| `compiler_mixing: true` | **Support**: competing GCC and Clang clients can share a family or use different build sets. A direct Clang pin on a fresh C/C++ client can leave Fortran to GCC if no matching Clang provides Fortran. `false` or `[]` enforces one compiler identity per language in the root non-build closure; a list exempts named clients, not their dependencies. **Guard**: Flang choices; restricted mixing with partial rounds, retained roots or inventory beyond bare host externals. | `test_native_compiler_unmixing`, `test_native_unified_mixed_compilers`, `test_native_clang_with_implicit_fortran`, `test_native_shared_compiler_families`, `test_native_compiler_policy_guards` |
| `duplicates.strategy: minimal` | **Support**: route pure build edges to tagged tool/compiler slots; `none` requests singletons. **Guard**: `full` needs ASP's reachability-based limits; excessive slot domains also retry. | `test_native_settings_retry` (unified and partial); M `test_generic_build_slots`, `test_sibling_build_dependencies_share_a_unification_set` |
| `duplicates.max_dupes` (integers ≥1; `default` and `fortran` 1, other 19 shipped entries 2, including `c`, `cxx`, `gcc`, `llvm`) | **Support**: named cap then default under `minimal`; `none` ignores overrides. A single C or C++ slot constrains fresh clients during unified and partial selection. Two mandatory GCC or Clang releases can share a fresh C/C++ solve. **Guard**: insufficient slots, ambiguous mandatory releases, or partial coverage with reserved slots. Simultaneous Clang and built LLVM need two `llvm` slots. | `test_native_mixed_compiler_guards`, `test_native_partial_compilers`, `test_native_separate_compiler_versions`, `test_native_partial_compiler_limits`, `test_distinct_llvm_compiler_and_library` |
| `splice.explicit: []` | **Support**: shared [`execute_explicit_splices`](../../spack/solver/asp.py) uses `target`, hash-bearing `replacement`, `transitive: false` or `true`. Missing hash is an error. **Guard**: e.g. virtual roots, named dependency constraints or unrepresentable carried graph. | `test_native_explicit_splices`, `test_native_partial_splices`, `test_native_partial_splice_retry` |
| `splice.automatic: false` | **Guard**: `true` always needs ASP's ABI choices and costs, not post-solve substitution. | `test_native_settings_retry` (before native setup); C `test_concretization_cache_stores_automatic_splice` |
| `timeout: 0`, `error_on_timeout: true` | **Support**: zero is unlimited. Positive seconds bound each native search including refinements, not setup or the whole environment. **Guard**: positive + `false` needs clingo's best available incumbent; `false` alone does not. | `test_native_deadline_and_interrupt`, `test_native_solver_guards` |
| `os_compatible: {}` | **Support**: Linux uses libc compatibility instead of the directional target-OS → source-OS list in both backends. **Guard**: non-Linux or no unique eligible host glibc. | `test_native_linux_libc_compatibility` exercises both mapping directions. |
| `externals.completion: default_variants` | **Support**: [shared parser](../../spack/externals_config.py) fills missing variants; `architecture_only` preserves omissions. Host compiler discovery consumes the selected externals. | `test_configured_externals`, `test_native_architecture_only` |
| `static_analysis: false` | **GAP** (optimization only): `true` selects ASP graph pruning; native `RecipeDomains` uses `NoStaticAnalysis` for targets regardless. No retry. | `test_native_static_analysis` (same graph with pruning on/off and `zlib-api` required to use `zlib`); E `test_static_analysis_in_environments` |
| `concretization_cache.enable: true`, `concretization_cache.url` defaults to `$misc_cache/concretization`, `concretization_cache.entry_limit` to 1000 | **GAP** (performance): native MaxSAT neither reads nor writes ASP answers. `RecipeCache` is request-local. Retries share the stock cache keyed by generated ASP and rules. `false` disables that cache; custom paths and limits (`0` disables pruning) apply to ASP. | [Repeat regression and cache requirements](maxsat-cache.md); `test_native_concretization_cache` (private cache, native bypass and ASP-output retry across a variant edit); C `test_concretization_cache_roundtrip`, `test_concretization_cache_count_cleanup` |

## Smallest production safeguards first

1. **Check slots on every accepted round.** `validate_compilers` checks
   active hashes, not compiler edges internal to reused build tools. See
   [compiler preferences](maxsat-compiler-preferences.md) for the checked
   subset and remaining mixed-language, release and ABI cases.
2. **Do not silently narrow reuse.** Stock `possible_compilers` adds installed
   compilers even with `reuse: false`. The factory retries on non-external
   compilers in the store, selected sources, concrete inputs and previous
   deployments. See `test_native_non_external_compiler_inventory`,
   `test_native_non_external_compiler_rounds`,
   `test_native_historical_compiler_inventory` and
   `test_native_library_only_llvm_inventory`. Native support would need to
   preserve compiler-only dependency hashes without making them independently
   selectable. See C
   `test_compiler_with_dependencies_is_reused_when_reuse_is_false` and
   `test_concretize_with_reused_compiler_and_no_configured_compilers`.
3. **Check compiler ties.** Host compilers pay concrete variant
   penalties, including with `reuse: false`. Distinct equal-cost hashes at
   one release retry with clingo. See `test_native_same_version_compiler_variants`
   and `test_native_same_version_compiler_tie_retry` for both orders and
   completion modes, `test_native_same_version_compiler_prefixes` for
   identical variants at different prefixes, C
   `test_compiler_selection_when_external_has_variant_penalty` and
   [variant ties](maxsat-verification.md).
4. **Separate configuration errors from retries.** Each `reuse.from` entry
   requires `type` in the shared schema. Reject `reuse.from: [{}]` before
   constructing a selector, not as a solver refusal. Deferring bootstrap
   in process pools will require coordinating worker retries.

For each parity case fix inputs, merged settings, recipes and inventory;
forbid fallback and compare input mapping, round coverage, typed variant maps,
dependency edges and reuse hashes across the entire graph. An unalignable
graph is not evidence of parity. For guard cases assert the reason and intact
retry inputs. See [`paired.py --factory`](../../../../share/spack/qa/pubgrub/paired.py)
and `test_distinct_variant_values_with_same_display`.
