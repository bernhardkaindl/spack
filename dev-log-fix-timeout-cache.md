# Standalone fix: retrying with the same clingo

2026-12-31 | [Fork draft #5](https://github.com/bernhardkaindl/spack/pull/5)
from `solver/fix-timeout-cache` to the fork's `develop` (`91a4d9431495`).
This extracts the [stock cache fix](dev-log-stock-timeout-cache.md)
without the other solver changes. The report stays outside the PR.

**One clingo 5.5.0 installation, one Python 3.12.3 process.** The
`mpileaks+debug` test stops an asynchronous search after its first real
model and advances a test clock to the one-second deadline. The warning
and best-effort answer are expected. This forces the timeout path; it
does not measure solver speed or imply that the request normally stalls.

1. [Test only](https://github.com/bernhardkaindl/spack/commit/5a652573819a3f45e56c59db202091237b75bef3):
   **4 strict XFAIL**, **4 failures** with `--runxfail`. Removing the
   deadline and retrying with the same cache returned a different DAG
   from the uncached full solve (`sopn2b35ekev` vs `ylmenuk3prpi` in
   this run). Three simulated old entries with incomplete, interrupted
   or missing completion status also suppressed a new search.
2. [Fix](https://github.com/bernhardkaindl/spack/commit/d44e022315fdb858837826cfd77f0b093df8c7ca):
   **4 passed** without XFAIL. The incomplete result was not stored.
   The unrestricted retry matched a full solve. Old entries were
   replaced and the next request hit the completed answer.

```bash
bin/spack unit-test -q lib/spack/spack/test/concretization/core.py -k 'concretization_cache and timeout'
```

The broader `-k concretization_cache` selection in the same module
passed **35 tests**, including the four above. Python compilation,
Ruff lint and format checks, scoped mypy and `git diff --check` passed.
