# p334: versioned Boolean root edits on clingo 5.5.0

## 2026-12-31 - starting point

`solver/p334-incremental-edits` starts at the verified local and fork tip
`f3c0650ba468` of `solver/p332-incremental`. The [p332 log](dev-log-p332-incremental.md)
records the earlier unversioned results. They do not establish parity for
versioned requests. No new solver changes or measurements yet.

* Scope: the existing opt-in, serial 5.5.0 LEGACY control only. Investigate
  a single Boolean on a root with a fixed version constraint, including
  `m4@1.4.20+sigsegv` / `m4@1.4.20~sigsegv` / restore. Do not learn the
  edit domain from a second setup or a reference solve.
* Check which facts production setup actually emits. Keep version and
  other non-editable constraints fixed. Require evidence of a real Boolean
  edit before reporting reuse. Fail closed on missing facts or changed
  fixed ASP, rules or edit domain. Keep the existing control lifetime,
  rollback and ordinary partial-round behavior.
* Compare to stock with the answer cache disabled, first on mocks and then
  small isolated real inputs. Check ordered roots, dependency variants,
  hashes, edges, optimization costs, status and diagnostics as well as
  native calls and grounding. No large benchmark or default change.

## 2026-12-31 - baseline and emitted facts

* Verified this worktree's `bin/spack python` uses 5.5.0 LEGACY, stock
  `clingo` by default, bootstrap off, and a private empty install tree,
  config and caches. Restored missing pytest and mypy only in scratch.
* With the cache off, the p332 implementation solved mock `fftw@1.0+mpi`
  and `fftw@1.0~mpi` as `fresh` / `fresh` (both ground, call 0). Identical
  unversioned `fftw+mpi` twice gave `initial` / `reuse` (calls 0 / 1):
  real control reuse, but **not** a Boolean edit.
* Compared setup-only output for `quantum-espresso@=1.0+invino` followed
  by `fftw@1.0+mpi` in the same request, versus both off. Aside from
  comments, only the two reasons, effect messages, imposed Boolean values,
  CLI defaults and two additional possible values changed. The imposed
  `node_version_satisfies` facts stayed fixed, with `=1.0` and `1.0`
  distinct. Spack's `{name}{@versions}` formatter preserves that distinction.
  This supports a narrow extension; parity and guard validation are pending.
