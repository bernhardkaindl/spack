# P3.35 — MaxSAT settings inventory

`solver/p335-settings`, clean base `d11e0a871176`. Status: documentation
only; [settings matrix](lib/spack/docs/solver/maxsat-settings.md) complete.
No change to solver, tests or Sphinx. The partial compiler-slot and compiler
variant ranking findings describe the base, not the outcome of separate fixes.

## Evidence

Traced schema and shipped defaults through configuration priorities, CLI and
environment dispatch, factory, ASP setup, reuse filters, native inventory,
worker deadlines, reconstruction and retries. Inspected stock and live tests
separately. Pylance timed out; used checkout sources and read-only Python
probes. No solver runs, bootstrapping, package installs or live-store changes.

Measured with `time.perf_counter()` inside bounded `nice -n 19 timeout`
processes (12–15 s limits), Python 3.12.3 `-ISB`, `lib/spack` on `sys.path`:

- **0.4344 s** — loaded `etc/spack/defaults/base/concretizer.yaml` using
  vendored safe YAML and validated it with `spack.schema.Validator`. 13 of
  14 top-level keys shipped; only `force` absent. 21 duplicate limits.
- **1.3615 s** — validated defaults plus three valid override sets covering
  all keys and rejected 11 invalid sets. Removing `InternalConfigScope`s
  in group, command-line, environment order changed `unify` from `true` to
  `false`, `when_possible`, then `true`. `force` read as `None` when absent.
  With synthetic Linux/builtin context, `Solver._unsupported([])` rejected
  `full`, automatic splicing and `timeout: 1` plus `error_on_timeout: false`
  before the empty-input check. Zero plus `false` and static analysis plus
  cache enabled reached that check.
- **1.4132 s** — synthetic selector/adapter probes with database and external
  parsing stubbed. Schema-valid `reuse.from: [{}]` raised `KeyError('type')`.
  `add_inventory` kept only ordinary `zlib-ng` of three inputs; spliced `m4`
  entered only as a previous-round result, installed GCC stayed absent.
  Two C providers with `c: 1` triggered `Unsupported` in `validate_compilers`
  for unified mode, not partial. First probe lacked a client `dag_hash`;
  corrected the stub and reran. These are method checks, not end-to-end
  mismatches. Both in-memory probes blocked writes, subprocesses and connects.
- **0.8227 s** — verified 14 schema keys in 17 matrix rows, the duplicate
  defaults, 18 local links and 43 test names against the checkout's Python AST.
  Final check including nested property names passed in **0.6357 s**.
  `git diff --check` and `git diff --cached --check` passed.

## Decision

Keep clingo available. Guard omitted installed compilers and initially spliced
reuse candidates; check physical LLVM slots as well as language slots. Treat
every variant mismatch as a regression, even under tied costs. Independent
environment solves still prepare clingo before dispatch. Cache and static
analysis are ASP-only optimizations, not native parity evidence.
