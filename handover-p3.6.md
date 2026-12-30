# P3.6 handover

P3.5 matched the five paired workloads but raised HPC 100 process medians
to 17.10 s compatible and 21.26 s conflicting without local reuse. The
Linux/GCC backend remains QA-only. See the [decision notes](lib/spack/docs/solver/maxsat-design-considerations.rst).

1. Keep conditional pricing: a skipped input may survive as a dependency
   and must not compete at root priority. Avoid gates only when the
   coverage optimum proves the role. Preserve alternatives among ties.
2. Exercise frozen build-cache and included-environment candidates through
   Spack's selector. These sources are needed for reuse parity; snapshots
   are optional controls to avoid changing inventories and network noise.
   Check include/exclude behavior independently of retained hash pins.
3. Compare cold and streamed decisions. Run two reversed-order pairs on
   compatible and conflicting 100-root graphs. Count only matching graphs
   and reuse decisions. Report regressions rather than relaxing the gate.
