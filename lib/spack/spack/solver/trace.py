# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Opt-in, request-local solver progress and private native replay inputs."""

import contextlib
import contextvars
import json
import os
import pathlib
import platform
import sys
import time
from typing import IO, TYPE_CHECKING, Iterable, Iterator, List, Optional, Sequence, Tuple, Union

import spack
import spack.error
import spack.util.filesystem as fs
from spack.util import tty

if TYPE_CHECKING:
    import spack.config
    import spack.spec


MAX_INPUT_BYTES = 128 * 1024 * 1024
MAX_EVENTS = 10000
active: contextvars.ContextVar[Optional["Trace"]] = contextvars.ContextVar(
    "solver_trace", default=None
)


class _InputLimit(Exception):
    """Discard the current temporary file, keeping the prefix of complete inputs."""


class Trace:
    def __init__(self, directory: pathlib.Path, log: IO[str], dump_inputs: bool):
        self.directory = directory
        self.log = log
        self.dump_inputs = dump_inputs
        self.remaining = MAX_INPUT_BYTES
        self.start = time.monotonic()
        self.events = 0
        self.session = 0
        self.frame = 0
        self.frontier = 0
        self.folder = directory

    def event(self, phase: str, **fields) -> None:
        """Only fixed labels, versions, settings and counters, never free-form diagnostics."""
        if self.events >= MAX_EVENTS:
            return
        if self.events == MAX_EVENTS - 1:
            phase, fields = "trace.event-limit", {}
            self.dump_inputs = False
        self.events += 1
        elapsed = round(time.monotonic() - self.start, 6)
        row = {"elapsed_s": elapsed, "phase": phase, **fields}
        try:
            self.log.write(json.dumps(row) + "\n")
            self.log.flush()
        except OSError as exc:
            raise spack.error.SpackError(f"Cannot write solver trace: {exc}") from exc
        details = " ".join(f"{key}={value}" for key, value in fields.items())
        tty.info(f"Solver +{elapsed:.3f}s: {phase} {details}".rstrip(), stream=sys.stderr)

    def begin(self, backend: str, **fields) -> None:
        """A new native control or worker, not a new shot on a retained control."""
        self.session += 1
        self.frame = 0
        self.frontier = 0
        self.folder = self.directory / f"{backend}-{self.session:04d}"
        self.event(f"{backend}.start", session=self.session, **fields)
        if self.dump_inputs:
            try:
                self.folder.mkdir(mode=0o700)
            except OSError as exc:
                raise spack.error.SpackError(f"Cannot create input directory: {exc}") from exc

    def save(self, name: str, data: Union[bytes, Iterable[bytes]]) -> None:
        if not self.dump_inputs:
            return
        try:
            with fs.write_tmp_and_move(str(self.folder / name), mode="wb") as stream:
                os.chmod(stream.name, 0o600)
                for chunk in (data,) if isinstance(data, bytes) else data:
                    if len(chunk) > self.remaining:
                        raise _InputLimit
                    stream.write(chunk)
                    self.remaining -= len(chunk)
        except _InputLimit:
            self.dump_inputs = False
            self.event("trace.input-limit", bytes=MAX_INPUT_BYTES)
            tty.warn("Solver input limit reached; only the preceding inputs were saved")
        except OSError as exc:
            # In particular, never reinterpret a trace failure as a broken solver pipe.
            raise spack.error.SpackError(f"Cannot save solver input: {exc}") from exc

    def clingo_input(self, problem: str, rules: List[str]) -> None:
        if not self.dump_inputs:
            return
        # Keep load order. Publish the problem last so a partial ruleset cannot be replayed.
        for index, path in enumerate(rules):
            self.save(f"rule-{index:02d}.lp", pathlib.Path(path).read_bytes())
        self.save(
            "problem.lp", (problem[i : i + 65536].encode() for i in range(0, len(problem), 65536))
        )

    def diagnostic_input(self, rules: pathlib.Path, facts: Sequence[object]) -> None:
        if not self.dump_inputs:
            return
        self.frame += 1
        name = f"diagnosis-{self.frame:02d}"
        self.save(f"{name}.lp", rules.read_bytes())
        self.save(f"{name}.jsonl", (json.dumps(str(atom)).encode() + b"\n" for atom in facts))

    def maxsat_input(self, frame: bytes) -> None:
        self.frame += 1
        self.save(f"{self.frame:06d}.jsonl", frame)
        self.event("maxsat.request", session=self.session, frame=self.frame, bytes=len(frame))

    def maxsat_frontier(self, pending: Sequence[Tuple[str, int]]) -> None:
        """Record the initial work list before expansion can append cached rules or restart."""
        # Several frontiers can restart without sending even one worker frame.
        self.frontier += 1
        if self.dump_inputs:
            self.save(f"frontier-{self.frontier:06d}.json", json.dumps(pending).encode())
        self.event(
            "maxsat.expand",
            session=self.session,
            frontier=self.frontier,
            frames=self.frame,
            pending=len(pending),
        )


def event(phase: str, **fields) -> None:
    trace = active.get()
    if trace is not None:
        trace.event(phase, **fields)


@contextlib.contextmanager
def capture(
    directory: Optional[str],
    *,
    dump_inputs: bool,
    config: "spack.config.Configuration",
    specs: Sequence["spack.spec.Spec"],
) -> Iterator[None]:
    if directory is None:
        yield
        return

    if dump_inputs and os.name != "posix":
        raise spack.error.SpackError("Private solver input capture requires POSIX permissions")
    path = pathlib.Path(directory).absolute()
    try:
        path.mkdir(mode=0o700)
        fd = os.open(path / "events.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as exc:
        raise spack.error.SpackError(f"Cannot create new solver trace directory: {exc}") from exc
    with os.fdopen(fd, "w", encoding="utf-8") as log:
        trace = Trace(path, log, dump_inputs)
        trace.event(
            "start",
            spack=spack.get_version(),
            python=platform.python_version(),
            solver=config.get("concretizer:solver", "clingo"),
            unify=config.get("concretizer:unify"),
            timeout=config.get("concretizer:timeout", 0),
            error_on_timeout=config.get("concretizer:error_on_timeout", True),
            cache=config.get("concretizer:concretization_cache:enable", False),
            roots=len(specs),
            dump_inputs=dump_inputs,
        )
        if dump_inputs:
            tty.warn("Solver inputs may contain private paths and flags. Review before sharing.")
            trace.save("roots.json", json.dumps([str(s) for s in specs]).encode())
        token = active.set(trace)
        outcome = "aborted"
        try:
            yield
            outcome = "complete"
        except KeyboardInterrupt:
            outcome = "interrupted"
            raise
        finally:
            active.reset(token)
            trace.event(outcome)
