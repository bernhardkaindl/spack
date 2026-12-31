# Stock clingo: what changes when only the build changes?

2026-12-31 | `solver/stock-reports` | **Six of eight deliberately
tie-sensitive mock requests changed variants across clingo builds.**
None changed between upstream Spack and the stock series at a fixed
binding. This is a release counterexample, not a frequency estimate.

## Separate the two comparisons

* Ran stock `asp.Solver.solve_with_stats` on unchanged upstream
  `c43c00b73ec7` and [stock-native-wait](dev-log-stock-native-wait.md)
  `21aa83b84497` with 5.5.0 LEGACY, 6.0.0.post93 and the
  [corrected 6 source build](dev-log-stock-fixed6.md). One new process
  per tree and binding. Compilers configured before solving; mock repo,
  unified, reuse and answer cache off, bootstrap off, no mirrors, seed 0,
  CPython 3.12.3. Each request used a new solver and one native call.
* For each of the **24 same-binding pairs**, the exact primary ASP and
  five ordered rules, serialized answer, full concrete graph, root hash,
  criteria, costs and model count matched between the two Spack trees.
* For each request on **unchanged upstream**, ASP, rules, package version,
  criteria and all 37 costs matched across builds. Both V6 builds picked
  the same graph. Against legacy, six selections changed root variant
  values, graph and hash. In a separate QA control, loaded the exact
  upstream program and rules on 5.5.0 with `optN`, limit 128. All eight
  enumerations exhausted uninterrupted. Counted only proven models with
  the original cost vector, projecting the listed root variants. Each
  changed choice was among the proven optima.

| Mock request | Policy | Proven models / maps | 5.5.0 | Both V6 builds |
| --- | --- | ---: | --- | --- |
| `mpileaks+debug` | A | 16 / 2 | `~shared+static` | `+shared~static` |
| `mpileaks~debug` | A | 8 / 1 | `+shared+static` | same |
| `mpileaks+fortran` | B | 16 / 2 | `~shared+static` | `+shared~static` |
| `mpileaks~fortran` | B | 16 / 2 | `~shared+static` | `+shared~static` |
| `mpileaks+opt` | C | 16 / 2 | `~shared+static` | `+shared~static` |
| `zlib+optimize` | D | 2 / 2 | `~pic+shared` | `+pic~shared` |
| `zlib~optimize` | D | 2 / 2 | `~pic+shared` | `+pic~shared` |
| `mvdefaults@0.9` | E | 2 / 2 | `foo=b` | same |

Apply just the indicated `packages:<root>` entry using a configuration
override around each request:

* A: `conflict: [{spec: "+static+shared", when: "+debug"}]`
* B: `require: [{one_of: ["+shared+static", "@:"]}]`
* C: `conflict: [{spec: "+static+shared", when: "+opt"}]`
* D: `conflict: ["+pic+shared"]`
* E: `variants: "foo=a,b"`

The ordinary solves did **not** enumerate all optima. For example,
`mvdefaults` returned the same `foo=b` graph with two callbacks on
legacy and one on each V6 build. The mock `zlib+optimize` root hash
prefix changed from `r2uqi247gp` to `h6axdvsih4` with one callback each.
Neither costs nor counts establish parity.

## Builtin control

Repeated `zlib+optimize` with policy D on **upstream only**, using
the [builtin and compiler fixture](dev-log-stock-measurements.md).
All three builds selected `builtin.zlib@1.3.2~pic+shared`, hash prefix
`pvuvcf72ps`, with two models. Full graphs, criteria, costs, 14,082,416
bytes of primary ASP and the five rules matched across builds. This is
not the mock `zlib@1.2.11` program. Do not extrapolate the mock rate to
builtin packages or the [HPC100 CLI result](dev-log-stock-warm-cli.md).
