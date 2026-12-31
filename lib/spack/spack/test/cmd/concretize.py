# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

import spack.environment as ev
import spack.error
import spack.solver
from spack import spack_version
from spack.main import SpackCommand
from spack.solver import asp, compat, trace
from spack.solver.error import UnsatisfiableSpecError

pytestmark = pytest.mark.usefixtures("mutable_config", "mutable_mock_repo")

env = SpackCommand("env")
add = SpackCommand("add")
concretize = SpackCommand("concretize")


unification_strategies = [False, True, "when_possible"]


@pytest.mark.parametrize("unify", unification_strategies)
def test_concretize_all_test_dependencies(unify, mutable_config, mutable_mock_env_path):
    """Check all test dependencies are concretized."""
    env("create", "test")

    with ev.read("test") as e:
        mutable_config.set("concretizer:unify", unify)
        add("depb")
        concretize("--test", "all")
        assert e.matching_spec("test-dependency")


@pytest.mark.parametrize("unify", unification_strategies)
def test_concretize_root_test_dependencies_not_recursive(
    unify, mutable_config, mutable_mock_env_path
):
    """Check that test dependencies are not concretized recursively."""
    env("create", "test")

    with ev.read("test") as e:
        mutable_config.set("concretizer:unify", unify)
        add("depb")
        concretize("--test", "root")
        assert e.matching_spec("test-dependency") is None


@pytest.mark.parametrize("unify", unification_strategies)
def test_concretize_root_test_dependencies_are_concretized(
    unify, mutable_config, mutable_mock_env_path
):
    """Check that root test dependencies are concretized."""
    env("create", "test")

    with ev.read("test") as e:
        mutable_config.set("concretizer:unify", unify)
        add("pkg-a")
        add("pkg-b")
        concretize("--test", "root")
        assert e.matching_spec("test-dependency")

        data = e._to_lockfile_dict()
        assert data["spack"]["version"] == spack_version


@pytest.fixture
def locked_env(tmp_path, mutable_config):
    mutable_config.set("concretizer:concretization_cache:enable", False)
    (tmp_path / ev.manifest_name).write_text(
        "spack: {specs: [zlib@1.2.8], view: false, concretizer: {unify: true}}"
    )
    with ev.Environment(tmp_path) as e:
        concretize("--quiet")
        yield e


def test_trace_opt_out_and_no_new_specs(locked_env, tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(ev.Environment, "user_specs", property(lambda e: pytest.fail("read roots")))
        patch.setattr(locked_env, "has_groups", lambda: pytest.fail("checked groups"))
        normal = concretize()
    assert "No new specs to concretize." in normal and "Solver +" not in normal

    path = tmp_path / "trace"
    assert normal in concretize("--trace-dir", str(path))
    events = (path / "events.jsonl").read_text()
    assert "environment.no-new-specs" in events and "clingo." not in events
    assert "clingo.solve" in concretize("--trace-dir", str(tmp_path / "force"), "--force")


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_trace_locked_edit(locked_env, tmp_path, capfd):
    previous = locked_env.matching_spec("zlib").dag_hash()
    add("pkg-a")
    path = tmp_path / "trace"
    concretize(
        "--quiet", "--test", "root", "--trace-dir", str(path), "--dump-inputs", capture=False
    )
    out, err = capfd.readouterr()
    assert not out and "clingo.solve" in err
    assert locked_env.matching_spec("test-dependency")
    assert locked_env.matching_spec("zlib").dag_hash() == previous
    assert "clingo.ground" in (path / "events.jsonl").read_text()
    assert json.loads((path / "roots.json").read_text()) == ["zlib@1.2.8", "pkg-a"]
    native = path / "clingo-0001"
    problem = (native / "problem.lp").read_text()
    assert previous in problem and "pkg-a" in problem and list(native.glob("rule-*.lp"))


@pytest.mark.parametrize(
    "error, outcome", [(UnsatisfiableSpecError, "aborted"), (KeyboardInterrupt, "interrupted")]
)
def test_trace_failure_keeps_lock(locked_env, tmp_path, monkeypatch, error, outcome):
    add("quantum-espresso+invino", "fftw~mpi")
    lock = tmp_path / ev.lockfile_name
    previous = lock.read_bytes()
    if error is KeyboardInterrupt:
        monkeypatch.setattr(spack.solver, "create_solver", Mock(side_effect=error))
    path = tmp_path / "trace"
    with pytest.raises(error):
        concretize("--trace-dir", str(path))
    assert lock.read_bytes() == previous
    assert outcome in (path / "events.jsonl").read_text()


@pytest.fixture
def split_env(locked_env, mutable_config):
    with mutable_config.override("concretizer:unify", "when_possible"):
        add("zlib@1.2.11")
        yield locked_env


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_trace_serial_rounds(split_env, tmp_path, monkeypatch):
    previous = split_env.matching_spec("zlib@1.2.8").dag_hash()
    controls = []

    def observe():
        control = Mock(wraps=compat.default_clingo_control())
        controls.append(control)
        return control

    monkeypatch.setattr(asp, "default_clingo_control", observe)
    path = tmp_path / "trace"
    concretize("--quiet", "--trace-dir", str(path), "--dump-inputs")
    events = [json.loads(line) for line in (path / "events.jsonl").read_text().splitlines()]
    assert [e["roots"] for e in events if e["phase"] == "clingo.setup"] == [2, 1]
    assert [e["session"] for e in events if e["phase"] == "clingo.start"] == [1, 2]
    assert events[-1]["phase"] == "complete"
    assert len(controls) == 2
    for session, control in enumerate(controls, 1):
        native = path / f"clingo-{session:04d}"
        assert (native / "problem.lp").read_text() == control.add.call_args[0][2]
        rules = [Path(call[0][0]) for call in control.load.call_args_list]
        assert "when_possible.lp" in [r.name for r in rules]
        assert [p.read_bytes() for p in sorted(native.glob("rule-*.lp"))] == [
            r.read_bytes() for r in rules
        ]
    assert previous in (path / "clingo-0001" / "problem.lp").read_text()
    assert all(not p.stat().st_mode & 0o077 for p in [path, *path.rglob("*")])
    assert split_env.matching_spec("zlib@1.2.8").dag_hash() == previous
    assert split_env.matching_spec("zlib@1.2.11")


def test_trace_interrupted_second_round(split_env, tmp_path, monkeypatch, mutable_config):
    lock = tmp_path / ev.lockfile_name
    previous = lock.read_bytes()
    path = tmp_path / "trace"
    controls = [compat.default_clingo_control(), KeyboardInterrupt("private diagnostic")]
    monkeypatch.setattr(asp, "default_clingo_control", Mock(side_effect=controls))
    # MaxSAT retries the entire mock-repository request with clingo.
    with mutable_config.override("concretizer:solver", "maxsat"):
        with pytest.raises(KeyboardInterrupt):
            concretize("--trace-dir", str(path))
    assert lock.read_bytes() == previous
    assert len(split_env.concretized_roots) == 1
    assert trace.active.get() is None
    assert list(path.iterdir()) == [path / "events.jsonl"]
    log = (path / "events.jsonl").read_text()
    assert all(private not in log for private in ("zlib", str(tmp_path), "private diagnostic"))
    phases = [json.loads(line)["phase"] for line in log.splitlines()]
    assert phases.index("maxsat.retry-clingo") < phases.index("clingo.setup")
    assert phases.count("clingo.search-end") == 1
    assert phases[-2:] == ["clingo.setup", "interrupted"]


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_trace_limits_do_not_restart_between_rounds(split_env, tmp_path, monkeypatch):
    monkeypatch.setattr(trace, "MAX_INPUT_BYTES", 1)
    monkeypatch.setattr(trace, "MAX_EVENTS", 3)
    path = tmp_path / "trace"
    concretize("--quiet", "--trace-dir", str(path), "--dump-inputs")
    assert len(split_env.concretized_roots) == 2
    assert list(path.iterdir()) == [path / "events.jsonl"]
    log = (path / "events.jsonl").read_text()
    phases = [json.loads(line)["phase"] for line in log.splitlines()]
    assert phases == ["start", "trace.input-limit", "trace.event-limit"]
    with pytest.raises(spack.error.SpackError, match="Cannot create new solver trace"):
        concretize("--trace-dir", str(path))
    assert (path / "events.jsonl").read_text() == log


@pytest.mark.parametrize(
    "unify, specs",
    [
        (False, "pkg-a, pkg-b"),
        ("when_possible", "{group: tools, specs: [pkg-a]}"),
        (True, "{group: tools, specs: [pkg-a]}"),
    ],
)
def test_reject_unsafe_trace_modes(tmp_path, mutable_config, monkeypatch, unify, specs):
    mutable_config.set("concretizer:unify", unify)
    manifest = tmp_path / ev.manifest_name
    manifest.write_text("spack: {specs: []}")
    path = tmp_path / "trace"
    with ev.Environment(tmp_path) as e:
        # The transaction must check the current manifest, not a stale activated environment.
        manifest.write_text(f"spack: {{specs: [{specs}]}}")
        forbidden = Mock(side_effect=AssertionError)
        monkeypatch.setattr(e, "concretize", forbidden)
        monkeypatch.setattr(e, "write", forbidden)
        output = concretize("--trace-dir", str(path), fail_on_error=False)
        assert "--trace-dir requires no spec groups and concretizer:unify" in output
        forbidden.assert_not_called()
    assert not path.exists()


def test_invalid_trace_destination(tmp_path):
    (tmp_path / ev.manifest_name).write_text("spack: {specs: [zlib], concretizer: {unify: true}}")
    with ev.Environment(tmp_path):
        assert "--dump-inputs requires" in concretize("--dump-inputs", fail_on_error=False)
        with pytest.raises(spack.error.SpackError, match="Cannot create new solver trace"):
            concretize("--trace-dir", str(tmp_path))
    assert not (tmp_path / ev.lockfile_name).exists()
