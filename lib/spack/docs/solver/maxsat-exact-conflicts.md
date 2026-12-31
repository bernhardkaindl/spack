# MaxSAT proofs for explicit variant conflicts

## Decision

The unified MaxSAT factory can reject incompatible exact values **before**
starting the worker. Use only explicit roots and mandatory link/run paths
to the same package in the same unification set. A failure of the restricted
search is still not a proof: retry the original request with clingo.

For example, `fftw precision:=double` excludes the `float` required by
`libemos` through its unconditional build/link dependency on
`fftw precision=double,float`. The diagnostic names both inputs, the
edge, the exact set and the excluded value. With
`fftw precision:=double,float` instead, the edge is compatible.

## Scope

Spack's `VariantValue.intersects` distinguishes exact `:=` sets from
additive `=` sets. Two unequal exact sets cannot both hold on the same
node; an exact set also conflicts with an additive request requiring
a value outside it. Two different additive requests alone need not
conflict. A wildcard imposes no particular value. Report extra values
in **both** directions if both requests are exact.

* Require nonempty, valid literals on a single unconditional multi-valued
  definition. Skip sticky, reserved, conditional or validator-only values.
  Accept ordinary enumerations and `DisjointSetsOfValues` with **one**
  group (as in FFTW), not arbitrary group validators or cross-group cases.
* Do not follow a historical parent's current recipe or infer today's
  variant semantics for a historical endpoint. Check the selector's full
  closure, including externals. No proof for partial rounds, retained
  roots, propagation, compiler or dependency requests, or explicit splices.
  A depth or node limit only stops discovery.
* Before reporting a proof, check variant names and prevalidate the
  explicit values on **all** roots. An unrelated malformed request must
  still get stock validation, not be masked by a faster contradiction.

See the [P3.46 controls](../../../../dev-log-maxsat.md#p346---exact-set-conflicts)
and [live tests](../../../../share/spack/qa/pubgrub/check_live.py).
This is not evidence of a faster native UNSAT search.

### Explicit root versions

Before reporting a mandatory conflict **or starting search**, check
**all** original abstract inputs, including those outside the proof.
For example, given
`fftw+mpi precision:=quad` and `m4@99`, stock rejects the unavailable M4
prefix before solving. In contrast, stock accepts `m4@=99` as an ad hoc
exact version by default.

Require a declared version satisfying each prefix, range, list or
unconstrained request. When `SPACK_CONCRETIZER_REQUIRE_CHECKSUM` is
present, also require this for exact versions and apply [ASP's checksum
filter](../../spack/solver/asp.py) to packages with code. For instance,
`lwm2` has a declaration but none survives the filter. Stock diagnoses
`lwm2` and `lwm2@=torus` with different exceptions.

A missing match is **not** proof of invalid input: reuse, configuration
or another input can supply versions. Retry stock with the original inputs.
The [proof-only check](../../../../dev-log-p371-validation.md) now also
covers [policy and search](../../../../dev-log-p375-stock-validation.md);
it does not relax the exact release rules below.

## Local recipe conflicts

`fftw+mpi precision:=quad` presents a different contradiction. The exact
set is valid on its own. The FFTW recipe forbids `precision=quad` when
`+mpi`. The explicit request implies **both** sides of that directive,
so no release or default choice can repair it. This also holds for
`precision=quad` (an additive request), not for `precision=*`. Use
`Spec.satisfies`, not intersection or the current preferred candidate.
Report the recipe's message, the explicit root and the two predicates.

Like clingo's `conflict_internal` rule, this proof requires a **build**:
an installed or external FFTW need not obey today's directive. Apply
the scope and input checks above. Require a buildable, untargeted package,
plain literals, a message and two variant predicates without dependency
edges. Keep the requests establishing the conflict unversioned except for
the [single release case](#one-exact-release). Never infer `+mpi` from a default.

### Two sources for the same build

One input can imply both predicates, or each can follow independently
from a different constraint on the **same** root-unification slot.
For the latter require an explicit root plus either another explicit
root or a mandatory link/run path. The variant names on the two requests
must be disjoint. Check both orientations of the recipe directive using
`satisfies` on the individual constraints. Do not merge partial variant
sets, reclassify an edge as an explicit request or follow a nonbuildable
or historical parent's current recipe.

* `fftw+mpi` and `fftw precision:=quad` force different sides directly.
* With `fftw precision:=quad` and `pfft`, only PFFT's mandatory
  build/link dependency `fftw+mpi+pfft_patches` forces `+mpi`. Show
  that edge and both user requests.
* With `fftw precision:=double,float` and `pfft`, search still runs.
  A version **prefix** such as `fftw@3.3.10+mpi` also remains outside
  this proof; a restricted search failure must still retry stock.

See the [factory controls](../../../../dev-log-maxsat.md#p350---two-sources-for-a-recipe-conflict).

### One exact release

`fftw@=3.3.10+mpi precision:=quad` forces the same two predicates.
The `@=` pin is an **eligibility check**, not evidence for either
predicate. Require one matching variant-only directive. Do not extend
the proof to version-dependent predicates or hide another local conflict
activated by the pin, as with `fftw@=2.1.5 precision:=quad` and `pfft`.

* Accept one explicit `StandardVersion` matching the spelling of a
  declared, checksummed builtin release. Exclude prefixes, ranges,
  alternative spellings, prereleases, development versions, Git provenance
  and any potentially applicable deprecation, even if policy allows it.
  Do not infer availability from a restricted candidate list.
* Cover **all** inputs: one root, two explicit constraints on that root,
  or one exact root plus a bare second root with a direct unconditional
  link/run edge. For example, `fftw@=3.3.10 precision:=quad` and `pfft`
  need the edge `fftw+mpi+pfft_patches`. The edge cannot supply the pin.
  Do not mask a separate input's version-availability check.
* Require unified, fresh, single-slot resolution with `reuse: false`,
  no test dependencies or package rules, and no variant, version or
  target preferences. The selector can still supply externals; keep
  the historical-closure and buildability checks for both endpoints.
  The existing input validation and compiler, target, partial-round,
  virtual and retained-root guards still apply.

In the [P3.64 factory checks](../../../../dev-log-p364-version-build.md)
the direct and PFFT proofs avoided both worker startup and the clingo
retry. Switching the PFFT case to `:=double,float` still required search
and matched the complete stock graph. These are small fresh-build cases,
not evidence for a more general version or UNSAT proof.

## Large factory checks

Run each case separately with a warmed provider index, fixed compiler
inventory and `PYTHONHASHSEED=0`:

```console
python3 share/spack/qa/pubgrub/paired.py --factory --duplicates minimal \
    --unify true --reuse false --pairs 2 --case fftw-quad
```

`fftw-quad` replaces the FFTW root in HPC100 with the MPI/quad request.
`fftw-control` instead uses `fftw+mpi precision:=double,float` and checks
the entire successful graph. `fftw-exact` pins `fftw precision:=double`
and adds `libemos` as root 101. For the latter, require the excluded
`float` on both sides and the imposing edge in the native proof; stock
reports the extra value without its path. Both failure checks reject a
clingo retry or an unrelated contradiction.

In [two pairs per case](../../../../dev-log-p347-fftw-pairs.md) the two
failures avoided worker startup (17.60x and 16.09x stock / native process
wall). The compatible control did require search: 53 exchanges and 13
domain restarts for the same 395-node DAG, at 1.87x. The failure ratios
do not measure the speed of MaxSAT search.

### PFFT as the second source at 101 roots

`fftw-split` replaces HPC100's FFTW root with `fftw precision:=quad`
and appends `pfft`. Unlike `fftw-quad`, **no explicit FFTW request sets
MPI**. Require both requests, PFFT's `fftw+mpi+pfft_patches` edge, the
two conflict predicates and FFTW's recipe message in both explanations.
Reject a clingo retry, a worker launch or a proof that presents the edge
as an explicit request. Stock also lists an AMReX path; it is not needed
to force this conflict.

`fftw-split-control` changes only precision to `:=double,float`. Require
worker startup and IPC, the same complete typed graph and actual reuse
decisions, and a direct PFFT edge to the requested MPI-enabled FFTW with
PFFT patches. Run the command above with each case name and `--pairs 1`
when taking a separate measurement lock for each pair. In
[two pairs per case](../../../../dev-log-p358-split-fftw.md) the proof
avoided search (16.55× stock / native median process wall); the compatible
396-node graph required search (1.82×). These results use fresh builds,
not historical FFTW or PFFT recipes.
