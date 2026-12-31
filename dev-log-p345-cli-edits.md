# P3.45 — Editing a locked MPI environment from the CLI

2026-12-31 · Spack `48a569479f8668b5cd6b848e47a6ff8d61ecf229` · experimental

**All three backend settings yielded identical locks, output and exits.** Native
MaxSAT took 13.615 s less than stock on the initial solve and 12.221 s less
on the compatible edit in this run. The incompatible edit went back to
clingo, and the unchanged repeat skipped solving. Neither measures native
solver performance.

## Process wall, seconds

One four-command sequence per backend, in column order on a shared host. Each time is
one fresh `bin/spack -e "$env" concretize` through process exit, including
startup, output and any retry. No factory harness, `--force` or quiet mode.
The second manifest root stayed `netcdf-c+mpi`.

| Step and first manifest root | Exit | clingo (stock) | maxsat | clingo-incremental |
| --- | ---: | ---: | ---: | ---: |
| Initial `hdf5+mpi`, no lock | 0 | 17.103278 | 3.488282 | 16.697443 |
| Unchanged `hdf5+mpi` | 0 | 1.311827 | 1.269236 | 1.272638 |
| Incompatible `hdf5~mpi` | 1 | 15.516249 | 15.239121 | 15.566226 |
| Compatible `hdf5+hl+mpi` | 0 | 14.859789 | 2.638520 | 14.246687 |

### What ran

- Measured MaxSAT worker starts: **1, 0, 1, 1**. Separate **untimed**
  `-d` controls on independent copies of the three solve inputs confirmed
  native success in 9 rounds initially and 8 on repair. On failure the worker ran,
  then `MaxSAT falling back to clingo: no solution in the restricted MaxSAT
  domains` preceded `Starting concretizer`. The retained concrete root
  excludes the [pre-search proof](lib/spack/spack/solver/maxsat/adapter.py)
  used for two fresh requests. This is **not** a native UNSAT result.
- The equivalent three incremental controls all reported
  `clingo-incremental: fresh (multi-member one_of requirement)`. No guarded
  solve or reused grounding. Separate CLI processes also cannot share a
  live control. All six controls matched measured exits and lock bytes.
- Stock and incremental each ended successive steps with **1, 1, 1, 2**
  answer files in their respective cache namespaces; MaxSAT had none.
  All repeats printed `No new specs to concretize.` and preserved lock and
  answer-file mtimes. With no new roots, [environment dispatch](lib/spack/spack/environment/environment.py)
  returns before calling a solver. This was not an answer-cache hit.

### Failure and recovery

The CLI named `hdf5~mpi` and gave the hash of the retained `netcdf-c@4.10.1`. Its
reason was **`'hdf5' is already concrete, and does not satisfy '~mpi'`**.
It reported no additional causes. The recipe and lock explain why: NetCDF-C
requires HDF5 `+hl` and, with MPI enabled, `+mpi`. Its build/link edge pins
the same HDF5 as the other root. Restore MPI support rather than requesting
serial HDF5 under that consumer. Making `+hl` explicit exercised a real
one-root edit, not just a return to an unchanged manifest.

For every backend the failed manifest remained edited, but `spack.lock`
matched the snapshot taken immediately before that invocation **byte for
byte**, with unchanged inode and mtime. The repeat also preserved it. Initial
lock: 91,365 bytes, SHA-256
`5154880a8e463c1224e21051b35d21b31f532b1217cba64bdd72f9c9984906a6`.
Repair: 91,368 bytes,
`a5f44344c478ed4c5f4c141cf14318585d7fd30137e7819123b1de4e7ab56388`.

| Root | Initial / repeat lock position | Repaired lock position | DAG hash throughout |
| --- | --- | --- | --- |
| HDF5 1.14.6 | 1 `hdf5+mpi` | 2 `hdf5+hl+mpi` | `246x2le2xfnjokj2cwxlmb726uqjjvds` |
| NetCDF-C 4.10.1 | 2 `netcdf-c+mpi` | 1 `netcdf-c+mpi` | `ipx7qutlicgua7zjisewxvbbawvbeh6e` |

The **retained root comes first in the repaired lock**, not the manifest.
For each step, manifests, stdout, stderr and full lock bytes matched across
backends. I also compared the ordered `roots` array and the full JSON of
every `concrete_specs` entry by hash, not just the root hashes. Traversing
dependency hashes from both roots covered all **54 nodes**, **227 variants**
(137 booleans, 68 strings, 22 lists, excluding flag keys) and **374 edges**
including dependency types and virtuals (129 edges with virtuals). Both
roots use Open MPI 5.0.11.
Even across the repair the complete node map was identical: SHA-256 of
`json.dumps(nodes, sort_keys=True, separators=(",", ":")).encode()` was
`5b0c3befa92e7a178609b94b3b96c09355e9a7647827bf8b3f8ad8df0ec155dd`.

## Replay

Ubuntu 24.04, Zen 2, Python 3.12.3, cached clingo **5.5.0 LEGACY** on
`PYTHONPATH`, local builtin `9bf2c8fb37535a40d59fc22394c0647becf7ab04`.
Linked the cached executable (SHA-256 prefix `17e55e8c01a9`) as
`lib/spack/spack/solver/maxsat/worker/target/release/spack-maxsat`.
Copied the same six external compiler entries (`packages.yaml` SHA-256
prefix `40f15611c6ac`: LLVM 18.1.3 and 20.1.2; GCC 12.4.0, 14.2.0 and two
13.3.0 configurations). Selected external GCC 14.2.0 and glibc 2.39.

1. Per backend use a private `HOME`, `SPACK_SYSTEM_CONFIG_PATH`, `TMPDIR`,
   `SPACK_{CONFIG,STATE,DATA,CACHE}_HOME`, empty `config:install_tree:root`
   and `config:misc_cache`. Set
   `repos::` to only `builtin` at the local `repos/spack_repo/builtin`;
   set `mirrors:: {}` and `upstreams:: {}`. Under `bootstrap`, set
   `enable: false`, `sources:: []` and `trusted:: {}`.
   Use `PYTHONHASHSEED=0`, bytecode off, `GIT_ALLOW_PROTOCOL=file` and
   a private Python startup guard denying socket connections, DNS and
   network tools, counting successful `spack-maxsat --maxsat-stream` starts.
   No downloads, installs or live inventory.
2. Leave stock unmodified; for each opt-in set only `concretizer:solver`
   in the private config. Verified all 13 [shipped settings](etc/spack/defaults/base/concretizer.yaml)
   apart from that selector, including unified, minimal duplicates, reuse
   and answer cache on, solver timeout 0. Start with the manifest below.
   Before timing, use `bin/spack -e "$env" python` to check compiler entries
   without discovery and call `spack.repo.PATH.providers_for("mpi")` to warm
   each recipe index, with no lock or cached answers.

   ```yaml
   spack:
     specs:
     - hdf5+mpi
     - netcdf-c+mpi
   ```

3. In table order, change only the first spec between calls, not touching
   the file for the repeat. Preserve the same environment and caches within
   each sequence. Run groups under `flock -w 1800 "$lock"` followed by
   `timeout -k 8 240 nice -n 19` on the driver, releasing between groups
   (stock repair in its own 120 s group). Pass the prepared environment
   directory to this loop from the checkout. Check streams, lock snapshots
   and graphs across backends outside the timer.

```python
import subprocess, sys, time
from pathlib import Path

env = Path(sys.argv[1]).resolve()
manifest, lock = env / "spack.yaml", env / "spack.lock"
initial = manifest.read_text()
assert not lock.exists()
argv = [Path.cwd() / "bin/spack", "-e", env, "concretize"]
for i, edit in enumerate(("hdf5+mpi", "hdf5+mpi", "hdf5~mpi", "hdf5+hl+mpi")):
    if i >= 2:
        manifest.write_text(initial.replace("hdf5+mpi", edit))
    before = lock.read_bytes() if i else None
    start = time.perf_counter_ns()
    p = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True)
    seconds = (time.perf_counter_ns() - start) / 1e9
    print(i, seconds, p.returncode)
    assert p.returncode == (1 if i == 2 else 0)
    if i in (1, 2):
        assert lock.read_bytes() == before
```

For route checks only, supply `-d` before `-e` on separate copies of the
pre-step manifest, lock if present and prior answer entries. No timeouts
or differences observed. Twelve timed calls, one host, no repetitions for
variance: not a stable speedup estimate or a test of installed reuse.
