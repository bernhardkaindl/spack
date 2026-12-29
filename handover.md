# Handover: PubGrub solver for Spack

State on 2026-12-30. Background and earlier results are in the
[design document](lib/spack/docs/design/pubgrub-solver.md), which **does not yet include the
multi-build reuse round or the performance plan below**.

## Short version

- **Goal not reachable with the current approach.** Unmodified PubGrub 0.3.0 is not enough to
  make optimization as fast as clingo in all cases. It can find a solution quickly, but proving
  that a solution is optimal is weak and can use gigabytes of memory.
- **Front end is promising.** On real recipes the bounded prototype is far faster and smaller
  than clingo, but it does not optimize and does not run Spack's default settings.
- **Next decision:** may PubGrub's search core be forked or replaced? See [Plan](#plan).

## Requirements given by the user

1. PubGrub should eventually replace clingo as the default solver.
2. It must be faster or on par (same number of seconds) in every case a user would see.
   Expensive solves must be considerably faster.
3. `unify: true` and `unify: false` both count. Multiple solver requests running at the same
   time do **not** need to be considered.
4. Memory: at most 8 GB on large HPC solves, ideally no more than clingo.
5. Full feature parity, including the configuration in `etc/spack`.
6. Two benchmark iterations are enough.

## Repository state

Branch `solver/first-pubgrub-PoC-for-Linux-gcc-only`, last commit `f6e4707194be`.
Uncommitted: the files marked * below, plus this file. `uv/` is untracked, predates this work
and must be left alone.

| Path | Purpose |
| --- | --- |
| [lib/spack/spack/solver/__init__.py](lib/spack/spack/solver/__init__.py) | P0 `Solver` protocol and factory. clingo is the only production backend. |
| [share/spack/qa/pubgrub/src/main.rs](share/spack/qa/pubgrub/src/main.rs) * | Rust worker: offline fixtures and `--live` metadata protocol, phase timers. |
| [share/spack/qa/pubgrub/live.py](share/spack/qa/pubgrub/live.py) | Bounded real-recipe adapter (first solution, no optimization). |
| [share/spack/qa/pubgrub/encoding.py](share/spack/qa/pubgrub/encoding.py) * | Guards, cost chains, ordered optimization. |
| [share/spack/qa/pubgrub/compare_p1.py](share/spack/qa/pubgrub/compare_p1.py) * | Conditional clients and transitive pins against clingo. |
| [share/spack/qa/pubgrub/compare_reuse.py](share/spack/qa/pubgrub/compare_reuse.py) * | New: several cached builds per client, several shared dependencies. |
| [share/spack/qa/pubgrub/check_fixtures.py](share/spack/qa/pubgrub/check_fixtures.py) * | Exhaustive finite-domain tests. |

## Latest experiment: multi-build reuse

`N` clients each have three cached builds. Each build pins one (*independent*) or two
(*coupled*) of `D` shared dependencies, each with three hashes. Minimize rebuilds, then hash
rank. `cap` allows one rebuild fewer than the optimum, so it is unsatisfiable.

| Method | How it optimizes |
| --- | --- |
| clingo | Native `#minimize`, Spack's default control |
| explicit | PubGrub with cost chains over one choice per client |
| profiles | PubGrub choosing among all `3^D` shared hash assignments (limit 10,000) |
| cores | PubGrub conflict derivations plus a Python minimum hitting set |
| decompose | **Python** branch and bound per independent component, then one PubGrub solve |

Each cell is mean time of two runs and peak resident memory in MiB (Python host plus Rust
worker, including about 50 MiB baseline). `T/O` is the 10 s limit; `limit` means not attempted.

| Case `N×D` | clingo | explicit | profiles | cores | decompose |
| --- | --- | --- | --- | --- | --- |
| indep. 8×2 | 2 ms, 50 | 8 ms, 48 | 3 ms, 48 | 14 ms, 48 | 4 ms, 48 |
| coupled 8×2 | 2 ms, 50 | 9 ms, 50 | 4 ms, 50 | 42 ms, 50 | 4 ms, 50 |
| coupled 8×2 cap | 3 ms, 50 | 6 ms, 50 | 5 ms, 50 | 54 ms, 50 | 1 ms, 47 |
| indep. 32×4 | 4 ms, 50 | 2.5 s, 433 | 19 ms, 51 | 76 ms, 50 | 4 ms, 50 |
| indep. 32×4 cap | 5 ms, 51 | 50 ms, 61 | 10 ms, 50 | 37 ms, 50 | 1 ms, 46 |
| coupled 32×4 | 3 ms, 51 | 284 ms, 104 | 17 ms, 50 | 2.0 s, 50 | 8 ms, 49 |
| coupled 32×4 cap | 9 ms, 53 | 340 ms, 144 | 18 ms, 52 | 1.2 s, 52 | 8 ms, 48 |
| indep. 100×4 | 8 ms, 51 | T/O, 1356 | 21 ms, 53 | 240 ms, 52 | 7 ms, 52 |
| indep. 100×4 cap | 17 ms, 59 | 1.5 s, 478 | 22 ms, 53 | 248 ms, 52 | 1 ms, 48 |
| coupled 100×4 | 27 ms, 53 | 6.8 s, 1632 | 25 ms, 53 | T/O, 99 | 21 ms, 52 |
| coupled 100×4 cap | 113 ms, 63 | T/O, 2750 | 29 ms, 55 | T/O, 102 | 17 ms, 50 |
| indep. 100×8 | 7 ms, 52 | T/O, 1715 | 5.9 s, 2570 | 8.0 s, 54 | 6 ms, 53 |
| indep. 100×8 cap | 35 ms, 59 | T/O, 797 | 7.0 s, 2619 | 7.6 s, 54 | 1 ms, 49 |
| coupled 100×8 | 21 ms, 52 | T/O, 2765 | T/O, 2107 | T/O, 102 | 673 ms, 53 |
| coupled 100×8 cap | 3.0 s, 65 | T/O, 1544 | T/O, 2011 | T/O, 101 | 614 ms, 49 |
| indep. 100×16 | 8 ms, 52 | T/O, 1699 | limit | T/O, 100 | 5 ms, 53 |
| indep. 100×16 cap | 124 ms, 56 | T/O, 496 | limit | T/O, 99 | 1 ms, 49 |
| coupled 100×16 | 8 ms, 51 | T/O, 2064 | limit | T/O, 100 | T/O, 49 |
| coupled 100×16 cap | **50.5 s, 86** † | T/O, 1015 | limit | T/O, 99 | T/O, 48 |

† The runner's limit cannot interrupt clingo mid-search. It printed `timeout`, so this figure
comes from a separate run without a limit. Only this case is affected.

All completed results agreed on verdict and cost. 40 random small instances also agreed with
exhaustive search. Timed-out PubGrub runs have unknown real duration, and their memory figure
is what had been reached after 10 s, not a maximum.

### What it shows

- **No PubGrub-only method keeps up.** `explicit` and `profiles` grow exponentially in time or
  memory. `cores` stays small but needs too many solver calls (109 cores at 32×4).
- **`decompose` is often the fastest of all**, but it wins by optimizing outside PubGrub, and it
  fails once dependencies are densely coupled.
- **Memory is a real risk.** PubGrub 0.3.0 keeps every learned incompatibility. An earlier run
  under a 2 GB cap aborted with allocation failures. clingo stayed below 90 MiB here.
- **Hard cases exist for clingo too** (coupled 100×8 cap and 100×16 cap), so "considerably
  faster" is possible there in principle, but needs a strong optimizer.

## Earlier results worth keeping

**Synthetic, simpler reuse structure** (100 clients, clingo / PubGrub): optimum 6 / 9 ms,
conditional transitive reuse 6 / 13 ms, impossible cap 11 / 0.3 ms, blocked conflict 9 / 9 ms.
These rely on reductions that are only valid for that structure.

**Real recipes** (`duplicates: none`, reuse off, supported profile only):

| Case | clingo | PubGrub prototype |
| --- | --- | --- |
| `m4` | 9.3 s, about 0.9 GB | 0.32 s, about 55 MB |
| parallel I/O, 6 roots, 94 nodes | 15.8 s, about 1.3 GB | 1.2 s, about 68 MB |
| serial HDF5 conflict, 6 roots | 17.6 s, about 1.3 GB | 0.41 s, about 57 MB |

Do not read this as a speedup claim. Spack's defaults are `reuse: true` and
`duplicates: minimal`, and the prototype optimizes nothing. Where it matched, it matched
clingo's DAG. Time outside the measured region (process startup) adds about 0.5 s to both.

**clingo 100-root baseline** (`duplicates: minimal`): 36–38 s solvable, 43–47 s unsatisfiable,
1.6–2.1 GB. Setup 5.5–7.4 s, load 1.5–1.8 s, ground 7.5–9.6 s, search 13–18 s, unsat
diagnosis up to 9.7 s. The PubGrub prototype cannot run this workload yet.

## Plan

### Acceptance criteria (proposed, please confirm)

- **Time:** median no slower than clingo, or within the same whole second *and* at most 100 ms
  slower. Where clingo needs 10 s or more, at least 2× faster.
- **Memory:** summed peak of all processes no higher than clingo's, never above 8 GB.
- **Correctness:** same verdict and objective vector, legal DAG, useful unsat explanation.

### Cases to cover

Cold and warm start; single small, medium and large root; large environments with `unify: true`,
`false` and `when_possible`; small and large unsatisfiable requests; reuse from a large store and
build cache; concretization cache hit; test dependencies, externals, splicing; incremental
environment changes. Measure with the shipped defaults.

### Work, highest risk first

1. **Optimization kernel.** Needed: assumptions, learned clauses kept across bound changes and
   pruned to limit memory, native cardinality or pseudo-boolean constraints, and core-guided
   optimization (clingo uses `usc`). Options:
   - A. Fork PubGrub and add these. This amounts to building a CDCL optimizer inside it.
   - B. Keep the lazy Python metadata front end and use a Rust SAT/MaxSAT core, with PubGrub
     kept only for explanations, if useful. RustSAT with CaDiCaL is a candidate; **not yet
     evaluated**, including licensing and packaging.

   Recommendation: a small spike of B first, using `compare_reuse.py`.
   **Gate:** on every row above, no slower and no larger than clingo. Component decomposition
   and lower bounds can stay as preprocessing, not as the only method.
2. **Front end.** This is where most real time goes. Persistent index of evaluated package
   metadata, lazy and batched expansion, an in-process or persistent worker instead of one
   process per call, compact transport, and profiling of DAG reconstruction (0.55 s for
   94 nodes).
3. **Default settings.** `duplicates: minimal`, reuse, targets, compiler mixing, requirements
   and externals. Benchmark each as it lands; any of them can erase the current lead.
4. **Reuse index.** Load store and build cache records by name. If clingo can use it too, its
   times improve and the target moves.
5. **Unsat explanations.** Build the explanation only when needed and bound its cost.
6. **`unify: false`.** Spack already solves roots in a pool of up to 8 workers here, with a
   fresh process per root ([concretize.py](lib/spack/spack/concretize.py)). Use the same pool
   and load shared metadata before forking. From single-root figures, 8 clingo workers could
   need 7–10 GB (estimate, not measured), so cap workers by memory.
7. **`when_possible`.** Implement rounds that keep what was learned.
8. **Startup.** Share the concretization cache design, keyed by backend. Ship a prebuilt
   binary; no compile on first use.
9. **Gates in CI.** The case list above, equal deadlines for both engines, summed memory.

### Order

Kernel gate → optimization on real small roots with default settings → 100-root `unify: true`
and `false` → remaining features and cases → opt-in release → default switch. Stop and
reconsider if the kernel gate fails.

## Open questions for the user

1. Is it acceptable to fork or replace PubGrub's search core? If "PubGrub" itself is a
   requirement, requirement 2 is at serious risk.
2. Are the proposed limits (100 ms, 2× from 10 s) right?
3. Is `when_possible` as important as `unify: true` and `false`? The plan assumes so.

## Known issues

- `compare_reuse.py` does not enforce its deadline on clingo (†). Fix: solve asynchronously
  and wait in short slices.
- The Rust worker aborts on allocation failure instead of reporting a status.
- The design document's "Next gate" section is outdated by the experiment above.
- Raw results live outside the repository, in
  `~/.copilot/session-state/ef9689df-b30d-4487-8d23-3d99ad24a586/files/`
  (`p1-multi-reuse.jsonl` for the table above).

## Reproduce

```bash
qa=share/spack/qa/pubgrub
cargo build --manifest-path "$qa/Cargo.toml" --locked --release
python3 "$qa/check_fixtures.py"                  # 11 tests
bin/spack python "$qa/compare_p1.py" --check     # 28 fixtures
bin/spack -m python "$qa/check_live.py"          # 6 tests
bin/spack python "$qa/compare_reuse.py" --check 40
ulimit -v 8388608                                # 8 GB cap
bin/spack python "$qa/compare_reuse.py" --timeout 10 > p1-multi-reuse.jsonl
```

Host used: Linux x86-64, AMD EPYC 7763 (8 CPUs available), 31 GB, Python 3.12.3, clingo 5.5.0.
Spack unit tests need an isolated pytest here:

```bash
uv run --no-project --python /usr/bin/python3 --with 'pytest>=8,<9' \
  python bin/spack unit-test lib/spack/spack/test/concretization/core.py -k <selection>
```
