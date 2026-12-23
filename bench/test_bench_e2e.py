# SPDX-License-Identifier: MIT
"""Pytest entrypoint executing all Stage 4 + Stage 5 black-box benchmark modules under `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1`."""

from __future__ import annotations

import pathlib

import pytest

from bench.suite_a_pdf_ocr import run_module_a
from bench.suite_b_hybrid_recall import run_module_b
from bench.suite_c_audit_isolation import run_module_c
from bench.suite_d_live_process import run_module_d_live_process


def test_bench_module_a_real_pdf_layout_and_rag_ocr(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")
    report = run_module_a(tmp_path / "mod_a")
    assert report["passed"] is True, report


def test_bench_module_b_real_gb_sds_hybrid_recall_and_abstain(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")
    report = run_module_b(tmp_path / "mod_b")
    assert report["recall_at_5"] >= 0.90, report
    assert report["sds_cross_contamination_rate"] == 0.0, report
    assert report["negative_fpr"] == 0.0, report
    assert report["passed"] is True, report


def test_bench_module_c_multi_enterprise_10trap_audit_and_backup_restore(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")
    report = run_module_c(tmp_path / "mod_c")
    assert report["passed"] is True, report


def test_bench_module_d_stage5_live_subprocess_and_mcp_stdio(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")
    report = run_module_d_live_process(tmp_path / "mod_d")
    assert report["passed"] is True, report
