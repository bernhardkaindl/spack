# P3.64 — exact releases in mandatory build conflicts

2026-12-31 · Base `6bc2579b5470`. The production MaxSAT factory started
one worker, failed in its restricted domain and retried clingo on
`fftw@=3.3.10+mpi precision:=quad`. Its diagnostic matched standalone
stock byte for byte. Each clingo run made 1,495 choices and hit 35 conflicts. The
[bounded proof](lib/spack/docs/solver/maxsat-exact-conflicts.md#one-exact-release)
now saves that extra search and retry: **21.943 → 0.963 s API wall**
in one observation. This is not a faster MaxSAT search.

## Decision

The recipe forbids `precision=quad` when `+mpi` independently of
version. A genuine declared release does not relax either predicate.
Check the release spelling as well as the version object: Spack
compares `3-3-10` equal to `3.3.10`, and `@3.3.10` without `=` denotes
a range. Neither form is admitted. Use stock's checksum eligibility
test and reject potential deprecations, Git provenance and ambiguous
or version-specific causes. FFTW 2.1.5 has a separate quad conflict.

Apply this only to fresh, unified requests fully covered by the one
or two sources. Do not follow longer paths, consume an edge's pin or
admit unrelated inputs even if their variants look valid: stock also
checks version availability and package policy. No changes to the
unversioned proofs, selector, worker, search or fallback. The prefix
`fftw@3.3.10+mpi` with `fftw precision:=quad` still reaches restricted
search and retries with the original requests.

## Measurements

Single fresh processes on a shared host; seconds from `baseline.measure`,
not process wall, medians or a general speedup estimate. A dash means
no complete trial. Stock ran four times including the original retry.

| Case | Stock | Factory before | Factory after | After route |
| --- | ---: | ---: | ---: | --- |
| Direct MPI/quad | 14.719 | 21.943 | 0.963 | Native proof |
| MPI via PFFT | 16.128 | — | 0.904 | Native proof |
| Two explicit FFTW inputs | — | — | 0.980 | Native proof |
| PFFT compatible | 15.711 | 1.894 | 1.724 | Native search |

* **Direct:** `fftw@=3.3.10+mpi precision:=quad`. Both diagnoses name
  the exact request, `+mpi`, `precision=quad` and `fftw: Quad precision
  is not supported in MPI`. Stock repeats the message; native reports
  it once. The native proof started no worker.
* **Via PFFT:** `fftw@=3.3.10 precision:=quad`, `pfft`. Stock (2,403
  choices, 47 conflicts) and native both identify those two requests,
  the same predicates and message, and the `fftw+mpi+pfft_patches`
  build/link edge. Native does not present the edge as an input.
* **Two explicit:** `fftw@=3.3.10+mpi`, `fftw precision:=quad`.
  Before the change, both split shapes each launched one worker and
  reached `no solution in the restricted MaxSAT domains`; intercepted
  both retries, so there are no complete before times or separate
  stock measurement for the two-explicit case. Both now give native
  proofs without worker startup, in either order.
* **Compatible:** `fftw@=3.3.10 precision:=double,float`, `pfft`.
  Stock made 2,438 choices with 47 conflicts. Each native run used one
  worker, nine rounds and two domain restarts. PFFT 1.0.8-alpha
  (`iiyyiere2liabj7gudzyq77pw4rnzha2`) directly links to FFTW 3.3.10
  (`45psboskojskhwlblobcokdgdoopcsyy`) with `+mpi`, `+pfft_patches`
  and exactly `double,float`.

`paired.agreement` and compact, sorted JSON comparisons matched both
ordered root hashes and every node before and after against stock:
47 nodes, 162 typed variant entries, 317 edges including flags and
virtuals. Package, version, target, external status and patches match.
Eligible and actually reused hash lists were empty. The `nodes` JSON
SHA-256 prefix is `4189b3eb2c4cb8b2`.

## Replay and checks

Offline cached builtin `9bf2c8fb3753`, Python 3.12.3, clingo 5.5.0,
Linux Ubuntu 24.04 Zen 2, fixed compiler configuration, empty private
store, warm provider index and the same release worker. Serialized
trials, `PYTHONHASHSEED=0`, no answer cache, 120 s search and 540 s
process limits. For example, run separately with `engine=clingo` and
`engine=maxsat-factory` in that configuration:

```sh
python3 share/spack/qa/pubgrub/baseline.py --engine "$engine" \
    --duplicates minimal --unify true --reuse false \
    --roots 'fftw@=3.3.10 precision:=quad' pfft
```

For native-only checks the driver rejected any stock retry. The original
factory attempt was measured without that interception. Before the fix
all five new failure orderings hit forbidden worker startup. Sixteen
focused builtin `check_live.py --maxsat` tests passed, including
conditional definitions, deprecations, historical closures, malformed
input retry and proof boundaries. Ruff, scoped formatting, Python 3.8
grammar, compilation and `git diff --check` passed.
