# P3.75 — stock version eligibility before MaxSAT proof and search

2026-12-31 · Base `690e61b3d28e` · experimental factory, not a change
to the default solver.

The [P3.71 guard](dev-log-p371-validation.md) covered explicit versions
only when a proof had already been found. It missed unqualified requests,
configuration and real candidate generation. On the base, the additional
[live tests](share/spack/qa/pubgrub/check_live.py) exposed six failures or
errors. A moving `libsigsegv` declaration was still selectable under
checksums. Separate comparisons found changes to M4's `sigsegv` variant
with both a configuration requirement and a guarded recipe requirement.

## Decision

Use [ASP's checksum predicate](lib/spack/spack/solver/asp.py) for fresh
recipe declarations of packages with code, before expanding preferences
and at every dependency depth. The environment variable's **presence**
matters. Neither retained artifacts nor configured compilers are fresh
declarations. Preserve the no-checksum ad hoc exact-input proof.

The [adapter](lib/spack/spack/solver/maxsat/adapter.py) checks original
abstract inputs and version policies before proof or search. Missing
declaration witnesses trigger the existing stock retry, not a diagnosis:
stock can see other sources. Possible packages need not appear in the
solution, and every member of a package-specific `require` matters.
Check all configured policies conservatively rather than duplicating
stock's possible graph. This can retry for an unrelated preference.
See [policy boundaries](lib/spack/docs/solver/maxsat-package-preferences.md)
and [proof eligibility](lib/spack/docs/solver/maxsat-exact-conflicts.md#explicit-root-versions).

## Checks

* Matched stock exception **class and text** before any worker or clingo
  search, including an unrelated invalid prefix alongside an FFTW proof,
  a package requirement `@99`, invalid `libsigsegv` choices even under
  `m4~sigsegv`, and malformed recipe requirements under both unconditional
  and inactive local guards. With checksums required
  (empty value), `lwm2` gives `InvalidVersionError`, `lwm2@=torus` gives
  `UnsatisfiableSpecError`, and a `cmake:version` preference for `master`
  gives `ConfigError`. Named moving dependency prefixes and exact requests
  also preserved the distinction. Partial rounds with `m4`, `lwm2`
  matched stock's `InvalidVersionError` before search.
* Conversely `packages:lwm2:version: ["1?"]` is irrelevant for
  `m4~sigsegv`. Retrying rather than surfacing the preference parser's
  `ValueError` returned the same valid stock result.
* A package-specific first choice of `@=1.4.22~sigsegv` can add a release;
  a recipe `requires` cannot. Ordered recipe choices and disabling a
  `+sigsegv` guard to keep a newer release are not captured by simply
  rejecting nonmatching candidates. Stock retry matched the complete
  variant selections and root hashes, including `~sigsegv` in all three
  M4 controls. A versioned requirement on `libsigsegv` encountered during
  expansion and an M4 choice guarded by `^libsigsegv` each retried after
  one worker and matched the stock graph (respectively `libsigsegv` 2.15
  and M4 1.4.20).
* With M4 1.4.21 and `libsigsegv` 2.16 marked moving, checksums enabled
  and preferences `1.4.19:` and `2.14:`, `m4+sigsegv` selected 1.4.20
  and 2.15. One worker, no retry; identical ordered hashes and complete
  `baseline.graph` JSON (9 nodes, 26 variant entries, 29 edges).
  For the dependency alone, disabling checksums or declaring no code
  restored 2.16 without retry.
* Ordinary `fftw+mpi precision:=double,float`, `m4@1.4` also took one
  worker without retry. FFTW 3.3.11 and M4 1.4.21, exact stock hashes
  and graph (46 nodes, 160 variant entries, 307 typed edges).
* Factory-only `serial-hdf5-100`, `shared-hdf5-100`, `fftw-quad`,
  `fftw-exact`, `fftw-split` and `jupyter-conflict` retained the expected
  100/101-root proofs with zero workers and no stock retries.
* The compatible [FFTW `ok100` workload](dev-log-p347-fftw-pairs.md#correctness-and-route)
  took one worker and no retry. The 100 ordered root hashes and complete
  graph (395 nodes, 1,876 variant entries, 3,102 edges) matched the
  previously recorded stock SHA-256 prefixes `4893e642ef9b80bb` and
  `74b1e0c2a3e1c27a` of compact, key-sorted JSON. No new stock HPC100 run.

## Replay

Private offline copy of the [factory fixture](dev-log-p347-fftw-pairs.md#workloads-and-measurement):
Python 3.12.3, cached clingo 5.5.0, builtin `9bf2c8fb3753`, compiler
configuration `40f15611c6ac` and release worker `17e55e8c01a9` (SHA-256
prefixes). Empty private store, no active environment, bootstrap, mirrors
and upstreams disabled. Hash seed 0, unified, minimal duplicates, no
installed reuse or answer cache for the direct comparisons. Shared
`flock -x -w 1800`, nice 15, 540 s process timeout, 4 GiB address-space
limit. These are correctness controls, not performance measurements.

29 focused builtin tests passed across validation, proof boundaries,
partial rounds, package policies, reuse and named dependencies. Ruff
lint, adapter and changed test range formatting, Python 3.8 grammar,
Python 3.12 compilation and whitespace checks passed. Core regressions:

```sh
python3 share/spack/qa/pubgrub/check_live.py --maxsat \
    BuiltinRecipes.test_native_preserves_version_validation \
    BuiltinRecipes.test_native_checksum_dependencies \
    BuiltinRecipes.test_native_version_policy_retry \
    BuiltinRecipes.test_native_proof_with_available_versions
```
