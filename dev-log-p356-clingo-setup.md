# P356: work before the clingo answer-cache lookup

## 2026-12-31 - shipped HPC100 setup profile

`solver/p356-clingo-setup` from `e36a5f6f887f`. This is the setup shared
by ordinary clingo, the incremental driver and retries through clingo.
A hit still has to emit the facts. Earlier [front-end changes](lib/spack/docs/solver/clingo-front-end.md)
already share configured compilers, bisect sorted version constraints
and use specialized writers for condition facts.

### Workload and boundary

* The 100 [baseline roots](share/spack/qa/pubgrub/baseline.py) in order,
  `hdf5+mpi netcdf-c+mpi` through `papi libceed heffte`. Worktree
  `bin/spack python`, CPython 3.12.3, `PYTHONHASHSEED=0`, verified cached
  clingo **5.5.0 LEGACY**, clean local builtin
  `9bf2c8fb37535a40d59fc22394c0647becf7ab04`. Private config, home,
  caches and empty store; offline, no bootstrap, downloads or installs.
  Serial, nice 19, one job, 3 GiB address space, 120 s process limit,
  exclusive `flock -w 1800` on `p342-measure.lock` outside the deadline.
* [Shipped settings](etc/spack/defaults/base/concretizer.yaml), including
  `reuse: true`, unified, minimal duplicates, no tests, static analysis
  off, answer cache enabled. The real selector passed six compiler
  externals (GCC 12.4.0, 13.3.0 twice, 14.2.0, LLVM 18.1.3 and 20.1.2)
  and glibc 2.39. No installed artifacts.
* Called `ensure_compilers_in_configuration`, `create_solver` and
  `solve_with_stats` in that order. Timed just `SpackSolverSetup.setup`.
  Captured raw output with `out=StringIO()` and sorted text at
  `_make_cache_key`. Unlike `setup_only=True`, this exercised production
  ordering and cache lookup. Stopped on the miss at `_run_clingo` before
  loading or grounding. These are **not** full requests or cache hits.

### Reference

One fresh setup took 6.391 process CPU / 6.827 wall s; a new solver in
the same process with recipe metadata warm took 3.880 / 3.977 s.
Both matched the separate profile's **33,014,549 raw bytes** (673,216
builder entries) and **32,908,618 sorted bytes** exactly, plus five rule
files in load order, inputs, reuse order and hashes. 1,266 possible
packages; key prefix `qyqmis665l`, as in the
[shipped-cache trial](dev-log-p343-default-perf.md).

`cProfile` on setup only: 22,124,319 calls in 14.151 s. Cumulative
seconds below overlap and include profiling overhead; they locate work,
not expected savings.

| Operation | Calls | Cumulative s |
| --- | ---: | ---: |
| `pkg_rules` | 1,266 | 8.606 |
| `_get_condition_id` | 73,085 | 4.416 |
| `spec_clauses` | 58,233 | 3.863 |
| `_variant_clauses` | 29,246 | 1.868 |
| `_record_possible_values` | 41,926 | 1.531 |
| `prevalidate_variant_value` | 41,926 | 1.323 |

Prevalidation called `has_variant` and `variant_definitions` 41,926
times each (0.235 and 0.283 s). Both scan the package's variant
dictionaries. Test whether one lookup per package class and variant name
**within one clause generator** helps. Cache definitions only, not the
42,512 `intersects` decisions or 42,487 calls to `validate_or_raise`:
the same name can have different applicable definitions on another spec,
and validators can reject different value combinations. No code change
at this checkpoint.
