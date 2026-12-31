# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)


import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

import spack.environment as ev
from spack import spack_version
from spack.main import SpackCommand
from spack.solver import asp, compat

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


def test_trace_no_new_specs(locked_env, tmp_path):
    path = tmp_path / "trace"
    assert "No new specs to concretize." in concretize("--trace-dir", str(path))
    events = (path / "events.jsonl").read_text()
    assert "environment.no-new-specs" in events and "clingo." not in events
    assert "clingo.solve" in concretize("--trace-dir", str(tmp_path / "force"), "--force")


@pytest.mark.skipif(os.name != "posix", reason="private capture requires POSIX permissions")
def test_trace_serial_rounds(locked_env, tmp_path, monkeypatch, mutable_config):
    previous = locked_env.matching_spec("zlib").dag_hash()
    controls = []

    def observe():
        control = Mock(wraps=compat.default_clingo_control())
        controls.append(control)
        return control

    monkeypatch.setattr(asp, "default_clingo_control", observe)
    path = tmp_path / "trace"
    with mutable_config.override("concretizer:unify", "when_possible"):
        add("zlib@1.2.11")
        concretize("--quiet", "--trace-dir", str(path), "--dump-inputs")
    events = [json.loads(line) for line in (path / "events.jsonl").read_text().splitlines()]
    assert [e["roots"] for e in events if e["phase"] == "clingo.setup"] == [2, 1]
    assert [e["session"] for e in events if e["phase"] == "clingo.start"] == [1, 2]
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
    assert locked_env.matching_spec("zlib@1.2.8").dag_hash() == previous
    assert locked_env.matching_spec("zlib@1.2.11")


def test_interrupted_trace_keeps_lockfile(locked_env, tmp_path, monkeypatch):
    add("pkg-a")
    previous = (tmp_path / ev.lockfile_name).read_bytes()
    monkeypatch.setattr(asp, "default_clingo_control", Mock(side_effect=KeyboardInterrupt))
    path = tmp_path / "trace"
    with pytest.raises(KeyboardInterrupt):
        concretize("--trace-dir", str(path))
    assert (tmp_path / ev.lockfile_name).read_bytes() == previous
    assert "interrupted" in (path / "events.jsonl").read_text()


@pytest.mark.parametrize(
    "unify, specs", [(False, "pkg-a, pkg-b"), (True, "{group: tools, specs: [pkg-a]}")]
)
def test_trace_rejects_unsupported_environments(tmp_path, mutable_config, unify, specs):
    mutable_config.set("concretizer:unify", unify)
    manifest = tmp_path / ev.manifest_name
    manifest.write_text("spack: {specs: []}")
    path = tmp_path / "trace"
    with ev.Environment(tmp_path):
        # Check the current manifest inside the write transaction, not the stale active one.
        manifest.write_text(f"spack: {{specs: [{specs}]}}")
        output = concretize("--trace-dir", str(path), fail_on_error=False)
        assert "--trace-dir requires no spec groups" in output
    assert not path.exists()
    assert not (tmp_path / ev.lockfile_name).exists()
