# P3.77 - Incomplete answers on the clingo factory paths

2026-12-31 | `solver/p377-timeout-cache` on [P3.76](dev-log-p376-validated.md)

Ported the [stock completion check](https://github.com/bernhardkaindl/spack/commit/f6a31e1c64330adbc40246c50e6194dc108ee926)
to the experimental driver. A best-effort answer is still usable by
the caller that requested it. Only an exhausted search with no signal
can supply a cache hit or write. This includes MaxSAT retries and the
separate incremental answer cache. The incremental driver still defers
publication until reconstruction succeeds and separately validates a
session before keeping its control. Native MaxSAT has no answer cache.

## Verification

* Ran the new tests first on the unmodified driver with legacy clingo
  5.5.0. **Five of six failed.** Stock and MaxSAT's non-builtin retry
  stored the interrupted model. The legacy incremental path already
  skipped this write. All three paths used the seeded incomplete or
  unverified cache entry instead of searching.
* The write tests expire the clock after stopping at the first real
  `mpileaks+debug` model. They check the warning, usable result, lack
  of exhaustion and absence of cache files. The read tests replace
  only the stored search summary. They require a real search followed
  by a normal hit, with unchanged complete results.
* With the shared check, **81 passed** on legacy 5.5.0 including
  incremental edits, rollback, MaxSAT retries, cache, trace and timeout
  tests. The cache, timeout, trace and MaxSAT selection on corrected
  clingo 6 passed **45**, with one legacy-only session test skipped.
  All six new cases ran on both builds. V6 uses ordinary clingo rather
  than guarded sessions. Ruff lint, format, scoped mypy and whitespace
  checks passed.

This changes cache eligibility, not time limits, solver selection,
or environment locks. It is not a new performance measurement.
