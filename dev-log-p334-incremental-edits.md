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
