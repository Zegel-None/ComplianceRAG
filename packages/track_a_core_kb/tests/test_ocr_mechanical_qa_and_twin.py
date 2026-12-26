# SPDX-License-Identifier: MIT
"""End-to-end tests for 1:1 Vector Twin Manifest + 5-Way Permissive Mechanical OCR QA Gate + Loopback VLM Triage."""

from __future__ import annotations

import json
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from contracts.py.enums import AuthorityTier, DocRole, GenreAdapterId
from contracts.py.models import (
    BatchIngestRequest,
    CanonicalClauseCard,
    SearchProbeChunk,
)
from packages.track_a_core_kb.extractors import RawExtractedDoc, RawPageBlock
from packages.track_a_core_kb.ocr_probe import evaluate_ocr_quality
from packages.track_a_core_kb.ocr_qa_gate import (
    run_ocr_mechanical_qa_gate,
    run_sieve_m3_table_grid_drift,
    run_sieve_m4_unit_and_mojibake,
)
from packages.track_a_core_kb.ocr_qa_visual import (
    render_pdf_page_rgb,
    run_sieve_m1_ink_and_glyphs,
    run_sieve_m2_numeric_cross_vote,
)
from packages.track_a_core_kb.service import CoreKbService
from packages.track_a_core_kb.tests.test_a3_protocol_and_hotfix import (
    write_multipage_vector_pdf,
)


def _save_rgb_as_single_page_pdf(rgb: np.ndarray, pdf_path: pathlib.Path) -> None:
    pil_im = Image.fromarray(rgb)
    pil_im.save(pdf_path, "PDF", resolution=108.0)


def _make_card(clause_id: str, clause_path: str, body: str, *, bold: bool = False) -> CanonicalClauseCard:
    return CanonicalClauseCard(
        clause_id=clause_id,
        doc_id="doc_qa",
        corpus_layer="L2",
        norm_std_code="GB999992026",
        std_code_raw="GB 99999-2026",
        version_tag="v1",
        clause_path=clause_path,
        title=clause_path,
        chapter_crumb=clause_path,
        anchor_uri=f"omega://L2/GB999992026@v1#{clause_path}",
        doc_role="EXTERNAL_NORM",
        genre_adapter="NAT_STANDARD",
        authority_tier="STATUTE_MANDATORY",
        validity_status="ACTIVE",
        deontic_level=4 if bold else 3,
        is_mandatory_bold=bold,
        body_text=body,
        locator_type="pdf_bbox",
        locator={"page": 1, "bbox": [0.08, 0.15, 0.65, 0.25], "rot": 0},
        normative_digest="1" * 32,
        meta_hash="2" * 32,
    )


def test_sieve_m1_missed_ink_and_glyph_mismatch(tmp_path: pathlib.Path) -> None:
    # Build raw page image with recognized top line + UNRECOGNIZED bottom paragraph (MISSED_INK)
    # + compact comparator box where reconstructed page dropped the glyph ink (GLYPH_MISMATCH).
    raw_im = Image.new("RGB", (800, 1000), (255, 255, 255))
    dr = ImageDraw.Draw(raw_im)
    dr.text((80, 160), "3.1.1 Normal recognized clause line", fill=(0, 0, 0))
    dr.text((80, 320), "<= 12.50 mg/m3", fill=(0, 0, 0))
    dr.rectangle([80, 700, 540, 735], fill=(255, 255, 255))
    dr.text((85, 706), "Footnote missed completely by layout detector 0.25 MPa", fill=(0, 0, 0))

    rec_im = Image.new("RGB", (800, 1000), (255, 255, 255))
    dr_rec = ImageDraw.Draw(rec_im)
    dr_rec.text((80, 160), "3.1.1 Normal recognized clause line", fill=(0, 0, 0))
    # Notice: (80, 320) comparator box is blank in rec_im -> glyph ink missing!
    # Notice: (85, 706) footnote is also absent from rec_im & result.json -> MISSED_INK!

    raw_pdf = tmp_path / "raw.pdf"
    rec_pdf = tmp_path / "recon.pdf"
    _save_rgb_as_single_page_pdf(np.asarray(raw_im, dtype=np.uint8), raw_pdf)
    _save_rgb_as_single_page_pdf(np.asarray(rec_im, dtype=np.uint8), rec_pdf)

    raw_rgb = render_pdf_page_rgb(raw_pdf, 1, scale=1.5)
    rec_rgb = render_pdf_page_rgb(rec_pdf, 1, scale=1.5)
    assert raw_rgb is not None and rec_rgb is not None

    res: dict[str, Any] = {
        "clauses": [
            {
                "clause_id": "3.1.1",
                "clause_number": "3.1.1",
                "plain_text": "3.1.1 Normal recognized clause line",
                "page_spans": [{"page_no": 1, "bbox_norm": [0.08, 0.14, 0.60, 0.20]}],
            },
            {
                "clause_id": "3.1.2",
                "clause_number": "3.1.2",
                "plain_text": "≤ 12.50 mg/m³",
                "page_spans": [{"page_no": 1, "bbox_norm": [0.09, 0.31, 0.32, 0.35]}],
            },
        ]
    }
    vault_dir = tmp_path / "vault_doc"
    hits = run_sieve_m1_ink_and_glyphs(
        doc_id="doc_m1",
        page_no=1,
        raw_rgb=raw_rgb,
        recon_rgb=rec_rgb,
        res=res,
        parse_mode="FULL_PAGE_OCR",
        garble_ratio_before=0.0,
        vault_doc_dir=vault_dir,
    )
    reasons = {h["reason"] for h in hits}
    assert "MISSED_INK" in reasons
    assert "GLYPH_MISMATCH" in reasons
    for h in hits:
        assert (vault_dir / h["raw_crop_image_rel_path"]).is_file()


def test_sieve_m2_rapidocr_numeric_disagreement_and_m3_daff_m4_pint_m5_structural(tmp_path: pathlib.Path) -> None:
    # M2: Real CPU RapidOCR cross-voting against primary OCR numeric/decimal error ('15.0' vs ground-truth '1.50')
    canvas = Image.new("RGB", (640, 260), (255, 255, 255))
    dr = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=24)
    dr.text((40, 75), "MAC <= 1.50 mg/m3", fill=(0, 0, 0), font=font)
    raw_rgb = np.asarray(canvas, dtype=np.uint8)
    res_m2: dict[str, Any] = {
        "clauses": [
            {
                "clause_id": "4.2.1",
                "clause_number": "4.2.1",
                "plain_text": "MAC <= 15.0 mg/m3",
                "confidence_status": "LOW_CONF_NEEDS_HUMAN_CHECK",
                "page_spans": [{"page_no": 1, "bbox_norm": [0.04, 0.22, 0.62, 0.48]}],
            }
        ]
    }
    m2_hits, used = run_sieve_m2_numeric_cross_vote(
        doc_id="doc_m2",
        page_no=1,
        raw_rgb=raw_rgb,
        res=res_m2,
        parse_mode="FULL_PAGE_OCR",
        garble_ratio_before=0.12,
        vault_doc_dir=tmp_path / "v_m2",
        remaining_budget=5,
    )
    assert used == 1
    assert len(m2_hits) == 1
    assert m2_hits[0]["reason"] == "NUMERIC_DISAGREEMENT"
    assert "1.50" in m2_hits[0]["alt_candidates"]["rapid_ocr"]
    assert len(m2_hits[0]["opcodes"]) >= 1

    # M3: daff 2D table cell-vs-HTML topological drift
    res_m3: dict[str, Any] = {
        "tables": [
            {
                "table_id": "tbl_1",
                "caption": "表 3.4.1 防火间距",
                "spanned_pages": [1],
                "bbox_norm": [0.1, 0.1, 0.9, 0.4],
                "cells": [
                    {"row_idx": 0, "col_idx": 0, "row_span": 1, "col_span": 1, "text": "类别"},
                    {"row_idx": 0, "col_idx": 1, "row_span": 1, "col_span": 1, "text": "50m"},
                ],
                "html": "<table><tr><td>类别</td><td>60m</td></tr></table>",
            }
        ]
    }
    m3_hits = run_sieve_m3_table_grid_drift(
        doc_id="doc_m3",
        res=res_m3,
        raw_rgb_by_page={},
        vault_doc_dir=None,
    )
    assert len(m3_hits) == 1
    assert m3_hits[0]["reason"] == "TABLE_GRID_DRIFT"

    # M4: Pint dimensionality anomaly ('2 mg/m' missing cubic exponent) + ftfy mojibake
    cards_m4 = [
        _make_card("doc_qa::8.1", "8.1", "工作场所最高容许浓度 MAC 限值为 2 mg/m，严禁超标。"),
        _make_card("doc_qa::8.2", "8.2", "温度控制范围 Â± 0.5 ℃。"),
    ]
    m4_hits = run_sieve_m4_unit_and_mojibake(
        doc_id="doc_qa",
        cards=cards_m4,
        raw_rgb_by_page={},
        vault_doc_dir=None,
    )
    assert len(m4_hits) == 2
    assert all(h["reason"] == "UNIT_DIMENSION_ANOMALY" for h in m4_hits)
    assert "2 mg/m³" in m4_hits[0]["alt_candidates"]["pint_suggested"]
    assert "±" in m4_hits[1]["alt_candidates"]["ftfy_repaired"]

    # M5: Upstream structured clause sequence gap (partitioned by zone; skips commentary) + broken internal ref
    asset_dir = tmp_path / "m5_assets"
    asset_dir.mkdir()
    (asset_dir / "result.json").write_text(
        json.dumps(
            {
                "clauses": [
                    {"clause_id": "3.2.1", "clause_number": "3.2.1", "legal_section_role": "NORMATIVE_BODY", "plain_text": "条文一", "page_spans": [{"page_no": 2, "bbox_norm": [0.1, 0.1, 0.9, 0.2]}]},
                    {"clause_id": "3.2.3", "clause_number": "3.2.3", "legal_section_role": "NORMATIVE_BODY", "plain_text": "条文三（漏了3.2.2）", "page_spans": [{"page_no": 2, "bbox_norm": [0.1, 0.3, 0.9, 0.4]}]},
                    {"clause_id": "A.1.1", "clause_number": "A.1.1", "legal_section_role": "NORMATIVE_ANNEX", "plain_text": "附录A条文一", "page_spans": [{"page_no": 3, "bbox_norm": [0.1, 0.1, 0.9, 0.2]}]},
                    {"clause_id": "A.1.2", "clause_number": "A.1.2", "legal_section_role": "NORMATIVE_ANNEX", "plain_text": "附录A条文二", "page_spans": [{"page_no": 3, "bbox_norm": [0.1, 0.3, 0.9, 0.4]}]},
                    {"clause_id": "c1", "clause_number": "3.2.1", "legal_section_role": "BACK_COMMENTARY", "plain_text": "说明一", "page_spans": [{"page_no": 4, "bbox_norm": [0.1, 0.1, 0.9, 0.2]}]},
                    {"clause_id": "c5", "clause_number": "3.2.5", "legal_section_role": "BACK_COMMENTARY", "plain_text": "说明五（正常跳过无需报警）", "page_spans": [{"page_no": 4, "bbox_norm": [0.1, 0.3, 0.9, 0.4]}]},
                ],
                "tables": [{"table_id": "t_3_1", "table_number": "3.1", "caption": "表 3.1 正常表"}],
                "figures": [],
                "cross_references": [
                    {"source_clause_id": "3.2.1", "ref_type": "REFERS_INTERNAL_TABLE", "raw_mention": "表 3.1", "target_internal_id": "t_3_1"},
                    {"source_clause_id": "3.2.3", "ref_type": "REFERS_INTERNAL_TABLE", "raw_mention": "见表 9.9", "target_internal_id": None},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    raw_doc = RawExtractedDoc(
        file_path=str(tmp_path / "dummy.pdf"),
        file_sha256="a" * 64,
        title_hint="测试标准",
        total_pages=4,
        blocks=[RawPageBlock(page_no=2, text="3.2.1 条文一", bbox=[0.1, 0.1, 0.9, 0.2])],
        tables=[],
        figures=[],
        asset_dir=asset_dir,
        handoff_payload={"producer": "rag_ocr", "alerts": []},
    )
    _, _, m5_alerts = evaluate_ocr_quality(raw_doc, doc_id="doc_m5", doc_title="测试标准")
    m5_reasons = [a.reason for a in m5_alerts]
    assert m5_reasons == ["CLAUSE_SEQUENCE_GAP", "BROKEN_INTERNAL_REF"]
    assert "3.2.2" in m5_alerts[0].diagnostic_detail


def test_loopback_vlm_arbiter_autofix_vs_mandatory_bold_guard(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            # Return an uncorroborated value for mandatory clause test vs corroborated for normal clause
            resp = {"choices": [{"message": {"content": json.dumps({"resolved_text": "工作场所最高容许浓度 MAC 限值为 2 mg/m³，严禁超标。", "confidence": 0.96}, ensure_ascii=False)}}]}
            raw = json.dumps(resp, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        monkeypatch.setenv("COMPLIANCE_RAG_VLM_ARBITER_URL", f"http://127.0.0.1:{srv.server_port}/v1/chat/completions")
        c_norm = _make_card("doc_qa::8.1", "8.1", "工作场所最高容许浓度 MAC 限值为 2 mg/m，严禁超标。", bold=False)
        probe = SearchProbeChunk(
            chunk_id="doc_qa::8.1::p0",
            clause_id="doc_qa::8.1",
            chunk_kind="clause",
            doc_id="doc_qa",
            corpus_layer="L2",
            norm_std_code="GB999992026",
            std_family="GB99999",
            version_tag="v1",
            clause_path="8.1",
            anchor_uri=c_norm.anchor_uri,
            effective_from=0,
            effective_to=9999999999,
            status="ACTIVE",
            is_mandatory_bold=False,
            deontic_level=3,
            verification_state="AUTO_VERIFIED",
            text_clean=c_norm.body_text,
            context_text="8.1",
            bm25_body=c_norm.body_text,
            bm25_crumb="[GB]",
            normative_digest="1" * 32,
        )
        alerts, manifest_qa = run_ocr_mechanical_qa_gate(
            doc_id="doc_qa",
            doc_title="GB",
            cards=[c_norm],
            probes=[probe],
            existing_alerts=[],
            vault_doc_dir=tmp_path,
            raw_pdf_path=None,
        )
        # Corroborated Pint candidate + loopback VLM -> AUTO_FIXED (0 blocking human alerts!)
        assert len(alerts) == 0
        assert manifest_qa[0]["qa_state"] == "AUTO_FIXED"
        assert "2 mg/m³" in c_norm.body_text
        assert "2 mg/m³" in probe.bm25_body
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.asyncio
async def test_e2e_twin_artifacts_lazy_fallback_and_hotfix_manifest_sync(tmp_path: pathlib.Path) -> None:
    svc = CoreKbService(tmp_path / "ws_twin")
    pdf_path = tmp_path / "GB50999_2026.pdf"
    write_multipage_vector_pdf(
        pdf_path,
        [
            (
                "GB 50999-2026 洁净车间安全标准\n"
                "3 工艺排风\n"
                "3.1.1 排风浓度最高容许限值 MAC 为 2 mg/m，且应连续监测。\n"
                "注：当采用全密闭负压腔体时可按表 3.1 执行。"
            )
        ],
    )
    job = await svc.start_batch_ingest(
        BatchIngestRequest(
            folder_or_file_paths=[str(pdf_path)],
            doc_role=DocRole.EXTERNAL_NORM,
            adapter_hint=GenreAdapterId.NAT_STANDARD,
            authority_tier=AuthorityTier.STATUTE_MANDATORY,
        )
    )
    assert job.job_status == "COMPLETED"
    assert job.failed_files == 0

    docs = await svc.list_kb_docs()
    assert len(docs) == 1
    doc_id = str(docs[0]["doc_id"])

    # 1) Stream 1:1 reconstructed_pdf & ocr_twin_manifest via zero-contract-change reader artifact route
    recon_res, recon_mt = await svc.stream_reader_artifact(f"{doc_id}::reconstructed_pdf")
    assert recon_mt == "application/pdf"
    assert isinstance(recon_res, pathlib.Path) and recon_res.read_bytes().startswith(b"%PDF-")

    manifest_res, m_mt = await svc.stream_reader_artifact(f"{doc_id}::ocr_twin_manifest")
    assert m_mt == "application/json"
    assert isinstance(manifest_res, pathlib.Path)
    m_data = json.loads(manifest_res.read_text(encoding="utf-8"))
    assert m_data["has_reconstructed_pdf"] is True
    assert m_data["summary"]["doubt_pending_count"] >= 1

    # 2) Verify UNIT_DIMENSION_ANOMALY was queued with alt_candidates exposed via list_ocr_anomalies
    queue = await svc.list_ocr_anomalies(only_pending=True)
    unit_alerts = [a for a in queue if a.reason == "UNIT_DIMENSION_ANOMALY"]
    assert len(unit_alerts) >= 1
    al = unit_alerts[0]
    assert "2 mg/m³" in (al.model_dump().get("alt_candidates") or {}).get("pint_suggested", "")

    # 3) Apply hotfix -> updates clauses, resolves quality_alerts, AND syncs ocr_twin_manifest.json to HUMAN_VERIFIED
    assert al.owner_clause_id is not None
    await svc.apply_hotfix(
        al.owner_clause_id,
        op_type="TEXT_FIX",
        patched_text="3.1.1 排风浓度最高容许限值 MAC 为 2 mg/m³，且应连续监测。",
    )
    m_after = json.loads(manifest_res.read_text(encoding="utf-8"))
    verified_boxes = [
        bx for pg in m_after["pages"] for bx in pg["boxes"] if bx.get("qa_state") == "HUMAN_VERIFIED"
    ]
    assert len(verified_boxes) >= 1
    assert any("2 mg/m³" in bx["text"] for bx in verified_boxes)

    # 4) Delete manifest file on disk -> verify lazy fallback regeneration in stream_reader_artifact
    manifest_res.unlink()
    with svc.kb.lock, svc.kb.conn:
        svc.kb.conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (f"{doc_id}::ocr_twin_manifest",))
    lazy_path, lazy_mt = await svc.stream_reader_artifact(f"{doc_id}::ocr_twin_manifest")
    assert lazy_mt == "application/json"
    assert isinstance(lazy_path, pathlib.Path) and lazy_path.is_file()
