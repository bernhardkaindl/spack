# P3.74 - Which stock CLI requests actually use clingo?

2026-12-31 | `solver/stock-reports` | Measured the combined stock branch
`aeaa4854de88` with **fresh CLI processes** sharing one private answer
cache. Changing the Python binding alone did not cause a cache miss.
An unchanged environment did not even ask for a cached answer.

## What ran

Mock recipes, Linux CPython 3.12.3, hash seed 0, unified solve, minimal
duplicates, reuse and answer cache on except for the explicit overrides.
Empty private store, local compiler discovery, no bootstrap or mirrors.
One new trace directory per invocation, `--dump-inputs` enabled. The
binding column is what was **on the path**, not proof that clingo ran.
Only searches produced `clingo.start`, `clingo.solve` and a control dump.

| Request, in order | Binding | Observed path |
| --- | --- | --- |
| `solve -j zlib+shared` | 5.5.0 | Miss, search, store |
| Same | 5.5.0 | Hit |
| Same, switch build | fixed 6 | **Hit**, no native comparison |
| `solve -j zlib~shared` | post93 | Miss, search, store |
| Restore `zlib+shared` | post93 | Hit on the original answer |
| `zlib+shared` with cache disabled, twice | 5.5.0 then fixed 6 | Two searches, no lookup or store |
| `solve quantum-espresso+invino fftw~mpi`, twice | 5.5.0 | Two misses, two searches and diagnoses, no store |
| `concretize -q`, new `zlib@1.2.8` environment | 5.5.0 | Miss, search, store |
| Unchanged `concretize -q` | fixed 6 | `environment.no-new-specs`, no cache access |
| `concretize -q --force` | fixed 6 | **Hit**, no native comparison |

All six `zlib+shared` commands returned the same 839 JSON bytes; the
`~shared` JSON differed. The original and both uncached commands sent
identical primary inputs and five ordered rule files. Both failed requests
exited 1 with the FFTW cause. The 1,102-byte lock was unchanged, including
mtime on the no-op. The forced command preserved its bytes.

## Repeating the check

Use a separate scratch home and config, cache, state and data roots.
Keep those paths fixed within this test. Run `bin/spack -m` from the
same source checkout, with `-c bootstrap:enable:false` and one binding
at a time on `PYTHONPATH`. First run a cache-disabled `solve zlib@1.2.3`
to pay for automatic compiler configuration before comparing JSON. For
the locked commands use `-e` with a fresh environment containing
`spack: {specs: [zlib@1.2.8], view: false, concretizer: {unify: true}}`.
Read `events.jsonl` and check for native inputs, not just exit codes or
wall time. For the uncached commands use `-c
concretizer:concretization_cache:enable:false` before the subcommand.

The first observer mistakenly retained `cache-` on its parsed labels
and stopped at the first assertion. Corrected the observer and repeated
the sequence with a new private home. No product change needed.

This is a deliberately chosen set of routes, **not** a population hit
rate. To compare binaries on a real report, [capture first](dev-log-stock-trace.md),
then force a real search on each build with the cache disabled. For an
environment work on a copy; `--force` alone is not a cache bypass.
