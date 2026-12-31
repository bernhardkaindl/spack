# Independent MaxSAT solves and clingo preparation

With `concretizer:solver` set to `maxsat` and `concretizer:unify` set
to `false`, a native independent solve **in the calling Python process**
does not need to import or bootstrap clingo. Fallback and process pools
still require clingo.

## Which calls use the pool?

An environment sends its new roots to
[`_concretize_separately`](../../spack/concretize.py), even for a group
of one. By contrast, `concretize_spec_pairs` has a one-pair shortcut
that never reaches that helper. A multi-pair call with only one pending
root does reach it. Count the tasks passed to
[`imap_unordered`](../../spack/util/parallel.py), not the input pairs.

| MaxSAT independent tasks | Python execution | Clingo preparation |
| --- | --- | --- |
| At most one | In caller | Only on demand |
| Multiple, `ENABLE_PARALLELISM` false | In caller | Only on demand |
| Multiple, parallelism enabled, even with one job | Pool | In parent before pool creation |

`processes=1` limits concurrency, not the number of children.
`maxtaskperchild=1` recycles the Python worker after each task. In the
two-root Linux check both a one-job and a two-job pool used **two**
distinct task-bearing child PIDs. The pool can also start an idle
replacement. The Rust worker is a separate subprocess: the same two
native solves started two Rust processes even without a Python pool.

## Fallback and constraints

Each task still goes through `concretize_one` and the configured solver
factory. MaxSAT can decline a request before search, or lose a worker
after search starts. The existing ASP retry can then load clingo through
`spack.solver.compat.clingo()`. If clingo is unavailable and bootstrap
is disabled, the error propagates. It is not an unsatisfiability result.

Keep the parent check for every pool: checking the executable or the
input up front cannot rule out a later retry in multiple children.
Removing that check would require coordinating retries in the parent
or otherwise guaranteeing that children never bootstrap concurrently.
The guard must stay in sync with `imap_unordered` if its pool policy
changes. This does not change job scheduling, compiler and index
preparation, Windows SDK checks, result ordering, or the default and
incremental clingo paths.

The [focused tests](../../spack/test/concretization/independent.py) need
no Rust binary. The [offline checks](../../../../dev-log-p335-independent-qa.md)
used a release worker and local clingo 5.5.0 on Linux with `fork`; they
do not establish behavior for other start methods or binding versions.
