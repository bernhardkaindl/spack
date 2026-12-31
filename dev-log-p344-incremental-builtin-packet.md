# P344: the builtin MPI success fits, the stock diagnosis does not

## 2026-12-31 - one locked A/B/A attempt, stopped at B

`solver/p344-incremental-builtin-packet` from [P343](dev-log-p343-incremental-packet.md)
`fb6bdae4a40c`. **One accepted SAT result; no delivered diagnosis.**
The fresh stock fallback needed **15,176,962 decoded bytes** against
262,144 allowed. No restore, independent reference sequence or retry.
This is a transport failure, not an accepted UNSAT result, a parity
check or a speed comparison. Documentation only; no limits, production
eligibility, defaults or solver code changed.

### Fixture and controls

Used the [P342 fixture and private settings](dev-log-p342-incremental-builtin.md)
with the isolated worktree's `bin/spack python` (no `-m`), CPython 3.12.3,
cached **clingo 5.5.0 LEGACY** verified in both children, external GCC
13.3.0 and only the clean local builtin repository at
`9bf2c8fb37535a40d59fc22394c0647becf7ab04`. Empty private store, no
bootstrap, install, download, answer cache, installed-spec reuse or
static analysis. Unified stock settings with minimal duplicates.

Ordered A: `mpi`, `fftw@3.3.11+mpi`, `pfft`, `mpi-serial@2.5.3 cflags="-g -O1"`.
B changes only the second root to `fftw@3.3.11~mpi`. PFFT requires
`fftw+mpi+pfft_patches`. The [worker](share/spack/qa/check_clingo_worker.py)
pins `mpi-serial` for MPI and requires `one_of: ["+mpi", "~mpi"]` for
FFTW. Called `shot` in A/B/A order on one
`WorkerSession(builtin=True, compress_replies=True)`, stopping on failure.
Both inputs passed the QA check that **production declines** the
multi-member requirement before grounding.

* Serial, nice 19, core dumps off, soft and hard `RLIMIT_AS` 2 GiB per process.
  Exclusive `flock -w 1800` on the shared `p342-measure.lock` waited
  27.769660 s **outside** the 220 s command cap. Each request had 35 s
  including launch and any recovery, solve 15 s, proof block 2 s.
* A private observer checked assignments, native calls, phases, packet
  lengths and process cleanup. It reported counts, not a second copy of
  the result. Times include observation. All requests were 69 bytes.
  The wire cap stayed 131,072 bytes; only final rows could use the
  opt-in 262,144-byte decoded budget.

### Results in execution order

1. **A, `qa-initial`, call 0.** 14,101,303 input bytes, 14,245,015
   guarded including 142,866 rule bytes (24 MiB limit). One ground;
   849 possible packages, 32 virtuals. Guards `0,3,5,6,8,9` true.
   Display 135,124 of 160,000; signed block 135,089 after 35 internal
   virtual-version exclusions, not exclusions from the returned model.
   Five models. The **225,257-byte** JSON arrived in one **26,561-byte**
   `SPZ1` packet including header. Encoding and send 14.213 ms, inflation
   alone 0.579 ms. The receiver checked exact compact re-encoding.
2. **B, same control, call 1.** 14,101,305 input bytes; same program,
   no load or ground. Eight of ten guards changed, now `1,2,4,7,8,9`
   true. Both calls matched actual model assignments. Five models,
   leading cost 61,000, unexhausted. The success proof stopped at
   `cannot project an error model`: 183-byte plain refusal, no row.
   Reaped the guarded worker before starting stock with the **same**
   request deadline (32.097 s left at fallback launch).
3. **B, fresh stock, call 0.** New process and ground, four models.
   Stock produced a local Spack `unsat` row, then failed at JSON staging
   **before compression**. Only a 178-byte plain size refusal came back,
   `diagnose=false`, no row. The supervisor raised `stock worker refused
   to diagnose` (command exit 3). No alternate payload or cached answer.

A had 1,182 model symbols, 32 nodes, 100 variant entries, 185 ordered
edges and 36 criteria. Checked four ordered roots (provider, FFTW, PFFT,
same provider), `+mpi+pfft_patches`, provider flags `-g` then `-O1`,
PFFT's FFTW edge and both MPI edges (mask 5). All three recorded
37-entry cost vectors had nonzero entries at zero-based indices
`14:28, 26:11, 30:4, 32:1, 33:4, 36:308`; both B attempts additionally
had `0:61000`. Equal costs do not establish model equality.

### What exceeded the limit

Stock collected 315,422 candidate diagnostic atoms in 0.325435 s.
Of the **244,647** strings in the sorted model, **243,460** had hidden
diagnostic signatures, including 150,594 `pkg_fact`, 32,825
`condition_requirement` and 25,686 `imposed_constraint`. The other
1,187 were displayed symbols. The secondary error handler's 20,080
symbols are not a substitute for the input model. The guarded display
limit does not count stock's hidden causes.

| Compact JSON value | Bytes |
| --- | ---: |
| Complete stock reply | 15,176,962 |
| `row.model` | 15,172,319 |
| `row.outcome` | 4,193 |
| Other fields and enclosing syntax | 450 |

Inside the outcome, exception / stdout / stderr were 1,888 / 0 / 1,977
raw bytes, or 1,918 / 2 / 2,009 as JSON values. Counting the oversized
reply to the first refusal took 79.100 ms, not including the subsequent
per-field counts. No compressed size was measured. Even just quotes,
commas and brackets for 244,647 strings need **733,942 bytes**.

### Time and retirement

Seconds. Attempt walls include the exchange; request walls below also
include final cleanup. Child phases are subsets, not additive overhead.

| Attempt | Setup | Load | Ground | Solve | Diagnose | Child work before send | Parent attempt |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A guarded | 2.073846 | 0.764189 | 5.311396 | 4.576252 | - | 19.078559 | 19.658579 |
| B guarded refusal | 1.243402 | - | - | 0.798608 | - | 2.586395 | 2.902397 |
| B stock refusal | 2.585344 | 0.828536 | 3.847761 | 4.932257 | 1.153708 | 13.972456 | 14.800396 |

* A/B partition 0.247285 / 0.240897 s, assignment 0.000090 / 0.126718 s.
  A's 0.139919 s block was inside the 0.167866 s proof tail, both in
  solve. A spec construction 0.008190 s.
* **19.658608 s A + 17.766623 s B = 37.425231 s** charged, including
  both B attempts and disposal. With parent checks 37.425474 s; entire
  locked command 37.935 s. No separate stock baseline.
* Observed peak virtual / resident KiB: guarded 1,619,276 / 1,342,972,
  stock 1,445,116 / 1,162,468. Guarded exited 0; stock was killed on
  discard (`-9`) **after** its explicit size refusal, not a timeout.
  Verified both reaped, neither process group surviving, process and
  channel cleared.

The private runner passed `bash -n`; the observer passed Ruff's `F`
checks and Python 3.8 grammar parsing. Checked the five new relative
links and the byte, symbol and wall-time totals without another solve.

The independent comparison required all three delivered rows, including
full costs, flags, variants, hashes, ordered graphs, unfiltered sorted
models, hidden causes and exact diagnostics and streams. It never ran.
Keep the [production exclusion and packet limits](lib/spack/docs/solver/clingo-incremental.md).
Screen a smaller candidate for diagnostic size before another paired run;
neither truncation nor a digest is an exact comparison.
