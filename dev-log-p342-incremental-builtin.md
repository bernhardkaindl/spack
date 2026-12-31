# P342: can the bounded clingo worker carry a builtin MPI conflict?

## 2026-12-31 - fixed input before grounding

`solver/p342-incremental-builtin` from [P341](dev-log-p341-incremental-worker.md)
`79dffe4c5469`. QA only. Test one builtin fixture against the existing
limits. Do not shorten the result, lift a limit, or benchmark a fallback
in isolation if the sequence cannot be delivered.

Used the isolated worktree's `bin/spack python`, cached **5.5.0 LEGACY**,
local `spack-packages` `9bf2c8fb37535a40d59fc22394c0647becf7ab04` as the
only repository (`builtin`, not `-m`), external GCC 13.3.0 with C, C++
and Fortran. Private home, configuration, empty store, cache, state and
temp; no bootstrap, installs or downloads. Seed 0, bytecode disabled,
`MALLOC_ARENA_MAX=2`, one build job, serial, nice 19, no core files.
Verified `RLIMIT_AS` soft and hard **2,147,483,648 bytes**. The
[QA settings](share/spack/qa/check_clingo_optima.py) select stock
`clingo`, unified, minimal duplicates, no reuse or answer cache, 15 s
solve timeout with errors. Static analysis off.

Ordered roots:

1. `mpi`
2. `fftw@3.3.11+mpi` (A), `fftw@3.3.11~mpi` (B)
3. `pfft`
4. `mpi-serial@2.5.3 cflags="-g -O1"`

Require `mpi-serial` for `mpi` and `[{one_of: ["+mpi", "~mpi"]}]` for
`fftw`. PFFT requires both `mpi` and `fftw+mpi+pfft_patches` regardless
of the edit. The conflict is in the pinned recipe, not a synthetic
error or a changed configuration.

Ran A and B under one 35 s outer timeout, intercepting the stock
driver's load before any native control construction. Required the
[production preflight](lib/spack/spack/solver/incremental.py) to
decline both for `multi-member one_of requirement`. FFTW group 0 had
two members on each. Checked required and forbidden facts and equality
of the two QA programs, including rule text and editable domain.

| Input | ASP bytes | Guarded bytes | Enabled guards | Setup s | Probe wall s |
| --- | ---: | ---: | --- | ---: | ---: |
| A | 14,101,303 | 14,245,015 | 0,3,5,6,8,9 | 1.870 | 8.235 |
| B | 14,101,305 | 14,245,015 | 1,2,4,7,8,9 | 1.751 | 2.475 |

Both fit the 24 MiB text cap; 849 possible packages, 32 possible
virtuals, 142,866 rule bytes included in guarded text, 8 of 10 bits
changed. Peak virtual size 1,511,788 KiB and peak RSS 450,240 KiB
across the two preflights. These are input checks, **not solves** or a
speed comparison. Still to test: actual worker display, memory,
deadlines and complete 128 KiB reply, before any paired comparison.
