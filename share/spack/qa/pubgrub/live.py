# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Resolve a bounded recipe or local-reuse problem with live PubGrub or MaxSAT."""

import argparse
import json
import pathlib

from spack.solver.maxsat.adapter import resolve
from spack.spec import Spec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+")
    parser.add_argument(
        "--engine",
        choices=("pubgrub", "maxsat", "maxsat-cold", "maxsat-verify"),
        default="pubgrub",
    )
    parser.add_argument("--duplicates", choices=("none", "minimal"), default="none")
    parser.add_argument("--reuse", choices=("false", "true", "dependencies"), default="false")
    parser.add_argument("--unify", choices=("true", "false", "when_possible"), default="true")
    parser.add_argument("--mpi-provider", action="append", help="ordered MPI provider pool")
    parser.add_argument(
        "--c-toolchain", type=pathlib.Path, help="mock mpich2 JSON, GCC closure only"
    )
    args = parser.parse_args()
    toolchain = None
    if args.c_toolchain:
        with args.c_toolchain.open() as stream:
            toolchain = Spec.from_json(stream)
    result = resolve(
        args.roots,
        args.mpi_provider,
        toolchain,
        engine=args.engine,
        duplicates=args.duplicates,
        unify={"true": True, "false": False, "when_possible": "when_possible"}[args.unify],
        reuse={"true": True, "false": False, "dependencies": "dependencies"}[args.reuse],
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
