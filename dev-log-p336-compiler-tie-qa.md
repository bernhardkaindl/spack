# P3.36 — configured compiler variant ties

`solver/p336-compiler-tie-qa`, base `3b69b9c591b918dbe1689ce74a8448b6b186c4c0`,
2026-12-31.

## Offline preflight

Used the builtin setup from `share/spack/qa/check_clingo_diagnostics.py`
with a checkout-local launcher in place of the diagnostic workload.
`nice -n 15 timeout -k 4 80 python3 -IB` confirmed Python 3.12.3, clingo
5.5.0 **LEGACY**, cached builtin recipes, minimal duplicates and an empty
private store. Private config, home and caches; bootstrap, mirrors, upstreams,
reuse and concretization cache off. The worktree links the existing release
worker (SHA-256 `17e55e8c01a91a5fd8f2170148ac029d39b0417cc5a10ed304e678db534cf74c`).
No build, installation or change to host configuration.

The host has GCC 14.2.0 and Clang 20.1.2 targeting glibc 2.39. The builtin
`gmake` recipe needs only one C client with Guile disabled. GCC `lto` defaults
off under `@9:+bootstrap`; LLVM `flang` defaults off. Use explicit provider
and guard variants so both choices still apply under `architecture_only`.
No solves in preflight. Pylance workspace lookup timed out.

## Same release, different variant penalties

`BuiltinRecipes.test_native_same_version_compiler_variants` passed in
**104.701 s** (one method, eight serial pairs; `nice -n 15 timeout -k 4 200
python3 -IB` via the private launcher). Configured two bare externals at the
same prefix with the same host compiler attributes, replacing both compiler
lists for each case. `gmake~guile %gcc` chose `languages=c,c++ +bootstrap
~lto` over `+lto`; `gmake~guile %llvm` chose `+clang ~flang` over `+flang`.
Each selection held in both list orders. No installed compilers, other client
or other release participated.

`check_native_preferences` used stock `asp.Solver` and the `maxsat` factory
with clingo retry forbidden. All eight comparisons had native IPC and matched
on typed edges, sharing, variants and root hash. The launcher also compared
the complete `baseline.graph` dictionaries, including every node hash.

| Compiler | Completion | Nodes / edges / variant entries | Root hash | Compiler hash |
| --- | --- | --- | --- | --- |
| GCC | `default_variants` | 5 / 6 / 20 | `chqtasgln3iy7qwqzekszrdekyexa2us` | `tket6qipsvszqd7ja6r32megzovjvnfx` |
| GCC | `architecture_only` | 5 / 6 / 8 | `u37yotgupol4aybjkewxf76hqxqomukx` | `66cky5zna2uaidxk2ds2rvmq2t3tkd53` |
| LLVM | `default_variants` | 4 / 3 / 35 | `zzion2eiwrr6jvdm6uv7vnku3ttymhnp` | `k5cyeri2m3dc3th5bfulizpjuqduis44` |
| LLVM | `architecture_only` | 4 / 3 / 6 | `gnxk5ijq6zld62ywudekydelrjcuomko` | `kinwycorb6ynhjhh4zfa4vecmxfrqadd` |

No production bug observed in these eight pairs. They tie on release, not
on non-default variant penalties. The Pylance syntax service timed out.
After wrapping three lines reported by Ruff, lint, touched-range formatting,
Python 3.8 grammar and `git diff --check` passed.

## Equal variant charges — mismatch on `2d7f39521c22`

Two more serial factory pairs (`nice -n 15 timeout -k 4 90 python3 -IB`,
same isolation) held GCC 14.2.0, `languages=c,c++ +bootstrap`, `gmake~guile
%gcc` and `architecture_only` fixed. Traded a single non-default Boolean
between `+binutils +lto` (A) and `~binutils ~lto` (B). Verified the selector
offered both C providers in the requested order. The stock 37-component
cost vector was unchanged across the two list orders.

| Choice | Compiler hash | Root hash |
| --- | --- | --- |
| A | `r2co7vldcpx4ji63axldzjga74qzonzq` | `cnltrr6cfkq42ikm6wtqualmksdkjr5x` |
| B | `nu62zutqij5jabycxicidsoxjqvrz4mo` | `uxu66z2bmoex4wey7xtodf2w5tzkpgjo` |

A then B matched on A. **B then A failed**: stock still chose A; native
accepted B without retry. This is a compiler variant and graph regression,
not evidence for a generally valid clingo tie-break by hash or by position.

## Guard

At convergence, inspect only the selected compiler's same-release peers
with different variants. Intersect the selected clients' hard constraints
and compare effective worker variant charges by priority, including active
discounts, plus package policy cost. Refuse an ambiguous choice rather than
invent a clingo tie-break. No change to the worker or to the stock solver.

`test_native_same_version_compiler_tie_retry` passed in **4.062 s**. All
eight guard checks (both modes, both orders, GCC A/B above and LLVM
`+lldb +flang` / `~lldb ~flang`) reached the expected retry exactly once
with the original inputs. The fallback was mocked, not counted as a native
pass and did not execute clingo.

## Final scoped validation

Combined serial run via the same isolated launcher, `nice -n 15 timeout -k 4
235 python3 -IB`: **2 tests passed in 116.428 s**. The eight uncached legacy
comparisons all matched the full graphs and hashes in the table after the
guard. All eight ambiguous cases still reached the mocked fallback exactly
once; repeating each with a hard pin to the first flag combination returned
the requested compiler natively, without another fallback.

To select the same methods in a prepared Linux checkout with the release
worker, GCC 9+ and Clang:

```sh
nice -n 15 bin/spack python share/spack/qa/pubgrub/check_live.py --maxsat \
  BuiltinRecipes.test_native_same_version_compiler_tie_retry \
  BuiltinRecipes.test_native_same_version_compiler_variants
```

The stock mismatch was demonstrated only on the GCC `architecture_only`
tie. The guard is conservative, not a proof of all alternate assignments.
No broader compiler inventories, multi-client assignments, package builds
or large benchmarks were tested.

Ruff lint on both files, formatting of the adapter and touched live-driver
range, Python 3.8 grammar and `git diff --check` passed. Pylance syntax
lookup also timed out on the adapter. Removed the private launcher, state
and worker link.
