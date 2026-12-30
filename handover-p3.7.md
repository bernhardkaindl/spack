# P3.7 handover: isolate optimization overhead

P3.6 matched clingo but did not recover P3.4 timings. Keep conditional
root pricing and build minimization in the live solver: both affect
observable choices.

1. Capture the same lazy HPC 100 snapshots for all controls. Replay the
   pricing and build objectives independently and together, twice in
   opposite orders. Diagnostic controls must never return user solutions.
2. Separate graph expansion, encoding, optimization and reconstruction.
   Compare SAT calls and cores, not just wall time. Check full replay
   against the original costs and decisions.
3. Accept only simple, measurable improvements preserving parity. Document
   more complex experiments separately outside the Sphinx navigation.
