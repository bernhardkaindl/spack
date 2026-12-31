# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import json
import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import spack.error
from spack.main import SpackCommand
from spack.solver import asp, compat, replay, trace
from spack.spec import Spec

pytestmark = pytest.mark.usefixtures("mutable_config", "mock_packages")
solve = SpackCommand("solve")


def phases(path):
    return [json.loads(line)["phase"] for line in (path / "events.jsonl").read_text().splitlines()]


def test_progress_and_cache_hit(
    tmp_path, use_concretization_cache, mutable_config, capfd, monkeypatch
):
    path, hit = tmp_path / "trace", tmp_path / "hit"
    mutable_config.set("concretizer:unify", True)
    monkeypatch.setenv("SPACK_TRACE_CANARY", "not-for-sharing")
    solve("--trace-dir", str(path), "-j", "hdf5+mpi", capture=False)
    out, err = capfd.readouterr()
    assert Spec.from_json(out).satisfies("hdf5+mpi")
    assert "clingo.ground" in err
    assert "clingo.cache-miss" in phases(path)
    monkeypatch.setattr(asp, "default_clingo_control", lambda: pytest.fail("missed the cache"))
    solve("--trace-dir", str(hit), "-j", "hdf5+mpi", capture=False)
    assert capfd.readouterr().out == out
    assert "clingo.cache-hit" in phases(hit) and "clingo.solve" not in phases(hit)
    assert solve("-j", "hdf5+mpi") == out
    assert list(path.iterdir()) == [path / "events.jsonl"]
    data = (path / "events.jsonl").read_text()
    assert all(private not in data for private in ("hdf5", "not-for-sharing", str(tmp_path)))
    with pytest.raises(spack.error.SpackError, match="Cannot create new solver trace"):
        solve("--trace-dir", str(path), "zlib")
    assert (path / "events.jsonl").read_text() == data
    assert "--dump-inputs requires" in solve("--dump-inputs", "zlib", fail_on_error=False)


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_replay_after_interrupt(tmp_path, mutable_config, monkeypatch, capfd):
    mutable_config.set("concretizer:concretization_cache:enable", False)
    path = tmp_path / "trace"
    program = path / "clingo-0001"
    control = compat.default_clingo_control()

    def interrupt(parts):
        # A developer needs both progress and complete inputs while ground is still blocked.
        assert phases(path)[-1] == "clingo.ground"
        assert "mpileaks" in (program / "problem.lp").read_text()
        assert (program / "control.json").is_file()
        raise KeyboardInterrupt

    interrupted = SimpleNamespace(add=control.add, load=control.load, ground=interrupt)
    monkeypatch.setattr(asp, "default_clingo_control", lambda: interrupted)
    with pytest.raises(KeyboardInterrupt):
        solve("--trace-dir", str(path), "--dump-inputs", "mpileaks")
    assert phases(path)[-1] == "interrupted"
    assert trace.current() is None
    assert json.loads((path / "roots.json").read_text()) == ["mpileaks"]
    assert all(not p.stat().st_mode & 0o077 for p in [path, *path.rglob("*")])
    assert replay.replay(program)["satisfiable"]
    assert capfd.readouterr().out.splitlines()[-1].endswith("solve handle ready")
    (program / "rule-00.lp").unlink()
    with pytest.raises(ValueError, match="Incomplete clingo rules"):
        replay.replay(program)


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_replay_diagnosis(tmp_path, mutable_config, monkeypatch):
    path = tmp_path / "conflict"
    mutable_config.set("concretizer:unify", True)
    mutable_config.set("concretizer:concretization_cache:enable", False)
    control = compat.default_clingo_control()
    monkeypatch.setattr(asp, "default_clingo_control", lambda: control)
    displayed = []

    class Observe(asp.ErrorHandler):
        def error_messages(self, error_args):
            if self.full_model is not None:
                displayed.extend(self.full_model)
            return super().error_messages(error_args)

    monkeypatch.setattr(asp, "ErrorHandler", Observe)
    with pytest.raises(asp.UnsatisfiableSpecError, match="quantum-espresso depends on fftw"):
        solve("--trace-dir", str(path), "--dump-inputs", "quantum-espresso+invino", "fftw~mpi")
    assert phases(path)[-2:] == ["clingo.diagnostic-format", "aborted"]
    program = path / "clingo-0001"
    assert replay.replay(program)["costs"] == control.statistics["summary"]["costs"]
    # Backend facts such as pkg_fact/2 must not leak through the diagnostic #show filter.
    assert {compat.symbol_name(s) for s in displayed} == {
        "error",
        "condition_reason",
        "condition_cause",
    }
    assert replay.replay_diagnosis(program / "diagnosis.jsonl") == displayed


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_trace_limits_do_not_abort_search(tmp_path, mutable_config, monkeypatch):
    path = tmp_path / "trace"
    monkeypatch.setattr(trace, "MAX_INPUT_BYTES", 100)
    mutable_config.set("concretizer:concretization_cache:enable", False)
    assert "mpileaks" in solve("--trace-dir", str(path), "--dump-inputs", "mpileaks")
    assert "trace.input-limit" in phases(path) and phases(path)[-1] == "complete"
    assert not list(path.rglob("*.tmp"))
    with pytest.raises(ValueError, match="incomplete capture"):
        replay.replay(path / "clingo-0001")
    monkeypatch.setattr(trace, "MAX_EVENTS", 2)
    limited = tmp_path / "limited"
    assert "mpileaks" in solve("--trace-dir", str(limited), "--dump-inputs", "mpileaks")
    assert phases(limited) == ["start", "trace.event-limit"]
    assert not list(limited.rglob("*.lp"))


@pytest.mark.parametrize("timeout,waits", [(1, 0), (6, 5)])
def test_wait_and_timeout(tmp_path, mutable_config, monkeypatch, timeout, waits):
    path = tmp_path / "trace"
    mutable_config.set("concretizer:concretization_cache:enable", False)
    mutable_config.set("concretizer:timeout", timeout)
    stalled = MagicMock()
    handle = MagicMock()
    handle.wait.return_value = False

    def enter():
        assert phases(path)[-1] == "clingo.solve"
        return handle

    stalled.solve.return_value.__enter__.side_effect = enter
    monkeypatch.setattr(asp, "default_clingo_control", lambda: stalled)
    monkeypatch.setattr(asp, "time", SimpleNamespace(monotonic=iter(range(7)).__next__))
    with pytest.raises(asp.UnsatisfiableSpecError, match="stopping concretization"):
        solve("--trace-dir", str(path), "mpileaks")
    assert handle.wait.call_count == waits
    events = phases(path)
    progress = ["clingo.wait"] if waits else []
    assert events[events.index("clingo.solve") :] == [
        "clingo.solve",
        "clingo.handle-ready",
        *progress,
        "clingo.timeout",
        "aborted",
    ]


def test_nested_trace_is_thread_local(tmp_path, mutable_config):
    def capture(name):
        return trace.capture(
            str(tmp_path / name), dump_inputs=False, config=mutable_config, specs=[]
        )

    with capture("outer"), ThreadPoolExecutor(max_workers=1) as pool:
        outer = trace.current()
        assert pool.submit(trace.current).result() is None
        with pytest.raises(ValueError), capture("inner"):
            assert trace.current() is not outer
            raise ValueError("private detail")
        assert trace.current() is outer
    assert trace.current() is None
    assert phases(tmp_path / "outer") == ["start", "complete"]
    assert phases(tmp_path / "inner") == ["start", "aborted"]
