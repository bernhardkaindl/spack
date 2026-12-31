# Deferred: exact multi-valued conflict proofs

## Decision

Keep exact multi-valued conflicts on clingo. This is a failure-path
optimization, not a prerequisite for the opt-in solver: the restricted
MaxSAT search retries the original request when it cannot prove UNSAT.
Do not treat a restricted-domain failure as a global contradiction.

On clingo 5.5.0 with builtin recipes `9bf2c8fb3753`, both
`fftw precision:=double` with `fftw precision:=double,float`, and
`fftw precision:=double` with `libemos`, retried clingo and reported
the extra `float`. The latter recipe has an unconditional link/run
dependency on `fftw precision=float,double`. These were single,
concurrent observations, not performance baselines.

## Possible extension

Spack's `VariantValue.intersects` distinguishes exact `:=` sets from
additive `=` sets. Two unequal exact sets cannot both hold on the same
node; an exact set also conflicts with an additive request requiring
a value outside it. Two different additive requests alone need not
conflict. A wildcard imposes no particular value.

Any future mandatory-path proof must establish that both constraints
apply to the same unification slot, check the active variant definition
and preserve validation errors. It must not infer restrictions on
historical artifacts from today's recipe, or treat partial rounds as a
unified solve. An invalid value, inactive or conditional definition,
custom validator, external artifact or interrupted proof must not be
silently turned into an unrelated UNSAT result.

Test exact sets that are equal, disjoint and overlapping; exact versus
additive subsets and supersets in both orders; two additive sets; and
wildcards. Include mandatory dependency paths, historical candidates,
invalid values and multi-round requests. Compare clingo's verdict and
causes, assert the original request reaches fallback when the proof is
inapplicable, and forbid both worker startup and fallback only for
proved conflicts. Measure a large conflict only after these checks pass.
