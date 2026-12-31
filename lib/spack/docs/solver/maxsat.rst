Experimental MaxSAT concretizer
===============================

The aim is to shorten the time users wait for a concrete Spack environment
or an explanation of why no valid environment exists. A replacement must
preserve Spack's policies, produce usable concrete dependency graphs and
match or beat clingo on small requests as well as substantially improve
expensive solves. MaxSAT is an opt-in experiment for Linux source checkouts.
Clingo remains the default and handles requests outside the supported subset.

**Release blocker:** Any variant value that differs from clingo for the
same inputs, configuration and reuse inventory is a bug and a regression.
This includes enabling or disabling a feature, selecting different
single or multiple values, and adding or losing a variant. It applies
to roots and dependencies, fresh or reused. Matching the recipe default,
solving faster or building fewer packages does not excuse a mismatch.

How it works
------------

MaxSAT means maximum satisfiability. Hard constraints must all hold.
Soft constraints express preferences: violating one incurs a cost.
For example, two clients may need different versions of a build tool.
If duplicates are allowed, using two copies may cost more but be the
only legal solution. No preference can override a dependency constraint.

Python evaluates real package recipes on demand. It sends finite choices
to a Rust worker, not Python code or the whole repository. A Boolean
variable represents a candidate for a package slot. Clauses limit each
slot to one choice, require compatible children for selected parents and
prevent unrequested packages from appearing without a parent.

The worker implements weighted, core-guided optimization on top of
CaDiCaL, a SAT solver. It first tries to avoid all outstanding penalties
at one priority. A failed set of assumptions proves that at least one
penalty must be paid. The optimizer accounts for that lower bound and
keeps searching until it proves the minimum. It preserves ties while
optimizing lower priorities, rather than choosing an arbitrary graph
after the first objective.

Initially some dependencies are unknown. Python expands the selected
candidates, rules out cycles and inconsistent build environments, then
asks the worker to optimize again. The worker rechecks reusable bounds
when the graph changes. Python reconstructs and validates concrete Spack
specs before reporting success. An unsupported recipe or exhausted
modeling budget is not a proof of unsatisfiability.

Why this approach
-----------------

* **Clingo** is Spack's reference answer-set solver. It grounds a
  declarative model and optimizes it. Its mature policy and diagnostic
  support set the correctness target. Lazy expansion aims to avoid
  grounding alternatives that the final graph never needs.
* **PubGrub** learns incompatibilities while resolving versions and can
  explain contradictions. It inspired the lazy metadata interface.
  Preference-ordered search alone does not prove a globally cheapest
  solution. Encoding costs as additional choices and using an outer
  hitting-set search both struggled on wide, shared graphs. The prototype
  still uses PubGrub to replay hard contradictions.
* **Decomposition and variable elimination** can be fast when groups of
  decisions interact weakly. On dense fixtures the intermediate tables
  exceeded the experiment's limits. Exhaustive enumeration remains a
  useful independent check on small problems.
* **Native MaxSAT** is an alternative to PubGrub, not a modification of
  it. It handles costs directly and retains learned clauses within an
  optimization. It does not always win: on a synthetic 64-client,
  five-pin fixture it took 1.06 seconds versus clingo's 0.61 seconds
  for success, but 0.42 versus 1.85 seconds for the capped conflict.

Evidence and limits
-------------------

In two alternating 100-root HPC comparisons through the solver factory,
fresh unified solves took 18.38 and 19.19 seconds for MaxSAT versus
34.66 and 33.80 for clingo 5.5.0. With a frozen inventory they took
20.72 and 21.63 versus 37.93 and 39.11 seconds. The ordered roots,
complete graphs and reuse choices matched, including 64 reused hashes
in the latter case. These process times on a shared Linux host used
minimal duplicates and disabled the answer cache. They are not estimates
for other machines, inventories or shipped defaults. Fast diagnoses of
mandatory HDF5 conflicts did not run a MaxSAT search.

On the 101-root JupyterLab partial solve, native MaxSAT returned
``chai~mpi`` where clingo returned ``chai+mpi``. This is a regression
even though Chai defaults to ``~mpi``. Spack now routes this ambiguous
case to clingo before native optimization. All 101 root hashes matched
in the guarded run. This is fallback, not native parity or a speedup.
The native regression test separately checks every corresponding node
in a control with explicit variant requests.

See :ref:`concretizer-options` to build and enable the worker in
``lib/spack/spack/solver/maxsat/worker``. The QA drivers remain separate.
From the Spack root, run
``bin/spack python share/spack/qa/pubgrub/check_live.py --maxsat``.
See ``lib/spack/docs/design/pubgrub-solver.md`` for reproduction commands
and ``lib/spack/docs/solver/maxsat-settings.md`` for the configuration
matrix and remaining gaps, including compiler mixing, cross-OS reuse,
splicing, caching and best-effort timeouts.
