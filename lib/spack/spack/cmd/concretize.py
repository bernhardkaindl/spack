# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import argparse

import spack.binary_distribution
import spack.cmd
import spack.config
import spack.environment as ev
from spack.cmd.common import arguments
from spack.concretize_ui import TerminalUI
from spack.solver import trace
from spack.util import tty
from spack.util.lang import nullcontext
from spack.util.string import plural

description = "concretize an environment and write a lockfile"
section = "environments"
level = "long"


def setup_parser(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--test",
        default=None,
        choices=["root", "all"],
        help="concretize with test dependencies of only root packages or all packages",
    )
    subparser.add_argument(
        "-q", "--quiet", action="store_true", help="don't print concretized specs"
    )

    arguments.add_solver_trace_args(subparser)
    arguments.add_concretizer_args(subparser)
    arguments.add_common_arguments(subparser, ["jobs", "show_non_defaults"])


def _solver_trace(env, args):
    if args.trace_dir is None:
        return nullcontext()

    # Serial rounds share one trace. A group could instead dispatch solves to a process pool.
    unify = spack.config.CONFIG.get("concretizer:unify")
    if env.has_groups() or (unify is not True and unify != "when_possible"):
        args.subparser.error(
            "--trace-dir requires no spec groups and concretizer:unify set to "
            "true or when_possible"
        )

    return trace.capture(
        args.trace_dir,
        dump_inputs=args.dump_inputs,
        config=spack.config.CONFIG,
        specs=list(env.user_specs),
    )


def concretize(parser, args):
    arguments.validate_solver_trace_args(args)
    env = spack.cmd.require_active_env(args.subparser)

    if args.test == "all":
        tests = True
    elif args.test == "root":
        tests = [spec.name for spec in env.user_specs]
    else:
        tests = False

    with env.write_transaction():
        with _solver_trace(env, args):
            concretized_specs = env.concretize(tests=tests, ui=TerminalUI())
            if args.trace_dir is not None and not concretized_specs:
                trace.event("environment.no-new-specs")
        if not args.quiet:
            if concretized_specs:
                tty.msg(f"Concretized {plural(len(concretized_specs), 'spec')}:")
                spack.binary_distribution.load_buildcache_index()
                status_fn = ev.install_status_fn(
                    env, spack.cmd.buildcache_status_fn(spack.binary_distribution.BINARY_INDEX)
                )
                ev.display_specs(
                    [concrete for _, concrete in concretized_specs],
                    highlight_non_defaults=args.non_defaults,
                    status_fn=status_fn,
                )
            else:
                tty.msg("No new specs to concretize.")
            env.warn_skipped_roots()
        env.write()
