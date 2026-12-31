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
