# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Linux QA only: bin/spack -m python share/spack/qa/check_clingo_worker.py -v.

Use private configuration, cache and store, bootstrap disabled and cached legacy 5.5.0.
"""

import contextlib
import io
import json
import os
import pathlib
import resource
import runpy
import signal
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import spack.paths

SCRIPT = pathlib.Path(__file__).resolve()
guarded = runpy.run_path(str(SCRIPT.with_name("check_clingo_guarded.py")))
MAX_REQUEST_S = guarded["MAX_REQUEST_S"]
MAX_SHOTS = guarded["MAX_SHOTS"]
MAX_PACKET = 128 * 1024
MAX_AS = 2 * 1024**3


def send(channel, message):
    data = json.dumps(message, allow_nan=False, separators=(",", ":")).encode()
    if len(data) > MAX_PACKET or channel.send(data) != len(data):
        raise ValueError("oversized or incomplete worker packet")


def receive(channel):
    # SOCK_SEQPACKET preserves message boundaries. Never parse a truncated result.
    data = channel.recv(MAX_PACKET + 1)
    if not data:
        raise EOFError("worker channel closed")
    if len(data) > MAX_PACKET:
        raise ValueError("oversized worker packet")
    return json.loads(data)


def attempt(session, roots):
    previous = session.state
    try:
        return {"row": session.shot(roots)}
    except guarded["Declined"] as exc:
        if not session.closed or session.state is not None:
            raise RuntimeError("declined control retained") from exc
        failure = {"reason": str(exc)}
        if previous:
            last, _ = previous
            summary = last.control.statistics["summary"]
            if summary["call"] == last.calls:
                failure.update(
                    call=last.calls,
                    exhausted=bool(summary["exhausted"]),
                    solve_s=summary["times"]["solve"],
                )
        return {"declined": failure}


def stall_after_staging(watch):
    """Fault injection only: block the second native call inside its proved callback."""
    cls = guarded["SuccessfulOptimum"]
    original = cls._on_proven

    def stall(proof, model, on_model):
        original(proof, model, on_model)
        if proof.call == 1:
            watch("staged", proof.block_end)
            time.sleep(MAX_REQUEST_S)

    return patch.object(cls, "_on_proven", stall)


def serve(channel, mode):
    channel.set_inheritable(False)
    channel.settimeout(MAX_REQUEST_S)

    def watch(phase, until):
        send(channel, {"step": step, "phase": phase, "until": until})

    with contextlib.ExitStack() as stack:
        ctx = guarded["oracle"]["stock_settings"](stack)
        if ctx.config.get("bootstrap:enable") or set(ctx.config.get("repos")) != {"builtin_mock"}:
            raise RuntimeError("requires mock packages and disabled bootstrap")
        policy = [{"one_of": ["+mpi", "~mpi"]}]
        stack.enter_context(ctx.config.override("packages:fftw:require", policy))
        if mode == "stall":
            stack.enter_context(stall_after_staging(watch))
        session = guarded["GuardedSession"](ctx, watch=watch)
        for step in range(MAX_SHOTS):
            try:
                roots = receive(channel)
            except EOFError:
                return
            # Backstop if the supervisor itself dies mid-request.
            signal.alarm(MAX_REQUEST_S)
            start = time.monotonic()
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                reply = attempt(session, roots)
            if out.getvalue() or err.getvalue():
                raise RuntimeError("unexpected output from guarded solve")
            reply.update(
                step=step,
                work_s=time.monotonic() - start,
                peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            )
            send(channel, reply)
            signal.alarm(0)
            if "declined" in reply:
                return


def remaining(deadline, phase):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError(f"{phase} deadline exceeded")
    return seconds


class WorkerSession(contextlib.AbstractContextManager):
    """Serial requests. Keep a process only across fully accepted guarded shots."""

    def __init__(self, mode="guarded"):
        self.mode = mode
        self.process = None
        self.channel = None
        self.requests = 0

    def __exit__(self, *exc):
        self.discard()
        self.requests = MAX_SHOTS

    def start(self, mode):
        limits = resource.getrlimit(resource.RLIMIT_AS)
        limit = min([MAX_AS] + [n for n in limits if n != resource.RLIM_INFINITY])
        self.channel, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with child:
            command = [
                "prlimit",
                f"--as={limit}:{limit}",
                "--core=0:0",
                "--",
                sys.executable,
                spack.paths.spack_script,
                "-m",
                "python",
                str(SCRIPT),
                "--worker",
                mode,
                str(child.fileno()),
            ]
            self.process = subprocess.Popen(
                command,
                pass_fds=(child.fileno(),),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                start_new_session=True,
            )
        self.step = 0

    def discard(self):
        proc, self.process = self.process, None
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        if proc is not None and proc.returncode is None:
            # The unreaped leader owns this private process group.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=2)

    def exchange(self, roots, deadline):
        phase, until = "request", deadline
        self.channel.settimeout(remaining(until, phase))
        send(self.channel, roots)
        while True:
            self.channel.settimeout(remaining(until, phase))
            try:
                packet = receive(self.channel)
            except socket.timeout as exc:
                raise TimeoutError(f"{phase} deadline exceeded") from exc
            # Even a phase transition must arrive before the *old* deadline.
            remaining(until, phase)
            if packet["step"] != self.step:
                raise ValueError("stale worker reply")
            if "phase" not in packet:
                return packet
            phase, until = packet["phase"], min(deadline, packet["until"])

    def run(self, roots, mode, deadline):
        start = time.monotonic()
        keep = False
        try:
            remaining(deadline, "request")
            if self.process is None:
                self.start(mode)
            reply = self.exchange(roots, deadline)
            if ("declined" in reply) == ("row" in reply):
                raise ValueError("invalid worker verdict")
            if "row" in reply and reply["row"]["call"] != self.step:
                raise ValueError("unexpected native call")
            self.step += 1
            done = "declined" in reply or self.requests == MAX_SHOTS
            if done:
                self.channel.close()
                code = self.process.wait(timeout=remaining(deadline, "request"))
                if code:
                    raise RuntimeError(f"worker exited with status {code}")
            remaining(deadline, "request")
            reply.update(pid=self.process.pid, elapsed_s=time.monotonic() - start)
            keep = not done
            return reply
        finally:
            if not keep:
                self.discard()

    def shot(self, roots):
        deadline = time.monotonic() + MAX_REQUEST_S
        if self.requests >= MAX_SHOTS or not 1 <= len(roots) <= 4:
            self.discard()
            raise ValueError("expected at most three shots of one to four roots")
        self.requests += 1
        return self.run(roots, self.mode, deadline)


SAT = ["mpi@2:", "fftw+mpi", "quantum-espresso+invino", 'mpich cflags="-g -O1"']
EDIT = [*SAT[:2], "quantum-espresso~invino", SAT[3]]


class TestWorker(unittest.TestCase):
    def assert_reaped(self, stream, child):
        self.assertIsNone(stream.process)
        self.assertIsNone(stream.channel)
        with self.assertRaises(ChildProcessError):
            os.waitpid(child.pid, os.WNOHANG)
        with self.assertRaises(ProcessLookupError):
            os.killpg(child.pid, 0)

    def test_kill_after_staging(self):
        with WorkerSession("stall") as stream:
            first = stream.shot(SAT)
            child = stream.process
            soft, hard = resource.prlimit(child.pid, resource.RLIMIT_AS)
            self.assertEqual(soft, hard)
            self.assertGreater(hard, 0)
            self.assertLessEqual(hard, MAX_AS)
            self.assertEqual(first["row"]["call"], 0)
            with self.assertRaisesRegex(TimeoutError, "staged deadline"):
                stream.shot(EDIT)
            self.assertEqual(child.returncode, -signal.SIGKILL)
            self.assert_reaped(stream, child)
            retry = stream.shot(EDIT)
            self.assertNotEqual(retry["pid"], first["pid"])
            self.assertEqual(retry["row"]["call"], 0)
            self.assertIn("ground", retry["row"]["phase_s"])
            for reply, value in ((first, True), (retry, False)):
                app = reply["row"]["outcome"]["nodes"]["quantum-espresso/0"]
                self.assertIs(app["variants"]["invino"], value)
            self.assertIsNone(stream.process)

    def test_interrupted_before_acceptance(self):
        with WorkerSession() as stream:
            first = stream.shot(SAT)
            child, exchange = stream.process, stream.exchange

            def interrupt(roots, deadline):
                row = exchange(roots, deadline)["row"]
                self.assertEqual((row["route"], row["call"]), ("reuse", 1))
                raise KeyboardInterrupt

            with patch.object(stream, "exchange", interrupt), self.assertRaises(KeyboardInterrupt):
                stream.shot(EDIT)
            self.assert_reaped(stream, child)
            restored = stream.shot(SAT)
            self.assertNotEqual(restored["pid"], first["pid"])
            self.assertEqual(restored["row"]["call"], 0)
            self.assertEqual(restored["row"]["outcome"], first["row"]["outcome"])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        with socket.socket(fileno=int(sys.argv[3])) as channel:
            serve(channel, sys.argv[2])
    else:
        unittest.main()
