# MaxSAT repeat solves and cache correctness

## Decision after P3.72

Do not serve a native answer from a hash of root strings, from a previous
deployment, or from the ASP cache. Keep native answers request-local until
we can reproduce the decision inputs on a new request. A stock retry must
still see exactly the stock cache and original inputs. This is a blocker
for a default switch, not a reason to disable caching for the reference.

On a [clingo retry](../../../../dev-log-p377-timeout-cache.md) the shared
driver rejects old answers without evidence of a completed search and
does not publish an interrupted incumbent. This applies even if the
caller accepts a best-effort result. It does not change native eligibility.

The [shipped-cache comparison](../../../../dev-log-p343-default-perf.md)
found that a second HPC100 request took 24.762 s with MaxSAT vs 11.643 s
with stock. MaxSAT repeated 53 exchanges and 13 domain restarts. Worker
encoding and optimization accounted for only 6.513 s of the 13.120 s gap.
Even a free worker would leave Python-side work to remove. A repeated M4
request still beat a stock hit, so do not add unconditional full ASP
generation to the small native path.

The [P3.49 repeat](../../../../dev-log-p349-repeat-control.md) reproduced
the gap: 25.220 s vs 12.149 s. A private control replaced only the
worker process. At each exchange it required the same epoch and the
exact next request bytes before returning the corresponding recorded
reply. All 53 frames, 13 restarts, choices, costs and graph records
matched. With no search it still took 16.338 s, including 7.921 s of
metadata expansion. The control knows the future replies and says
nothing about safe cache keys. **Do not ship a worker-only replay cache.**
Investigate repeated expansion and pricing as well as worker cost.

After reducing restarts from 13 to 12 and frames from 53 to 48, the
[P3.60 shipped repeat](../../../../dev-log-p360-shipped.md) still took
19.427 s vs 11.859 s stock. The gap (7.568 s) exceeded the worker's
encode and optimize time (5.291 s). Expansion took another 5.756 s.
This was a real second request in a new process with the same configured
externals, **no** installed artifacts and no native answer-cache access.
The stock and incremental hits reconstructed from separate cached answers.
Neither reused a live control. Keep measuring cold and repeat separately.

[P3.66](../../../../dev-log-p366-shipped.md) rechecked known cycle paths
within each solve, reducing HPC100 to 34 requests. On repeat the worker
spent 4.168 s encoding and optimizing, less than the 7.163 s gap
(18.310 s vs 11.147 s). The remaining 12 restarts still cost Python
expansion and snapshot assembly. Rechecking a path is not an answer
cache and does not skip recipe discovery on the next request.

The [P3.72 integrated run](../../../../dev-log-p372-shipped.md) cut
HPC100 to 29 worker requests but still restarted 12 times on **each**
invocation. The repeat took 16.743 s vs a 10.611 s stock hit. Encoding
and optimization (3.398 s) again cost less than the 6.131 s gap; Python
recipe expansion alone took 6.339 s. M4 still won on repeat (1.906 vs
4.691 s). The large repeat remains a release blocker, not evidence that
all repeats lose or that a worker cache alone would close the gap.

## Why a list of previously demanded variants is not enough

The [P3.54 experiment](../../../../dev-log-p354-final-epoch.md) injected
48 previously discovered variant choices into an otherwise fresh HPC100
request. This avoided all 13 restarts, but required 34 worker exchanges.
The ordinary last epoch needed just 21: it inherited 401 domains and
510 rule entries and could expand known rules immediately. No request
frame matched. Two cycle cuts were numbered differently even though
the typed result, reuse, cost and package choices ultimately agreed.

An axes-only run took 16.371 s vs 26.486 s unseeded. The latter had
9.366 s left at the last restart, **after** 17.120 s of work. Neither
measurement is a cache hit. Supplying demands from an earlier solve
can change candidate ordering, prices and ties. Never combine such a
seed with recorded worker replies or treat the final epoch as an
independent solve. Reduce restarts by collecting actual demands from
the current solve before considering cross-request reuse.

## What must be identified

Stock keys the generated ASP and control files, not the CLI string.
MaxSAT discovers the problem lazily: even an unselected package can
change a domain, repair a conflict or alter a tie. The final selected
graph alone cannot establish that an alternative is still unavailable.

* Re-evaluate the actual selector and installed compilers. Include ordered
  inputs and pins, tests, unification and duplicate policy, effective
  package/provider policy, targets, runtime and external identities, and
  full eligible inventory, including historical edges and build provenance.
  The same version at a different external prefix is not the same input.
* Validate the exact recipe and solver semantics consulted, including
  provider discovery, conditional definitions, costs and rejected choices.
  A checkout revision alone misses modified recipes. A package digest of
  the selected roots alone misses transitive metadata. Key the worker
  protocol, policy and algorithm revisions separately from ASP.
* Never continue a divergent suffix on a worker that did not receive its
  prerequisites. Restart cleanly. Check epoch boundaries too: four of
  the 14 epochs in P3.49 sent no frames.

## Publication and rejection

Start with unified, fully validated successes in a distinct versioned
namespace. Preserve configured enablement, location, limits, atomic writes
and cleanup. Reject invalid entries before use; never publish a restricted
failure, timeout, partial result, clingo retry or rejected reconstruction.
Reconstruct against the current context and recheck the complete input
mapping, typed graph and reuse. Charge all work including missed lookups.
Do not present a hit as native search or retain a stale failure reason.

Test cold/repeat/edit/restore in separate processes, including a changed
unselected provider, a modified conditional dependency, an additional
compiler, filtered or removed reuse, cache disabled, concurrent writers,
interrupted writes and corrupt entries. Require equality against uncached
solves and stock on every request, and no stock-cache reads or writes on
the native path. Measure both small and expensive cases before enabling it.
