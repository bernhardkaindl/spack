..
   Copyright Spack Project Developers. See COPYRIGHT file for details.

   SPDX-License-Identifier: (Apache-2.0 OR MIT)

.. meta::
   :description lang=en:
      Understand how to control the build process in Spack by customizing package-specific build settings and environment variables.

.. index::
   single: concretizer; configuring
   single: microarchitecture; target granularity

.. _concretizer-options:

Concretization Settings (concretizer.yaml)
==========================================

The ``concretizer.yaml`` configuration file allows users to customize aspects of the algorithm used to select the dependencies they install.
The default configuration is the following:

.. literalinclude:: _spack_root/etc/spack/defaults/base/concretizer.yaml
   :language: yaml

Experimental solver selection
-----------------------------

``concretizer:solver`` defaults to ``clingo``.

Incremental clingo
^^^^^^^^^^^^^^^^^^

``clingo-incremental`` is an opt-in experiment for **legacy clingo 5.5.0**.
It benefits callers that keep one solver instance for a sequence of unified
requests. It does not keep a process-wide solver or share state between CLI
invocations. For example, in ``spack python`` with compilers configured:

.. code-block:: python

   import spack.context
   import spack.solver
   from spack.spec import Spec

   context = spack.context.default()
   with context.config.override("concretizer:solver", "clingo-incremental"):
       solver = spack.solver.create_solver(context=context)
       for request in ("hdf5+mpi", "hdf5~mpi", "hdf5+mpi"):
           result = solver.solve([Spec(request)])
           print(solver.route, result.specs[0].variants["mpi"].value)

The ``solve`` command can also handle multiple **independent** inputs in
one process. With ``unify: false``, these three requests are separate solves,
not contradictory constraints on a single DAG:

.. code-block:: console

   $ spack -c concretizer:solver:clingo-incremental -c concretizer:unify:false \
       -c concretizer:concretization_cache:enable:false solve --timers --show solutions \
       'm4@1.4.20+sigsegv' 'm4@1.4.20~sigsegv' 'm4@1.4.20+sigsegv'

An editable root has one or two Boolean variants and optionally a single
standard version constraint, e.g. ``pkg@1.2+flag`` or ``pkg@=1.2~a+b``.
Either or both values can change. The variant names and version constraint
must stay fixed; the version constraint keeps its usual Spack meaning.
Unchanged requests without a cache hit use a fresh control rather than count
as edits. The solver still runs Spack's
input generation, optimization, diagnostics and reconstruction. It checks the
remaining ASP and control rules before each reuse and retains at most one
grounded program for eight native calls. Other changes, unsupported bindings
and ``when_possible`` rounds use ordinary clingo.

Equal costs do not guarantee identical variants or DAG hashes. Use the
default ``clingo`` if you need its exact choice between tied optima. Even
on the first request, the experiment uses ordinary clingo for programs
with a multi-member ``one_of`` requirement, including configured conflicts.
This excludes a known source of differences, not all possible ties.

``solver.route`` (also
printed with ``--timers`` or ``--stats``) separates
``initial`` grounding, ``reuse``, ``fresh`` fallback, ``cache`` hits and
``setup``. A cache hit does not run clingo, even if cached statistics include
a nonzero call number. Disable ``concretizer:concretization_cache:enable``
when measuring actual re-solves.

MaxSAT
^^^^^^

In a Linux source checkout, ``maxsat`` enables an experimental backend for the builtin repository
with Python 3.9 or newer. Build its optional Rust worker from the checkout
root with Cargo and a C++ compiler:

.. code-block:: console

   $ cargo build --locked --release --manifest-path lib/spack/spack/solver/maxsat/worker/Cargo.toml
   $ spack -d -c concretizer:solver:maxsat spec zlib-ng
   $ spack -d -c concretizer:solver:maxsat spec --fresh zlib-ng
   $ spack -c concretizer:solver:maxsat solve --timers --stats m4
   $ spack -d -c concretizer:solver:maxsat concretize

For a deployment without the Cargo build tree, install the worker under
the Spack prefix before deployment:

.. code-block:: console

   $ cargo install --locked --path lib/spack/spack/solver/maxsat/worker --root opt/maxsat

Spack looks for the release build first, then ``opt/maxsat/bin/spack-maxsat``
under its own prefix. No ``PATH`` change is needed. Rebuild or reinstall
after an incompatible worker protocol change.

The ``concretize`` command requires an active environment. To opt in for an environment,
set the following under ``spack:`` in its manifest:

.. code-block:: yaml

   concretizer:
     solver: maxsat
     unify: true

Selecting MaxSAT leaves ``reuse`` unchanged. The backend uses Spack's
configured sources and filters for installed packages, build caches,
environments and externals. It can retain concrete roots when adding specs
to a unified environment. A root such as ``/hash`` or ``name/hash``
pins that concrete spec. Hashes on dependencies still use clingo.
``--fresh`` disables ordinary artifact reuse; it does not discard explicit
pins, existing lockfile entries or configured externals.

For example, a retained ``netcdf-c`` can pin a direct ``hdf5+mpi``
dependency by hash. Changing the other root to ``hdf5~mpi`` cannot
satisfy that lock. For a single unambiguous Boolean edit, MaxSAT can
report the pinned dependency and its parent before starting the worker.
Restore a compatible request, or use ``--force`` if the retained roots
should also be reconsidered.

With ``unify: when_possible``, MaxSAT maximizes the number of roots solved
in each round within its candidate domains. A later round can reuse earlier
results. If any round needs clingo, Spack retries the original request
before publishing any results. Direct compiler constraints such as
``zlib-ng %gcc@12`` and ``zlib-ng %llvm@18`` can be solved in separate
rounds. If a conditional dependency between roots can force a conflicting
variant on another root, Spack may use clingo to resolve the choice.

For fresh unified builds, separate roots can request GCC and Clang when
the duplicate limits allow both. Unpinned clients, including build tools,
can share a requested compiler to avoid extra language providers or
separate build environments. Two C/C++ clients can also require
different releases of one family, for example ``m4 %gcc@12`` and
``zlib-ng %gcc@14``, if each pin identifies a single installation.
For ``openblas+fortran %llvm@18``, a matching Clang can supply C and C++
while GCC supplies Fortran when no matching LLVM provides it. Explicit
``%fortran=llvm`` or a possible Flang choice still requires clingo.
Ambiguous equal-cost compiler installations use clingo.
Spack-installed compilers can be candidates even with ``--fresh``.
MaxSAT retries with clingo if a non-external compiler is available
from the store, the selected inventory or a concrete input or prior round.
With ``compiler_mixing: false`` or a list
of exceptions, the backend checks compiler identity per language across
the root unification set. Restricted mixing with installed artifacts,
partial rounds, or additional externals still requires clingo.

Fresh roots can specify non-propagating compiler flags such as
``m4 cflags="-O2 -g" %gcc``. Spack preserves flag groups and ordering.
Propagated flags (``==``), flags on dependencies or repeated roots,
and flags with installed candidates, partial rounds or splices still
use clingo.

MaxSAT handles ``require`` (including ordered ``one_of`` and ``any_of``),
``prefer`` and ``conflict`` rules on versions and Boolean variants, including
local ``when`` conditions and applicable ``packages:all`` defaults. It
supports ordered release ranges and package variant defaults. Complex
conditions, ambiguous defaults and Git preferences use clingo. For ordinary
virtual dependencies it can require a single named provider, such as
``zlib-api: {require: zlib}``. MPI also supports an ordered list of
provider alternatives. For a single fresh unified consumer, a plain
``prefer`` on a direct ``zlib-api`` or ``mpi`` dependency can select
the preferred provider. For example, ``zlib-api: {prefer: [zlib]}``
can select zlib for libpng. If zlib cannot be used, Spack retries
with clingo rather than treating the preference as a requirement.
Compiler virtual policies, conditional provider requirements and
automatic splicing still use clingo.

Test dependencies can be enabled for all packages or for selected packages.
The selection applies to the package declaring the dependency. Root variant
propagation such as ``libpng~~shared`` is supported for simple definitions.
Ambiguous combinations of explicit and propagated values or incompatible
test dependencies in an existing artifact cause a retry with clingo.

Fresh unified solves can constrain a named dependency by declared version
or unconditional Boolean variant, for example ``m4 ^libsigsegv@2.14``.
The selected dependency must be reachable from that input. Missing paths,
provider choices and constraints on duplicate build tools use clingo.

Fresh ``mpi`` and ``zlib-api`` roots may select the configured first
provider or a single required provider. A version constraint applies to
the virtual interface. Ambiguous providers, reuse beyond the host toolchain
and incomplete partial rounds with a virtual root still use clingo.

The native backend uses Spack's selected externals, including the configured
completion mode. On Linux, as with clingo, reuse depends on libc compatibility
rather than a directional ``os_compatible`` mapping. Multiple distinct
host libc candidates still require clingo. Explicit splices use the same
post-solve hash lookup and replacement logic as clingo. In partial solves
the next round can reuse the deployed graph, not the original dependencies
that were replaced. If the deployment cannot be represented in the next
round, Spack retries the entire request with clingo.

A positive ``timeout`` with
``error_on_timeout: true`` limits each native search, including its
refinements. Expiration stops concretization without retrying. Requests
for a best-effort answer on timeout use clingo from the outset.

A missing worker, unsupported metadata or a negative result from the
restricted search causes a retry with clingo. For unified solves, MaxSAT
can diagnose disjoint versions or conflicting variant requests along
mandatory link/run dependencies. For example, ``cuda@11.3`` requires
``ncurses abi=5`` and cannot share a fresh ncurses build with
``ncurses abi=6``. Similarly,
``libsplash~mpi netcdf-c+mpi`` requires both serial and parallel HDF5
when both consumers must be built from source. The diagnostic shows how
each request constrains HDF5, even without an explicit HDF5 root.
An exact multi-valued request such as ``fftw precision:=double`` can also
exclude a value required by another package. A single request can force
a recipe conflict: ``fftw+mpi precision:=quad`` requires quad precision
and MPI together, which the FFTW recipe forbids for a fresh build.

Use ``-d`` to see which backend answered an ordinary solve.
``spack solve --timers --stats`` reports the selected solver's own
measurements. For MaxSAT, ``maxsat`` includes metadata expansion, worker
communication, optimization and reconstruction; ``validate`` checks the
returned roots. The worker and expansion statistics are included in, not
additional to, the elapsed time. If the request falls back, Spack reports
the reason and prints clingo's measurements instead. Requesting ASP text
still selects clingo.

For a slow solve, ``spack solve --trace-dir DIR`` writes progress to
stderr and a new directory while the solver runs. See
:ref:`tracing-slow-solves` for private input capture and replay.

The experimental backend may choose different versions, compilers or
dependency graphs. **Any variant value that differs from clingo is a
release-blocking regression**, including on dependencies and reused specs.
Spack does not routinely run both solvers to check this. MaxSAT does not
certify global optimality or populate clingo's concretization cache.
Keep clingo available.


Completion of external nodes
----------------------------

:ref:`The external packages <sec-external-packages>` available from the ``packages.yaml`` configuration file are usually reporting only a few of the variants defined in the corresponding recipe.
Users can configure how Spack deals with missing information for externals via the ``concretizer:externals:completion`` attribute:

.. code-block:: yaml

   concretizer:
     externals:
       completion: default_variants

This attribute currently allows two possible values:

- ``architecture_only``: only the mandatory architectural information is completed on externals
- ``default_variants``: external specs are also completed with missing variants, using their default values


.. index::
   single: reuse; configuring
   single: fresh; configuring

Reuse Already Installed Packages
--------------------------------

The ``reuse`` attribute controls how aggressively Spack reuses binary packages during concretization.
The attribute can be either a single value or an object for more complex configurations.

In the former case ("single value"), it allows Spack to:

1. Reuse installed packages and build caches for all the specs to be concretized, when ``true``.
2. Reuse installed packages and build caches only for the dependencies of the root specs, when ``dependencies``.
3. Disregard reusing installed packages and build caches, when ``false``.

In case finer control over which specs are reused is needed, the value of this attribute can be an object with the following keys:

1. ``roots``: if ``true`` root specs are reused, if ``false`` only dependencies of root specs are reused
2. ``from``: list of sources from which reused specs are taken

Each source in ``from`` is itself an object with the following attributes:

.. list-table:: Attributes for a source or reusable specs
   :header-rows: 1

   * - Attribute name
     - Description
   * - type (mandatory, string)
     - Can be ``local``, ``buildcache``, ``external``, or ``environment``.
   * - path (optional, string)
     - For ``environment``, the name or directory of the environment to reuse.
   * - include (optional, list of specs)
     - If present, reusable specs must match at least one of the constraints in the list.
   * - exclude (optional, list of specs)
     - If present, reusable specs must not match any of the constraints in the list.

For instance, the following configuration:

.. code-block:: yaml

   concretizer:
     reuse:
       roots: true
       from:
       - type: local
         include:
         - "%gcc"
         - "%clang"

tells the concretizer to reuse all specs compiled with either ``gcc`` or ``clang`` that are installed in the local store.
Any spec from remote build caches is disregarded.

To reduce the boilerplate in configuration files, default values for the ``include`` and ``exclude`` options can be pushed up one level:

.. code-block:: yaml

   concretizer:
     reuse:
       roots: true
       include:
       - "%gcc"
       from:
       - type: local
       - type: buildcache
       - type: local
         include:
         - "foo %oneapi"

In the example above, we reuse all specs compiled with ``gcc`` from the local store and remote build caches, and we also reuse ``foo %oneapi``.
Note that the last source of specs overrides the default ``include`` attribute.

For one-off concretizations, there are command-line arguments for each of the simple "single value" configurations.
This means a user can:

.. code-block:: console

   % spack install --reuse <spec>

to enable reuse for a single installation, or:

.. code-block:: console

   $ spack install --fresh <spec>

to do a fresh install if ``reuse`` is enabled by default.

.. seealso::

   FAQ: :ref:`Why does Spack pick particular versions and variants? <faq-concretizer-precedence>`

Selection of Target Microarchitectures
------------------------------------------

The options under the ``targets`` attribute control which targets are considered during a solve.
Currently, the options in this section are only configurable from the ``concretizer.yaml`` file, and there are no corresponding command-line arguments to enable them for a single solve.

The ``granularity`` option can take two possible values: ``microarchitectures`` and ``generic``.
If set to:

.. code-block:: yaml

   concretizer:
     targets:
       granularity: microarchitectures

Spack will consider all the microarchitectures known to ``archspec`` to label nodes for compatibility.
If instead the option is set to:

.. code-block:: yaml

   concretizer:
     targets:
       granularity: generic

Spack will consider only generic microarchitectures.
For instance, when running on a Haswell machine, Spack will consider ``haswell`` as the best target in the former case and ``x86_64_v3`` as the best target in the latter case.

The ``host_compatible`` option is a Boolean option that determines whether or not the microarchitectures considered during the solve are constrained to be compatible with the host Spack is currently running on.
For instance, if this option is set to ``true``, a user cannot concretize for ``target=icelake`` while running on a Haswell machine.

Duplicate Nodes
---------------

The ``duplicates`` attribute controls whether the DAG can contain multiple configurations of the same package.
This is mainly relevant for build dependencies, which may have their version pinned by some nodes and thus be required at different versions by different nodes in the same DAG.

The ``strategy`` option controls how the solver deals with duplicates.
If the value is ``none``, then a single configuration per package is allowed in the DAG.
This means, for instance, that only a single ``cmake`` or a single ``py-setuptools`` version is allowed.
The result would be a slightly faster concretization at the expense of making a few specs unsolvable.

If the value is ``minimal``, Spack will allow packages tagged as ``build-tools`` to have duplicates.
This allows, for instance, to concretize specs whose nodes require different and incompatible ranges of some build tool.
For instance, in the figure below, the latest `py-shapely` requires a newer `py-setuptools`, while `py-numpy` still needs an older version:

.. figure:: images/shapely_duplicates.svg
   :width: 5580
   :height: 1842

Up to Spack v0.20, ``duplicates:strategy:none`` was the default (and only) behavior.
From Spack v0.21, the default behavior is ``duplicates:strategy:minimal``.

.. index::
   single: splicing; in config
   :name: splicing

Splicing
--------

The ``splice`` key covers configuration attributes for splicing specs in the solver.

"Splicing" is a method for replacing a dependency with another spec that provides the same package or virtual.
There are two types of splices, referring to different behaviors for shared dependencies between the root spec and the new spec replacing a dependency: "transitive" and "intransitive".
A "transitive" splice is one that resolves all conflicts by taking the dependency from the new node.
An "intransitive" splice is one that resolves all conflicts by taking the dependency from the original root.
From a theory perspective, hybrid splices are possible but are not modeled by Spack.

All spliced specs retain a ``build_spec`` attribute that points to the original spec before any splice occurred.
The ``build_spec`` for a non-spliced spec is itself.

The figure below shows examples of transitive and intransitive splices:

.. figure:: images/splices.png
   :width: 2308
   :height: 1248

The concretizer can be configured to explicitly splice particular replacements for a target spec.
Splicing will allow the user to make use of generically built public binary caches while swapping in highly optimized local builds for performance-critical components and/or components that interact closely with the specific hardware details of the system.
The most prominent candidate for splicing is MPI providers.
MPI packages have relatively well-understood ABI characteristics, and most High Performance Computing facilities deploy highly optimized MPI packages tailored to their particular hardware.
The following configuration block configures Spack to replace whatever MPI provider each spec was concretized to use with the particular package of ``mpich`` with the hash that begins ``abcdef``.

.. code-block:: yaml

   concretizer:
     splice:
       explicit:
       - target: mpi
         replacement: mpich/abcdef
         transitive: false

.. warning::

   When configuring an explicit splice, you as the user take on the responsibility for ensuring ABI compatibility between the specs matched by the target and the replacement you provide.
   If they are not compatible, Spack will not warn you, and your application will fail to run.

The ``target`` field of an explicit splice can be any abstract spec.
The ``replacement`` field must be a spec that includes the hash of a concrete spec, and the replacement must either be the same package as the target, provide the virtual that is the target, or provide a virtual that the target provides.
The ``transitive`` field is optional -- by default, splices will be transitive.

.. note::

   With explicit splices configured, it is possible for Spack to concretize to a spec that does not satisfy the input.
   For example, with the configuration above, ``hdf5 ^mvapich2`` will concretize to use ``mpich/abcdef`` instead of ``mvapich2`` as the MPI provider.
   Spack will warn the user in this case, but will not fail the concretization.

.. _automatic_splicing:

Automatic Splicing
^^^^^^^^^^^^^^^^^^

The Spack solver can be configured to do automatic splicing for ABI-compatible packages.
Automatic splices are enabled in the concretizer configuration section:

.. code-block:: yaml

   concretizer:
     splice:
       automatic: true

Packages can include ABI-compatibility information using the ``can_splice`` directive.
See :ref:`the packaging guide <abi_compatibility>` for instructions on specifying ABI compatibility using the ``can_splice`` directive.

.. note::

   The ``can_splice`` directive is experimental and may be changed in future versions.

When automatic splicing is enabled, the concretizer will combine any number of ABI-compatible specs if possible to reuse installed packages and packages available from binary caches.
The end result of these specs is equivalent to a series of transitive/intransitive splices, but the series may be non-obvious.

.. index::
   single: concretization cache

.. _concretization-cache:

Concretization Cache
--------------------

Spack can cache the results of successful concretization runs and reuse them for identical solves.
The cache is configured under the ``concretizer:concretization_cache`` attribute in ``concretizer.yaml``.

``concretizer:concretization_cache:enable``
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

When set to ``true``, Spack will utilize a cache of solver outputs from successful concretization runs.
When enabled, Spack will check the concretization cache prior to running the solver.
If a previous request to solve a given problem is present in the cache, Spack will load the solver's answer from the cache rather than running the solver, and build the concrete specs from it.
Specs not previously concretized will be added to the cache on a successful solve.
If ``concretizer:error_on_timeout`` is ``false``, Spack can return the best configuration found before a timeout.
An incomplete search does not populate the cache. Spack also ignores cached answers from incomplete searches saved by older versions.
The cache additionally holds solver statistics, so commands like ``spack solve`` will still return information about the run that produced a given solver result.

This cache is a subcache of the :ref:`Misc Cache` and as such will be cleaned when the Misc Cache is cleaned.

When ``false`` or omitted, all concretization requests will be performed from scratch.

``concretizer:concretization_cache:url``
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Path to the location where Spack will root the concretization cache.
Currently this only supports paths on the local filesystem.

Default location is under the :ref:`Misc Cache` at: ``$misc_cache/concretization``

The cache can be shared among users on the same machine.
Spack creates cache directories and entries with permissions that follow your umask, so sharing is controlled entirely by how the cache directory is set up.
There are two ways to share:

* **Read-only sharing**: one user (e.g. a CI account) populates the cache with a typical umask (e.g. ``022``), and other users point ``concretizer:concretization_cache:url`` at it.
  Spack degrades gracefully in a cache it cannot write to.
  Hits are returned, and misses simply re-run the solver.

* **Read/write sharing**: point ``concretizer:concretization_cache:url`` at a directory owned by a common group, group-writable, and with the setgid bit set:

  .. code-block:: console

     $ chgrp spackusers $cache_dir
     $ chmod 2770 $cache_dir

  If sharers may have restrictive umasks, you can also set a default ACL so that entries are always group read/write:

  .. code-block:: console

     $ setfacl -d -m u::rwx,g::rwx,o::--- $cache_dir

  Avoid sticky, world-writable locations like ``/tmp``: the sticky bit prevents users from replacing or pruning each other's entries.

``concretizer:concretization_cache:entry_limit``
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Sets a limit on the number of concretization results that Spack will cache.
The limit is evaluated after each concretization run; if Spack has stored more results than the limit allows, the oldest concretization results are pruned until 10% of the limit has been removed.

Setting this value to 0 disables automatic pruning.
It is expected that users will be responsible for maintaining this cache.

``concretizer:concretization_cache:size_limit``
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Sets a limit on the size of the concretization cache in bytes.
The limit is evaluated after each concretization run; if Spack has stored more results than the limit allows, the oldest concretization results are pruned until 10% of the limit has been removed.

Setting this value to 0 disables automatic pruning.
It is expected that users will be responsible for maintaining this cache.
