# P342: can the bounded clingo worker carry a builtin MPI conflict?

## 2026-12-31 - fixed input before grounding

`solver/p342-incremental-builtin` from [P341](dev-log-p341-incremental-worker.md)
`79dffe4c5469`. QA only. Test one builtin fixture against the existing
limits. Do not shorten the result, lift a limit, or benchmark a fallback
in isolation if the sequence cannot be delivered.

Used the isolated worktree's `bin/spack python`, cached **5.5.0 LEGACY**,
local `spack-packages` `9bf2c8fb37535a40d59fc22394c0647becf7ab04` as the
only repository (`builtin`, not `-m`), external GCC 13.3.0 with C, C++
and Fortran. Private home, configuration, empty store, cache, state and
temp; no bootstrap, installs or downloads. Seed 0, bytecode disabled,
`MALLOC_ARENA_MAX=2`, one build job, serial, nice 19, no core files.
Verified `RLIMIT_AS` soft and hard **2,147,483,648 bytes**. The
[QA settings](share/spack/qa/check_clingo_optima.py) select stock
`clingo`, unified, minimal duplicates, no reuse or answer cache, 15 s
solve timeout with errors. Static analysis off.

Ordered roots:

1. `mpi`
2. `fftw@3.3.11+mpi` (A), `fftw@3.3.11~mpi` (B)
3. `pfft`
4. `mpi-serial@2.5.3 cflags="-g -O1"`

Require `mpi-serial` for `mpi` and `[{one_of: ["+mpi", "~mpi"]}]` for
`fftw`. PFFT requires both `mpi` and `fftw+mpi+pfft_patches` regardless
of the edit. The conflict is in the pinned recipe, not a synthetic
error or a changed configuration.

Ran A and B under one 35 s outer timeout, intercepting the stock
driver's load before any native control construction. Required the
[production preflight](lib/spack/spack/solver/incremental.py) to
decline both for `multi-member one_of requirement`. FFTW group 0 had
two members on each. Checked required and forbidden facts and equality
of the two QA programs, including rule text and editable domain.

| Input | ASP bytes | Guarded bytes | Enabled guards | Setup s | Probe wall s |
| --- | ---: | ---: | --- | ---: | ---: |
| A | 14,101,303 | 14,245,015 | 0,3,5,6,8,9 | 1.870 | 8.235 |
| B | 14,101,305 | 14,245,015 | 1,2,4,7,8,9 | 1.751 | 2.475 |

Both fit the 24 MiB text cap; 849 possible packages, 32 possible
virtuals, 142,866 rule bytes included in guarded text, 8 of 10 bits
changed. Peak virtual size 1,511,788 KiB and peak RSS 450,240 KiB
across the two preflights. These are input checks, **not solves** or a
speed comparison. Still to test: actual worker display, memory,
deadlines and complete 128 KiB reply, before any paired comparison.

## 2026-12-31 - the first reply exceeds the cap, after `91272883f944`

**Stop at A.** The initial guarded control reached a certified success
locally but could not send the complete QA record. No accepted result,
no B solve, no diagnostic fallback, no restore and no independent stock
sequence. The recipe contradiction is not a measured diagnosis. No
stock parity, edit performance or scale claim.

Added an explicit `WorkerSession(builtin=True)` path to the
[Linux QA worker](share/spack/qa/check_clingo_worker.py). Only this
path omits `-m` on exec. Require just a local `builtin` checkout with
`repo.yaml` and disabled bootstrap. Pin `mpi-serial` on both guarded
and stock paths; keep the FFTW group and all P341 caps. The default
worker still requires `builtin_mock`. No production code, cache,
eligibility, package or solver-default changes.

### One supervised attempt

CPython 3.12.3, settings above. One private measurement wrapper around
the worker entry point recorded the load, display, phase changes and
failed send. It used the same supervisor, exec limits, guarded session,
socket and serializer. A 220 s outer stop covered at most six serial
requests **if eligible**. The active request had the usual 35 s
including startup, 15 s solve, 2 s block. Verified the child's soft
and hard address limits at exec and from the parent. Sampled the
child's own Linux status every 50 ms and checked its reported peaks.

* A separate import check went from 59,416 to 1,116,592 KiB virtual,
  including a 1,048,576 KiB anonymous mapping; a one-atom SAT control
  had the same peak and 57,608 KiB peak RSS. Virtual and resident
  sizes are not additive. For the actual A worker: **1,441,300 KiB**
  peak virtual vs 2,097,152 allowed; **1,165,616 KiB** peak RSS.
  These are per-process measurements, not a process-tree limit.
* Guarded `qa-initial`, native call 0, one ground, 10 guards.
  **135,124** displayed atoms before solve (limit 160,000), no
  unsupported output. The signed block covered 135,089 of 135,124
  shown polarities after 35 virtual exclusions. Five native models.
  The staged result included 37 costs, 32 nodes, 100 variant entries,
  185 ordered edges and 1,182 model symbols. These are counts, not
  a comparison against an independent reference.
* Setup 3.059935 s, guarded preflight/partition 0.256006 s, load
  1.013044 s, ground 5.884180 s, solve 5.399672 s, construction
  0.006677 s. Block 0.252385 s inside the 0.290922 s proof tail,
  **both already in solve**. Child work before final encoding
  16.352722 s. Encoding and refusing the packet took 2.782 ms.
* On that run the sender raised before writing any result bytes. The
  parent received EOF (`worker channel closed`, command exit 3),
  discarded the channel, killed the private process group and reaped
  the worker (`-9`). Verified no waitable child or surviving group.
  The recorded refusal preceded cleanup; this was not an inferred
  out-of-memory kill. Parent elapsed **17.130089 s** including startup,
  measurement, failed exchange and cleanup. No successful sequence to time.

### What fills the packet

Compact `json.dumps` with `allow_nan=False`, separators `(",", ":")`
and default escaping, encoded exactly as in the worker. Value counts
exclude the enclosing key and separator; nested rows overlap.

| Value | Bytes |
| --- | ---: |
| Complete worker reply | 225,258 |
| `row.outcome` | 144,259 |
| `row.outcome.by_input` | 107,794 |
| `row.outcome.nodes` | 18,955 |
| `row.outcome.ordered_edges` | 14,733 |
| `row.model` | 78,374 |
| Everything outside the outcome and model values | 2,625 |

Over **131,072** by **94,186 bytes**. The four ordered `by_input`
entries alone used 6,073 / 47,004 / 48,610 / 6,102 bytes before list
punctuation. Each includes a full spec dictionary with its dependencies.
The outcome exceeds the cap by 13,187 bytes even ignoring the raw
model and every other field. Do not replace dictionaries by hashes,
drop hidden causes, truncate flags or compare a subset.

After rejection only, measured a local re-encoding (2.612 ms), zlib
level 1 (1.177 ms, **26,549 bytes**) and decompression plus byte
equality (0.467 ms). The entire post-rejection probe cost 15.767 ms
including field accounting, already in parent elapsed. No alternate
payload was sent, saved or accepted. See the
[bounded transport proposal](lib/spack/docs/solver/clingo-incremental.md):
one packet, explicit decoded budget, exact length and stream checks.
This sample does **not** show that a builtin diagnostic fits.

### Refusal reporting and validation

Changed only QA refusal reporting after that run, without repeating
the builtin solve. A too-large result now sends one small `declined`
packet with the step and size counts, **no row and no diagnosis
permission**, then exits. Requests and refusal packets themselves
still have to fit. The supervisor propagates the reason rather than
mistaking the refusal for a user conflict. No compression or splitting
in the worker.

* Before the measured run: a real builtin child launched and exited 0
  on empty input. `bin/spack -m python share/spack/qa/check_clingo_worker.py
  -v` under a 90 s outer cap: **5 passed** in 16.612 s.
* Final same command: **6 passed** in 16.353 s. New socket test: JSON
  escaping alone pushed `by_input` to 131,076 bytes; only counts crossed
  the channel, even with a second edit queued. The existing mock
  conflict, exact stock comparison, timeout and cancellation tests pass.
* Separate 22 s private check with native solving forbidden: injected
  oversized records at the guarded and stock request boundaries in
  separate worker execs. 131,201-byte guarded reply (`by_input` 131,076)
  and 131,224-byte stock reply (`diagnostic` 131,074) both failed with
  the expected byte counts. One worker per refusal, no returned row,
  retry, waitable child or surviving group. These were **fault injections**,
  not builtin results.
* Ruff 0.17.5 lint and format check, Python 3.8 grammar and whitespace
  checks passed. The editor syntax checker could not resolve the
  isolated file. A multiline scratch `bin/spack python -c` probe failed
  to parse; reran as a private script. Removed an unused scratch import
  before measurement. No failed mock tests.

To reproduce just the gate, run this as a private script with
`bin/spack python` (not `-m`) and the isolated environment above
exported to child execs, including the cached binding on `PYTHONPATH`
and Linux `prlimit` on `PATH`. Expect an explicit size refusal on this
fixture; exact timing digits and local paths can change byte counts.

```python
import runpy

qa = runpy.run_path("share/spack/qa/check_clingo_worker.py")
roots = ["mpi", "fftw@3.3.11+mpi", "pfft", 'mpi-serial@2.5.3 cflags="-g -O1"']
with qa["WorkerSession"](builtin=True) as stream:
    stream.shot(roots)
```

Next gate: verify a separately bounded lossless encoding on small
controls, including malformed frames and rejection cleanup, before
retrying this fixture. No large workload; the historical 100-root text
still exceeds the input cap.
