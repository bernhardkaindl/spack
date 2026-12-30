# P3.14: Architecture-aware quality

P3.13 measured 20 Zen 2 nodes with clingo versus 368 with sparse
propagation in the mixed 100-root experiment. Both had 393 non-external
builds. These are proposed DAGs, not observations of the installed store.
The separate frozen-reuse trial changed Axom's Umpire variant.

Plan before implementation:

1. Check installed spec targets and prefixes read-only. Contrast ordinary
   host solves with the explicit family-target HDF5 / host-target NetCDF
   benchmark. Trace hard compatibility versus soft mismatch costs.
2. Separate root link/run closure quality from build-only selections.
   Align duplicates by consumer edges, retaining ambiguity when necessary.
3. Compare a target-first experimental policy with the existing joint
   preference order. Keep compatibility hard; do not infer throughput
   from target labels or count a different answer as a parity speedup.
4. Trace Axom and Umpire with identical frozen inventories, checking
   whether narrowing versions, reuse, or the target policy changes variants.
5. Record measurements and remaining limits. Do not change production clingo.

Hypothesis: forcing generic HDF5 forces generic linked dependencies, but
not all reverse dependencies. Matching targets may be cheaper than choosing
Zen 2 for compatible consumers. Ordinary installs need not encounter this
trade-off. Check actual spec metadata: a directory projection alone cannot
establish the compiler flags used. A later experiment could compare build
logs and representative application timings on identical hardware.

## Findings

The store confirmed 83 non-external specs, all Zen 2 and all under
`linux-zen2/`. The other three were two external GCCs and glibc, all
x86_64. Ordinary HPC 100 with reuse disabled selected Zen 2 for all
393 non-external nodes. The earlier 20 was a deliberate stress case,
not the normal host behavior. See the [measurements](lib/spack/docs/design/pubgrub-solver.md#p314-architecture-aware-quality).

Next: model directive-imposed variant costs before generalizing the
mixed-reuse guard search. Keep target-first experimental. To test if the
extra specialization matters, compare representative application runs,
not solver times or node counts alone.
