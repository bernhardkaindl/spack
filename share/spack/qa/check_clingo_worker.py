# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Linux QA only: bin/spack -m python share/spack/qa/check_clingo_worker.py -v.

Use private configuration, cache and store, bootstrap disabled and cached legacy 5.5.0.
WorkerSession(builtin=True) requires a local builtin checkout instead of mock packages.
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

import spack.deptypes as dt
import spack.paths
import spack.solver

SCRIPT = pathlib.Path(__file__).resolve()
guarded = runpy.run_path(str(SCRIPT.with_name("check_clingo_guarded.py")))
MAX_REQUEST_S = guarded["MAX_REQUEST_S"]
MAX_SHOTS = guarded["MAX_SHOTS"]
MAX_PACKET = 128 * 1024
MAX_AS = 2 * 1024**3


class PacketTooLarge(ValueError):
    """The complete packet was refused before sending any bytes."""


def encode(message):
    return json.dumps(message, allow_nan=False, separators=(",", ":")).encode()


def send(channel, message):
    data = encode(message)
    if len(data) > MAX_PACKET:
        raise PacketTooLarge(f"worker packet needs {len(data)} bytes, limit {MAX_PACKET}")
    if channel.send(data) != len(data):
        raise ValueError("incomplete worker packet")


def size_refusal(row, error):
    """Report byte counts, not a truncated model, graph or diagnosis."""
    outcome = row["outcome"]
    sizes = [f"model={len(encode(row['model']))}", f"outcome={len(encode(outcome))}"]
    for key in ("by_input", "nodes", "ordered_edges", "diagnostic", "stdout", "stderr"):
        if key in outcome:
            sizes.append(f"{key}={len(encode(outcome[key]))}")
    return {"reason": f"{error} ({', '.join(sizes)})", "diagnose": False}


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
        failure = {
            "reason": str(exc),
            "diagnose": isinstance(exc, guarded["oracle"]["ErrorModel"]),
        }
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


def serve(channel, mode, *, builtin=False):
    channel.set_inheritable(False)
    channel.settimeout(MAX_REQUEST_S)

    def watch(phase, until):
        send(channel, {"step": step, "phase": phase, "until": until})

    with contextlib.ExitStack() as stack:
        ctx = guarded["oracle"]["stock_settings"](stack)
        repo = "builtin" if builtin else "builtin_mock"
        repos = ctx.config.get("repos")
        if ctx.config.get("bootstrap:enable") or set(repos) != {repo}:
            raise RuntimeError(f"requires only {repo} packages and disabled bootstrap")
        if builtin:
            path = repos[repo]
            if not isinstance(path, str) or not (pathlib.Path(path) / "repo.yaml").is_file():
                raise RuntimeError("requires a local builtin checkout")
            stack.enter_context(ctx.config.override("packages:mpi:require", "mpi-serial"))
        policy = [{"one_of": ["+mpi", "~mpi"]}]
        stack.enter_context(ctx.config.override("packages:fftw:require", policy))
        if mode == "stall":
            stack.enter_context(stall_after_staging(watch))
        session = None if mode == "stock" else guarded["GuardedSession"](ctx, watch=watch)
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
                if session is None:
                    solver = spack.solver.create_solver(context=ctx)
                    reply = {"row": guarded["request"](solver, roots, allow_diagnostic=True)}
                else:
                    reply = attempt(session, roots)
            if session is None and reply["row"]["outcome"]["status"] == "unsat":
                reply["row"]["outcome"].update(stdout=out.getvalue(), stderr=err.getvalue())
            elif out.getvalue() or err.getvalue():
                raise RuntimeError("unexpected output without a stock diagnosis")
            reply.update(
                step=step,
                work_s=time.monotonic() - start,
                peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            )
            try:
                send(channel, reply)
            except PacketTooLarge as exc:
                if "row" not in reply:
                    raise
                send(channel, {"step": step, "declined": size_refusal(reply["row"], exc)})
                return
            finally:
                signal.alarm(0)
            if session is None or "declined" in reply:
                return


def remaining(deadline, phase):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError(f"{phase} deadline exceeded")
    return seconds


class WorkerSession(contextlib.AbstractContextManager):
    """Serial requests. Keep a process only across fully accepted guarded shots."""

    def __init__(self, mode="guarded", *, builtin=False):
        if mode not in ("guarded", "stock", "stall"):
            raise ValueError(f"unknown worker mode: {mode}")
        self.mode = mode
        self.builtin = builtin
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
                *([] if self.builtin else ["-m"]),
                "python",
                str(SCRIPT),
                "--builtin-worker" if self.builtin else "--worker",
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

    def _run(self, roots, mode, deadline):
        start = time.monotonic()
        remaining(deadline, "request")
        if self.process is None:
            self.start(mode)
        elif mode == "stock":
            raise RuntimeError("stock requires a new process")
        pid = self.process.pid
        reply = self.exchange(roots, deadline)
        if ("declined" in reply) == ("row" in reply):
            raise ValueError("invalid worker verdict")
        if "row" in reply:
            route = "reuse" if self.step else "qa-initial"
            if mode == "stock":
                route = "fresh"
            if reply["row"]["call"] != self.step or reply["row"]["route"] != route:
                raise ValueError("unexpected native call or route")
        elif mode == "stock":
            raise ValueError(f"stock worker refused to diagnose: {reply['declined']['reason']}")
        self.step += 1
        if mode == "stock" or "declined" in reply or self.requests == MAX_SHOTS:
            self.channel.close()
            code = self.process.wait(timeout=remaining(deadline, "request"))
            if code:
                raise RuntimeError(f"worker exited with status {code}")
            self.discard()
        reply.update(pid=pid, elapsed_s=time.monotonic() - start)
        return reply

    def shot(self, roots):
        start = time.monotonic()
        deadline = start + MAX_REQUEST_S
        accepted = False
        try:
            if self.requests >= MAX_SHOTS or not 1 <= len(roots) <= 4:
                raise ValueError("expected at most three shots of one to four roots")
            self.requests += 1
            reply = self._run(roots, self.mode, deadline)
            if "declined" in reply:
                if not reply["declined"]["diagnose"]:
                    raise guarded["Declined"](reply["declined"]["reason"])
                # The old process is gone. Stock gets only the remaining wall budget.
                stock = self._run(roots, "stock", deadline)
                if stock["row"]["outcome"]["status"] != "unsat":
                    raise ValueError("guarded error disagrees with fresh stock")
                stock["discarded"] = reply
                reply = stock
            reply["total_s"] = time.monotonic() - start
            remaining(deadline, "request")
            accepted = True
            return reply
        finally:
            if not accepted:
                self.discard()


SAT = ["mpi@2:", "fftw+mpi", "quantum-espresso+invino", 'mpich cflags="-g -O1"']
EDIT = [*SAT[:2], "quantum-espresso~invino", SAT[3]]
CONFLICT = [SAT[0], "fftw~mpi", *SAT[2:]]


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

    def test_no_diagnosis_for_unchanged_input(self):
        with WorkerSession() as stream:
            stream.shot(SAT)
            child = stream.process
            with self.assertRaisesRegex(guarded["Declined"], "Boolean edit"):
                stream.shot(SAT)
            self.assert_reaped(stream, child)

    def test_oversized_reply_stops_at_size_refusal(self):
        # JSON escaping alone pushes this field over the wire budget.
        outcome = {"status": "sat", "by_input": ["\n" * (MAX_PACKET // 2)]}
        row = {"outcome": outcome, "model": ["private"]}
        client, worker = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with client, worker, patch.object(
            guarded["GuardedSession"], "shot", return_value=row
        ) as shot:
            send(client, SAT)
            send(client, EDIT)
            client.shutdown(socket.SHUT_WR)
            serve(worker, "guarded")
            worker.shutdown(socket.SHUT_WR)
            reply = receive(client)
            with self.assertRaises(EOFError):
                receive(client)
        shot.assert_called_once_with(SAT)
        self.assertEqual(set(reply), {"step", "declined"})
        failure = reply["declined"]
        self.assertFalse(failure["diagnose"])
        self.assertNotIn("private", failure["reason"])
        self.assertIn(f"by_input={MAX_PACKET + 4}", failure["reason"])

    def test_stopped_fallback_shares_request_deadline(self):
        with WorkerSession() as stream:
            stream.shot(SAT)
            exchange, attempts = stream.exchange, []

            def stop_stock(roots, deadline):
                attempts.append((stream.process, deadline))
                if len(attempts) == 2:
                    stream.process.send_signal(signal.SIGSTOP)
                return exchange(roots, deadline)

            with patch.object(stream, "exchange", stop_stock), patch.dict(
                WorkerSession.shot.__globals__, MAX_REQUEST_S=2
            ), self.assertRaisesRegex(TimeoutError, "request deadline"):
                stream.shot(CONFLICT)
            (guard, first_end), (stock, second_end) = attempts
            self.assertEqual(first_end, second_end)
            self.assertEqual(guard.returncode, 0)
            self.assertEqual(stock.returncode, -signal.SIGKILL)
            self.assert_reaped(stream, guard)
            self.assert_reaped(stream, stock)

    def test_stock_diagnosis_and_restore(self):
        with WorkerSession() as stream:
            first = stream.shot(SAT)
            child = stream.process
            conflict = stream.shot(CONFLICT)
            self.assert_reaped(stream, child)
            restored = stream.shot(SAT)
            self.assertIsNone(stream.process)
        failed = conflict["discarded"]
        self.assertNotIn("row", failed)
        self.assertEqual(failed["pid"], first["pid"])
        self.assertEqual(failed["declined"]["call"], 1)
        self.assertFalse(failed["declined"]["exhausted"])
        self.assertGreater(failed["elapsed_s"], 0)
        self.assertGreaterEqual(conflict["total_s"], failed["elapsed_s"] + conflict["elapsed_s"])
        self.assertLess(conflict["total_s"], MAX_REQUEST_S)

        with WorkerSession("stock") as oracle:
            stock = [oracle.shot(roots) for roots in (SAT, CONFLICT, SAT)]
        shots = (first, conflict, restored)
        self.assertEqual(len({s["pid"] for s in (*shots, *stock)}), 6)
        for reply in (*shots, *stock):
            self.assertEqual(reply["row"]["call"], 0)
            self.assertIn("ground", reply["row"]["phase_s"])
        for actual, expected in zip(shots, stock):
            # Exact comparison, including diagnostic order, both streams and hidden causes.
            self.assertEqual(
                json.dumps(actual["row"]["outcome"], sort_keys=True),
                json.dumps(expected["row"]["outcome"], sort_keys=True),
            )
            self.assertEqual(actual["row"]["model"], expected["row"]["model"])
        self.assertEqual([s["row"]["route"] for s in shots], ["qa-initial", "fresh", "qa-initial"])
        self.assertEqual(first["row"]["guards"], restored["row"]["guards"])
        self.assertEqual(first["row"]["outcome"], restored["row"]["outcome"])
        graph = restored["row"]["outcome"]
        fftw, mpich = graph["nodes"]["fftw/0"], graph["nodes"]["mpich/0"]
        provider = mpich["hash"]
        self.assertIs(fftw["variants"]["mpi"], True)
        self.assertEqual(
            graph["roots"],
            [provider, fftw["hash"], graph["nodes"]["quantum-espresso/0"]["hash"], provider],
        )
        self.assertIn([provider, dt.BUILD | dt.LINK, ["mpi"]], fftw["edges"])
        self.assertEqual([f["value"] for f in mpich["flags"]["cflags"]], ["-g", "-O1"])
        error = conflict["row"]["outcome"]
        self.assertEqual(error["status"], "unsat")
        self.assertGreater(error["cost"][0], 0)
        self.assertIn("fftw~mpi requested explicitly", error["diagnostic"])
        self.assertIn("quantum-espresso depends on fftw+mpi", error["diagnostic"])
        self.assertIn("failed to concretize", error["stderr"])


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("--worker", "--builtin-worker"):
        with socket.socket(fileno=int(sys.argv[3])) as channel:
            serve(channel, sys.argv[2], builtin=sys.argv[1] == "--builtin-worker")
    else:
        unittest.main()
