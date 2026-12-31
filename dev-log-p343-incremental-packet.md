# P343: bounded single-packet replies for clingo QA

## 2026-12-31 - direct codec gate

`solver/p343-incremental-packet` from [P342](dev-log-p342-incremental-builtin.md)
`7551e0ec4cee`. Small controls only. No builtin retry, production change,
eligibility change, alternate solver or installed-package reuse.

Used the isolated worktree's `bin/spack -m python` with **only**
`builtin_mock`, external GCC 13.3.0, cached clingo **5.5.0 LEGACY**,
Python 3.12.3 and zlib 1.3. Private home, config, state, cache, store
and temporary directory, bootstrap off, seed 0, bytecode off, one job,
nice 19, no core files and soft/hard 2 GiB `RLIMIT_AS` per process.
Every run held the shared `p342-measure.lock` exclusively via `flock`,
with the test timeout inside the lock. A separate nonblocking lock
attempt confirmed exclusion. No downloads or installs.

### Small fixture selection

Before changing the protocol, appended a short `-DQA_PACKET=MEASURED_TOKEN`
to the existing mock provider flags. Under a 45 s cap, the P342 worker
returned SAT `qa-initial` call 0, SAT `reuse` call 1 (changed `invino`),
then a fresh stock diagnosis on call 0 for `fftw~mpi`. The three
original replies re-encoded to 55,252 / 55,195 / 103,841 bytes and
contained 15 / 15 / 17 copies of the token. A longer **input flag**
should exercise larger replies with the same small mock graph, without
padding a result, shrinking the wire limit or constructing a builtin DAG.

### Limits and exactness

The [QA codec](share/spack/qa/check_clingo_worker.py) retains the ordinary
JSON representation through **131,072 bytes**. Extra capacity is opt-in
and limited to final result rows. No new request format. The
[design note](lib/spack/docs/solver/clingo-incremental.md) specifies the
eight-byte `SPZ1` header and both independent limits.

* Count the compact encoder's ASCII-escaped chunks. Stop staging at the
  selected cap; on overflow count the remaining bytes and field sizes
  without joining the oversized result. The input objects and a single
  token allocated by the JSON library are not bounded by the staging
  limit. Refuse a compressed body that cannot fit **with** its header.
* Check wire and declared sizes before decompression. A bounded
  `decompress` permits one sentinel byte; never call `flush`. Require
  one complete stream, no trailing or unconsumed bytes, exact decoded
  length and exact compact JSON round trip. Reject compressed phase and
  refusal packets. No truncation, splitting or external storage.

`bin/spack -m python share/spack/qa/check_clingo_worker.py -v
TestReplyPacket TestWorker.test_oversized_reply_stops_at_size_refusal`:
**6 passed** in 0.059 s (35 s cap). Tested the opt-in and default,
over-budget sender with no writes, wrong version, short header, declared
length limits, invalid zlib, corruption, truncation, concatenation,
trailing bytes, short/excess output and noncanonical or malformed JSON.
Sentinels prevented inflation or parsing on invalid upstream stages.
The first lock wait expired before launch; the successful retry waited
74.438 s, outside the test budget. No tests ran without the lock.

A separate 20 s socket check compared both the original compact bytes
and restored objects. Actual counts, not ratios:

| JSON bytes | Wire bytes | Result |
| ---: | ---: | --- |
| 131,071 | 131,071 | Plain, exact |
| 131,072 | 131,072 | Plain, exact |
| 131,073 | 660 | Compressed, exact |
| 262,143 | 1,232 | Compressed, exact |
| 262,144 | 1,232 | Compressed, exact |
| 262,145 | - | Refused before compression |
| 176,101 | 131,072 | 131,064-byte body plus header, exact |
| 176,103 | 131,073 required | Both sender and receiver refused |

The first six use the test's repeated string with escaped characters.
For the last two, filled `{"step":0,"row":{"model":[text]}}` with
prefixes of `"".join(random.Random(0).choices(string.ascii_letters,
k=220000))` to reach the indicated JSON sizes. Searched by compressed
length locally; zlib versions need not produce identical compressed
sizes. The over-limit frame was injected separately to check the
receiver did not call zlib.

Ruff 0.17.5 lint passed; applied one formatter blank line and rechecked
formatting and whitespace. Python 3.8 grammar passed. The editor syntax
tool did not recognize the isolated file. Next: verify explicit worker
opt-in, deadlines, retirement and strict small mock comparisons.

## 2026-12-31 - supervised mock gate after `b0a367bed29c`

**3/3 matched independent stock, including the full diagnosis.**
`WorkerSession(compress_replies=True)` enables the codec at both ends
by passing `--compress-replies` to each child, not through the requests
or a global setting. Stock receives the same option, including when
it starts after discarding a guarded error model. The worker and
supervisor retain the original deadlines (35 s including startup and
any fallback, 15 s solve, 2 s block) and the 2 GiB per-process limit.
The opt-in changes neither the proof nor the production solver.

### One locked comparison

Same private configuration and limits as above. The ordered mock roots
were `mpi@2:`, `fftw+mpi`, `quantum-espresso+invino` and `mpich` with
the ordered flags `-g`, `-O1` and `-DQA_PACKET=` followed by 7,168
copies of `x`. Change the third root to `quantum-espresso~invino`.
Then use `fftw~mpi` with the original `quantum-espresso+invino`.
All requests still encoded to 7,254 bytes using the original serializer.
The last input conflicts with the recipe's FFTW dependency.

One 70 s private check measured frames at the parent and verified
byte-for-byte compact JSON after inflation. All six returned rows,
even without the enclosing metadata, exceeded the old wire limit.
Counts include the full envelope on the wire. Times are one sample
with extra validation, not a benchmark.

| Attempt | Native call | Decoded bytes | Wire bytes | Parent wall s |
| --- | ---: | ---: | ---: | ---: |
| Guarded initial | 0 | 162,560 | 8,503 | 0.696788 |
| Guarded edit | 1 | 162,506 | 8,459 | 0.125412 |
| Guarded conflict refusal | 2 | 185 | 185 | 0.137753 |
| Fresh stock diagnosis | 0 | 225,460 | 16,189 | 0.677471 |
| Initial reference | 0 | 160,738 | 8,108 | 0.702653 |
| Edit reference | 0 | 160,742 | 8,113 | 0.799564 |
| Conflict reference | 0 | 225,458 | 16,190 | 0.762696 |

* One initial ground, real call 1 without grounding and different
  guard assignments, then unexhausted call 2 with **no row**, only
  the plain error-model refusal. Reaped the guarded worker before
  fresh diagnosis on the same absolute deadline. Last request
  0.815242 s including both attempts. Sum of charged request walls
  1.637442 s vs 2.264913 s for three independent stock workers.
  The six inflations alone took 0.181-0.383 ms each. Repetition makes
  this an unusually compressible input; do not infer a speedup.
* Matched the complete outcome and all 284 sorted model symbols on
  each success: 10 nodes, 18 variant entries, 23 ordered typed edges,
  provider and root order, full hashes, flags, spec dictionaries and
  37 costs. `invino` true then false. Only the third root hash changed
  (`wprd5bnppe` to `2jowebtmts`, prefixes). The diagnosis matched all
  1,685 symbols including hidden causes, 37 costs, 9,481 exception
  bytes, empty stdout and 9,570 stderr bytes in order. No relaxed
  comparison. All five processes reaped.

### Negative checks and deadlines

* Without opt-in the same initial input refused a 162,559-byte reply.
  Only 183 bytes of counts and refusal metadata crossed the socket;
  no diagnosis, no second attempt. Exact lengths vary with timing digits.
* With opt-in and **10,240** copies of `x`, A fit (208,640 to 9,489
  bytes). The guarded conflict on call 1 requested fresh stock. Its
  **277,683-byte** diagnosis exceeded the decoded limit (model alone
  241,439 bytes). Only a 177-byte plain size refusal came back.
  Explicit failure after 0.886459 s including both attempts and
  retirement; no verdict. Both workers reaped. A fresh process,
  ground and call 0 restored the exact original outcome and model.
* A separate 35 s fault injection stalled the child inside the
  level-1 compression call on the second 162,505-byte result. Shortened
  the parent request to 2 s. It timed out, killed and reaped the
  worker in 2.016988 s including cleanup. The retry used a different
  process and grounded at call 0 with `invino=False`. No worker
  alarm, socket timeout or fallback grants extra acceptance time.
* The regression test separately appended junk to the reused frame
  and delayed return after inflation by 2 s on a 2 s request. Both
  failed before acceptance, retired the old process and restored
  the **edited** result on a new call 0. Checked `waitpid`, process
  group absence and cleared channels. Parent-side decoding is bounded
  and checked for lateness, not asynchronously preempted.

### Validation and limit of this gate

Under the same shared lock, `bin/spack -m python
share/spack/qa/check_clingo_worker.py -v`:

* `TestWorker.test_compressed_edit_and_stock_diagnosis` and
  `TestWorker.test_bad_or_late_compressed_edit_retires_worker`:
  **2 passed** in 9.100 s (75 s cap).
* Final whole worker suite, including the oversized stock regression:
  **14 passed** in 25.695 s (115 s cap, 12.251 s lock wait excluded).
  Five packet and nine worker tests. Ruff lint, format, Python 3.8
  grammar and whitespace checks passed. No solver test failures.

Stop at small controls. No builtin solve, scale run or production
opt-in. Review this gate separately before attempting P342 again.
In particular, the size of that fixture's **stock conflict** is still
unknown and cannot be inferred from the successful model.
