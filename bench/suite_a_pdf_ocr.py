# SPDX-License-Identifier: MIT
"""Benchmark Module A: Real GB PDF Layout & `RAG-OCR` Torture Suite under `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1`.

Selects representative real read-only PDFs from `RAG-OCR/难题集`:
1. Electronic vector GB standard with normal figures & complex tables (`GB_T 48167-2026`, 0 false-positive alerts).
2. Real scanned chemical reagent GB standard with complex tables & OCR anomalies (`GB／T 686-2023 化学试剂丙酮(2).pdf`).
3. Real repealed (`_已废止`) GB standard with complex tables & blurry symbol anomalies (`GB／T 20206-2006 ..._已废止.pdf`).

Strictly black-box via `/api/v1/*` and `/mcp`:
- Non-blocking batch ingest completes (`COMPLETED`, `failed_files == 0`).
- Electronic vector standard with normal figures produces 0 false-positive `quality_alerts`.
- Anomaly PDFs produce real `quality_alerts` with valid PNG `crop.png` and non-empty OCR `overlays` on `reconstruct`.
- Table limits & body clauses recall cleanly via `/mcp` `search_compliance_kb` with valid `/workbench/reader?anchor_uri=` deep links.
- `GET /api/v1/reader/raw-pdf/{doc_id}` supports HTTP `Range: bytes=0-1023` returning `206 Partial Content`.
- Post-batch WDDM GPU VRAM drops to `0.0 MB`.
"""

from __future__ import annotations

import pathlib
import tempfile
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from packages.integration_server import IntegrationSettings, create_app

from .client import (
    BlackboxClient,
    query_compliancerag_all_gpu_vram_residual_mb,
    query_rag_ocr_vram_residual_mb,
)

TORTURE_PDF_DIR = pathlib.Path(r"D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-OCR\难题集")
VECTOR_FIG_PDF = "GB_T 48167-2026 定量核磁共振波谱氢谱内标法分析通则.pdf"
SCANNED_CHEM_PDF = "GB／T 686-2023 化学试剂丙酮(2).pdf"
REPEALED_COMPLEX_PDF = "GB／T 20206-2006 银行业印鉴核验系统技术规范_已废止.pdf"


def run_module_a(work_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Execute Benchmark Module A purely through public `/api/v1/*` and `/mcp` endpoints."""
    t0 = time.perf_counter()
    if work_dir is not None:
        return _execute_module_a(work_dir, t0)
    with tempfile.TemporaryDirectory(prefix="compliancerag_bench_a_") as td:
        return _execute_module_a(pathlib.Path(td), t0)


def _execute_module_a(root: pathlib.Path, t0: float) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    clean_pdf = TORTURE_PDF_DIR / VECTOR_FIG_PDF
    scanned_pdf = TORTURE_PDF_DIR / SCANNED_CHEM_PDF
    repealed_pdf = TORTURE_PDF_DIR / REPEALED_COMPLEX_PDF
    for p in (clean_pdf, scanned_pdf, repealed_pdf):
        assert p.is_file(), f"Missing read-only torture PDF: {p}"

    cfg = IntegrationSettings(data_dir=root / "data")
    with TestClient(create_app(cfg)) as http:
        cli = BlackboxClient(http)

        # 1. Batch ingest all 3 real PDFs on one persistent hot RAG-OCR GPU worker (single non-blocking job)
        t_ing = time.perf_counter()
        job = cli.ingest_and_wait(
            [clean_pdf, scanned_pdf, repealed_pdf],
            doc_role="EXTERNAL_NORM",
            authority_tier="TECH_RECOMMENDED",
            timeout_s=360.0,
        )
        ingest_elapsed_s = round(time.perf_counter() - t_ing, 2)
        assert job["job_status"] == "COMPLETED", job
        assert job["total_files"] == 3 and job["failed_files"] == 0, job
        assert job["auto_passed_files"] == 1 and job["low_conf_warn_files"] == 2, job

        # Check WDDM GPU VRAM immediately after batch completion -> must drop to 0.0 MB
        post_batch_vram_mb = query_rag_ocr_vram_residual_mb()
        assert post_batch_vram_mb == 0.0, f"Expected 0.0 MB post-batch GPU VRAM, got {post_batch_vram_mb} MB"

        # 2. Verify document metadata & 0 false-positive alerts on electronic vector normal-figure PDF
        docs = cli.api("GET", "/docs")
        assert len(docs) == 3
        clean_doc = next(d for d in docs if "48167" in str(d["norm_std_code"]))
        scanned_doc = next(d for d in docs if "686" in str(d["norm_std_code"]))
        repealed_doc = next(d for d in docs if "20206" in str(d["norm_std_code"]))
        assert clean_doc["ingest_quality_flag"] == "AUTO_PASSED"

        all_alerts = cli.api("GET", "/ocr-review/queue", params={"only_pending": "false"})
        clean_alerts = [a for a in all_alerts if a["doc_id"] == clean_doc["doc_id"]]
        scanned_alerts = [a for a in all_alerts if a["doc_id"] == scanned_doc["doc_id"]]
        repealed_alerts = [a for a in all_alerts if a["doc_id"] == repealed_doc["doc_id"]]
        assert len(clean_alerts) == 0, f"Normal-figure vector PDF produced false-positive alerts: {clean_alerts}"
        assert len(scanned_alerts) >= 1 and len(repealed_alerts) >= 1

        # 3. Verify `crop.png` returns genuine PNG & `reconstruct` returns real OCR overlays for both anomaly docs
        checked_alerts: list[dict[str, Any]] = []
        for sample_al in (scanned_alerts[0], repealed_alerts[0]):
            aid = sample_al["alert_id"]
            crop_r = cli.raw("GET", f"/api/v1/ocr-review/{aid}/crop.png")
            assert crop_r.status_code == 200 and crop_r.headers["content-type"] == "image/png"
            assert crop_r.content.startswith(b"\x89PNG\r\n\x1a\n") and len(crop_r.content) > 200

            recon = cli.api("GET", f"/ocr-review/{aid}/reconstruct")
            assert recon["raw_pdf_url"] == f"/api/v1/reader/raw-pdf/{sample_al['doc_id']}"
            assert recon["crop_image_url"] == f"/api/v1/ocr-review/{aid}/crop.png"
            overlays = list(recon.get("overlays") or [])
            assert len(overlays) >= 1, f"Empty OCR overlays for alert {aid}"
            assert all(len(ov.get("bbox") or []) == 4 and str(ov.get("text") or "").strip() for ov in overlays)
            checked_alerts.append(
                {
                    "alert_id": aid,
                    "doc_id": sample_al["doc_id"],
                    "page_no": sample_al["page_no"],
                    "reason": sample_al["reason"],
                    "crop_png_bytes": len(crop_r.content),
                    "overlays_count": len(overlays),
                }
            )

        # 4. Verify clause & table-limit recall via MCP `search_compliance_kb` + deep links + `Range` 206 PDF streaming
        recall_specs = [
            ("GB/T 48167 内标物 纯度已知 有机化合物", clean_doc["doc_id"], ("内标物", "溶剂")),
            ("GB/T 48167 精密度 相对标准偏差 RSD 测量次数", clean_doc["doc_id"], ("精密度", "RSD")),
            ("GB/T 686 化学试剂 丙酮 甲醇外标溶液 表1 指标 0.0001g", scanned_doc["doc_id"], ("甲醇", "表1", "丙酮")),
            ("GB/T 20206 银行业印鉴核验系统 电子标准印鉴 详细日志", repealed_doc["doc_id"], ("印鉴", "日志", "核验")),
        ]
        recall_hits_ok = 0
        deeplinks_ok = 0
        range_206_ok = True
        verified_queries: list[dict[str, Any]] = []

        for q_text, expected_doc_id, expected_terms in recall_specs:
            s_res = cli.search(q_text, top_k=5)
            hits = list(s_res.get("domestic_hits") or [])
            matched = next(
                (
                    h
                    for h in hits
                    if h["doc_id"] == expected_doc_id
                    and any(t in (h.get("body_text") or "") for t in expected_terms)
                ),
                None,
            )
            hit_ok = matched is not None
            if hit_ok:
                recall_hits_ok += 1
                link = urlparse(str(matched["reader_deeplink_url"]))
                assert link.path == "/workbench/reader"
                anchor_vals = parse_qs(link.query).get("anchor_uri") or []
                assert anchor_vals and anchor_vals[0] == matched["anchor_uri"]

                reader_res = cli.api("GET", "/reader/clause", params={"anchor_uri": anchor_vals[0]})
                assert reader_res["status"] == "OK" and reader_res["clause"]["clause_id"] == matched["clause_id"]
                deeplinks_ok += 1

            verified_queries.append(
                {
                    "query": q_text,
                    "expected_doc_id": expected_doc_id,
                    "matched": hit_ok,
                    "matched_clause": matched["clause_path"] if matched else None,
                }
            )

        # Verify HTTP Range 206 Partial Content streaming on raw PDFs for all 3 ingested real PDFs
        range_results: list[dict[str, Any]] = []
        for doc in (clean_doc, scanned_doc, repealed_doc):
            r206 = cli.raw(
                "GET",
                f"/api/v1/reader/raw-pdf/{doc['doc_id']}",
                headers={"Range": "bytes=0-1023"},
            )
            ok_206 = (
                r206.status_code == 206
                and r206.headers.get("content-type") == "application/pdf"
                and r206.headers.get("content-range", "").startswith("bytes 0-1023/")
                and r206.content.startswith(b"%PDF")
                and len(r206.content) == 1024
            )
            if not ok_206:
                range_206_ok = False
            range_results.append(
                {
                    "doc_id": doc["doc_id"],
                    "status_code": r206.status_code,
                    "content_range": r206.headers.get("content-range", ""),
                    "bytes_returned": len(r206.content),
                    "ok": ok_206,
                }
            )

    final_vram_mb = query_compliancerag_all_gpu_vram_residual_mb()
    gates = {
        "batch_ingest_completed_zero_fail": job["job_status"] == "COMPLETED" and job["failed_files"] == 0,
        "vector_normal_figures_zero_false_alerts": len(clean_alerts) == 0,
        "anomaly_crop_png_and_overlays_valid": len(checked_alerts) == 2,
        "clause_and_table_recall_all_hit": recall_hits_ok == len(recall_specs),
        "reader_deeplinks_all_valid": deeplinks_ok == len(recall_specs),
        "raw_pdf_range_206_supported": range_206_ok,
        "post_exit_gpu_vram_zero_mb": post_batch_vram_mb == 0.0 and final_vram_mb == 0.0,
    }
    return {
        "module": "A_real_pdf_and_rag_ocr",
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "ingest_elapsed_s": ingest_elapsed_s,
        "pdfs_tested": [VECTOR_FIG_PDF, SCANNED_CHEM_PDF, REPEALED_COMPLEX_PDF],
        "peak_gpu_memory_mb": float(job.get("peak_gpu_memory_mb") or 0.0),
        "post_batch_gpu_vram_mb": post_batch_vram_mb,
        "final_gpu_vram_mb": final_vram_mb,
        "vector_pdf_false_alerts": len(clean_alerts),
        "anomaly_alerts_total": len(scanned_alerts) + len(repealed_alerts),
        "checked_alerts": checked_alerts,
        "verified_queries": verified_queries,
        "range_206_checks": range_results,
        "gates": gates,
        "passed": all(gates.values()),
    }
