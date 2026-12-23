# SPDX-License-Identifier: MIT
"""End-to-end verification of RTX 4080 SUPER CUDA `Qwen3-Embedding-0.6B` + `Qwen3-Reranker-0.6B` & `0.0 MB` exit cleanup."""

from __future__ import annotations

import pathlib

import pytest

from bench.client import query_compliancerag_all_gpu_vram_residual_mb
from contracts.py.models import BatchIngestRequest, SearchKbRequest
from packages.track_a_core_kb import CoreKbService
from packages.track_a_core_kb.bridges.gpu_rerank_bridge import (
    _MANAGED_RERANK_SERVER,
    is_local_gpu_reranker_available,
    shutdown_managed_rerank_server,
)
from packages.track_a_core_kb.lance_index import (
    _MANAGED_EMBED_SERVER,
    shutdown_managed_embed_server,
)
from packages.track_a_core_kb.runtime_flags import probe_nvidia_cuda_available


@pytest.mark.asyncio
async def test_cuda_gpu_embedding_and_reranker_with_zero_vram_teardown(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES", "1")
    monkeypatch.delenv("COMPLIANCE_RAG_FORCE_CPU", raising=False)
    monkeypatch.delenv("COMPLIANCE_RAG_RETRIEVAL_PROFILE", raising=False)

    has_cuda, gpu_name = probe_nvidia_cuda_available()
    assert has_cuda and gpu_name, "Expected NVIDIA CUDA GPU available on host"
    assert is_local_gpu_reranker_available(), "Expected local CUDA Qwen3-Reranker-0.6B assets available"

    shutdown_managed_embed_server()
    shutdown_managed_rerank_server()

    sample_md = tmp_path / "GB50016_gpu_test.md"
    sample_md.write_text(
        "# GB 50016-2014 建筑设计防火规范\n"
        "3.4.1 除采用耐火极限不低于3.00h的防爆墙隔开外，严禁在甲类厂房内设置办公室和休息室。\n"
        "3.4.2 甲类厂房与重要公共建筑的防火间距不应小于50m，与明火或散发火花地点的防火间距不应小于30m。\n",
        encoding="utf-8",
    )

    svc = CoreKbService(tmp_path / "ws_gpu")
    try:
        job = await svc.start_batch_ingest(BatchIngestRequest(folder_or_file_paths=[str(sample_md)]))
        await svc.wait_for_job(job.job_id)
        assert _MANAGED_EMBED_SERVER.is_gpu_mode is True
        assert _MANAGED_EMBED_SERVER.active_pid is not None

        res = await svc.search_kb(SearchKbRequest(query="甲类厂房设置办公室防爆墙耐火极限要求"))
        assert len(res.domestic_hits) >= 1
        assert res.domestic_hits[0].clause_path == "3.4.1"
        assert res.extra_meta["ranking_profile"] == "gpu_dense"
        assert res.extra_meta["embed_device"] == "cuda"
        assert res.extra_meta["rerank_device"] == "cuda:0"

        health = _MANAGED_RERANK_SERVER.last_health
        assert health.get("device") == "cuda:0"
        assert float(health.get("vram_allocated_mb") or 0.0) > 500.0
    finally:
        svc.close()

    assert _MANAGED_EMBED_SERVER.active_pid is None
    assert _MANAGED_RERANK_SERVER.active_pid is None
    assert query_compliancerag_all_gpu_vram_residual_mb() == 0.0

    # Verify COMPLIANCE_RAG_FORCE_CPU=1 cleanly falls back to llama-cpu without touching GPU reranker
    monkeypatch.setenv("COMPLIANCE_RAG_FORCE_CPU", "1")
    assert is_local_gpu_reranker_available() is False
    _, _, use_gpu_forced_cpu = _MANAGED_EMBED_SERVER._resolve_assets()
    assert use_gpu_forced_cpu is False
