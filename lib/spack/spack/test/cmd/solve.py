# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import json
import os
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

import spack.error
from spack.main import SpackCommand
from spack.solver import asp, compat, trace
from spack.spec import Spec

pytestmark = pytest.mark.usefixtures("mutable_config", "mock_packages")
solve = SpackCommand("solve")


def phases(path):
    return [json.loads(line)["phase"] for line in (path / "events.jsonl").read_text().splitlines()]


def test_private_progress_and_json_output(tmp_path, mutable_config, capfd, monkeypatch):
    path = tmp_path / "trace"
    monkeypatch.setenv("SPACK_TRACE_CANARY", "not-for-sharing")
    mutable_config.set("concretizer:unify", True)
    cache = {"enable": True, "url": str(tmp_path / "cache")}
    with mutable_config.override("concretizer:concretization_cache", cache):
        solve("--trace-dir", str(path), "-j", "hdf5+mpi", capture=False)
        out, err = capfd.readouterr()
        assert Spec.from_json(out).satisfies("hdf5+mpi")
        assert "clingo.ground" in err
        assert "clingo.cache-miss" in phases(path)
        hit = tmp_path / "hit"
        solve("--trace-dir", str(hit), "-j", "hdf5+mpi", capture=False)
        assert capfd.readouterr().out == out
        assert "clingo.cache-hit" in phases(hit) and "clingo.solve" not in phases(hit)
        assert solve("-j", "hdf5+mpi") == out
    assert list(path.iterdir()) == [path / "events.jsonl"]
    data = (path / "events.jsonl").read_text()
    for private in ("hdf5", "not-for-sharing", str(tmp_path)):
        assert private not in data
    with pytest.raises(spack.error.SpackError, match="Cannot create new solver trace"):
        solve("--trace-dir", str(path), "zlib")
    assert (path / "events.jsonl").read_text() == data
    assert "--dump-inputs requires" in solve("--dump-inputs", "zlib", fail_on_error=False)


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_interrupt_during_grounding(tmp_path, mutable_config, monkeypatch):
    path = tmp_path / "trace"
    program = path / "clingo-0001"
    control = compat.default_clingo_control()

    def interrupt(parts):
        # Progress and complete inputs must be visible before the blocking call returns.
        assert phases(path)[-1] == "clingo.ground"
        assert "mpileaks" in (program / "problem.lp").read_text()
        assert list(program.glob("rule-*.lp"))
        raise KeyboardInterrupt

    interrupted = SimpleNamespace(add=control.add, load=control.load, ground=interrupt)
    monkeypatch.setattr(asp, "default_clingo_control", lambda: interrupted)
    with mutable_config.override("concretizer:concretization_cache:enable", False):
        with pytest.raises(KeyboardInterrupt):
            solve("--trace-dir", str(path), "--dump-inputs", "mpileaks")
    assert phases(path)[-1] == "interrupted"
    assert trace.active.get() is None
    assert json.loads((path / "roots.json").read_text()) == ["mpileaks"]
    assert all(not p.stat().st_mode & 0o077 for p in [path, *path.rglob("*")])


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_input_limit_keeps_the_original_conflict(tmp_path, mutable_config, monkeypatch):
    path = tmp_path / "trace"
    monkeypatch.setattr(trace, "MAX_INPUT_BYTES", 100)
    mutable_config.set("concretizer:unify", True)
    mutable_config.set("concretizer:concretization_cache:enable", False)
    with mutable_config.override("concretizer:solver", "maxsat"):
        with pytest.raises(asp.UnsatisfiableSpecError, match="quantum-espresso depends on fftw"):
            solve("--trace-dir", str(path), "--dump-inputs", "quantum-espresso+invino", "fftw~mpi")
    assert not list(path.rglob("*.lp"))
    events = phases(path)
    assert "trace.input-limit" in events and "maxsat.retry-clingo" in events
    assert "clingo.diagnose" in events and events[-1] == "aborted"


def test_wait_and_timeout(tmp_path, mutable_config, monkeypatch):
    path = tmp_path / "trace"
    mutable_config.set("concretizer:concretization_cache:enable", False)
    mutable_config.set("concretizer:timeout", 6)
    control = compat.default_clingo_control()
    stalled = SimpleNamespace(
        add=control.add,
        load=control.load,
        ground=control.ground,
        solve=lambda **kwargs: nullcontext(SimpleNamespace(wait=lambda seconds: False)),
    )
    monkeypatch.setattr(asp, "default_clingo_control", lambda: stalled)
    monkeypatch.setattr(asp, "time", SimpleNamespace(monotonic=iter(range(7)).__next__))
    with pytest.raises(asp.UnsatisfiableSpecError, match="stopping concretization"):
        solve("--trace-dir", str(path), "mpileaks")
    assert phases(path)[-3:] == ["clingo.wait", "clingo.timeout", "aborted"]


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_event_limit_stops_input_capture(tmp_path, mutable_config, monkeypatch):
    path = tmp_path / "trace"
    monkeypatch.setattr(trace, "MAX_EVENTS", 2)
    mutable_config.set("concretizer:concretization_cache:enable", False)
    assert "mpileaks" in solve("--trace-dir", str(path), "--dump-inputs", "mpileaks")
    assert phases(path) == ["start", "trace.event-limit"]
    assert not list(path.rglob("*.lp"))
