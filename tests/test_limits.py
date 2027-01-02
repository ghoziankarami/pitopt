# SPDX-License-Identifier: AGPL-3.0-only
"""Memory guard: the estimate must match measured peaks and must not refuse runs that fit."""
import pytest

from pitopt.core import limits


def test_estimate_matches_measured_gold_run():
    # openpit_gold: 106,340 blocks, 8,081,066 arcs, scipy_dinic measured peak footprint 1.55 GB (macOS arm64)
    need = limits.estimate_solver_bytes(106_340, 8_081_066, "scipy_dinic")
    assert 1.4e9 < need < 1.8e9


def test_refuses_when_it_cannot_fit_and_says_what_to_change(monkeypatch):
    monkeypatch.delenv("PITOPT_SKIP_MEMORY_CHECK", raising=False)
    with pytest.raises(limits.ModelTooLarge, match="reblock"):
        limits.check_solver_memory(230_164, 10_300_000, available=4_000_000_000, method="preflow_push")


def test_skip_env_runs_anyway(monkeypatch):
    monkeypatch.setenv("PITOPT_SKIP_MEMORY_CHECK", "1")
    assert limits.check_solver_memory(230_164, 10_300_000, available=1_000_000_000)["need_gb"] > 1


def test_macos_available_is_not_just_instantaneous_free_ram(monkeypatch):
    # 8 GB Mac, busy: vm_stat shows only 1.4 GB free, but gold needs 1.56 GB and runs fine.
    vm_stat = "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 80000.\nPages inactive: 5000.\nPages speculative: 0.\nPages purgeable: 0.\n"
    monkeypatch.setattr(limits.subprocess, "check_output", lambda *a, **k: vm_stat)
    monkeypatch.setattr(limits.os, "sysconf", lambda name: {"SC_PHYS_PAGES": 8 * 2**30 // 16384, "SC_PAGE_SIZE": 16384}[name])
    have = limits._macos_available_memory_bytes()
    assert have == 4 * 2**30
    monkeypatch.delenv("PITOPT_SKIP_MEMORY_CHECK", raising=False)
    limits.check_solver_memory(106_340, 8_081_066, available=have, method="scipy_dinic")  # must not raise


def test_macos_still_refuses_a_model_bigger_than_the_machine(monkeypatch):
    monkeypatch.delenv("PITOPT_SKIP_MEMORY_CHECK", raising=False)
    have = 4 * 2**30
    with pytest.raises(limits.ModelTooLarge):
        limits.check_solver_memory(230_164, 10_300_000, available=have, method="preflow_push")  # needs 9.5 GB


def test_solver_fallback_checks_preflow_push_memory(monkeypatch):
    import numpy as np

    from pitopt.core import solver

    monkeypatch.delenv("PITOPT_SKIP_MEMORY_CHECK", raising=False)
    monkeypatch.setattr(limits, "available_memory_bytes", lambda: 1_000)
    nx_called = False

    def _forbid_nx(*args, **kwargs):
        nonlocal nx_called
        nx_called = True
        raise AssertionError("_solve_networkx should not be called without sufficient memory")

    monkeypatch.setattr(solver, "_solve_networkx", _forbid_nx)
    with pytest.raises(limits.ModelTooLarge):
        solver.solve_max_closure(
            np.array([1_000_000_001.0, -1_000_000_000.0]),
            np.array([[0, 1]], dtype=np.int64),
            method="scipy_dinic",
        )
    assert not nx_called
