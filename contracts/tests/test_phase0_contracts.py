# SPDX-License-Identifier: MIT
"""Phase 0 contract & upstream omega-ir / RAG-Retrieval compatibility verification tests."""

from __future__ import annotations

import pathlib
import sqlite3

import pytest

from contracts.api.mcp_tools_stub import UniversalComplianceMcpTools
from contracts.py.enums import DocRole, GenreAdapterId, ValidityStatus
from contracts.py.models import (
    CanonicalClauseCard,
    DocumentMetaRecord,
    SearchProbeChunk,
)

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCHEMA_KB = (ROOT / "contracts" / "sql" / "schema_kb.sql").read_text(encoding="utf-8")
SCHEMA_EPHEMERAL = (ROOT / "contracts" / "sql" / "schema_ephemeral.sql").read_text(encoding="utf-8")


def test_kb_schema_privacy_and_dual_layer_constraints() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_KB)

    # Privacy invariant: CORP_ACTIVE_RULE without enterprise_id MUST fail SQLite CHECK
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO documents (doc_id, title, file_sha256, updated_at, doc_role, enterprise_id) "
            "VALUES ('doc_bad', '无主家规', 'a1b2c3d4', 1700000000, 'CORP_ACTIVE_RULE', NULL)"
        )

    # Enterprise private note without enterprise_id MUST fail SQLite CHECK
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO bookmark_notes (note_id, scope_type, enterprise_id, note_content) "
            "VALUES ('n_bad', 'ENTERPRISE_PRIVATE', NULL, 'leak')"
        )

    # Dual-layer card (clauses) -> probe (search_probes + probes_fts_trigram) roundtrip
    conn.execute(
        "INSERT INTO enterprises (enterprise_id, enterprise_name, region_code, is_active, updated_at) "
        "VALUES ('ent_1', '测试企业A', '320571', 1, 1700000000)"
    )
    conn.execute(
        "INSERT INTO documents (doc_id, norm_std_code, title, file_sha256, updated_at, doc_role, "
        "enterprise_id, genre_adapter) VALUES ('doc_sds_hf', 'SDS_HF_2026', '氢氟酸安全技术说明书', "
        "'sha256_hf_0001', 1700000000, 'EXTERNAL_NORM', NULL, 'SDS_16SEC')"
    )
    uri = 'omega://L5/SDS_HF_2026@v1#sec_08?loc=pdf_bbox:{"bbox":[0.1,0.2,0.9,0.5],"page":4,"rot":0}'
    conn.execute(
        "INSERT INTO clauses (clause_id, doc_id, anchor_uri, clause_path, body_text, normative_digest, "
        "validity_status, meta_hash) VALUES ('doc_sds_hf::sec_08', 'doc_sds_hf', ?, 'sec_08', "
        "'第8部分 接触控制：最高容许浓度 MAC 2 mg/m3', 'digest_01', 'ACTIVE', 'meta_01')",
        (uri,),
    )
    conn.execute(
        "INSERT INTO search_probes (chunk_id, clause_id, chunk_kind, doc_id, norm_std_code, clause_path, "
        "anchor_uri, text_clean, normative_digest) VALUES ('doc_sds_hf::sec_08::p1', 'doc_sds_hf::sec_08', "
        "'sds_section_prop', 'doc_sds_hf', 'SDS_HF_2026', 'sec_08', ?, "
        "'[氢氟酸 | CAS:7664-39-3 | 第8部分] 最高容许浓度 MAC 2 mg/m3', 'digest_01')",
        (uri,),
    )
    conn.execute(
        "INSERT INTO probes_fts_trigram (chunk_id, clause_id, doc_id, norm_std_code, clause_path, text_clean) "
        "VALUES ('doc_sds_hf::sec_08::p1', 'doc_sds_hf::sec_08', 'doc_sds_hf', 'SDS_HF_2026', 'sec_08', "
        "'[氢氟酸 | CAS:7664-39-3 | 第8部分] 最高容许浓度 MAC 2 mg/m3')"
    )
    hit_rows = conn.execute(
        'SELECT clause_id FROM probes_fts_trigram WHERE probes_fts_trigram MATCH \'"7664-39-3"\''
    ).fetchall()
    assert hit_rows == [("doc_sds_hf::sec_08",)]
    conn.close()


def test_ephemeral_schema_and_mcp_readonly_invariant() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_EPHEMERAL)
    conn.close()

    tool_methods = [m for m in dir(UniversalComplianceMcpTools) if not m.startswith("_")]
    assert set(tool_methods) == {
        "get_active_enterprise_context",
        "search_compliance_kb",
        "stage_ephemeral_audit_doc",
        "get_ephemeral_audit_slices",
        "update_ephemeral_audit_ledger",
        "verify_output_citations",
    }
    # Zero permanent KB ingestion/delete/hotfix methods exposed on MCP surface
    for forbidden in ("ingest", "delete_kb", "hotfix", "override", "upsert_doc"):
        assert not any(forbidden in m for m in tool_methods)


def test_live_omega_ir_and_rag_retrieval_compatibility() -> None:
    omega_ir = pytest.importorskip("omega_ir")
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_KB)

    # Verify omega_ir additive schema check & canonical batch upsert work directly on ComplianceRAG schema_kb.sql
    omega_ir.ensure_canonical_sqlite_schema(conn)
    doc = omega_ir.DocumentRecord(
        doc_id="doc_gb30871_2022",
        corpus_layer="L2",
        norm_std_code="GB 30871-2022",
        title="危险化学品企业特殊作业安全规范",
        version_tag="2022",
        file_sha256="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    clause = omega_ir.ClauseNode(
        clause_id="doc_gb30871_2022::cl_5_2_1",
        doc_id=doc.doc_id,
        corpus_layer="L2",
        norm_std_code=doc.norm_std_code,
        version_tag="2022",
        clause_path="5.2.1",
        body_text="5.2.1 特级、一级动火安全作业票有效期不应超过 8 h。",
        is_mandatory_bold=True,
        locator_type="pdf_bbox",
        locator={"page": 12, "bbox": [0.1, 0.2, 0.85, 0.28], "rot": 0},
    )
    batch = omega_ir.CanonicalIRBatch(
        document=doc,
        clauses=[clause],
        alerts=[
            omega_ir.QualityAlert(
                alert_id="al_gb30871_p12",
                reason="BLURRY_NUMBER_OR_SYMBOL",
                suspect_text="8 h",
                confidence_score=0.41,
                page_no=12,
                bbox=[0.6, 0.2, 0.7, 0.25],
            )
        ],
    )
    omega_ir.upsert_canonical_batch_to_sqlite(conn, batch)

    row = conn.execute(
        "SELECT doc_role, genre_adapter, validity_status FROM documents d "
        "JOIN clauses c ON d.doc_id = c.doc_id WHERE d.doc_id = ?",
        (doc.doc_id,),
    ).fetchone()
    assert row == (DocRole.EXTERNAL_NORM.value, GenreAdapterId.GENERIC_FALLBACK.value, ValidityStatus.ACTIVE.value)

    alert_row = conn.execute("SELECT review_status FROM quality_alerts WHERE alert_id = 'al_gb30871_p12'").fetchone()
    assert alert_row == ("PENDING",)

    # Verify lossless Pydantic conversion between omega_ir models and ComplianceRAG models
    card = CanonicalClauseCard.model_validate(clause.model_dump())
    assert card.anchor_uri == clause.anchor_uri
    assert card.normative_digest == clause.normative_digest
    probe = SearchProbeChunk(
        chunk_id=f"{card.clause_id}::p0",
        clause_id=card.clause_id,
        doc_id=card.doc_id,
        norm_std_code=card.norm_std_code,
        clause_path=card.clause_path,
        anchor_uri=card.anchor_uri,
        text_clean=f"[{doc.title}] {card.body_text}",
        normative_digest=card.normative_digest,
    )
    assert DocumentMetaRecord.model_validate(doc.model_dump()).norm_std_code == "GB308712022"
    assert probe.status == "ACTIVE"

    # If rag_retrieval is importable in venv, verify SQLite schema & IndexedChunk 1-to-1 compatibility
    try:
        from rag_retrieval.models import IndexedChunk
        from rag_retrieval.sqlite_index import (
            ensure_patch_vault_schema,
            ensure_retrieval_sqlite_schema,
        )

        ensure_retrieval_sqlite_schema(conn)
        ensure_patch_vault_schema(conn)
        ic = IndexedChunk.model_validate(probe.model_dump())
        assert ic.chunk_id == probe.chunk_id and ic.anchor_uri == probe.anchor_uri
    except ImportError:
        pass
    conn.close()


def test_fastapi_mock_server_and_openapi_contract() -> None:
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from contracts.api.mock_server import MockWorkbenchGateway, build_workbench_router

    test_app = FastAPI()
    test_app.include_router(build_workbench_router(MockWorkbenchGateway()))
    c = TestClient(test_app)

    # Privacy guard: CORP_ACTIVE_RULE without enterprise_id rejected (400 or 422)
    r_bad = c.post(
        "/api/v1/ingest/batch",
        json={"folder_or_file_paths": ["a.pdf"], "doc_role": "CORP_ACTIVE_RULE", "enterprise_id": None},
    )
    assert r_bad.status_code in (400, 422)

    # Valid batch ingest + status check
    r_ok = c.post(
        "/api/v1/ingest/batch",
        json={"folder_or_file_paths": ["gb.pdf"], "doc_role": "EXTERNAL_NORM"},
    )
    assert r_ok.status_code == 200
    assert c.get(f"/api/v1/ingest/jobs/{r_ok.json()['job_id']}").status_code == 200

    # OCR review queue + resolve
    alerts = c.get("/api/v1/ocr-review/queue").json()
    assert len(alerts) == 1 and alerts[0]["alert_id"] == "alert-01"
    assert c.get("/api/v1/ocr-review/alert-01/reconstruct").status_code == 200
    assert c.post("/api/v1/ocr-review/alert-01/resolve?action=FIXED").status_code == 200

    # Reader lookup -> hotfix -> delete doc -> SOURCE_REMOVED_BY_USER
    cid = "doc_gb50016_2014::cl_3_4_1"
    r_cl = c.get("/api/v1/reader/clause", params={"clause_id": cid})
    assert r_cl.status_code == 200 and r_cl.json()["status"] == "OK"
    anchor = r_cl.json()["clause"]["anchor_uri"]
    r_hf = c.post(
        "/api/v1/reader/hotfix",
        json={"clause_id": cid, "anchor_uri": anchor, "patched_text": "修正后的条文正文"},
    )
    assert r_hf.status_code == 200
    assert c.get("/api/v1/reader/clause", params={"clause_id": cid}).json()["clause"]["body_text"] == "修正后的条文正文"

    assert c.delete("/api/v1/docs/doc_gb50016_2014").status_code == 200
    r_removed = c.get("/api/v1/reader/clause", params={"clause_id": cid})
    assert r_removed.status_code == 200 and r_removed.json()["status"] == "SOURCE_REMOVED_BY_USER"

    # Backup export + restore (raw zip & multipart) + sandbox status/purge + host pick-paths + v2.2 new routes
    r_zip = c.post("/api/v1/backup/export?scope=PERSONAL_GENERAL_ONLY")
    assert r_zip.status_code == 200 and r_zip.headers["content-type"] == "application/zip"
    r_res = c.post("/api/v1/backup/restore", content=r_zip.content, headers={"content-type": "application/zip"})
    assert r_res.status_code == 200 and r_res.json()["restored"] is True
    r_res_mp = c.post(
        "/api/v1/backup/restore",
        files={"file": ("backup.zip", r_zip.content, "application/zip")},
    )
    assert r_res_mp.status_code == 200 and r_res_mp.json()["restored"] is True

    assert c.get("/api/v1/ocr-review/alert-01/crop.png").headers["content-type"] == "image/png"
    assert c.get("/api/v1/reader/artifacts/doc_gb50016_2014::cl_3_4_1::fig_0").status_code == 200
    assert c.get("/api/v1/reader/artifacts/missing_art").status_code == 404
    assert c.patch("/api/v1/docs/doc_corp_hotwork", json={"is_enabled": False}).json()["is_enabled"] is False
    assert c.patch(f"/api/v1/clauses/{cid}/mute", json={"is_muted": True}).json()["is_muted"] is True
    assert c.post("/api/v1/host/pick-paths", json={"mode": "folder"}).json()["supported"] is False
    assert c.get("/api/v1/sandbox/status").json()["ttl_seconds"] == 86400
    assert c.post("/api/v1/sandbox/purge").status_code == 200
