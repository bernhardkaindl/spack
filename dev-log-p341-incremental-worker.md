# P341: supervising guarded clingo proofs

## 2026-12-31 - fixture and limits

`solver/p341-incremental-worker` from `5b5c313327fc`. QA only. The
[P340 probe](dev-log-p340-incremental-guarded-proof.md) could reject
a late callback, but could not stop one. Keep its success-only proof,
production `one_of` exclusion, strict oracle and all caps. The goal is
to discard **the process**, not just drop a Python handle. Never treat a
refused proof as a Spack conflict.

Verified the worktree `bin/spack -m python`, CPython 3.12.3, cached
5.5.0 **LEGACY**, only `builtin_mock`, external GCC 13.3.0, bootstrap
off. Private empty store, configuration, home, state, cache and temp
directories. No active environment, answer cache, installed-spec reuse,
downloads or installs. `PYTHONHASHSEED=0`, bytecode writes off, nice
19, one run at a time. Parent and independent scratch probes limited to
6 GiB address space, no core dumps, external `timeout -k 3s`. No large
workload or other solver build.

Four ordered mock roots:

1. `mpi@2:`
2. `fftw+mpi` (A), `fftw~mpi` (B)
3. `quantum-espresso+invino` (depends on `fftw+mpi`)
4. `mpich cflags="-g -O1"`

`packages:fftw:require: [{one_of: ["+mpi", "~mpi"]}]`. A private
35 s preflight using the unchanged P340 session accepted A: native
call 0, 20 assigned guards, 1,285 possible outputs, 1,258 blocked.
The virtual and real provider mapped to the same `4s7zlqvkpx` hash;
`fftw` had the build+link MPI edge, `mpi=True` and hash `22nwwmlnms`.
The complete A record took 56,005 bytes with ordinary JSON spacing.
Peak virtual size 1,263,156 KiB; peak RSS 102,704 KiB. Local Unix
socket send buffer 212,992 bytes.

B was a **real second native solve** on the old control (call 1).
The proof refused `cannot project an error model`, leaving the session
closed and empty. Native statistics showed three enumerated models,
one optimal, `exhausted=0`, signal 0 and first objective 61,000. Do
not publish that incomplete search's cost, model or diagnosis. The
worker should retain only failure and timing evidence on this path.

## 2026-12-31 - external deadlines and cancellation

The [worker check](share/spack/qa/check_clingo_worker.py) execs the
same interpreter and worktree script in a new Linux session. `prlimit`
sets **both** address-space limits to at most 2 GiB before Python
startup (never raises a lower inherited limit). This is per process,
not aggregate memory accounting. The supervisor owns a single worker.
The only cross-request state is in that process, not an answer file.

* At most three requests, one to four roots each. The parent's monotonic
  35 s budget starts **before** launch. The child reports the original
  absolute solve (15 s) and block (2 s) deadlines before entering each
  region. Only a timely phase transition can end the previous deadline.
  Retain P340's checks including 24 MiB text and 160,000 displayed atoms.
* One private `SOCK_SEQPACKET` channel. Progress carries a step and
  deadline, not a candidate. Final JSON must fit one 128 KiB packet,
  with the right step and native call. Timeout, broken transport or
  interruption unwinds without publishing a row, closes the channel,
  kills the worker's private process group and waits for the child.
  Reaping has a separate 2 s cleanup timeout, not extra solve time.
  A child alarm backs up the supervisor during a request. This is not
  a hard real-time scheduling guarantee.
* Forced a stall of 35 s **inside** the second proved callback, after
  the original callback had staged the model and inserted its clause.
  Used a satisfiable edit (`quantum-espresso~invino`, keeping `fftw+mpi`).
  The supervisor timed out on the staged marker's block deadline.
  Verified `SIGKILL` exit, no waitable child or surviving process group,
  and no channel or process left in the session. Retrying the edit used
  a different PID, ground and call 0, and returned `invino=False`, not
  the original true value. Checked the running child's kernel limits
  with `resource.prlimit`, not just the launch arguments.
* Separately interrupted the parent **after receiving** a valid reused
  call 1, before acceptance. `KeyboardInterrupt` propagated, the process
  was reaped and A on the new call 0 had the original full outcome.

Validation (from the isolated worktree in the environment above):

* `bin/spack -m python share/spack/qa/check_clingo_worker.py -v`:
  initial timeout test **1 passed** in 3.603 s (65 s outer limit).
* `bin/spack -m python -m unittest discover -v -s share/spack/qa -p
  'check_clingo_[gw]*.py'`: **7 passed** in 8.865 s (95 s outer
  limit). Includes both supervisor tests and all five P340 tests.
* Ruff 0.15.0 `check --no-fix` and `format --check`, Python 3.8
  grammar and whitespace checks passed. The editor syntax tool did not
  recognize either file in this isolated worktree; no editor diagnostic
  claim. No failed solver tests at this checkpoint.

Still to check: independent diagnosis, evidence of new grounding on
restore after B, and the cost of both attempts under one deadline.

## 2026-12-31 - discard, stock diagnosis and restore after `1e4aca52812d`

**3/3 exact, but slower than fresh on this fixture.** A guarded
[success proof](share/spack/qa/check_clingo_optima.py) now distinguishes
an error model from an ordinary refusal. Only that error path requests
diagnosis. No change to the strict proof. The supervisor requires
the original process to exit successfully and be reaped **before** it
starts a stock process. Only the remaining 35 s request budget is
available. No retry for a tie, missing objective, unchanged request,
timeout, transport failure or cancellation. A stock success after a
guarded error would fail the check, not turn the error into a verdict.

The stock path uses a fresh factory with the same settings, no guard
rewrite or proof. [The recorder](share/spack/qa/clingo_incremental.py)
requires exhausted optimization, a consistent nonzero first objective
and a printed `UnsatisfiableSpecError` from real diagnosis. Only this
path can return an error record in the new worker. The stock exception,
stdout and stderr stay private until the final packet is accepted.
The success comparison adds traversal and dependency iteration order
to the previous typed-edge comparison.

### One serial measurement

Same isolation as above, 90 s outer limit. Guarded sequence first;
three new stock processes afterwards. Read the live worker's address
limits: **2,147,483,648 bytes** soft and hard. Six distinct PIDs across
the seven attempts. The first two attempts shared one process; every
other attempt started a new one. Checked `waitpid` and process-group
absence after each worker's retirement. Guarded A and restored A had
`qa-initial`, `clingo.Control` underneath the proof, ground and call
0. The rejected edit reused the original control on call **1**,
unexhausted. Both the fresh diagnostic fallback and all three stock
references grounded at call 0. No cache hits.

Seconds, not medians. Parent wall includes startup when needed, IPC
and retirement when due. Child work includes the factory request and
record construction but excludes launch, protocol encoding and exit.
The refused row reports clingo's native solve time, not a completed
Spack phase. Dashes are unreported or inapplicable, not a zero cost.

| Attempt | Parent wall | Child work | Setup | Ground | Solve | Diagnosis |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A guarded | 1.101687 | 0.328672 | 0.068837 | 0.081691 | 0.028061 | - |
| B refused | 0.102065 | 0.069489 | - | - | 0.010810 | - |
| B stock fallback | 0.798897 | 0.250775 | 0.054906 | 0.057593 | 0.032553 | 0.010174 |
| A restored | 0.849687 | 0.289992 | 0.054554 | 0.066693 | 0.036023 | - |
| A reference | 0.887676 | 0.286555 | 0.064767 | 0.053058 | 0.014935 | - |
| B reference | 0.780264 | 0.229531 | 0.053411 | 0.052360 | 0.029480 | 0.008802 |
| A reference | 0.833646 | 0.274438 | 0.052933 | 0.048628 | 0.016368 | - |

The two B attempts had the **same absolute deadline**; 34.894 s
remained at the start of stock IPC. User-facing B wall **0.900981 s**
includes **both** attempts and dispatch. Sum of request walls
**2.852369 s** vs **2.501619 s** for the fresh sequence. On this small
mock, avoiding one ground on a refused result did not pay for process
launch, proof and recovery. Peak single-worker RSS 99,344 KiB. This
does not measure aggregate process-tree memory or a speedup.

* The two A programs were 84,343 bytes (B 84,345). All 282 sorted
  raw model symbols on each A matched its own reference. No virtual
  exclusions needed for comparison. Both A outcomes matched in full:
  10 nodes, 18 variant entries, 23 ordered typed edges including
  virtuals, 36 criteria, all hashes and selections, flags and propagation,
  warnings and root dictionaries. Ordered root hash prefixes:
  `4s7zlqvkpx`, `22nwwmlnms`, `hgnqefw5mf`, `4s7zlqvkpx`. `fftw+mpi`
  used `mpich` via build+link; `-g`, `-O1` stayed in order. Both A
  shots had the same 20 guard values.
* B's refused packet was only 184 bytes: telemetry and reason, **no
  row**. The fresh fallback matched independent stock exactly, including
  all 1,682 symbols sent to the error handler, the 2,300-byte exception
  with six numbered causes, empty stdout and 2,389-byte stderr. No
  sibling reordering allowed. This is a diagnosed optimal error model,
  **not** native UNSAT. The fresh diagnostic packet needed 103,098
  bytes of the 131,072-byte cap; guarded A used 54,639.
* All 37 costs matched per input. A nonzero entries, zero-based:
  `2:1 8:1 11:1 14:6 26:2 30:4 33:4 36:10`. The stock B diagnosis
  added `0:61000`. No score from the rejected callback was returned.

### Tests and reproduction

With the private environment described above visible to **child execs**,
the same compiler config, `PYTHONPATH` pointing at the cached binding
and Linux `prlimit` on `PATH`:

* `bin/spack -m python share/spack/qa/check_clingo_worker.py -v
  TestWorker.test_stock_diagnosis_and_restore
  TestWorker.test_no_diagnosis_for_unchanged_input`: **2 passed** in
  6.102 s, 85 s cap. An unchanged input retired the first worker and
  did not trigger stock diagnosis.
* `bin/spack -m python -m unittest discover -v -s share/spack/qa -p
  'check_clingo_[gow]*.py'`: **17 passed** in 20.448 s, 120 s cap.
* Moved the final deadline and discard check around the **entire**
  operation. `bin/spack -m python share/spack/qa/check_clingo_worker.py
  -v TestWorker.test_stopped_fallback_shares_request_deadline`:
  **1 passed** in 2.872 s, 55 s cap. Shortened the parent request to
  2 s, stopped only the newly started stock child with `SIGSTOP` and
  checked that both attempts received the same deadline. The first
  worker exited 0, stock died by `SIGKILL`, both were reaped. Timeout
  propagated, not a partial diagnostic or a retry.
* Final `bin/spack -m python -m unittest discover -v -s share/spack/qa
  -p 'check_clingo_*.py'`: **22 passed** in 24.688 s, 135 s cap.
  Five worker, five guarded, eight optimum and four incremental QA
  tests. Expected conflict output from earlier checks. No test failures.
  Ruff lint and formatting, Python 3.8 grammar and `git diff --check`
  passed. The editor syntax tool also could not see the optimum module.
* A first local link scan mistook the Python call below for a link to
  `mode`. Excluding fenced code, all 25 relative links resolved. The
  timing snippet parsed separately with Python 3.8 grammar.

To print timings without persisting full local reports, use this with
`bin/spack -m python` inside the same external limits. Keep the paired
test above for assertions.

```python
import runpy

q = runpy.run_path("share/spack/qa/check_clingo_worker.py")
for mode in ("guarded", "stock"):
    with q["WorkerSession"](mode) as stream:
        for roots in (q["SAT"], q["CONFLICT"], q["SAT"]):
            reply = stream.shot(roots)
            failed = reply.get("discarded")
            if failed:
                print("discard", failed["elapsed_s"], failed["declined"])
            row = reply["row"]
            print(mode, row["route"], row["call"], reply["elapsed_s"], reply["total_s"])
```

### Limits and next gate

No production, default, cache or Sphinx integration changes. This is a
Linux mock QA transport, not an API for arbitrary requests. The stock
fallback has the shared outer deadline and Spack solve timeout, not
the guarded proof's callback events. Verified live kernel limits, not
native out-of-memory recovery. A stalled OS scheduler or uninterruptible
system call cannot be made real-time by Python.

Before scale, preflight **one small builtin** MPI conflict fixture for
the same text, display, address-space and reply budgets. Refuse oversized
reports rather than truncating or timing an easier fallback. Only if
eligible, repeat the paired recovery and charge startup and re-grounding.
No 100-root run: the historical ASP alone exceeds the 24 MiB cap.
