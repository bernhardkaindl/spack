# P3.76 - Combined version eligibility and guard pruning

2026-12-31 | `solver/p376-validated` | Experimental solver only.

Combined `135eea9d0b58` (child guard pruning and one-pass clingo
diagnosis) with `9ec6b05b2515` ([P3.75](dev-log-p375-stock-validation.md),
including [P3.71](dev-log-p371-validation.md)). The earlier proof-only
guard missed unqualified roots, dependency candidates and policy errors.
The combined adapter checks original version constraints before proving
a conflict or starting the worker. An uncertain version source retries
stock rather than proving that the requested graph is impossible.

**18 focused builtin tests passed** in the combined tree. The
[live checks](share/spack/qa/pubgrub/check_live.py) cover:

* Stock exception types and text for invalid prefixes, `lwm2` with
  checksums required, named dependencies and configured versions, alone
  or alongside FFTW or HDF5 conflicts. The pre-search checks prohibit
  starting the worker or entering native clingo search.
* Filtering a moving `libsigsegv` release, with no-code and disabled
  checksum controls; versioned requirements, variant choices and DAG
  hashes on stock retry. Valid exact and prefix inputs still permit the
  expected zero-worker proof.
* All four child version-guard tests plus the changing child domain,
  original-input and exact-release validation, mandatory, shared, exact,
  explicit, split and transitive contradictions and FFTW cause evidence.

Reused the [private offline fixture](dev-log-p347-fftw-pairs.md#workloads-and-measurement)
with CPython 3.12.3, seed 0, clingo 5.5.0 LEGACY, builtin
`9bf2c8fb3753`, release worker SHA-256 prefix `17e55e8c01a9`. One
serialized `check_live.py --maxsat` run under the measurement lock,
nice 15, 4 GiB address space, 540 s process deadline. Ruff lint,
adapter and changed test range formatting and whitespace checks passed.
This verifies the integration, not a new large-workload speed comparison.
