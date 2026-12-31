# P3.47 — Why unified HPC100 restarts

2026-12-31 · `solver/p347-restart-profile` · base `859c19075f4d`

**Keep the epoch-local virtual matches.** The [P3.45](dev-log-p345-restart-cost.md)
workload still needed 13 restarts. Replaying a known recipe rule did
not reuse its MPI provider scan. Sharing those matches **within** each
epoch removed 47,640 checks per solve. Median Python CPU for replayed
parents with MPI edges fell from 0.615 to 0.429 s. No change to the
53 requests, their order, worker decisions or typed result.

## Where the restarts come from

One fresh profile recorded `RecipeDomains.request` axis additions,
the parent and triggering rule, `DomainChanged` exceptions and actual
worker writes by `exchange_snapshots` invocation (a Python epoch).
All 13 restarts came from new variant choices for already materialized
recipes. There were **32 invalidations of 22 recipes**: 17 dependency
requests, eight conflict alternatives, six competing-root alternatives
and one unsatisfied recipe requirement. None came from widening targets,
compiler unmixing, a failed search or a timeout.

An invalidation interrupts the current expansion, not the whole frontier.
`competing_edges` also collects multiple invalidations in one root expansion.
This gives 28 interrupted `Metadata.expand` calls, 13 restarted frontiers
and 14 epochs. Ten further requests grew axes without invalidating a
cached domain, including three after invalidation in the same frontier.
The adapter replays cached rules as it declares unchanged domains; that
replay can itself force a restart before any send.

Frames are numbered from one; a dash means no worker request in this
epoch. Expansions include interrupted calls. The last column names the
new options, not necessarily the final selections.

| Epoch | Frames | Expansions | Why the epoch ended |
| ---: | ---: | ---: | --- |
| 1 | — | 1 | Competing root edges: `trilinos~kokkos`, `adios2~zfp`, `adios~zfp`, `axom~umpire`, `py-dask~distributed`. Both ADIOS domains also gained `~sz` before rebuilding. |
| 2 | — | 1 | The same Axom `+mpi+umpire` guard now reaches its second alternative, `~mpi`. |
| 3 | 1 | 101 | `axom+openmp+umpire` needs `umpire+openmp`; `gdb@10.1:+debuginfod` needs `elfutils+debuginfod`; Kokkos `~hpx~openmp~threads` requires `+serial` (Kokkos Kernels `+shared` also imposes `+pic`); NetCDF-C needs `hdf5+hl`; `openpmd-api@0.16.1:` needs `toml11 cxx_std=17`; `valgrind+boost` needs `boost+atomic+chrono+exception+system+thread`. |
| 4 | — | 97 | Replaying Trilinos `@14.4:+kokkos` requests `kokkos-kernels+blas+lapack`; Axom `+mpi+umpire` requests `umpire+mpi3_shmem`. |
| 5 | — | 96 | Those parents get farther: Trilinos needs `kokkos~complex_align`; Axom `+openmp+raja` needs `raja+openmp`. |
| 6 | 2 | 232 | Protobuf `@34:+shared` conflicts with `%gcc@:12` (try `~shared`); RAJA needs `camp+openmp`; Trilinos `~kokkos` conflicts with `+tpetra` (try `~tpetra`); Umpire `~mpi` conflicts with `+mpi3_shmem` (try `+mpi`). |
| 7 | 3–4 | 289 | Tar needs `zstd+programs`. |
| 8 | 5–7 | 332 | Arrow adds Boost `+filesystem`; LLVM when `%gcc+binutils` adds Binutils `+gas+ld`; `py-pyarrow@24.0.0` needs `arrow@24.0.0+python`. |
| 9 | 8–12 | 388 | `py-pyzmq@26.3:` needs `py-scikit-build-core+pyproject`; Trilinos `~tpetra` conflicts with `+amesos2` (try `~amesos2`). |
| 10 | 13–15 | 410 | `py-jupyter-events@0.7:` needs `py-jsonschema+format-nongpl`; Thrift `build_system=cmake` conflicts with `+python` (try `~python`). |
| 11 | 16–21 | 484 | Axom `+conduit~mpi` needs `conduit~mpi`. |
| 12 | 22–27 | 520 | Conduit `~mpi` conflicts with `+parmetis`; Trilinos `~tpetra` conflicts with `+ifpack2`. Try `~parmetis` and `~ifpack2`. |
| 13 | 28–32 | 525 | Trilinos `@17:~ifpack2` conflicts with `+muelu` (try `~muelu`). |
| 14 | 33–53 | 590 | Complete, reconstructed and validated. |

The first root pass compares preferred releases and their non-build
edges. Trilinos `@17.3.0+kokkos` pins Kokkos and Kokkos Kernels to
5.2.2, not 5.3.1. Both ADIOS consumers need `zfp@0.5.1:0.5` rather
than 1.0.1, and their SZ requirements are disjoint (`sz@1.4.12.3:1.4.12`
vs `sz@2.0.2.0:`).
Dask asks for Distributed 2026.7.1 rather than 2026.11.0. Axom imposes
`umpire+mpi3_shmem`, incompatible with Umpire's `~mpi` default.
Requesting the first new Boolean alternative interrupts that guard,
so only the next pass reaches the second one.

## How much work repeats

| Phase | Frames | SAT calls | Request bytes | Ordered selections | Expansions using cached rules |
| --- | ---: | ---: | ---: | ---: | ---: |
| Restarted epochs 1–13 | 32 | 2,125 | 9,179,762 | 29,025 | 2,845 / 3,476 |
| Final epoch | 21 | 1,674 | 2,741,121 | 24,559 | 510 / 590 |

Only ten frames redeclared `root`; epochs 1, 2, 4 and 5 never sent a
frame. All 53 frames were distinct. On the two baseline runs the first
13 epochs took a median 7.270 s of Python CPU inside `exchange_snapshots`
and 3.291 s of worker encoding and optimization. **Epochs 9–13 alone**
accounted for 25 of the 32 earlier frames and 2.924 s of worker time.
Trilinos grew from 38 to 76, 152, 304, 608 and 1,216 candidates as
successive conflicts exposed new options. Boost grew 55 → 1,448 → 2,896.

This is not a savings estimate. Earlier frames expose new demands,
unchanged recipes keep their rules, and the worker can revalidate cores.
Pre-opening the Trilinos chain or skipping frames changes the relaxation,
IDs or tie order. No such change, solver-result replay or cross-solve cache
was tried. See the [design](lib/spack/docs/solver/maxsat-design-considerations.rst).

## One measured change

`Metadata.expand` dominated the `cProfile` sample (19.292 s inclusive;
`encoding.maxsat` took 9.956 s including the worker). Even expansions
with cached rules used 7.240 profiled CPU seconds, versus 2.906 for
rebuilding invalidated recipe domains. These intervals can overlap.
The direct `Spec.satisfies` calls in `expand` took 2.375 profiled seconds.
Real recipe matches were already cached, but every `virtual:mpi` request
rescanned 120 Open MPI candidates.

The new `Metadata` table keys the raw allowed IDs by proxy and request.
Check each distinct range once per epoch, then apply per-parent filters
and intersections as before. Do not carry IDs to the next epoch: a
provider can gain candidates. Across the 12 epochs that materialized MPI,
421 scans became 24 (`mpi` and `mpi@2.3:` each time). Including the
unchanged provider construction checks, `_provides_virtual` calls for
MPI fell from 51,960 to 4,320 in both pairs.

Seconds, always A → B (base → change); execution order A/B, then B/A.
Private `process_time_ns` observers timed expansions and counted MPI
checks on both arms. MPI replay is the whole expansion of a cached-rule
parent that requested MPI, not just the matching loop. Intervals overlap.

| Interval | Pair 1 | Pair 2 |
| --- | ---: | ---: |
| MPI replay CPU | 0.643 → 0.431 | 0.586 → 0.428 |
| All cached-rule expansions CPU | 2.690 → 2.294 | 2.429 → 2.295 |
| All metadata expansion wall | 7.197 → 6.208 | 6.543 → 6.241 |
| Factory API CPU | 13.328 → 12.146 | 12.587 → 12.257 |
| Worker encode + optimize | 6.747 → 5.794 | 5.956 → 5.964 |
| Factory API wall | 21.057 → 18.516 | 19.211 → 18.826 |
| Process wall | 22.511 → 19.890 | 20.858 → 20.215 |

MPI replay CPU fell in all 11 applicable epochs in both pairs (median
total −30.1%). Median process wall fell 21.684 → 20.052 s (−7.5%), but
the unchanged worker also varied by nearly a second in pair 1. Do not
attribute all of that wall difference to this change or infer a new
ratio against clingo from two shared-host pairs.

## Verification

Used the offline P3.45 setup: `paired.py`'s
`trial("maxsat-factory", "hpc-100", "minimal")`, unified, no reuse or
answer cache, private empty store, warm provider index, seed 0. Ubuntu
24.04 Zen 2, Python 3.12.3, cached clingo 5.5.0 LEGACY, builtin
`9bf2c8fb3753`, configured externals and linked release worker
`17e55e8c01a9`. Each heavy case ran separately under the exclusive P342
lock at nice 10; lock wait excluded from 120 s search and 180 s trial caps.

* No retries. The profile and four trials matched every frame byte for
  byte (11,920,883 bytes, SHA-256
  `4a8a28e5e087bfc0dd528cffc97d6a32098e83d096cd391b5928bd7205039de6`).
  All 53,584 ordered selections, costs and search counters matched,
  excluding timing, RSS and response lengths. SHA-256 prefix of the
  ordered per-frame `[key, id]` lists in compact JSON: `1ed681005ed1a44b`.
  Final costs:
  `[6,22,0,2,41,0,1,2,31,0,0,0,0,7,0,11]`.
* `factory_problem`, `same_dag` and canonical typed JSON comparisons
  matched both P3.40 stock records: 100 ordered roots, 395 nodes, 3,102
  typed edges (649 with virtuals), 1,876 variants (1,197 booleans,
  607 strings, 72 lists), no eligible or reused hashes. SHA-256 prefixes
  of sorted compact JSON: roots `4893e642ef9b80bb`, nodes `74b1e0c2a3e1c27a`.
* One control per arm: `m4` matched all five frames, choices, costs and
  the P3.31 stock graph (9 nodes, 29 edges, 26 variants). `serial-hdf5-100`
  matched the same pre-search rejection without a frame; both P3.40 stock
  diagnostics passed `same_factory_conflict`.
* 13 focused `check_live.py --maxsat` tests passed, including builtin and
  mock provider cases, delta and core replay. The new regression failed
  on the base rescan, then passed with distinct MPI ranges and a wider
  Open MPI domain after restart. Ruff lint and scoped formatting, Python
  3.8 grammar, 3.12 compilation, targeted mypy 1.20.2 and whitespace passed.
