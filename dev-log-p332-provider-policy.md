# P3.32 — guarded provider preferences

Branch `solver/p332-provider-policy`, based on `8d6986b0ca12`. All solves
used the linked release worker and the existing clingo 5.5.0 Python path
via `bin/spack python` and `spack.solver.compat.clingo()`. No installations,
bootstrap changes, real inventory modifications, or persistent configuration.

## Checkpoint 1 — baseline

- Reproduced one factory retry per request: `unsupported virtual policy for
  zlib-api` with `libpng`, and `unsupported virtual policy for mpi` with
  both `hdf5` and `hdf5+mpi`. Factory clingo chose `zlib` (22 nodes,
  `ogmhnmiwr33ar7cbss6hlosykn3qk3nf`) and `mpich` (42 nodes,
  `xequr6fyohjtctuzfvmz3wq3sgm6al5q`). Existing hard-provider solves agreed
  for these inputs, but cannot represent the soft fallback.
- An initial multiline `spack python -c` probe failed with `SyntaxError`
  before running; reran as one `exec` statement. Pylance symbol lookup
  timed out; used the local source, runtime probes and live tests.

## Checkpoint 2 — bounded optimization

- Separated `prefer` from hard provider requirements. Generalized the MPI
  choice proxy so `zlib-api` can also use two real provider domains. Priced
  each nonmatching proxy choice once at requirement priority. Retry when
  the bounded optimum has positive cost, or the selected graph cannot
  demonstrate a unique preferred provider with consistent versions.
- Initial native probes matched all three root hashes without fallback.
  Inactive preferences (`m4`, `hdf5~mpi`) retried. Alternate factory checks
  matched every node for `zlib-ng` (22 nodes) and `openmpi` (49 nodes).
  With `zlib` nonbuildable, clingo selected `zlib-ng` and MaxSAT declined
  rather than claiming UNSAT.
- Initial Ruff checks found two long adapter lines, then one long test
  line after extending guard coverage; wrapped them. A full-file format
  check also reported pre-existing unrelated test formatting, left alone.

## Checkpoint 3 — regression tests

`share/spack/qa/pubgrub/check_live.py --maxsat` uses the configured factory
for both reference and candidate. New tests forbid fallback for supported
cases and compare root hashes, the input mapping, all graph nodes, typed
variants and dependency edges. Retry tests check original request identity,
blocked builds, conflicting policies, unsupported reuse and partial rounds.

- Initial five-method run: `test_native_provider_preference_retry`,
  `test_native_virtual_root_guards`, `test_native_preference_fallback`,
  `test_native_provider_preferences` and `test_native_policy_parity` passed
  (158.228 s).
- Virtual-root guard, retry and graph parity methods passed (3 tests,
  107.034 s). Updated the guard expectation to require a virtual-root
  reason instead of the previous blanket virtual-policy error.
- After adding the positive-cost guard, real blocked-provider retry,
  synthetic selector candidate, and both alternate providers: preference
  fallback plus the two new methods passed (3 tests, 92.224 s).
- Tightened validation of configured providers and required a direct link
  or run dependency. A focused probe confirmed default `hdf5` selected
  `mpich` with the same hash; `hdf5~mpi` retried with its input intact.
  Targeted, propagated and explicit `^zlib-ng` requests also retried.
- Final run of `test_native_preference_fallback`,
  `test_native_virtual_root_guards`, `test_native_provider_preference_retry`
  and `test_native_provider_preferences`: **4 passed in 95.280 s**. All
  four provider graphs matched with no fallback. The actual blocked-provider
  retry chose `zlib-ng`. No live-test failures at any checkpoint.
- `ruff check --no-cache` passed on both Python files. Ruff formatting
  checks passed on the adapter and the modified test range. `git diff --check`
  passed. Implementation, documentation and focused validation complete.

## Boundaries

One fresh unified built-in consumer with a direct virtual dependency, a
single unconditional provider name, the standard two-provider pool, and
default root choices. No new virtual-root, compiler, conditional policy,
multiple-root, retained/installed, test dependency, splice or propagation
support. Competing requirements and an unproven optimum stay on clingo.
