# Stock clingo: retaining one incumbent

2026-12-31 | [solver/stock-models, 7350e16f4285](https://github.com/bernhardkaindl/spack/commit/7350e16f4285)
on [stock setup](dev-log-stock-setup.md). Keep the first minimum of
`(cost, ordered symbols)` in each search, including hidden error atoms.
Still count every callback. The incumbent and incoming model can coexist;
this does not bound the size of the winning list or diagnostic index.

## Verification

The new test submitted five models, including a worse cost, a symbol
tie-break and an exact tie. Before the change all five symbol lists were
still live. With the change only the third survived, as verified by weak
references before leaving the solve context. After a partial timeout the
driver warned, cancelled once and returned the first minimum. Progress,
timeout, final search event and answer all reported **five** models.

CPython 3.12.3: **31 passed** on 5.5.0 LEGACY, covering the partial
answer, strict timeout, replay, rounds, cache round trips and configuration
isolation. Smaller callback, setup and replay selections passed **8/8**
on each of 5.8.0 CFFI and 6.0.0.post93. Ruff, mypy and whitespace passed.

On the combined `aeaa4854de88` branch, 5.5.0, 5.8.0, `.post93` and
the [fixed source build](dev-log-stock-fixed6.md) each enumerated four
models of `error(1000,"tied reason"). 1 { condition_reason(8,1..4) } 1.
#show error/2.` with unlimited model enumeration for this check. Only
the hidden atom differed. Each selected `condition_reason(8,1)` and
reported the error. Native UNSAT on the same driver raised `SolverError`
and a subsequent `attr("restored",1).` solve returned exactly one model.

The [earlier memory experiment](dev-log-p346-clingo-models.md) found
19-21 MiB lower peak RSS on a ten-root failure, not a consistent time
saving. Do not measure earlier release by keeping every losing model alive
in an observer. This layer does not skip any model or change search.
