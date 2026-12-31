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
the scope and input checks above and require a buildable, unversioned,
untargeted root with at least two explicit variants. Both sides must
contain variants, have no dependency edges and match that same root.
Require plain literals on the root and on both sides and a recipe message.
Do not combine separate requests or infer `+mpi` from defaults.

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
