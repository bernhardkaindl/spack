# Stock clingo: peak RSS with shorter buffer lifetimes

2026-12-31 · Independent check on `solver/stock-buffer-checks`. The measured
trees were **A** `21aa83b84497c969de905711126f5f670a98b76e` and
**B** `9929b2a702c18df295f3930eaae9cab4c3df79e5`, not this report
branch. B releases the temporary ASP lines and quotes after joining and
the diagnostic literal/symbol lookup after primary search. This tests
the two changes together, not their individual contributions.

**Missed the target of at least 3% lower conflict peak RSS in each
order.** B saved 32,896 KiB (1.418%) in AB and 32,872 KiB (1.417%)
in BA, using `(A − B) / A`. Wall time moved in opposite directions;
these shared-host samples do not establish a speedup.

## Process peak through answer or exception

Rows are in launch order. CPU and wall in seconds.

| Pair | Request | Arm | Peak KiB | CPU | Wall |
| --- | --- | --- | ---: | ---: | ---: |
| AB | Conflict cold | A | 2,319,532 | 47.510 | 48.143 |
| AB | Conflict cold | B | 2,286,636 | 48.055 | 48.658 |
| BA | Conflict cold | B | 2,286,152 | 47.375 | 47.836 |
| BA | Conflict cold | A | 2,319,024 | 49.153 | 49.707 |
| AB | SAT cold | A | 2,320,352 | 44.191 | 44.556 |
| AB | SAT repeat | A | 350,280 | 11.974 | 12.018 |
| AB | SAT cold | B | 2,289,204 | 45.331 | 45.737 |
| AB | SAT repeat | B | 316,208 | 11.750 | 11.765 |

SAT peak fell by 31,148 KiB (1.34%) cold and 34,072 KiB (9.73%) on
the answer-cache hit. Just one pair each, not replicated. A process
high-water mark cannot identify which phase or allocation set the peak.

## Parity checks

All eight paired children exited 0, including expected catches. No time
or memory limit fired. Each request passed post-answer checks before
the next launch. For each workload the complete sorted ASP bytes, five
control files in load order, full key, observed cache paths, settings,
inventory and chosen externals matched. Paths under `concretization/v2/`:

| Workload | ASP bytes | Key input bytes | Entry name |
| --- | ---: | ---: | --- |
| Conflict | 32,908,620 | 33,051,486 | `25ngkhbyiflo3jahahhyufurv3s7bv7d` |
| SAT | 32,908,618 | 33,051,484 | `qyqmis665lymfa66ufhwerpk22o32c2e` |

Every primary search enumerated eight models. Each callback's symbol
count and costs, all ordered winning symbols, and native search statistics
excluding timings matched. All 37 winning costs equalled the lower
bounds. Nonzero SAT costs by zero-based index:
`2:6 3:20 7:2 11:41 14:391 15:1 16:2 26:7 30:4 32:1 33:4 36:1690`;
conflict adds `0:1000`.

**Conflict.** All four misses ran primary and secondary controls; no
store, cache entry or DAG. Spack reported the MPI conflict despite a
native optimum. All 609,132 ordered winning symbols matched, including
589,163 hidden diagnostic atoms. One 703,166-entry diagnostic lookup
per search. The secondary model matched in full: 44,645 reasons,
56,964 causes and six errors. Both ordered message lists (one preview,
six final), their arguments, ten cause-tree traversals, stdout/stderr
(0/1,950 bytes) and exception type, arguments, attributes (`printed=True`)
and text (1,861 bytes) matched exactly. Ordered primary/secondary symbol
JSON SHA-256 prefixes: `8e9b8ea5030c1ae0` / `625dcf883a034896`.

**SAT.** Each cold miss stored one answer. The 19,965 ordered winning
symbols matched (JSON SHA-256 prefix `944bb1098d6d6256`). Each repeat
hit its unchanged entry without importing clingo, creating a control or
running callbacks. The cached model count describes the cold solve.
Across arms and repeats, both streams were empty and the serialized
answer, 36 criteria, result fields, input mapping and full DAG matched.
All 100 ordered roots satisfied their requests. Checked closure,
395 node records and hashes, 3,102 typed edges (649 with virtuals),
compiler flags, and 1,197 boolean, 607 string and 72 list variant
values. Answer JSON SHA-256 prefix `57557c85a60b0153`.

## Method

* Verified clean, pinned trees before and after the runs. Used the
  [stock fixture](dev-log-stock-measurements.md) and the 100
  [ordered roots](share/spack/qa/pubgrub/baseline.py) at `135eea9d0b58`.
  The conflict changes only root zero, `hdf5+mpi` → `hdf5~mpi`; root
  one remains `netcdf-c+mpi`. Local builtin
  `9bf2c8fb37535a40d59fc22394c0647becf7ab04`, `packages.yaml` SHA-256
  prefix `40f15611c6ac8049`. Seven external candidates; GCC 14.2.0 and
  glibc 2.39 selected, target `zen2`. Shipped unified solve, minimal
  duplicates, reuse and answer cache enabled, solver timeout zero.
  Primary controls: `tweety`, `domain,0`, `usc,oll`, `opt`. No active
  environment, mirrors, upstreams, bootstrap or network.
* Ubuntu 24.04.5 x86-64, CPython 3.12.3 `-Bs`, `PYTHONHASHSEED=0`,
  no solver randomization, bytecode writes disabled and a fresh empty
  `PYTHONPYCACHEPREFIX`. Only clingo **5.5.0 LEGACY**. The private verifier initially
  assumed all shared objects lived in `site-packages`; preflight rejected
  the linked library in the same installation's `lib64`. Before any solve,
  I pinned both the extension and `libclingo.so.4.0` (SHA-256 prefixes
  `1986379cf68fa121` and `1aae65fc1f326434`). I checked actual mappings
  after each native run.
* Two cold conflict pairs, AB then BA, followed by SAT A cold/repeat
  then B cold/repeat. Separate exclusive `flock -x -w 1800` on
  `p342-measure.lock` per pair. Fresh processes, nice 15, core dumps
  off, 4 GiB address space, 235 s per child plus 4 s kill grace.
  Each cold run starts with a separate private home, store and caches;
  only its own repeat reuses them. No OS page-cache flush.
* Wall (`monotonic`) starts at parent launch. Process CPU (`process_time`)
  and Linux peak RSS (`getrusage(RUSAGE_SELF).ru_maxrss`, KiB) include
  startup, not subprocess totals. Parse `Spec` inputs, call
  `ensure_compilers_in_configuration()`, create `asp.Solver(context=ctx)`,
  call `solve_with_stats(specs)` and stop at `result.specs` or the caught,
  fully reported `UnsatisfiableSpecError`.
  Exclude lock wait, fixture prep, export, checks and shutdown.
* Private `sys.monitoring` return probes (`--capture winner`) record
  callback costs and counts, not losing models. Keep references to
  the existing winner, secondary symbols and joined program/key strings
  for post-answer export. Never sample the raw ASP list, copy the
  diagnostic index, retain frame dictionaries or extract extra symbols
  during timing. This is an instrumented API measurement, not an
  unobserved CLI run. The winner reference can extend its lifetime on SAT.

An initial A conflict completed (2,324,404 KiB, 46.359 CPU / 46.869 wall
seconds) but my post-export check incorrectly expected sorted physical
lines. Spack sorts **statements**, including multiline rules. The check
stopped before B; this unpaired A is excluded. I removed that assertion,
kept the measured child unchanged and restarted the pair with fresh homes.
All 19 comparison files and both streams also matched the new A.
