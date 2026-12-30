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

## 2026-12-31 - guarded versioned literals and mock parity

* Extended the opt-in domain to single standard prefixes and exact versions.
  Generate both literal strings from the canonical name and versions, but
  never guard `node_version_satisfies`. Check the requested facts and reject
  an opposing reason or imposed Boolean constraint. A recipe may contribute
  both messages or possible values. Missing expected facts, including for
  an additional definition, conservatively force a fresh solve. The control
  remembers the last checked request so an unchanged input is not an edit.
* `bin/spack python -m pytest` on `core.py` and `errors.py` with
  `-k 'test_incremental_ or test_solver_result_contract or test_error_messages'`:
  **18 passed, 641 deselected in 19.88 s**. Both ordinary and versioned
  FFTW / Quantum ESPRESSO requests changed both flags, reversed input order,
  diagnosed a mixed conflict and restored the original. Calls 0/1/2/3 with
  one ground; ordered hashes, graph, variants, SAT criteria and costs and
  conflict text matched stock. A versioned root also selected, rejected and
  reselected the offered FFTW hash.
* Changing `@1.0` to `@2.0` or `@=1.0`, changing a fixed libelf version,
  and repeating the input all gave `fresh`, call 0 with grounding. A stale
  effect ID on one of two roots did not reach guard assignment. A wider
  range and a dependency constraint were ineligible. Cache/rollback,
  lifetime, rule change, lost guard and partial-round checks still passed.
* Ruff lint/format, Python 3.8 grammar, project mypy on both changed Python
  files and whitespace checks passed. The editor Pylance calls timed out.
  This is mock evidence only; separate production-factory QA is next.

## 2026-12-31 - independent mock factory runs at `365f00b6d586`

Ran the QA driver with `bin/spack -m python`, `--expect 5.5.0`, first
`--factory clingo` then `--factory clingo-incremental --reference ...`:

```bash
'fftw@1.0+mpi' 'quantum-espresso@=1.0+invino' \
  --edit 'quantum-espresso@=1.0~invino' 'fftw@1.0~mpi' \
  --edit 'fftw@1.0~mpi'
```

* Three distinct ASP inputs and an identical restore. `clingo.Control`
  calls 0/0/0/0 vs 0/1/2/3, one selected ground, no retry or cache hits.
  Strict equality of the four complete outcome objects, including all 37
  costs and the 446-byte conflict diagnostic (error cost 1000). Both
  versions were 1.0. Checked the ordered hashes against the actual input
  order and both flags in each SAT result. On/off/restored counts:
  10/9/10 nodes, 23/18/23 edges and 18/16/18 variant entries.
* Existing `check_clingo_incremental.py`: **4/4 passed in 2.535 s**,
  including its expected conflicts. Real versioned m4 still pending.
