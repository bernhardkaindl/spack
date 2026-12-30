# MaxSAT worker: candidate lookup during lazy solves

Live domains have consecutive IDs starting at zero. The worker records `(ID,
literal)` pairs in a vector, checks the ID at the requested offset, and falls
back to binary search for sparse offline fixtures. It allocates literals in
fixture order but visits them in ID order, including each prefix used for
pairwise exclusions. This preserves the old tree's clause order: even a
logically equivalent reordering can change which tied optimum CaDiCaL returns.

## Measurement

Compared with `d24939f0c327` on Linux, using Rust 1.101.0 and CaDiCaL 1.9.5.
From `lib/spack/spack/solver/maxsat/worker`, build with
`cargo build --release --locked --offline -j 2`. The inputs were synthetic
protocol-1 `--maxsat-stream` replays, not full Spack concretizations:

* **Shared dependencies:** Six rounds, six optional inputs, seven versions
  per application. Two inputs require incompatible ABIs. Expand only the
  selected versions, each requiring broad ranges of ten shared libraries
  with 128 candidates each. The first four expansions also require an
  incompatible compiler, forcing new choices. Minimize skipped inputs,
  version index, then two library preferences. The stream found 25 cores
  and retained five across rounds.
* **Projected prices:** Five rounds, six inputs with the same ABI conflict,
  six 96-candidate domains initially, then seven more per round. Price
  root and dependency roles separately, with conditional variant charges
  and the first two candidates excluded for two roots. Eleven cores,
  four retained.
* **Compatible control:** Same domain widths and growth as projected prices,
  without the ABI conflict, exclusions, projections or conditional charges.
  All levels cost zero.

A private release-mode comparison ran both implementations sequentially on
one CPU, alternating which ran first per frame. Each had independent core
history, reset at the start of each replay. After one warm-up, we summed
process CPU time across each stream's frames for 11 pairs. Encoding includes solver
creation. The combined interval ends when optimization returns, excluding
parsing, validation, IPC and teardown.

| Stream | Median encoding ms, before → after | Median encoding + optimization ms, before → after | Median paired reduction, combined |
| --- | ---: | ---: | ---: |
| Shared dependencies | 19.25 → 16.76 | 51.60 → 48.46 | 6.4% |
| Projected prices | 15.74 → 14.10 | 57.37 → 52.43 | 8.0% |
| Compatible control | 17.04 → 15.40 | 60.91 → 57.98 | 6.0% |

Paired reductions use `1 - after/before` per pair, not the ratio of the two
medians. Combined CPU time fell in all 33 pairs. Separate-process wall times
were noisy on the shared host, so these are **worker hot-path measurements**,
not an end-to-end speedup estimate.

Uninstrumented binaries agreed on every non-timing, non-RSS response field,
including exact tied selections, costs and solver counters. Checks covered
the above streams, a domain restart invalidating a retained core, 72 small
offline cases (including hard and capped failures), six cold replays and
nine malformed or incompatible requests. Worker tests run with
`cargo test --release --locked --offline -j 2 -- --test-threads=1`.
