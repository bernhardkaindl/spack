# Stock CLI: warm indexes, answer cache disabled

2026-12-31 · Combined stock tree `aeaa4854de88`, not the untouched
reference or the report branch. **No consistent HPC100 wall-time win.**
Corrected clingo 6 was 0.250 s slower in AB and 1.017 s faster in BA.
It took 0.913 s and 3.294 s longer to report the MPI conflict, with a
**reproducible difference in the order of causes**.

## Launch to exit

A = clingo 5.5.0 LEGACY; B = [corrected 6.0.0 V6](dev-log-stock-fixed6.md)
(`5f6132db2438` with clasp `6563e046f523`, local Release build).
Seconds. AB and BA give each process's wall time in that pair; the
remaining columns are means of those two observations.

| Input | AB | BA | Wall | Outside | Front | ASP | Order | Load | Ground | Search | Tail |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| HPC100 A | 39.362 | 41.447 | 40.405 | 0.626 | 0.736 | 6.483 | 0.150 | 1.836 | 9.601 | 18.050 | 2.923 |
| HPC100 B | 39.612 | 40.430 | 40.021 | 0.688 | 0.738 | 5.530 | 0.139 | 0.971 | 7.724 | 21.080 | 3.151 |
| Conflict A | 38.878 | 37.328 | 38.103 | 0.821 | 0.819 | 5.683 | 0.122 | 1.566 | 8.046 | 16.850 | 4.196 |
| Conflict B | 39.791 | 40.622 | 40.206 | 0.647 | 0.781 | 5.423 | 0.134 | 0.927 | 7.755 | 21.529 | 3.011 |

Monotonic wall includes startup, parsing, tracing, output to files and
shutdown. Outside = wall less `start` to `complete`/`aborted`. Front ends
at `clingo.setup`, ASP at `ordering`, Order includes control creation
through the start of `load`. Search = `solve` to `search-end`, including
callbacks and waits. Tail runs from there through reconstruction and JSON
or diagnosis. B loaded and grounded faster but searched longer (10 vs 8
models). In the conflict tail, secondary facts/load, ground, solve and
format-to-abort averaged 1.166/2.390/0.129/0.279 s on A and
0.764/1.027/0.163/0.713 s on B. Two pairs on a shared host; even ASP
setup varied before clingo import. Not a speedup estimate or default change.

## Output checks

* All four HPC100 exits were 0, with no non-trace stderr. **Byte-identical**
  ordered JSON stdout (8,085,269 bytes, SHA-256 prefix `bf61ca8b6765d6f6`).
  Checked all 100 roots in request order, both `+mpi` constraints, each
  root's graph closure and all 5,057 node records. The 395 distinct DAG
  hashes, package hashes, typed variants, flags and 3,102 dependency edges
  including types and virtuals (649 edges with virtuals) matched.
* All four conflicts exited 1 with empty stdout. The primary model carried
  one initial error; Spack passed 609,132 facts to the diagnostic solver.
  Removed only stderr trace lines verified against `events.jsonl`. The
  full 1,950-byte reports matched within each build but **not between**
  builds (SHA-256 prefixes A `513e8e2755ea27bf`, B `c7d25da739a1cbdd`).
  In explanation 5 the explicit `netcdf-c+mpi` request moved from last
  to first among sibling causes (line 25 to 19); every other byte matched.
  `ErrorHandler.get_cause_tree` appends parents in diagnostic model order,
  not sorted order. This is an ordering difference, not a different MPI
  conflict. Raw streams and traces retained privately.

## Reproduction

Use [all 100 ordered roots](share/spack/qa/pubgrub/baseline.py) at
`135eea9d0b58`; change only root zero to `hdf5~mpi` for conflict.
CPython 3.12.3, Linux `zen2`, `PYTHONHASHSEED=0`, no user site or bytecode.
One isolated home, config, cache, state and data tree; empty store, local
builtin `9bf2c8fb3753`, no mirrors, upstreams or network. Baseline
[compiler fixture](dev-log-stock-measurements.md) (`packages.yaml` SHA-256
prefix `40f15611c6ac8049`): LLVM 18.1.3/20.1.2 and GCC 12.4.0/14.2.0/13.3.0
(13 with and without Fortran). Selected external GCC 14.2.0 and glibc 2.39.
Set `PYTHONPATH` to A's extension directory or B's `prefix/python`;
checked module paths and B's mapped library and build IDs.

```bash
spack --color=never -c bootstrap:enable:false \
  -c concretizer:concretization_cache:enable:false solve --trace-dir "$new_dir" -j "${roots[@]}"
```

Warm once with A and `m4+sigsegv` (excluded). Compiler cache (six outputs)
and provider, patch and tag indexes kept their hashes and mtimes throughout;
only the empty binary index was rewritten. Run HPC100 AB, conflict AB,
HPC100 BA, conflict BA. Per pair take `flock -x -w 1800 p342-measure.lock`
outside timing; each fresh process nice 15, 4 GiB address space, cores off,
235 s timeout plus 5 s kill grace. All eight traces confirmed cache and
input dumping off, no cache events, one expected `clingo.start` version/API
and a finished search. No retries.
