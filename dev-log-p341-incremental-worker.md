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
