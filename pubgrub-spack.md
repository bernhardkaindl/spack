The spack package manager currently has a clingo solver
for concretizing environments for building packages.

It would be interesting to evaluate the feasibility to
implement an alternative solver for spack using PubGrub.

A benefit of PubGrub is that it can dyanmically pull in rules
as it is solving for incremental resolution,
where clingo requires building all of the rules up front.

Another request by users is that the solver should provide insight into the constraints causing to take a certain edge.

Another aim should be to make the overall solving process more
efficient using the same considerations uv's pubgrub-based solver applies to be efficient (in the local uv checkout):

uv/docs/reference/internals/resolver.md

Notes on the considerations uv's solver uses:

- The slowest part of resolution in uv is loading package and version metadata, even if it's cached.

  - Spack: While spack has most package build recipes in a local
    spack-packages repository in Python classes,
    e.g. m4's recipe is
    ~/spack-packages/repos/spack_repo/builtin/packages/m4/package.py,
    spack has 9234 recipes currently and likes to extend that.
    Spack's environments can have many hundreds of precomilied packages and spacks local package builds can have hundreds
    of builds too.
    Notably, Spack supports caches of already built packages
    that can be installed if they are an exact match.
    They are called binary mirrors in spack and cause the
    solver to slow down a lot as they may contain thousands
    of binary builds.
    Spack can use and create binary builds using many compilers
    and compiler versions, spack's packages often have many
    variants (boolean flags but also choices eg release/debug)
    and about 30 different compiler optimisations per package.

- There are many possible solutions, but some are preferable to others. For example, we generally prefer using the latest version of packages.

  - Spack: Likewise for spack, but the spack package installer
    also defaults to reusing a local existing binary build
    or a package in a binary mirror, if a sufficient build exists and use the closest-to-preferred version from that pool, where spack has an optional preferred version flag
    for one version number of a package of the latest version shall not be the preferred version.

- Package dependencies are complex, e.g., there are contiguous versions ranges — not arbitrary
  boolean inclusion/exclusions of versions, adjacent releases often have the same or similar
  requirements, etc.

  - Spack: Likewise for spack. Like Python dependencies in
    uv's solver, dependencies are conditional on the OS, or
    e.g. the version of a package in the build or runtime environment of the spack package build and also dependent
    on package variant flags.
    
- For most resolutions, the resolver doesn't need to backtrack, picking versions iteratively is
  sufficient. If there are version preferences from a previous resolution, barely any work needs to
  be done.

  - Spack will have to backtrack much more often than uv,
    but spack can take the pool of already locally-installed
    spack packages and (if mirrors are configured, mirrors) as starting points.

- When resolution fails, more information is needed than a message that there is no solution (as is
  seen in SAT solvers). Instead, the resolver should produce an understandable error trace that
  states which packages are involved so the user can remove the conflict.

  - Spack: Ack, besides being slow with many binary versions
    available, a problem with the clingo solver that its  messages are difficult to understand for a user.

- The most important heuristic for performance and user experience is determining the order in which
  decisions are made through prioritization.

  - Spack: A possible assumption to verify (if needed or
    feasible with a PoC) would be if, using priorizations,
    the solving performance could be improved using pubgrub.


Create a design document in lib/spack/docs/design/pubgrub-solver.md with an evaluation and if feasible
a plan to create a proof of concept (PoC) for evaluating
a pubgrub solver.

There could be a number of pubgrub implementations, and
it might be that rs-pubgrub, as used by uv's solver could
possibly be a implementation that might be highly optimized,
which would be valuable even if that would require to
integrate a development source of rs-pubgrub with a Rust-based
solver frontend that spack's Python code could use. However,
if there is another pubgrub implementation that would be
more suitable for a proof of concept to check if a working
pubgrub-solver is reachable using a plan you can draft, then
such other implementation might be preferable and can be used.