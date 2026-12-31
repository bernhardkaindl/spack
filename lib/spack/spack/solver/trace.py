# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Opt-in progress for serial solves, with separate, private capture of clingo inputs."""

import contextlib
import json
import os
import pathlib
import platform
import sys
import threading
import time
from typing import IO, TYPE_CHECKING, Iterable, Iterator, Optional, Sequence, Union

import spack
import spack.error
import spack.util.filesystem as fs
from spack.util import tty

from . import compat

if TYPE_CHECKING:
    import spack.config
    import spack.spec


MAX_INPUT_BYTES = 128 * 1024 * 1024
MAX_EVENTS = 10000
_state = threading.local()


class _InputLimit(Exception):
    """Discard the temporary file without stopping the solve."""


class Trace:
    def __init__(self, directory: pathlib.Path, log: IO[str], dump_inputs: bool):
        self.directory = directory
        self.log = log
        self.dump_inputs = dump_inputs
        self.start = time.monotonic()
        self.remaining = MAX_INPUT_BYTES
        self.events = 0
        self.session = 0
        self.folder = directory

    def event(self, phase: str, **fields) -> None:
        """Log only fixed labels, versions, settings and counters, never specs or errors."""
        if self.events >= MAX_EVENTS:
            return
        if self.events == MAX_EVENTS - 1:
            phase, fields = "trace.event-limit", {}
            self.dump_inputs = False
        self.events += 1
        elapsed = round(time.monotonic() - self.start, 6)
        try:
            self.log.write(json.dumps({"elapsed_s": elapsed, "phase": phase, **fields}) + "\n")
            self.log.flush()
        except OSError as exc:
            raise spack.error.SpackError(f"Cannot write solver trace: {exc}") from exc
        details = " ".join(f"{key}={value}" for key, value in fields.items())
        tty.info(f"Solver +{elapsed:.3f}s: {phase} {details}".rstrip(), stream=sys.stderr)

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
            tty.warn("Solver input limit reached; only preceding complete files were saved")
        except OSError as exc:
            raise spack.error.SpackError(f"Cannot save solver input: {exc}") from exc

    def clingo_input(self, problem: str, rules: Sequence[str]) -> None:
        self.session += 1
        metadata = {
            "version": compat.clingo_version(),
            "api": compat.clingo_flavor().name,
            "rules": len(rules),
        }
        self.event("clingo.start", session=self.session, **metadata)
        if not self.dump_inputs:
            return
        self.folder = self.directory / f"clingo-{self.session:04d}"
        try:
            self.folder.mkdir(mode=0o700)
        except OSError as exc:
            raise spack.error.SpackError(f"Cannot create solver input directory: {exc}") from exc
        for i, path in enumerate(rules):
            self.save(f"rule-{i:02d}.lp", pathlib.Path(path).read_bytes())
        self.save(
            "problem.lp", (problem[i : i + 65536].encode() for i in range(0, len(problem), 65536))
        )
        # Publish the manifest last: a kill or input limit must not leave a replayable prefix.
        self.save("control.json", json.dumps(metadata).encode())

    def diagnostic_input(self, rules: pathlib.Path, facts: Sequence[object]) -> None:
        if self.dump_inputs:
            self.save("diagnosis.lp", rules.read_bytes())
            self.save(
                "diagnosis.jsonl", (json.dumps(str(atom)).encode() + b"\n" for atom in facts)
            )


def current() -> Optional[Trace]:
    return getattr(_state, "trace", None)


def event(phase: str, **fields) -> None:
    recorder = current()
    if recorder is not None:
        recorder.event(phase, **fields)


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
        recorder = Trace(path, log, dump_inputs)
        recorder.event(
            "start",
            spack=spack.get_version(),
            python=platform.python_version(),
            unify=config.get("concretizer:unify"),
            timeout=config.get("concretizer:timeout", 0),
            error_on_timeout=config.get("concretizer:error_on_timeout", True),
            cache=config.get("concretizer:concretization_cache:enable", False),
            roots=len(specs),
            dump_inputs=dump_inputs,
        )
        if dump_inputs:
            tty.warn("Solver inputs may contain private paths and flags. Review before sharing.")
            recorder.save("roots.json", json.dumps([str(s) for s in specs]).encode())
        previous = current()
        _state.trace = recorder
        outcome = "aborted"
        try:
            yield
            outcome = "complete"
        except KeyboardInterrupt:
            outcome = "interrupted"
            raise
        finally:
            _state.trace = previous
            recorder.event(outcome)
