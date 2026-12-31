# p339: virtual version choices and successful Spack results

## 2026-12-31 - scope

`solver/p339-incremental-observables` starts at verified `5da1f0059b85`.
The [p338 experiment](dev-log-p338-incremental-proof.md) found eight
different shown answers for a single mock mpileaks DAG. A version on
the virtual MPI node and its satisfied ranges changed, not the real MPI
provider's version.

Audit which consumers can see these differences. Keep p338's strict
full-answer test and the production pre-ground exclusion. Only consider
a separate QA proof of a narrower, successful-result contract, and only
on 5.5.0 LEGACY. Reject errors and unsupported cases. No large run.

## 2026-12-31 - consumer audit

**Not equivalent as raw answers.** A narrower QA question is justified:
for a fixed program, repository, inputs and reuse lookup, does every
optimum reconstruct the same successful concrete result? Keep the
full stock answer for all consumers. Never edit, cache or return a
projected answer.

* [ASP](lib/spack/spack/solver/concretize.lp#L400) may choose one
  version (or none) for a `virtual_node`. The same
  [satisfaction rules](lib/spack/spack/solver/concretize.lp#L432)
  can derive several `node_version_satisfies` facts. These facts have
  meaning **during search**. Do not remove rules, requirements, facts
  or constraints from the program or the optimization. Keep provider
  selection, virtual root and [virtual edge](lib/spack/spack/solver/concretize.lp#L1155)
  information, and every cost and priority.
* [The stock callback](lib/spack/spack/solver/asp.py#L798) keeps all
  shown atoms. With errors it adds unshown diagnostic inputs.
  [ErrorHandler](lib/spack/spack/solver/asp.py#L621) returns immediately
  only if there are no errors. [Error causation](lib/spack/spack/solver/error_messages.lp#L91)
  reads **both** version and satisfied constraint and can name the
  selected version. Reject every error, even a zero-weight one.
* [Answer](lib/spack/spack/solver/result.py#L119) retains every
  `attr`, plus priorities, costs and model count. The
  [cache](lib/spack/spack/solver/asp.py#L398) stores this object and
  statistics under the full program/rules key. A cache hit reconstructs
  from it, not from a DAG snapshot. Changing a virtual version can
  change these bytes. No cache compatibility claim.
* [Result construction](lib/spack/spack/solver/asp.py#L853) passes a
  copy of the attributes to `SpecBuilder`, not to the criteria builder.
  [SpecBuilder](lib/spack/spack/solver/asp.py#L3206) skips `*_satisfies`
  and skips actions on a node whose name the **same repository** calls
  virtual. `version` on a real provider, `hash`, `variant_selected`,
  `node_flag`, `depends_on` and `virtual_on_edge` can change the result.
  Keep even otherwise ignored attributes except the two exact
  virtual-version cases. [Criteria](lib/spack/spack/solver/result.py#L53)
  use the cost vector and `opt_priority`, not these attributes.
* [Postprocessing](lib/spack/spack/solver/asp.py#L3406) rebuilds
  [provided virtual ranges](lib/spack/spack/repo.py#L2177) from matching
  recipe clauses on the concrete provider, not the chosen virtual
  version. [Root matching](lib/spack/spack/solver/result.py#L213) and
  [single-spec concretization](lib/spack/spack/concretize.py#L329)
  take the first providing package name and its minimum duplicate ID.
  `Result` also checks [satisfaction](lib/spack/spack/spec.py#L3511)
  against the frozen ranges. An ambiguous provider order is not proof
  of an unambiguous virtual-root mapping.
* [Graph](lib/spack/spack/cmd/graph.py#L82), [spec](lib/spack/spack/cmd/spec.py#L111)
  and [solve solutions](lib/spack/spack/cmd/solve.py#L109) consume
  concrete specs, including flags, virtual edges and provided ranges.
  `solve --show asp` prints input; `output` is accepted in the option
  list but has no raw-model printing branch here. `solve --show opt`
  also prints `nmodels`, which [Result equality](lib/spack/spack/solver/result.py#L241)
  compares. Counts, statistics and timers are search observations, not
  implied by uniqueness. Do not equate two solver invocations merely
  because their concrete graphs agree.

Verified the worktree's stock factory, 5.5.0 LEGACY `clingo.Control`,
`domain,0`, `usc,oll`, `opt`, `auto`, enumeration assumptions enabled.
Private empty store, cache and config, bootstrap disabled, GCC 13.3.0,
`PYTHONHASHSEED=0`, builtin recipes `9bf2c8fb3753`. Mock repo classifies
`mpi` as virtual and `mpich`, `zmpi`, `mpileaks` as real. The decoder
returns `NodeId(id='0', pkg='mpi')`. Serial nice 19, 6 GiB address-space
cap, per-process timeouts. No builtin solve yet.

## 2026-12-31 - replaying **all** optima at `e914a21cde42`

Stock `opt`, then plain unprojected `optN` on the same control, cap 64
and 12 s. All six small mock enumerations exhausted. Replayed all 63
proved models, **without dropping any attributes**, as stock `Answer`s
through `_result_from_answer` and `post_process_concretization_result`.
Used p338's isolated stock settings. Conditional policy = mpileaks
conflict `+static+shared` when `+debug`. The fortran case uses p336's
unconditional `one_of: ["+shared+static", "@:"]` instead.

| Inputs in order | Distinct full answers | Concrete results | Differed from stock |
| --- | ---: | ---: | ---: |
| `mpileaks~debug` | 8 | 1 | 0 |
| `mpileaks+debug` | 16 | 2 | 8 |
| `mpileaks~fortran` | 16 | 2 | 8 |
| `mpi` | 8 | 1 | 0 |
| `mpi@2:`, `mpileaks~debug`, `mpich` | 7 | 1 | 0 |
| `mpileaks~debug cflags="-g -O1"` | 8 | 1 | 0 |

* `Answer.to_dict()` produced as many different JSON values as there
  were full symbol sets. For the first two per case, actually stored
  and fetched them successively at the same full program key in a
  disposable private `ConcretizationCache`, checking exact answer and
  statistics round trips. Used JSON encode/decode for the others. Kept
  the **same stock search metadata** (`nmodels` 1 or 2) when varying
  the model: this isolates the choice, not a comparison of search counts.
* All costs and priorities agreed. Compared `Result` equality,
  `specs_by_input`, every node's dictionary, DAG hash, compiler flags
  and provided virtuals, root JSON/YAML, DOT, and captured
  `solve._process_result` opt + solutions output. Virtual-only cases
  matched throughout. In the mixed input the first and third roots
  both selected mpich `fb3izut`, providing `mpi@:3`, with mpileaks
  `pzzfypp` between them. No chosen virtual MPI version leaked into
  the frozen provider range.
* In the two negative cases, real `variant_value` and
  `variant_selected` changed alongside the MPI version attributes.
  Competing root hashes were `2tbhjkz`/`ilajl3f` and
  `d3qnwd7`/`5dt3ymd`. The DAG, root exports, DOT and printed solution
  changed. Never relax the version test to all attributes of virtuals,
  or to all versions or all ignored attributes.

This justifies a **separate** success-only QA block, not a change to
the full-answer oracle. Check that the signed block reproduces these
decisions without enumerating every MPI version.

## 2026-12-31 - first signed-block probe

After `e5653fe6878c`, tried a separate QA block on the stock control,
call 0 `opt`, call 1 `optN`, no re-grounding. For the first proved
model require a shown `virtual_node` marker, a ground `virtual` fact
and agreement from the repository. Exclude only `version` and
`node_version_satisfies` of that exact node ID from **both** polarities
of the block. Retain every marker and the full model. Cap at two proved
answers; require exhaustion for acceptance.

* The four unique cases in the replay table exhausted with one witness
  each. The ordered shown symbols on that witness matched stock even
  before filtering; this is not required of different virtual versions.
  Block lengths in table order (skipping ties): 1,322, 933, 1,330,
  1,326. First-proved callback to proof return: 2.4, 3.3, 2.5, 3.9 ms
  respectively. These times exclude finding the optimum.
* Each p336 case stopped at two models. The two `shared`/`static`
  assignments differed in **eight** retained atoms, at identical stock
  costs. On `+debug` even the **first** proved witness differed from
  stock; on `~fortran` it agreed. Do not accept on first agreement.
* New real provider tie: `mpileaks~debug`, `mpich`, `mpich2`, removing
  MPI provider preferences (`packages:all:providers:mpi::` = `[]`).
  Both real providers were present either way. Two witnesses differed
  in **14** retained atoms: eight `depends_on`, four `virtual_on_edge`,
  two `virtual_on_incoming_edges`. The first agreed with stock. Declined.
* With normal preferences, `mpi`, `mpich`, `mpich2` succeeded, mapping
  `mpi` to mpich, but both nodes provide MPI. Declined this virtual root
  **before** the extra search. Do not infer root identity from the
  unordered shown set when iteration order can decide it.

This was a private mock probe of the proposed rule. Check isolated
negative controls, error handling and the unchanged strict oracle
before considering a single builtin control.

## 2026-12-31 - reproducible QA comparison

Added `SuccessfulOptimum` and `check_success` to the
[QA checker](share/spack/qa/check_clingo_optima.py). **Not** a solver.
The shared `optN` loop still uses the entire signed display and hidden
diagnostic inputs for p338; only the separate successful-result probe
overrides which literals go into the block. It keeps the original full
symbols in both the callback and the witnesses. No change to the
production solver, exclusion, display rules, cache or configuration.

* Use `stock_settings` and the stock 5.5.0 LEGACY factory. Abstract
  inputs only, unified, minimal duplicates, no installed-spec reuse,
  answer cache or splicing. Require a bounded successful stock solve
  with no unsolved input, errors, signal or ambiguity in virtual roots.
  Record the `Answer` and setup actually passed to the stock builder.
* Call 1 is a separate search on that same control, **not** an edit.
  Require the first proved model to have no errors, including
  zero-cost errors. Match a positive `node(integer,string)` exactly.
  Legacy `Symbol.match(name, arity)` also matched `-attr(...)` in a
  runtime check, so require positive signs explicitly. Filter only
  exact string-valued version attributes on verified virtual nodes,
  using the displayed complement, not the symbolic table. Markers,
  all other attributes and `opt_priority` stay in the block.
* A second witness, interrupted search or missing proof declines.
  On exhaustion with one witness, check stock costs, priorities and
  the **ordered** remaining attribute sequence. Rebuild from the
  **unfiltered** witness and the original setup, fixing `nmodels` to
  the stock count solely for replay. Compare `Result`, ordered root
  hashes by input, and every node dictionary keyed by full node ID,
  taking a snapshot before replay. This checks a concrete witness;
  the certificate concerns truth assignments, not output order across
  different groundings or invocations.

`bin/spack -m python share/spack/qa/check_clingo_optima.py -v`:
**8 passed in 4.936 s** (nice 19, 95 s, 6 GiB). Both printed zlib
conflicts and the mpileaks conflict were expected.

* All four successful controls passed the new check. On each, a
  subsequent strict p338 search (call 2) **still declined**. Its two
  raw answers differed only within the excluded set at the stock cost.
* Both real variant ties and the real mpich/mpich2 edge tie declined
  with their changed retained attributes. `when_possible` declined
  before solving; ambiguous `mpi` and the stock error declined at
  call 0 without starting a proof.
* Six separate tiny native controls varied **one** retained atom in
  addition to virtual MPI versions: real version, real satisfied range,
  unmarked duplicate ID, hash, virtual edge, compiler flag. All six
  found the second answer. Also declined a zero-cost error, a real
  node masquerading as virtual, repository disagreement, wrong sign,
  hard UNSAT, cap of one, and interruption after a proved callback.
* Ruff lint, format, Python 3.8 grammar and `git diff --check` passed.
  The editor syntax check timed out. Only mock/native tests so far.

These results justify **one** small builtin MPI control, not a large
run. Even success cannot establish raw `Answer`, cache or model count
equivalence.

## 2026-12-31 - one builtin MPI control at `9f7810eed2e4`

**Yes for this successful concrete result; no for the full answer.**
Asked for the virtual root `mpi`, requiring `mpi-serial` and pinning
that provider to `@=2.5.3`. One serial `bin/spack python` process,
nice 19, 95 s, 6 GiB, 15 s per search, 24 MiB input cap. Private
settings as above, builtin recipes `9bf2c8fb3753`, empty store before
and after. Stock `clingo.Control` 5.5.0 LEGACY, `domain,0`, `usc,oll`,
`auto`, no native projection, enumeration assumptions on. **One** load
and grounding, three calls on that exact control without any change of
inputs. No retries or edits.

* 14,079,673 input bytes, 847 possible packages, 32 possible virtuals.
  The result was `mpi-serial@2.5.3`, hash `ku46pa7xek`, providing
  `mpi`, 6 nodes, 11 edges, 23 variant entries, `hash` selections for
  gcc and glibc. All witnesses agreed on all 37 costs. Nonzero entries
  by zero-based index: `14:2 26:11 30:4 32:1 33:4 36:33`.
* The successful-result proof exhausted with one witness. It excluded
  13 versions and 13 satisfied ranges of virtual MPI and three of each
  for virtual libgfortran from the signed block. Every other displayed
  truth value stayed in the block.
* The strict probe found **two** optimal raw answers. The only changes
  were the **addition** of `attr("version",node(0,"mpi"),"infinity")`
  and `attr("node_version_satisfies",node(0,"mpi"),"3.1:")`. Stock
  and the first strict witness had no selected MPI version. Blocking
  only present atoms could have missed this difference.
* Replayed both strict witnesses from their complete ordered symbols
  through the stock builder and postprocessing with stock `nmodels`.
  Only the first equalled the raw stock `Answer`; **both** matched
  `Result`, input mapping, node dictionaries, flags, provided ranges,
  hashes, JSON/YAML, `solve` opt + solutions output and DOT graph.
  `Result.answers` contains built specs, **not** the cached `Answer`.

| Call | Purpose | Enumerated / proven | Exhausted | Block | Wall (s) |
| --- | --- | --- | --- | ---: | ---: |
| 0 | Stock `opt` | 1 / 1 | yes | - | 12.937 |
| 1 | Success `optN` | 2 / 1 | yes | 134,648 | 0.991 |
| 2 | Strict `optN` | 3 / 2 | no, cap reached | 134,680 | 0.982 |

Stock wall includes setup 3.277 s, load 0.928 s, grounding 4.535 s
and Spack's solve timer 4.039 s. Call 1 includes reconstruction and
comparison, with 0.255 s from the first proved callback through proof
completion. Call 2 excludes the subsequent witness replays. These are
**additional** searches on a warm control, not a speedup estimate.
The model counts in the table are native statistics, not values
substituted into the stored answer.

### Minimal reproduction

Use the same isolated configuration and caps, without `-m` for the
builtin repository. The QA suite above checks the strict comparison
also on mock inputs. For the builtin case:

```python
import contextlib
import runpy

import spack.solver
from spack.spec import Spec

qa = runpy.run_path("share/spack/qa/check_clingo_optima.py")
with contextlib.ExitStack() as stack:
    ctx = qa["stock_settings"](stack)
    stack.enter_context(ctx.config.override("packages:mpi:require", "mpi-serial"))
    stack.enter_context(ctx.config.override("packages:mpi-serial:require", "@=2.5.3"))
    solver = spack.solver.create_solver(context=ctx)
    result, proof = qa["check_success"](solver, [Spec("mpi")])
    print(result.specs[0], proof.block_size, len(proof.omitted), proof.tail_s)
    strict = qa["ObservableOptimum"](solver.driver)
    try:
        with strict.solve(on_model=lambda model: None, async_=True) as handle:
            if not handle.wait(15):
                handle.cancel()
                raise TimeoutError("strict probe")
            handle.get()
    except qa["Declined"]:
        if len(strict.optima) != 2:
            raise
    (cost1, first), (cost2, second) = strict.optima
    assert cost1 == cost2 == proof.optima[0][0]
    assert first != second and (first ^ second) <= proof.omitted
    print(sorted(map(str, first ^ second)))
```

### Decision

Keep the narrower comparison **QA only**. For the present stock
display, fixed setup, repository and unambiguous inputs, the omitted
attributes cannot invoke a builder action. The proof does not authorize
dropping facts from search, diagnostics, serialized answers or caches.
It does not prove that a rewritten guarded program, another edit, a
different repository or another ordering has the same observable
optimum. Even this small result needed a six-figure clause. No change
to the production `one_of` exclusion; no large solve or recovery of the
old p332 timing. Stop here.
