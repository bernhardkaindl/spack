# P3.46 — Rejecting a locked MPI edit before search

2026-12-31 · Spack `9f429b8b6a279643ef938f27457fe44f3418e880` · opt-in MaxSAT

The incompatible `hdf5~mpi` edit exited 1 in **2.233167 s** with MaxSAT
versus **16.183366 s** with stock clingo. MaxSAT started **no worker** and
did not retry clingo. Both preserved the preceding lock exactly; the next
edit successfully repaired the environment. In [P3.45](dev-log-p345-cli-edits.md)
the failure took the worker **and** a full clingo retry.

## Why the rejection is safe

`netcdf-c` is a concrete **input**, not an offered reuse candidate. Its
actual build/link edge pins the first root's HDF5 hash. For this edge,
[`_concrete_edge_clauses`](lib/spack/spack/solver/clauses.py) emits the
child hash and [`literal_specs`](lib/spack/spack/solver/asp.py) retains
it even though it removes `depends_on` clauses. The [root unification
rules](lib/spack/spack/solver/concretize.lp) require one slot for this real
package. Its frozen `+mpi` cannot satisfy the explicit `~mpi`. Changing
reuse preferences cannot make a different hash fit that slot.

The [factory check](lib/spack/spack/solver/maxsat/adapter.py) uses the
original pair, not a stripped request, the selector's output or a recipe
dependency. It accepts only one direct unconditional nonvirtual link/run
edge and one opposite Boolean with an unambiguous, unconditional definition.
Build-only or test-only edges, partial solves, splices, providers, tools,
duplicate ambiguity, compiler constraints, flags, extra constraints and
nontrivial policy are not evidence. The rest of the concrete graph can
disqualify a proof, never supply the conflicting pin. See the
[design](lib/spack/docs/solver/maxsat-design.rst#reuse-and-retained-roots).

## Fresh CLI pairs

One sequence per backend, stock first. Seconds from immediately before
launching `bin/spack -e "$env" concretize` until process exit, capturing
both streams. Each invocation used a fresh process and the same environment
and caches as the preceding step **within** its sequence. Second manifest
root: `netcdf-c+mpi`.

| First root / operation | Exit (both) | clingo 5.5.0 LEGACY | maxsat | Worker starts |
| --- | ---: | ---: | ---: | ---: |
| `hdf5+mpi`, no lock | 0 | 16.548801 | 4.002525 | 1 |
| Unchanged repeat | 0 | 1.342332 | 1.580383 | 0 |
| `hdf5~mpi` | 1 | 16.183366 | 2.233167 | 0 |
| `hdf5+hl+mpi` | 0 | 14.975182 | 2.599191 | 1 |

The repeat printed `No new specs to concretize.`; it did not solve.
Stock answer counts were 1, 1, 1, 2, with unchanged answer mtime on
repeat and failure. MaxSAT had none. Separate untimed `-d` controls
confirmed native success in 9 and 8 rounds and `MaxSAT proved a root
link/run conflict without search` in between. No fallback or clingo
solve in these MaxSAT controls. The failure difference was 13.950 s
in this pair, not a general speedup estimate. Eight timed calls on one
shared host; no installed inventory, variance study or incremental backend.

### Exact comparisons

- Exit codes, manifests and lock bytes matched across backends at every
  step. The unchanged repeat and failed edit preserved the immediate
  pre-call lock's bytes, inode and nanosecond mtime. The failed manifest
  still requested serial HDF5. Initial lock: 91,365 bytes, SHA-256
  `fe481fed5f245407c182d0180668d710f315dfa09d4cac18d19f278bee1b9385`.
  Repair: 91,368 bytes,
  `fc5435115c0f97d84010d2a4225935953a2be282e3f807732f7c0e74f1067475`.
- Compared ordered lock inputs and hashes. Initially `hdf5+mpi`
  (`246x2le2xfnjokj2cwxlmb726uqjjvds`) preceded `netcdf-c+mpi`
  (`ipx7qutlicgua7zjisewxvbbawvbeh6e`). Repair put retained NetCDF-C
  first and `hdf5+hl+mpi` second. Both hashes stayed the same.
- Traversing from those roots reached all 54 nodes, 227 non-flag variants
  (137 booleans, 68 strings, 22 lists) and 374 typed edges (129 carrying
  virtuals). Every concrete node record matched, including across repair.
  SHA-256 of the sorted compact JSON node map was
  `5b0c3befa92e7a178609b94b3b96c09355e9a7647827bf8b3f8ad8df0ec155dd`.
  Substituting only P3.45's `spack.commit` reproduced both P3.45 lock digests.
- Both streams were byte-identical on all successes. On failure the
  stderr header naming both inputs and the numbered stock cause matched
  byte for byte: **`'hdf5' is already concrete, and does not satisfy '~mpi'`**.
  Stock then printed `Analyzing the cause of the failure, this may take
  a moment...` on stderr and `No additional error causes discovered` on
  stdout. MaxSAT emitted no stdout. Its stderr instead identified the
  explicit request, retained `netcdf-c@4.10.1` and hash, and `hdf5+mpi`
  pinned to HDF5 1.14.6 and hash on the build/link edge. The environment's
  existing advice about `--force` and `unify: when_possible` or `false`
  was also visible because the native exception had not already been
  printed. Stock stdout/stderr: 42/252 bytes; MaxSAT: 0/650.

## Validation and replay

Follow [P3.45's replay](dev-log-p345-cli-edits.md#replay) at the measured
revision with only stock and MaxSAT. Same Ubuntu 24.04 Zen 2 host, Python
3.12.3, cached clingo 5.5.0 LEGACY, local builtin
`9bf2c8fb37535a40d59fc22394c0647becf7ab04`, cached release worker SHA-256
prefix `17e55e8c01a9`, six compiler entries (`40f15611c6ac`); selected
external GCC 14.2.0 and glibc 2.39. Verified all 13 shipped concretizer
settings except the backend choice. Separate private homes, configs,
stores and caches, no bootstrap, mirrors, upstreams or network, bytecode
off, `PYTHONHASHSEED=0`. Warmed the local provider index but no answers.
Held the shared measurement lock before `timeout -k 8 240 nice -n 19`
per timed sequence, with a 110 s subprocess cap per CLI call. No timeouts.

In the same private setup these selectors passed:

```sh
bin/spack python share/spack/qa/pubgrub/check_live.py --maxsat \
  BuiltinRecipes.test_native_retained_edge_conflict \
  BuiltinRecipes.test_native_incremental_environment \
  BuiltinRecipes.test_native_proven_conflict \
  BuiltinRecipes.test_native_conflict_uses_clingo_diagnostic
```

The new regression forbids worker and fallback for both input orders,
checks native repair with ordinary reuse disabled, and exercises the guards.
In separate factory controls the two backends returned identical exception
classes and full messages for `hdf5~mpi+unknown`, `hdf5~mpi api=invalid`,
`hdf5 mpi=neither` and `hdf5@999:~mpi`. The malformed Boolean previously
reached domain expansion and leaked `ValueError`; prevalidation now hands
it to stock `InvalidVariantValueError` handling. The extra version constraint
still reached clingo through the restricted-domain retry, preserving its
additional causes. None of these controls contributed to the CLI times.
