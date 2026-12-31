# P3.39 — non-external compiler inventory

2026-12-31 · `solver/p339-inventory` · base `7030542eb017`

## Store and selector guard

**Status: guarded, not native compiler support.** `reuse: false` does not
mean "only external compilers". The real selector accepts a factory-supplied
GCC, while stock ASP also adds installed compiler packages independently of
the selector. MaxSAT skipped the non-external GCC and still returned SAT.
Before proving a conflict or starting a worker, check the selected inventory
and one unsorted installed-store query against the context's compiler tags.
Retry with clingo on a non-external provider of C, C++ or Fortran. Merely
being tagged is insufficient: `llvm~clang~flang` provides only `libllvm`.
No compiler is converted into an external, and no compiler dependency is
promoted to general reuse.

The supplied `check-inventory.py factory store` reproduced both failures
in a private store. The fixture is GCC 15.2.0 `qcnxttz` linked to host
glibc, with `packages:gcc:prefer: ["@15"]`. It appeared in selector output
only for the factory; the store-only case appeared in the database instead.

| `zlib-ng` source | Before (root / compiler) | Stock and after retry |
| --- | --- | --- |
| `SpecFilter` factory | `mqegxjy` / `3ps6rc5` (14.2.0) | `pssepq6` / `qcnxttz` (15.2.0) |
| Installed record | `mqegxjy` / `3ps6rc5` (14.2.0) | `pssepq6` / `qcnxttz` (15.2.0) |

Both new unified subtests failed on full DAG hashes before the change;
the partial case incorrectly made zero retries. The library control passed
(three tests, 28.476 s). After the guard, the unchanged reproducer matched
stock for both sources. Four `check_live.py --maxsat` tests passed in
75.607 s, using `BuiltinRecipes`:

- `test_native_non_external_compiler_inventory`: exact root hashes and
  explicit non-external compiler retry for both real sources.
- `test_native_non_external_compiler_rounds`: one real clingo retry with
  the original input list and materialized test selector; both opposing
  `zlib-ng` shared variants solved in two rounds with `qcnxttz`.
- `test_native_library_only_llvm_inventory`: GCC excluded by the filter,
  library-only LLVM in selector and store, no clingo retry. Rechecked after
  formatting (1.907 s).
- `test_native_external_compiler_filter`: existing filtered host compiler
  case stayed native.

## Historical compiler handoff

**Status: guarded on late rounds and concrete inputs.** After `28547a34be27`,
a second failure remained when the factory offered only the locked
`zlib-ng+shared` root, not its build compiler. Neither solver saw GCC 15
in the initial selector. Both reused `pssepq6` in round one. ASP then
offered the whole deployment in round two, choosing GCC 15 `qcnxttz`
for `zlib-ng~shared` (`h3oiuek`). Native silently chose GCC 14 `3ps6rc5`
(`s7yucum`). `test_native_historical_compiler_inventory` failed on zero
retries (16.788 s).

Check the validated previous deployment before adding its closure to the
next round. Do not expand every selected artifact to its build provenance
up front. The same guard inspects concrete input closures from round one,
as stock extracts them separately. For a concrete `pssepq6` input plus
`libsigsegv`, the earlier adapter already retried on restricted UNSAT;
it now reports the actual compiler limitation instead.

Final serial `BuiltinRecipes` checks:

- 3 passed in 91.975 s: `test_native_non_external_compiler_rounds`,
  `test_native_historical_compiler_inventory`, `test_native_late_round_fallback`.
  The historical case reached two native attempts and one real full-input
  retry, returned only the two clingo rounds with the locked first root and
  GCC 15 for the second, and retained the concrete input on unified retry.
  The simulated late worker failure emitted its expected warning.
- 4 passed in 59.408 s: the unified inventory, library-only LLVM and
  external compiler filter checks above plus `test_native_partial_splice_retry`.

## Conditions and limits

Serial `nice -n 19 timeout -k 5s`, one CPU, Python 3.12 `-SB`,
`PYTHONHASHSEED=0`, supplied cached clingo 5.5.0 LEGACY. Used
`check_clingo_diagnostics.py`'s builtin setup with the QA script in place
of its diagnostic case, `check_offline_build.py` isolation, a checkout-local
release-worker symlink, and private home, store and caches. Bootstrap,
mirrors, upstreams and answer cache disabled. No installs or downloads.
Ruff lint and changed-range formatting, Python 3.8 grammar, 3.12 compilation
and `git diff --check` passed. Pylance timed out. Removed the checkout-local
launcher, worker link and scratch state.

The refusal is conservative even if another compiler would win. This
does not model compiler-only closures, change standalone experiments,
or establish parity for all reuse sources. No other compiler families,
buildcache traffic, performance runs or full suite tested.
