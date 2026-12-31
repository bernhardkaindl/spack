# P3.44 — Resolve the recipe key once per MaxSAT domain

2026-12-31 · `solver/p344-expansion` · base `b32e3e5b508c`

**Keep the local lookup change.** In two alternating fresh HPC100 pairs,
median snapshot assembly CPU fell by 0.476 s. Median process wall fell
from 19.291 to 18.533 s (3.9%). These are MaxSAT before/after samples,
not a new comparison against clingo or evidence of reaching 2×.

## Profile and decision

One `cProfile` run through the production factory reproduced 53 worker
frames and 13 domain restarts. Across 14 calls to `exchange_snapshots`,
4,066 `Metadata.expand` calls accumulated 18.224 profiled seconds and
53 `encoding.maxsat` calls 8.274 s including the worker. Outside both,
`exchange_snapshots` made 368,292 direct class-property calls taking
1.678 s, including proxy names. `pkg.fullname` derives the namespace
from the module name. The loop read it three times per fresh candidate
for variant changes, guard assignments and optional guards.

Resolve that name once per package declaration, including after a
restart. Keep the worker slot distinct from the recipe key, including
for duplicate build tools. No candidate, price or guard order changes.
See the [design](lib/spack/docs/solver/maxsat-design-considerations.rst).

## Paired measurements

Fresh processes, order A/B then B/A (A = base, B = local lookup).
Seconds per pair, always displayed A → B. The profile is excluded.

| Interval | Pair 1 | Pair 2 |
| --- | ---: | ---: |
| Process wall | 20.014 → 18.780 | 18.569 → 18.285 |
| Factory API wall | 19.445 → 18.110 | 17.977 → 17.691 |
| Process tree CPU | 19.874 → 18.733 | 18.569 → 18.270 |
| Python API CPU | 13.005 → 12.019 | 12.099 → 11.775 |
| Snapshot assembly CPU | 1.067 → 0.553 | 0.983 → 0.545 |
| `Metadata.expand` wall | 6.707 → 6.609 | 6.241 → 6.363 |
| Worker encode + optimize | 5.793 → 5.498 | 5.365 → 5.386 |

Private observers on both arms timed `exchange_snapshots` with
`process_time_ns`, including aborted epochs, less `Metadata.expand`,
`encoding.maxsat`, cycle/unification cuts and compiler tie checks.
This residual includes pricing and other Python frame bookkeeping,
not just the lookup. It fell 48.1% and 44.6%. The existing `expansion_s`
counter excludes pricing. Worker and expansion times varied on this
shared host; don't attribute the entire wall difference to the change.

Used `trial("maxsat-factory", "hpc-100", "minimal")` from
`share/spack/qa/pubgrub/paired.py` with observers around `baseline.py`
(unify true, reuse and answer cache off). Each case held the shared
P342 measurement lock separately, excluding lock wait; 120 s search
and 180 s process limits.
Ubuntu 24.04 Zen 2, Python 3.12.3, hash seed 0, cached clingo 5.5.0
LEGACY, builtin `9bf2c8fb3753`, configured GCC 14.2.0 and glibc 2.39,
empty private store, warm provider index, bootstrap off. Linked the
existing release worker (SHA-256 prefix `17e55e8c01a9`) in this worktree.

## Differential checks

Retries were forbidden. The profile and all four HPC100 runs agreed
byte for byte on the 11,920,883 bytes written to worker stdin across
53 frames (SHA-256 `4a8a28e5e087bfc0dd528cffc97d6a32098e83d096cd391b5928bd7205039de6`).
Ten frames declared the root; a restart can precede the first send.
All 53,584 ordered selected entries, per-frame cost vectors and search
counters matched. Reply timings, RSS and reply lengths were excluded.
Final costs: `[6,22,0,2,41,0,1,2,31,0,0,0,0,7,0,11]`.

Checked `factory_problem`, `same_dag` and the complete JSON payloads:
100 ordered root hashes, 395 nodes, 3,102 typed edges including 649
with virtuals, 1,876 variants (1,197 booleans, 607 strings, 72 lists),
and empty eligible/reused hashes. SHA-256 prefixes of compact, sorted-key
JSON: `root_hashes` `4893e642ef9b80bb`, `nodes` `74b1e0c2a3e1c27a`.
Both saved P3.40 clingo records matched; `b33a33da41f5` to base had no
production solver or `baseline.py` changes. No new large stock solve.

One correctness check per arm for each control:

* `serial-hdf5-100`: identical diagnostic, no worker frames.
  `same_factory_conflict` checked both explicit requests and the mandatory
  parallel HDF5 dependency against both P3.40 stock records. This is a
  pre-search proof, not native UNSAT optimization.
* `m4`: same root and full 9-node, 29-edge, 26-variant graph, also matching
  the saved P3.31 single-root independent clingo graph. Identical five
  frames (5,652 request bytes), selections and costs, no restarts.

17 focused `check_live.py --maxsat` checks passed, including mock duplicate
slots, restart replay, pricing and variant parity. Ruff 0.17.5 lint and
range formatting, Python 3.8 grammar, 3.12 compilation, targeted mypy
1.20.2 and whitespace checks passed. Optional `--check-untyped-defs`
reported the same 68 errors as base with `--follow-imports=silent`.
