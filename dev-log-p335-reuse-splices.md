# P3.35 — reusing an already spliced deployment

`solver/p335-reuse-splices`, base `4ce1e75cc421`, 2026-12-31.

## Reproduction and decision

Wrote and reopened a disposable environment lock with `grep+pcre` built
against `pcre2~jit` and spliced to `pcre2+jit`. No new splice was requested.
Both `create_solver` backends used the environment's `ReusableSpecsFactory`
and real `ReusableSpecsSelector` for a plain `grep` request.

Before the fix the selector offered the deployment `laqpn6je` and replacement
`glmieowo` to both solvers. The QA `TrialDriver` observed both hashes in
stock clingo's answer. MaxSAT accepted a fresh `grep~pcre` (`vp46w6lv`)
without retrying. The new regression failed on those two missing reuse hashes
(80.987 s); its two filter controls already passed.

Removed the splice exclusion in `Metadata.add_inventory`. This is existing
concrete reuse, not synthesis of a new splice. `impose_reuse` checks deployed
edges, and `ConcreteSpecsByHash` preserves `build_spec` without making its
nodes candidates. `from_round` still rejects out-of-domain carried results.

| Environment source | Selector offers among grep and pcre2 | Both solvers after fix |
| --- | --- | --- |
| Unfiltered | deployment and replacement | Reuse both; original build `o2jlqckb` still points to `rnkbh2fa` |
| `roots: false` | replacement only | Fresh `grep~pcre` |
| `include: [grep]` | deployment only | Fresh `grep~pcre`; missing deployed dependency cannot be imposed |

## Verification

Linux, Python 3.12.3, cached clingo 5.5.0 LEGACY, local builtin recipes,
minimal duplicates. A disposable checkout-local launcher used the builtin
setup from `check_clingo_diagnostics.py` **instead of** its diagnostic case:
private home, store, config and caches; bootstrap, mirrors, upstreams and
answer cache off. Pointed `encoding.BINARY` at the supplied release worker
in-process. No package installs, live-store changes or worker build.

`nice -n 19 timeout -k 4 300 python3 -IB` running that launcher with
[`check_live.py`](share/spack/qa/pubgrub/check_live.py) `--maxsat -v`
and the following `BuiltinRecipes` methods: **5 passed in 207.936 s**.

- `test_native_reuse_spliced_environment`: compares deployed and original
  graphs, variants, reuse decisions and unmodified inputs; forbids fallback.
- `test_native_partial_splices`: checks the actual second-round inventory,
  not just the offered hashes, for both transitive and intransitive splices.
- `test_native_partial_splice_retry`: incompatible carried deployment retries
  with the original inputs and no published native plan.
- `test_native_explicit_splices` and `test_native_reuse_sources` passed.

Ruff lint on both Python files, Ruff formatting on changed ranges, Python
3.8 grammar and `git diff --check` passed. Pylance timed out. The saved-splice
case covers one real lockfile, not a live mirror or every possible splice.
Automatic splicing still goes to clingo. No full suite or large benchmark.
