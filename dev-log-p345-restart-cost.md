# P3.45 — Recipe defaults across MaxSAT domain restarts

2026-12-31 · `solver/p345-restart-cost` · base `a7e1c27e0d5c`

**Keep the fresh pricing change.** Across epochs 2–14, median Python CPU
in `RecipeDomains.variant_changes` fell from 0.792 to 0.216 s (−72.8%).
All requests, ordered choices, costs and typed results matched
[P3.44](dev-log-p344-expansion.md).

## Repeated work

The P3.44 profile attributed 1.382 profiled seconds to `make_default`
under `variant_costs`. One new HPC100 profile counted calls by active
recipe definition and `exchange_snapshots` epoch. It found 472,525
default constructions from 1,914 definitions. Of these calls, 419,708
(88.8%) used a definition already seen in an earlier epoch. Only 672
calls were outside fresh domain construction. The same `RecipeDomains`
served all 14 epochs; 475 definitions recurred across epochs, with no
change in their raw defaults or parsed tuples of booleans and strings.

Fresh pricing now keeps only `definition.make_default().values` by
declaration identity on that `RecipeDomains` instance. A new definition
for the same variant name gets a separate entry. Pricing still applies
preferences, penalty order, missing-default charges and imposed discounts
per candidate. No sharing across solve rounds or requests. No changes to
variant validity, compiler handling, conflict proofs, worker or tracing.
See the [design](lib/spack/docs/solver/maxsat-design-considerations.rst).

## Two fresh HPC100 pairs

Seconds, displayed A → B (base → change); order A/B then B/A. Private
`process_time_ns` observers timed `RecipeDomains.domain` and
`variant_changes` by epoch on both arms, not during the profile. The
intervals overlap; do not add them. Each run made 4,184 domain calls
and 14,891 pricing calls with identical per-epoch counts.

| Interval | Pair 1 | Pair 2 |
| --- | ---: | ---: |
| Pricing CPU, epochs 2–14 | 0.768 → 0.221 | 0.816 → 0.210 |
| Pricing CPU, all epochs | 0.839 → 0.246 | 0.884 → 0.234 |
| Domain CPU | 3.176 → 2.411 | 3.200 → 2.382 |
| Metadata expansion wall | 7.686 → 6.807 | 7.884 → 6.667 |
| Python API CPU | 13.664 → 12.909 | 14.046 → 12.941 |
| Worker encode + optimize | 6.697 → 6.151 | 7.593 → 6.427 |
| Factory API wall | 21.097 → 19.735 | 22.452 → 20.021 |
| Process wall | 21.665 → 20.364 | 23.119 → 20.601 |

Pricing CPU fell in every epoch of both pairs, saving a median 0.622 s
overall. Process wall fell from 22.392 to 20.483 s (−8.5%), but even the
unchanged worker took 0.855 s less at the median on identical inputs.
Do not credit the entire wall difference to Python or combine these
shared-host samples with an earlier clingo timing.

## Controls

Used the P3.44 offline factory setup and `paired.py`'s
`trial("maxsat-factory", "hpc-100", "minimal")`: private empty store,
warm provider index, unify true, reuse and answer cache off, seed 0,
Ubuntu 24.04 Zen 2, Python 3.12.3, cached clingo 5.5.0 LEGACY, builtin
`9bf2c8fb3753`, configured externals and linked release worker
`17e55e8c01a9`. Each case held the exclusive P342 lock separately;
lock wait was outside the 120 s search and 180 s process caps.

* No retries. Profile and four trials matched byte for byte on all
  53 requests through 13 restarts (11,920,883 bytes, P3.44 SHA-256
  prefix `4a8a28e5e087bfc0`). All 53,584 ordered choices, full cost
  vectors and search counters matched, excluding timings, RSS and
  reply lengths. `factory_problem`, `same_dag` and canonical JSON
  comparisons matched both saved P3.40 stock graphs: 100 ordered root
  hashes, 395 nodes, 3,102 typed edges, 1,876 variants (1,197 booleans,
  607 strings, 72 lists) and empty eligible and reused hash sets.
* The `m4` control matched the saved P3.31 independent stock graph and
  all five P3.44 frames, choices and costs: 9 nodes, 29 edges, 26 variants.
  The single pair was slower overall (1.450 → 1.653 s process wall), despite
  pricing taking 0.407 → 0.313 ms. No small-case speedup claim.
* 15 focused `check_live.py --maxsat` tests passed, including a new
  same-name definition and preference regression. Ruff lint and scoped
  formatting, Python 3.8 grammar, 3.12 compilation, targeted mypy 1.20.2
  and whitespace passed. Optional `--check-untyped-defs` reported the
  same 68 errors as base with `--follow-imports=silent`.
