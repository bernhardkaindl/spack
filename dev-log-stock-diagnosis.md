# Stock clingo: indexing the explanation model

2026-12-31 | [solver/stock-diagnosis, aeaa4854de88](https://github.com/bernhardkaindl/spack/commit/aeaa4854de88)
on [bounded model retention](dev-log-stock-models.md). On the first
requested explanation, decode `condition_reason/2` and `condition_cause/4`
together. Index parent lists by **both** condition and set ID in native
order. Each traversal has its own visited set. The preview, secondary
program, ordinary error decoding, numbering and exception are unchanged.

## Verification

* With a cycle, a quoted ID, ordered parents and two sets for the same
  condition, three explanations required **six scans before, one after**.
  The exact trees matched, including a second traversal of the same root.
* With CPython 3.12.3 and 5.5.0 LEGACY, **65 passed** across errors,
  conflicts, replay, trace, model retention and setup. **7 passed** on
  each of CFFI 5.8.0 and 6.0.0.post93 (causes, error messages, deprecation
  and diagnostic replay). Ruff lint and format, mypy and whitespace passed.
* With [clingo 6 and the corrected clasp](dev-log-stock-fixed6.md),
  **22 passed** on the full stack, including trace/replay, timeouts,
  cache, setup, cause traversal and error messages. The separate CLI
  replay of the 5.5 `zlib` capture reached the expected optimum. The
  saved FFTW diagnosis yielded 1,776 symbols on this build. The replay
  test checks the complete ordered sequence against the live handler on
  the same binding, not an assumed count across versions.
* A separate compiler-reuse selection passed **18/18 on each** of 5.5.0
  and the corrected source build: `core.py -k '(compiler and (reuse or
  installed or hash)) or reusing_gcc_same_version_different_libcs'`.
  This exercises the class of requests behind potassco/clingo#738 in
  Spack, in addition to testing the reduced native example.

This targets formatting after the first message, not time to first
conflict. The [design](lib/spack/docs/solver/clingo-front-end.md#preserving-order-in-live-diagnosis)
explains why a rule rewrite that reordered explanations was rejected.
