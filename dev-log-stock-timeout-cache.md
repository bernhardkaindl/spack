# Stock clingo: retrying a best-effort solve

2026-12-31 | [solver/stock-timeout-cache, f6a31e1c6433](https://github.com/bernhardkaindl/spack/commit/f6a31e1c64330adbc40246c50e6194dc108ee926)
on [stock-native-wait](dev-log-stock-native-wait.md).

**An unrestricted retry could silently return the wrong graph.** With
`concretizer:error_on_timeout: false`, Spack can warn and return a
usable model before clingo finishes optimizing. Upstream also stored it
as an ordinary answer. Neither the time limit nor the clingo build is
part of the key, so even a new process with another build could skip
search and return that same suboptimal model.

The fix does not take the result away from the caller that allowed it.
It requires `summary.exhausted == 1` and `summary.signal == 0` for
both publication and a hit. Treat an old entry without that evidence
as a miss. A successful full search can replace it through the normal
atomic write. No wholesale invalidation, new key, clingo import on a
hit, timeout policy change or change to existing environment locks.

## Real interrupted search

Used mock `mpileaks+debug`, CPython 3.12.3, hash seed 0, private offline
homes and compiler configuration, unified solve, reuse off, cache on.
Delayed the first usable model callback by 1.6 s under a one-second
best-effort deadline. This exercises real asynchronous cancellation;
it is **not** a natural timeout rate or a performance test. Removed the
delay and deadline for both retries and a separate cache-disabled search.

| Step | Unchanged `c43c00b73ec7` | Fixed `f6a31e1c6433` |
| --- | --- | --- |
| Best effort | Warn, one model, signal 9, store | Same warning and model, no store |
| First unrestricted retry | Hit partial answer | Miss, full search, store |
| Second unrestricted retry | Hit partial answer | Hit full answer |
| Cache disabled | Full search differs from both retries | Full search matches both retries |

Reproduced on 5.5.0 LEGACY, 5.8.0 CFFI, `6.0.0.post93` and the
[corrected V6 build](dev-log-stock-fixed6.md). The initial result had
zero reported optima. The complete solve found two models, one optimum.
The partial graph had a higher cost and a different set of packages.
No variant difference on a package name common to both sets was needed
to show the bug.

## Switching builds with an existing entry

Also tested **both** 5.5.0 to corrected 6 and the reverse, with a new
private cache per direction. Created a genuine interrupted entry on
unmodified Spack as above. No edits to the file. The zero-based costs
at levels 8, 20 and 34 were `100, 2, 10` vs `1, 0, 0` after optimization.

1. An unrestricted upstream `solve -j` with the other build still
   returned the partial root (`sgpjcfziiu` hash prefix), leaving the
   entry bytes unchanged.
2. The fixed CLI with that same build reported `clingo.cache-miss`,
   ran the expected binding, then `clingo.cache-store`. The **same**
   entry now held an exhausted, signal-free answer (`wkw4h3q4hw`).
3. Switching back gave `clingo.cache-hit` and no native call. A fourth
   CLI with caching disabled really ran the replacement build. Its
   **11,449 JSON bytes** matched both fixed responses exactly.

Each CLI ran in a fresh process. The fixed invocations used event-only
traces. This verifies migration, **not** cache isolation by version.
For an actual build comparison, [bypass the cache on both sides](dev-log-p374-repeat-exposure.md).

## Automated checks

The new tests cover returning a real first model without storing it
and replacing old entries with interrupted, signalled or missing status.
The pre-fix driver failed the write and read checks. The focused cache,
timeout, trace and replay selection passed **48** on each of 5.5.0 and
corrected 6; a smaller selection passed **9** each on CFFI and post93.
The combined seven-layer selection passed **76 on each** of 5.5.0 and
corrected 6, including setup, compiler reuse, cause traversal and
environment tracing. These selections overlap. Ruff lint and format,
scoped mypy and whitespace checks passed.

The [experimental port](dev-log-p377-timeout-cache.md) checks MaxSAT's
clingo retry and the isolated incremental cache without adding either
backend to the upstream-based series.
