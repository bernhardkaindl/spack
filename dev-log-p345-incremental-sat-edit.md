# P345: the first builtin SAT pair differs in the public model count

## 2026-12-31 - no-go under full stock parity

`solver/p345-incremental-sat-edit` from [P344](dev-log-p344-incremental-builtin-packet.md)
`d0b933a7964f`. **Stopped on A.** Both solves succeeded and the entire
recorded outcome and model matched. But stock returned `Result.nmodels`
**4**, the guarded proof **1**. The first wait was **16.725 s stock vs
19.773 s guarded**. No B, restore, reverse-order pair or retry. This
does not measure whether later edits could repay the initial cost.
No protocol, limit, production or test-code changes.

### What the packet comparison missed

The [driver](lib/spack/spack/solver/asp.py#L807) appends each callback's
model and copies `len(models)` through `Answer.nmodels` to the result.
The [proof](share/spack/qa/check_clingo_optima.py#L84) skips unproved
models and forwards only the first proved optimum. The
[recorder](share/spack/qa/clingo_incremental.py#L191) reports native
enumeration as `row.models`; `row.model` is the complete sorted winning
model. Neither is the public count, which is absent from `row.outcome`.

| A | Native models enumerated | `Result.nmodels` | `Result.optimal` | Answer rank |
| --- | ---: | ---: | --- | ---: |
| Stock `opt` | 4 | 4 | `None` | 0 |
| Guarded `optN` | 5 | 1 | `None` | 0 |

A private observer read the actual result at `Solver.solve` return on
both paths, before export. The child checked `(1, None, (0,))` in
process; the parent compared the stock tuple against that same invariant.
No packet fields added. This is not just a difference in native statistics:
[result equality](lib/spack/spack/solver/result.py#L246) compares the
count and [unformatted `spack solve --show opt`](lib/spack/spack/cmd/solve.py#L62)
prints it as the number of considered solutions. Those are source checks,
not extra CLI solves. Neither the guarded native count nor subtracting
one proof witness establishes what an independent stock search would find.

### Single paired check

Removed `pfft` from P344. Ordered requests: `mpi`, `fftw@3.3.11+mpi`,
`mpi-serial@2.5.3 cflags="-g -O1"`. Planned B changed only FFTW to
`fftw@3.3.11~mpi`, then restore A. Both sides used the same unmodified
strings, `mpi` requiring `mpi-serial` and FFTW requiring
`one_of: ["+mpi", "~mpi"]`. The production preflight still declined.

One `bin/spack python` client, first the [QA worker](share/spack/qa/check_clingo_worker.py)
with `builtin=True, compress_replies=True`, then an independent stock
factory in the client. Compare before advancing either side. Stock was
**not** a worker per request: one ordinary `create_solver`, parsing the
roots and calling `solve` with no control supplied. Both grounded once,
call 0 (`qa-initial` vs `fresh`), 14,095,347 input bytes, 848 possible
packages. No diagnosis or fallback.

* Compared all 14 outcome fields using compact JSON without sorting
  keys, and all **762** sorted model strings, including multiplicity
  and virtual attributes. No digest or omitted fields. Both had 20 nodes,
  75 variant entries, 103 ordered typed edges, no extra dependencies,
  two hash selections and 36 criteria. Included input mapping and full
  spec dictionaries, ordered flags and propagation, variants, full hashes,
  warnings and unsolved inputs. Both streams were empty on success.
* Root hash prefixes `2e2wsj4vb5`, `roi2qx3sc7`, `2e2wsj4vb5`.
  FFTW had `mpi=True` and the build+link MPI edge (mask 5) to the
  flagged provider with `-g`, `-O1` in order. All 37 costs agreed;
  nonzero zero-based entries `14:16 26:11 30:4 32:1 33:4 36:187`.
* Ten guards, actual true indices `0,3,5,6,8,9`. The signed proof
  blocked 134,908 of 134,943 displayed polarities. Its 35 virtual
  exclusions affected only the proof, never the full model comparison.

### Time to return A

Seconds, one sample on a shared host. Time from just before client exec
through initialization charged once per alternative. The direct estimate
excludes the measured 0.028823 s QA module load. Each side started with
its own empty metadata cache; OS page caches were not controlled.

| Component | Ordinary stock | Guarded worker |
| --- | ---: | ---: |
| Client startup | 0.498352 | 0.527175 |
| Stock factory or QA supervisor construction | 5.593893 | 0.000007 |
| Request through return | 10.632596 | 19.245673 |
| **Wait including startup** | **16.724841** | **19.772854** |
| `Solver.solve` alone | 10.632198 | 12.701757 |
| Setup | 1.940581 | 2.098403 |
| Guard preflight and partition | - | 0.279347 |
| Load | 0.750143 | 0.741468 |
| Ground | 3.944838 | 5.349149 |
| Solve | 3.799141 | 4.005856 |
| Construct specs | 0.003737 | 0.003164 |

Totals use unrounded waits. Rows below the total are nested timings.
The 0.138679 s block is inside the 0.166290 s proof tail, both in
solve. The tail does not include finding the first proved optimum.

* Direct request includes parsing and observation up to API return,
  not subsequent graph export or comparison. Factory plus request and
  observer through export took 16.270016 s before adding client startup.
* Guarded request includes child launch, factory, proof, export and
  IPC. Child work 18.494585 s; **0.751088 s** outside it, mostly
  0.743885 s from launch to the first receive. Request 62 bytes, progress
  210 bytes, final packet **116,505 bytes plain**. Encoding and sending
  took 5.606 ms; decoding after receipt 1.343 ms. Compression not needed.
* Guarded was **3.048 s slower** on A. The waits share one client;
  do not sum them as the run wall. Actual locked command **36.449 s**
  including comparison, retirement and exit. On mismatch the supervisor
  killed the idle worker (`-9`), reaped it and verified no remaining
  process group, child or channel. Command exit 3, not a timeout.

### Bounds and checks

CPython 3.12.3 and cached clingo **5.5.0 LEGACY** verified in both
processes. P344 private offline settings, builtin `9bf2c8fb3753`,
external GCC 13.3.0, empty store, unified minimal duplicates, no
bootstrap, downloads, installs, static analysis, answer cache or
installed-spec reuse. Serial nice 19, one job, seed 0. Exclusive
`flock -w 1800` on `p342-measure.lock` waited 0.000004 s outside
the 220 s command limit. Request / solve / block: 35 / 15 / 2 s.
Text 24 MiB, display 160,000, wire 128 KiB, opt-in decode 256 KiB.
Soft and hard address space 2 GiB per process. Observed peak virtual /
resident KiB: client 1,601,032 / 1,325,576; worker 1,616,060 / 1,344,392.

Private runner `bash -n`, Ruff `E9,F` and Python 3.8 grammar passed.
The editor syntax tool could not see the isolated file. Keep the
[current exclusion](lib/spack/docs/solver/clingo-incremental.md).
Under the strict API and CLI contract a successful DAG certificate
alone cannot justify using this worker in production.
