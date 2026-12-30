# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Compare alternate first-round models on the *same* grounded clingo 5 program."""

import argparse
import json
import pathlib
import runpy
import tempfile

import spack.config
import spack.context
import spack.repo
import spack.solver.asp as asp
import spack.store
from spack.solver.compat import clingo
from spack.spec import Spec

FLAGS = [
    ("axom", "umpire"),
    ("axom", "mpi"),
    ("chai", "mpi"),
    ("umpire", "mpi"),
    ("umpire", "mpi3_shmem"),
    ("umpire", "openmp"),
]
CASES = [(False, True, False), (True, True, False), (True, True, True), (True, False, False)]


def probe(roots, cases):
    solver = asp.Solver(context=spack.context.default())
    result = next(solver.solve_in_rounds(roots))
    control = solver.driver.control
    optimum = result.answers[0][0]
    if not control.statistics["summary"]["exhausted"] or optimum[0]:
        raise RuntimeError("expected an error-free, completed production optimization")

    selected = {s.name: s for s in result.specs}
    print(
        json.dumps(
            {
                "clingo": clingo().__version__,
                "roots": len(roots),
                "deferred": [str(s) for s, _ in result.unsolved_specs],
                "production": [f"{p}{selected[p].variants[v]}" for p, v in FLAGS],
                "optimum": optimum,
            }
        ),
        flush=True,
    )

    # CLI pins also replace defaults. Assumptions on grounded values leave every
    # objective intact, including the price of changing the assumed variant.
    term = clingo().parse_term
    coverage = [(term(f'attr("root",node(0,"{s.name}"))'), s.name in selected) for s in roots]
    choices = [
        {b: term(f'attr("variant_value",node(0,"{p}"),"{v}","{b}")') for b in (True, False)}
        for p, v in FLAGS
    ]
    penalties = [
        a.symbol
        for a in control.symbolic_atoms.by_signature("variant_penalty", 4)
        if a.symbol.arguments[0].arguments[1].string in ("axom", "chai", "umpire")
    ]
    criteria = [f"{c.band}: {c.name}" for c in result.criteria]
    criteria = ["errors"] * (len(optimum) - len(criteria)) + criteria

    for values in cases:
        models = []

        def capture(model):
            models.append(
                {
                    "cost": model.cost,
                    "variants": [
                        [b for b, atom in choice.items() if model.contains(atom)]
                        for choice in choices
                    ],
                    "charges": sorted(str(p) for p in penalties if model.contains(p)),
                }
            )

        assumptions = coverage + [(c[v], True) for c, v in zip(choices, values)]
        answer = control.solve(assumptions=assumptions, on_model=capture)
        if not answer.exhausted or not answer.satisfiable:
            raise RuntimeError(f"inconclusive optimization for {values}: {answer}")
        best = min(models, key=lambda m: m["cost"])
        if (
            best["cost"] < optimum
            or best["cost"][0]
            or best["variants"][:3] != [[v] for v in values]
            or any(len(v) != 1 for v in best["variants"])
        ):
            raise RuntimeError(f"inconsistent optimization for {values}: {best}")
        best["variants"] = [
            f"{pkg}{'+' if value else '~'}{name}"
            for (pkg, name), (value,) in zip(FLAGS, best["variants"])
        ]
        best["first_difference"] = next(
            (name for name, a, b in zip(criteria, optimum, best["cost"]) if a != b), None
        )
        print(json.dumps(best), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jupyter", action="store_true", help="use the 101-root partial conflict")
    parser.add_argument("--pin-guard", action="store_true", help="pin only axom+mpi+umpire")
    parser.add_argument("extra", nargs="*", help="additional unrelated roots")
    args = parser.parse_args()
    if not clingo().__version__.startswith("5."):
        parser.error("the assumption probe requires clingo 5")
    roots = ["axom", "chai", "umpire"]
    if args.jupyter:
        roots = runpy.run_path(str(pathlib.Path(__file__).with_name("baseline.py")))["ROOTS"]
        roots[roots.index("py-jupyterlab")] = "py-jupyterlab@4.6"
        roots.append("py-jsonschema~format-nongpl")
    cases = CASES
    if args.pin_guard:
        roots[roots.index("axom")] = "axom+mpi+umpire"
        cases = [c for c in cases if c[0] and c[1]]
    specs = [Spec(s) for s in roots + args.extra]
    names = {s.name for s in specs}
    if len(names) != len(specs) or any(spack.repo.PATH.is_virtual(name) for name in names):
        parser.error("expected distinct, non-virtual root names")
    with tempfile.TemporaryDirectory(dir=".") as directory, spack.store.use_store(
        directory
    ), spack.config.CONFIG.override("concretizer:reuse", True), spack.config.CONFIG.override(
        "concretizer:duplicates:strategy", "minimal"
    ), spack.config.CONFIG.override("concretizer:concretization_cache:enable", False):
        probe(specs, cases)


if __name__ == "__main__":
    main()
