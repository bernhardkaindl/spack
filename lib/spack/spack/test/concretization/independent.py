# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import importlib
from unittest.mock import Mock, patch

import pytest

import spack.bootstrap
import spack.concretize
import spack.solver.compat
import spack.solver.maxsat
import spack.util.parallel
from spack.spec import Spec


@pytest.mark.parametrize(
    "parallel,roots,lost_worker",
    [(True, ["pkg-b"], False), (False, ["pkg-b", "pkg-a"], False), (True, ["pkg-b"], True)],
)
def test_serial_maxsat_defers_clingo(
    parallel, roots, lost_worker, mutable_config, mock_packages, monkeypatch
):
    """Use the real clingo retry after a repository rejection or a lost worker."""
    retained = spack.concretize.concretize_one("libelf")
    mutable_config.set("concretizer:unify", False)
    mutable_config.set("concretizer:solver", "maxsat")
    mutable_config.set("concretizer:concretization_cache:enable", False)
    monkeypatch.setattr(spack.util.parallel, "ENABLE_PARALLELISM", parallel)
    monkeypatch.setattr(spack.solver.compat, "_CLINGO_MODULE", None)
    if lost_worker:
        monkeypatch.setattr(spack.solver.maxsat.Solver, "_unsupported", Mock(return_value=None))
        monkeypatch.setattr(spack.solver.maxsat.Solver, "_run", Mock(side_effect=BrokenPipeError))
    events = []
    import_module = importlib.import_module
    fallback = spack.solver.maxsat.Solver._fallback

    def record_import(name, *args, **kwargs):
        if name == "clingo":
            events.append("clingo")
        return import_module(name, *args, **kwargs)

    def record_fallback(self, reason, **kwargs):
        events.append(reason)
        return fallback(self, reason, **kwargs)

    monkeypatch.setattr(importlib, "import_module", record_import)
    monkeypatch.setattr(spack.solver.maxsat.Solver, "_fallback", record_fallback)
    pairs = [(retained, None)] + [(Spec(name), None) for name in roots]
    result = spack.concretize.concretize_spec_pairs(pairs)
    reason = "worker failure" if lost_worker else "non-builtin repository"
    assert events == [reason, "clingo"] + [reason] * (len(roots) - 1)
    assert result[0] is retained
    assert [s.name for s in result[1:]] == roots
    assert all(s.concrete for s in result)


@pytest.mark.parametrize(
    "solver,jobs", [(None, 1), ("clingo-incremental", 1), ("maxsat", 1), ("maxsat", 2)]
)
def test_parent_prepares_clingo(solver, jobs, mutable_config, mock_packages, monkeypatch):
    """Even a one-process pool starts children when it has two tasks."""
    mutable_config.set("concretizer:unify", False)
    mutable_config.set("config:build_jobs", jobs)
    if solver:
        mutable_config.set("concretizer:solver", solver)
    monkeypatch.setattr(spack.util.parallel, "ENABLE_PARALLELISM", solver == "maxsat")
    with patch.object(spack.concretize, "importlib") as imports, patch.object(
        spack.bootstrap, "ensure_bootstrap_configuration"
    ), patch.object(
        spack.bootstrap, "ensure_clingo_importable_or_raise", side_effect=ImportError("no clingo")
    ), patch.object(spack.util.parallel, "imap_unordered") as dispatch:
        imports.import_module.side_effect = ImportError
        with pytest.raises(ImportError, match="no clingo"):
            spack.concretize.concretize_spec_pairs([(Spec("pkg-a"), None), (Spec("pkg-b"), None)])
        imports.import_module.assert_called_once_with("clingo")
        dispatch.assert_not_called()
