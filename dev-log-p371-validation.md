# P3.71 — preserve stock version errors before MaxSAT proofs

2026-12-31 · Base `62799b65e829`. **Confirmed a diagnostic regression.**
The [factory](lib/spack/spack/solver/maxsat/adapter.py) could report a real
contradiction while hiding a different root's input error. The
[new guard](lib/spack/docs/solver/maxsat-exact-conflicts.md#explicit-root-versions)
checks only prospective mandatory proofs, not candidate generation.

## Live comparisons

| Inputs | Stock before search | Original factory |
| --- | --- | --- |
| `fftw+mpi precision:=quad`, `m4@99` | `InvalidVersionError`: `No version exists that satisfies these input specs:` followed by `m4@99` | FFTW quad/MPI conflict |
| `hdf5~mpi`, `netcdf-c+mpi`, `m4@=99`, checksums required | `UnsatisfiableSpecError`: `No matching version for constraint m4@=99` | HDF5 MPI conflict |
| `cmake@master`, `fftw+mpi precision:=quad`, `m4@999:`, checksums required | `InvalidVersionError` listing `cmake@master, m4@999:` in order | FFTW quad/MPI conflict |

After the change all three retried stock with the original inputs and
matched exception type and text. No Rust worker or clingo search on
either side. An empty `SPACK_CONCRETIZER_REQUIRE_CHECKSUM` also counts
as present; CMake's declared `master` branch then fails the checksum filter.

[ASP setup](lib/spack/spack/solver/asp.py) registers reusable versions
and recipe declarations, filtering the latter for packages with code
when checksums are required. `define_ad_hoc_versions_from_specs` admits
a concrete input version by default, **not** a prefix. After collecting
other sources, `input_spec_version_check` tests `v.satisfies(spec.versions)`
and reports all failures together. A qualifying recipe declaration is
sufficient for that check. If none matches, defer to stock rather than
trying to reconstruct its full version inventory or invent an error.

## Controls and checks

* Without the checksum requirement, the same `m4@=99` plus HDF5/NetCDF
  reached a full stock search and diagnosed the MPI conflict. The factory
  still proved it natively. With checksums required, `m4@1.4` and
  `m4@=1.4.20` each retained the native FFTW proof.
* `fftw+mpi precision:=double,float` and `m4@1.4` required search. One
  worker, no retry. Stock and MaxSAT returned FFTW 3.3.11 and M4 1.4.21
  with identical ordered root hashes and complete `baseline.graph` JSON:
  46 nodes, 160 variant entries and 307 typed edges.
* Factory-only `serial-hdf5-100`, `shared-hdf5-100`, `fftw-quad`,
  `fftw-exact`, `fftw-split` and `jupyter-conflict` retained their
  expected 100/101-root diagnoses with zero workers and no retries.
* All three new error subcases failed before the fix. Afterward 21 focused
  builtin tests passed. Ruff lint, changed-range formatting, Python 3.8
  grammar, 3.12 compilation, targeted mypy 1.20.2 (`--follow-imports=silent`)
  and whitespace checks passed. Two unrelated formatting hunks in
  `check_live.py` predate the change.

## Replay

Private offline copy of the [factory fixture](dev-log-p347-fftw-pairs.md#workloads-and-measurement):
Python 3.12.3, cached clingo 5.5.0 LEGACY, builtin `9bf2c8fb3753`, same
compiler configuration and release worker. Fresh comparison processes,
empty store, hash seed 0, unified, minimal duplicates, no installed reuse
or answer cache. Serialized under the shared measurement lock
(`flock -x -w 1800`, nice 15, 180 s process timeout, 4 GiB address-space
limit). Two full stock searches. Rerun the focused cases in that fixture:

```sh
python3 share/spack/qa/pubgrub/check_live.py --maxsat \
    BuiltinRecipes.test_proof_preserves_version_validation \
    BuiltinRecipes.test_native_proof_with_available_versions
```
