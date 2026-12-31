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

## Conditions and limits

Serial `nice -n 19 timeout -k 5s`, one CPU, Python 3.12 `-SB`,
`PYTHONHASHSEED=0`, supplied cached clingo 5.5.0 LEGACY. Used
`check_clingo_diagnostics.py`'s builtin setup with the QA script in place
of its diagnostic case, `check_offline_build.py` isolation, a checkout-local
release-worker symlink, and private home, store and caches. Bootstrap,
mirrors, upstreams and answer cache disabled. No installs or downloads.
Ruff lint and changed-range formatting, Python 3.8 grammar, 3.12 compilation
and `git diff --check` passed. Pylance timed out.

The refusal is conservative even if another compiler would win. This
does not model compiler-only closures, change standalone experiments,
or establish parity for all reuse sources. Historical compiler candidates
introduced by concrete inputs or by an earlier partial result still need
separate verification.
