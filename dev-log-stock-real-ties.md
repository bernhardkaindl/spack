# Stock clingo on the openPMD variant tie

2026-12-31 · `solver/stock-real-ties` · report base `c3beaaf31083`

**All six searches selected the same graph.** For the ordered builtin roots
`hdf5~mpi openpmd-api`, neither changing the clingo build nor switching
between `duplicates: none` and `minimal` changed a single variant. This
tests one [known tie](dev-log-p355-openpmd.md), not how often ties change
the answer. It neither establishes a tie-break rule nor re-proves the tie.

## Selected graph

1. `hdf5@1.14.6~mpi` — `l3jtopng5bhvselouybnqmp7x7j4fbsg`
2. `openpmd-api@0.17.1~hdf5+mpi` — `yyr7yd6tfmks64d5g5dxtx3epym6f3pp`

No openPMD → HDF5 edge. Both openPMD and its dependency `adios2@2.13.0+mpi`
(`hcwhewppik45qf43vd354rzxaqy5aslj`) have build/link edges to
`openmpi@5.0.11` via `mpi`. Checked input satisfaction and closure. Ordered
root serializations, all 88 DAG hashes and node dictionaries, compiler
flags (all empty), 650 edges including type masks and virtuals (219
annotated), and **all 475 variants** (295 Boolean, 146 string, 34 list)
matched byte for byte, including transitive nodes. SHA-256 prefixes of
sorted-key compact JSON: ordered hash list `45f65d837fdd551e`, DAG hash
to `to_node_dict()` map `0d4cdafdc86e2658`.

## Inputs and search results

Within each strategy, raw and sorted ASP and all five rule files in load
order matched byte for byte **before search** (LF-joined rules SHA-256
prefix `42732bac13938251`). Settings and seven external candidates also
matched. Search columns are choices/conflicts.

| Duplicates | Raw / sorted ASP bytes | Sorted SHA-256 prefix | 5.5.0 | Post93 | Corrected 6 |
| --- | ---: | --- | ---: | ---: | ---: |
| `none` | 22,615,104 / 22,541,550 | `9ffde749c514615f` | 3,843/71 | 3,794/52 | 3,785/52 |
| `minimal` | 22,603,065 / 22,529,509 | `96ad4563ba87c2f3` | 4,207/78 | 4,430/71 | 4,434/71 |

Each search exhausted with eight models and one reported optimum, not a
uniqueness test. All 36 ordered criteria and 37 winning costs agreed across
builds per strategy. Nonzero costs (zero-based):
`3:2 11:5 14:84 26:7 30:4 32:1 33:4`, plus `36:567` only for `minimal`.
Legacy `summary.lower` matched the winner; both V6 builds reported zeros
instead at `30,32,33` and, for `minimal`, `36`. Intermediate costs differed
at callbacks 0 and 4 for `none`, 3 and 4 for `minimal` (zero-based).

The 4,206 winning symbols agreed as multisets, not in order. The 4,170
decoded attributes differed from legacy only in order. In 12 priority rows
legacy decoded two quote characters where V6 decoded an empty string.
The two V6 serialized answers matched within each strategy.

## Method

Clean upstream Spack `c43c00b73ec7`, builtin `9bf2c8fb3753`, CPython
3.12.3 `-Bs`, hash seed 0, Zen 2, [compiler fixture](dev-log-stock-measurements.md)
`40f15611c6ac8049` (GCC 14.2.0 and glibc 2.39 selected). Verified module
paths and mapped extension/library SHA-256 prefixes: LEGACY 5.5.0
`1986379cf68f/1aae65fc1f32`, `6.0.0.post93` `62800ea2c577/1710cc9daf75`,
source `6.0.0` `0ac5678463c2/880cb353a8ba` (clingo `5f6132db2438` with
clasp `6563e046f523`).

One fresh offline `asp.Solver(context=ctx).solve_with_stats(specs)` per
cell after `ensure_compilers_in_configuration()`, `unify: true`, reuse,
answer cache and bootstrap off. Private empty home/cache/store per process.
Exclusive P342 `flock -x -w 1800` before each 235 s cap (4 s kill grace),
nice 15, 4 GiB address space, no core dumps. No reruns or timing comparison.
