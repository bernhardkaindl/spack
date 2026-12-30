# Future experiment: charge build presence once per slot

P3.7 found that removing the build objective saved more optimizer time
than reverting conditional root pricing. Removing it is not a fix: even
without installed artifacts, two equally large root subsets can require
different numbers of builds. The M4 variant comparison exercises this.

## Hypothesis

For a package slot at most one candidate can be selected. Its build cost
is therefore the OR of its fresh candidate literals. Try one priced
literal per slot rather than pricing every fresh candidate. Encode both
directions: each fresh candidate implies the literal, and the literal
requires at least one fresh candidate. An absent slot or a reused build
costs zero. Keep duplicate slots distinct. Do not count routing proxies.

This compression is exact only for a common unit weight at one priority.
It adds clauses and changes core membership and downstream search order.
It may be slower, especially for narrow domains. Keep it experimental
until the following checks justify the extra native machinery:

1. Exhaust small mixed fresh/reused domains, optional dependencies and
   multiple slots. Compare every attainable objective vector.
2. Revalidate any retained cores against the new literals on each frame.
   Never reuse a proof about a slot after changing its candidate set
   without checking it again.
3. Replay the P3.7 streams with both encodings. Attribute calls and
   time to **all** later priorities, not only build count. Compare cold
   and streamed answers, including tied choices.
4. Run two alternating live pairs against clingo on compatible and
   conflicting HPC 100, local and frozen mirror reuse, and the small
   variant tie. Reject regressions in ordered DAGs and reuse decisions.

The fixed-stream controls save only about one second of optimization
by omitting build count entirely. If the encoding gain is small, profile
Python expansion and the number of refinement rounds instead. Do not
add a second permanent optimization path merely to recover a historical
timing on a different workload or machine load.
