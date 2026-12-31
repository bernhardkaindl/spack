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
