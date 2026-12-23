# SPDX-License-Identifier: MIT
"""Stage 1 contracts v2.2 end-to-end verification tests:
- Legacy v2.1 SQLite schema additive migration (documents.is_enabled, clauses.is_muted, citations.dst_clause_path)
- PATCH /api/v1/docs/{doc_id} document enable/disable toggle filtering search recall
- PATCH /api/v1/clauses/{clause_id}/mute single-clause noise mute filtering search recall
- BatchIngestRequest.replace_doc_id single-file guard (400), old ACTIVE -> SUPERSEDED, bookmark yellow lamp + ack_change_alert clear
- GET /api/v1/ocr-review/{alert_id}/reconstruct strongly typed overlays + crop_image_url & GET .../crop.png
- GET /api/v1/reader/artifacts/{artifact_id} streaming PDF figure PNG & HTML preview + 404 + traversal guard
- GET /api/v1/sandbox/status live session/doc/slice counters & nearest_expire_ts
- POST /api/v1/backup/restore supporting both raw application/zip and multipart/form-data file upload
- POST /api/v1/host/pick-paths safe headless/test fallback
"""

from __future__ import annotations

import pathlib
import sqlite3
import time

from _support import ComplianceRagClient, make_gb50016_pdf

from packages.integration_server import IntegrationSettings
from packages.track_a_core_kb.sqlite_kb import SqliteKbStore


def test_legacy_v21_sqlite_migration_adds_v22_columns(tmp_path: pathlib.Path) -> None:
    db_file = tmp_path / "legacy_v21_kb.db"
    raw_conn = sqlite3.connect(str(db_file))
    # Simulate a pre-v2.2 database lacking `documents.is_enabled`, `clauses.is_muted`, and NOT NULL `citations.dst_clause_path`
    raw_conn.executescript(
        """
        CREATE TABLE documents (
            doc_id TEXT PRIMARY KEY,
            corpus_layer TEXT NOT NULL DEFAULT 'L2',
            norm_std_code TEXT NOT NULL DEFAULT 'UNKNOWN_STD',
            title TEXT NOT NULL,
            version_tag TEXT NOT NULL DEFAULT 'v1',
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            effective_from INTEGER DEFAULT 0,
            effective_to INTEGER DEFAULT 9999999999,
            file_sha256 TEXT NOT NULL,
            source_tier TEXT NOT NULL DEFAULT 'LOCAL_CONTROLLED',
            canonical_url TEXT,
            updated_at INTEGER NOT NULL,
            extensions_json TEXT NOT NULL DEFAULT '{}',
            std_code_raw TEXT NOT NULL DEFAULT '',
            doc_role TEXT NOT NULL DEFAULT 'EXTERNAL_NORM',
            enterprise_id TEXT,
            genre_adapter TEXT NOT NULL DEFAULT 'GENERIC_FALLBACK',
            doc_subject_meta_json TEXT NOT NULL DEFAULT '{}',
            authority_tier TEXT NOT NULL DEFAULT 'TECH_RECOMMENDED',
            language TEXT NOT NULL DEFAULT 'zh',
            region_code TEXT NOT NULL DEFAULT 'CN',
            source_file_path TEXT NOT NULL DEFAULT '',
            ocr_quality_score REAL NOT NULL DEFAULT 1.0,
            ingest_quality_flag TEXT NOT NULL DEFAULT 'AUTO_PASSED'
        );
        INSERT INTO documents (doc_id, title, file_sha256, updated_at)
        VALUES ('doc_old', '旧版存量文档', 'sha_old', 1700000000);

        CREATE TABLE clauses (
            clause_id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
            anchor_uri TEXT NOT NULL UNIQUE,
            clause_path TEXT NOT NULL,
            parent_clause_id TEXT,
            title TEXT,
            body_text TEXT NOT NULL,
            deontic_level INTEGER NOT NULL DEFAULT 0,
            is_mandatory_bold INTEGER NOT NULL DEFAULT 0,
            locator_type TEXT NOT NULL DEFAULT 'pdf_bbox',
            locator_json TEXT NOT NULL DEFAULT '{}',
            normative_digest TEXT NOT NULL,
            verification_state TEXT NOT NULL DEFAULT 'AUTO_PARSED',
            node_kind TEXT NOT NULL DEFAULT 'clause',
            rich_content TEXT,
            extensions_json TEXT NOT NULL DEFAULT '{}',
            chapter_crumb TEXT NOT NULL DEFAULT '',
            validity_status TEXT NOT NULL DEFAULT 'ACTIVE',
            effective_from INTEGER DEFAULT 0,
            effective_to INTEGER DEFAULT 9999999999,
            replaced_by_anchor_uri TEXT,
            status_note TEXT NOT NULL DEFAULT '',
            explanation_text TEXT NOT NULL DEFAULT '',
            meta_hash TEXT NOT NULL DEFAULT ''
        );
        INSERT INTO clauses (clause_id, doc_id, anchor_uri, clause_path, body_text, normative_digest)
        VALUES ('doc_old::1.1', 'doc_old', 'omega://L2/OLD@v1#1.1', '1.1', '旧条款正文', 'dig_1');

        CREATE TABLE citations (
            src_clause_id TEXT NOT NULL,
            dst_norm_code TEXT NOT NULL,
            dst_clause_path TEXT,
            edge_type TEXT NOT NULL,
            extensions_json TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY (src_clause_id, dst_norm_code, dst_clause_path, edge_type)
        ) WITHOUT ROWID;
        INSERT INTO citations (src_clause_id, dst_norm_code, dst_clause_path, edge_type)
        VALUES ('doc_old::1.1', 'GB50016', '3.4.1', 'CROSS_REF');
        """
    )
    raw_conn.close()

    store = SqliteKbStore(db_file)
    try:
        d_row = store.conn.execute("SELECT is_enabled FROM documents WHERE doc_id = 'doc_old'").fetchone()
        assert d_row is not None and int(d_row["is_enabled"]) == 1
        c_row = store.conn.execute("SELECT is_muted FROM clauses WHERE clause_id = 'doc_old::1.1'").fetchone()
        assert c_row is not None and int(c_row["is_muted"]) == 0
        cit_cols = {str(r["name"]): r for r in store.conn.execute("PRAGMA table_info(citations)").fetchall()}
        assert int(cit_cols["dst_clause_path"]["notnull"]) == 1
        # Verify inserting a citation relying on DEFAULT '' for dst_clause_path works cleanly
        with store.conn:
            store.conn.execute(
                "INSERT INTO citations (src_clause_id, dst_norm_code, edge_type) VALUES ('doc_old::1.1', 'GB30871', 'DOC_REF')"
            )
        cit_check = store.conn.execute(
            "SELECT dst_clause_path FROM citations WHERE dst_norm_code = 'GB30871'"
        ).fetchone()
        assert cit_check is not None and cit_check["dst_clause_path"] == ""
    finally:
        store.close()


def test_doc_enable_toggle_and_clause_mute_filter_search(compliancerag: ComplianceRagClient, tmp_path: pathlib.Path) -> None:
    md_file = tmp_path / "GB50016_mute.md"
    md_file.write_text(
        "# GB 50016-2014 建筑设计防火规范\n"
        "3.4.1 甲类厂房防火间距不应小于 50m。\n"
        "3.4.2 乙类厂房防火间距不应小于 30m。\n",
        encoding="utf-8",
    )
    compliancerag.api("POST", "/ingest/batch", json={"folder_or_file_paths": [str(md_file)]})
    docs = compliancerag.api("GET", "/docs")
    assert len(docs) == 1 and docs[0]["is_enabled"] is True
    doc_id = docs[0]["doc_id"]

    initial_hits = compliancerag.tool("search_compliance_kb", {"query": "厂房防火间距"})["domestic_hits"]
    assert {h["clause_path"] for h in initial_hits} >= {"3.4.1", "3.4.2"}
    cl_341 = next(h for h in initial_hits if h["clause_path"] == "3.4.1")

    # 1) Mute single noisy clause 3.4.1 -> 3.4.1 disappears from search while 3.4.2 stays!
    muted = compliancerag.api("PATCH", f"/clauses/{cl_341['clause_id']}/mute", json={"is_muted": True})
    assert muted == {"clause_id": cl_341["clause_id"], "doc_id": doc_id, "is_muted": True}
    hits_after_mute = compliancerag.tool("search_compliance_kb", {"query": "厂房防火间距"})["domestic_hits"]
    assert all(h["clause_id"] != cl_341["clause_id"] for h in hits_after_mute)
    assert any(h["clause_path"] == "3.4.2" for h in hits_after_mute)
    # Reader lookup still allows viewing muted clause in workbench
    reader_muted = compliancerag.api("GET", "/reader/clause", params={"clause_id": cl_341["clause_id"]})
    assert reader_muted["status"] == "OK" and reader_muted["clause"]["is_muted"] is True

    # Unmute 3.4.1 -> restored in search
    compliancerag.api("PATCH", f"/clauses/{cl_341['clause_id']}/mute", json={"is_muted": False})
    assert any(
        h["clause_id"] == cl_341["clause_id"]
        for h in compliancerag.tool("search_compliance_kb", {"query": "甲类厂房防火间距"})["domestic_hits"]
    )

    # 2) Disable entire document -> all clauses disappear from search; re-enable -> restored immediately!
    patched_off = compliancerag.api("PATCH", f"/docs/{doc_id}", json={"is_enabled": False})
    assert patched_off["doc_id"] == doc_id and patched_off["is_enabled"] is False
    assert compliancerag.tool("search_compliance_kb", {"query": "厂房防火间距"})["domestic_hits"] == []

    patched_on = compliancerag.api("PATCH", f"/docs/{doc_id}", json={"is_enabled": True})
    assert patched_on["is_enabled"] is True
    assert len(compliancerag.tool("search_compliance_kb", {"query": "厂房防火间距"})["domestic_hits"]) >= 2

    compliancerag.api("PATCH", "/docs/nonexistent_doc", expect=404, json={"is_enabled": False})
    compliancerag.api("PATCH", "/clauses/nonexistent_clause/mute", expect=404, json={"is_muted": True})


def test_replace_doc_id_supersedes_old_clauses_and_ack_change_alert_clears_lamp(
    compliancerag: ComplianceRagClient,
    tmp_path: pathlib.Path,
) -> None:
    compliancerag.api(
        "PUT",
        "/enterprises",
        json={"enterprise_id": "ent_r", "enterprise_name": "换版测试企业", "region_code": "320500"},
    )
    compliancerag.api("POST", "/enterprises/ent_r/activate")

    v1_file = tmp_path / "公司动火制度_v2024.md"
    v1_file.write_text("# 公司动火安全管理制度\n4.1 动火清理半径不应小于 10m。\n", encoding="utf-8")
    compliancerag.api(
        "POST",
        "/ingest/batch",
        json={"folder_or_file_paths": [str(v1_file)], "doc_role": "CORP_ACTIVE_RULE", "enterprise_id": "ent_r"},
    )
    old_doc_id = compliancerag.api("GET", "/docs")[0]["doc_id"]
    old_hit = compliancerag.tool("search_compliance_kb", {"query": "动火清理半径"})["domestic_hits"][0]

    # Bookmark old clause in an enterprise note
    created_note = compliancerag.api(
        "PUT",
        "/notes",
        json={
            "note_id": "note_rep_1",
            "scope_type": "ENTERPRISE_PRIVATE",
            "enterprise_id": "ent_r",
            "note_content": "关注动火清理半径条款",
            "todo_status": "OPEN_TODO",
            "bookmarked_uris": [old_hit["anchor_uri"]],
        },
    )
    assert created_note["has_doc_change_alert"] is False

    v2_file = tmp_path / "公司动火制度_v2026.md"
    v2_file.write_text("# 公司动火安全管理制度(2026新版)\n4.1 动火清理半径全面提升至不应小于 15m。\n", encoding="utf-8")
    extra_file = tmp_path / "多余文件.md"
    extra_file.write_text("# 另一份制度\n1.1 内容。\n", encoding="utf-8")

    # Multi-file ingest with replace_doc_id MUST return 400
    compliancerag.api(
        "POST",
        "/ingest/batch",
        expect=400,
        json={
            "folder_or_file_paths": [str(v2_file), str(extra_file)],
            "doc_role": "CORP_ACTIVE_RULE",
            "enterprise_id": "ent_r",
            "replace_doc_id": old_doc_id,
        },
    )

    # Single-file ingest with replace_doc_id succeeds, marks old ACTIVE clauses SUPERSEDED, and lights note yellow lamp
    rep_job = compliancerag.api(
        "POST",
        "/ingest/batch",
        json={
            "folder_or_file_paths": [str(v2_file)],
            "doc_role": "CORP_ACTIVE_RULE",
            "enterprise_id": "ent_r",
            "replace_doc_id": old_doc_id,
        },
    )
    assert rep_job["job_status"] == "COMPLETED"

    active_hits = compliancerag.tool("search_compliance_kb", {"query": "动火清理半径"})["domestic_hits"]
    assert active_hits
    assert all(h["validity_status"] == "ACTIVE" and h["doc_id"] != old_doc_id for h in active_hits)
    new_clause_hit = next(h for h in active_hits if "15m" in h["body_text"])

    hist_hits = compliancerag.tool("search_compliance_kb", {"query": "动火清理半径", "include_superseded": True})["domestic_hits"]
    sup_hit = next(h for h in hist_hits if h["clause_id"] == old_hit["clause_id"])
    assert sup_hit["validity_status"] == "SUPERSEDED"
    assert sup_hit["replaced_by_anchor_uri"] == new_clause_hit["anchor_uri"]

    # Note now carries server-side has_doc_change_alert=True & change_alert_hint (RFC-C03)
    notes = compliancerag.api("GET", "/notes", params={"enterprise_id": "ent_r"})
    flagged = next(n for n in notes if n["note_id"] == "note_rep_1")
    assert flagged["has_doc_change_alert"] is True
    assert "替换" in flagged["change_alert_hint"] or "SUPERSEDED" in flagged["change_alert_hint"]

    # Updating note with ack_change_alert=False preserves the yellow lamp
    kept_lamp = compliancerag.api(
        "PUT",
        "/notes",
        json={
            "note_id": "note_rep_1",
            "scope_type": "ENTERPRISE_PRIVATE",
            "enterprise_id": "ent_r",
            "note_content": "关注动火清理半径条款（补充备注但尚未消灯）",
            "todo_status": "OPEN_TODO",
            "bookmarked_uris": [old_hit["anchor_uri"]],
            "ack_change_alert": False,
        },
    )
    assert kept_lamp["has_doc_change_alert"] is True

    # Updating note with ack_change_alert=True clears the yellow lamp!
    cleared = compliancerag.api(
        "PUT",
        "/notes",
        json={
            "note_id": "note_rep_1",
            "scope_type": "ENTERPRISE_PRIVATE",
            "enterprise_id": "ent_r",
            "note_content": "已按2026新版15m复核完毕",
            "todo_status": "DONE",
            "bookmarked_uris": [new_clause_hit["anchor_uri"]],
            "ack_change_alert": True,
        },
    )
    assert cleared["has_doc_change_alert"] is False
    assert cleared["change_alert_hint"] == ""


def test_ocr_crop_png_reader_artifacts_sandbox_status_backup_restore_and_host_picker(
    compliancerag: ComplianceRagClient,
    tmp_path: pathlib.Path,
    settings: IntegrationSettings,
) -> None:
    pdf_path = tmp_path / "GB50016_fig.pdf"
    make_gb50016_pdf(pdf_path)
    compliancerag.api("POST", "/ingest/batch", json={"folder_or_file_paths": [str(pdf_path)]})

    # 1) OCR reconstruct preview + crop.png
    alerts = compliancerag.api("GET", "/ocr-review/queue")
    assert len(alerts) >= 1
    alert_id = alerts[0]["alert_id"]
    preview = compliancerag.api("GET", f"/ocr-review/{alert_id}/reconstruct")
    assert preview["crop_image_url"] == f"/api/v1/ocr-review/{alert_id}/crop.png"
    for ov in preview["overlays"]:
        assert set(ov.keys()) >= {"bbox", "text", "confidence", "clause_id", "clause_path"}

    crop_resp = compliancerag.http.get(preview["crop_image_url"])
    assert crop_resp.status_code == 200
    assert crop_resp.headers["content-type"] == "image/png"
    assert crop_resp.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert compliancerag.http.get("/api/v1/ocr-review/missing_alert/crop.png").status_code == 404

    # 2) Reader artifacts: stream auto-extracted PDF figure PNG + custom HTML Office preview + 404 + path traversal guard
    kb_conn = compliancerag.runtime.kb.kb.conn
    fig_row = kb_conn.execute(
        "SELECT artifact_id, doc_id FROM artifacts WHERE artifact_kind IN ('figure', 'figure_crop') LIMIT 1"
    ).fetchone()
    assert fig_row is not None
    art_resp = compliancerag.http.get(f"/api/v1/reader/artifacts/{fig_row['artifact_id']}")
    assert art_resp.status_code == 200
    assert art_resp.headers["content-type"] == "image/png"
    assert art_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    html_preview = settings.data_dir / "vault" / str(fig_row["doc_id"]) / "office_preview.html"
    html_preview.parent.mkdir(parents=True, exist_ok=True)
    html_preview.write_text("<!doctype html><html><body><h1>Office HTML Preview</h1></body></html>", encoding="utf-8")
    now_ts = int(time.time())
    with compliancerag.runtime.kb.kb.lock, kb_conn:
        kb_conn.execute(
            "INSERT INTO artifacts (artifact_id, doc_id, artifact_kind, rel_path, media_type, created_at) "
            "VALUES (?, ?, 'office_html', 'office_preview.html', 'text/html; charset=utf-8', ?)",
            ("art_html_1", str(fig_row["doc_id"]), now_ts),
        )
        kb_conn.execute(
            "INSERT INTO artifacts (artifact_id, doc_id, artifact_kind, rel_path, media_type, created_at) "
            "VALUES (?, ?, 'evil', '../../../outside.txt', 'text/plain', ?)",
            ("art_evil_traversal", str(fig_row["doc_id"]), now_ts),
        )
    (settings.data_dir.parent / "outside.txt").write_text("OUTSIDE_SECRET", encoding="utf-8")

    html_resp = compliancerag.http.get("/api/v1/reader/artifacts/art_html_1")
    assert html_resp.status_code == 200
    assert "text/html" in html_resp.headers["content-type"]
    assert "Office HTML Preview" in html_resp.text
    assert compliancerag.http.get("/api/v1/reader/artifacts/art_evil_traversal").status_code == 404
    assert compliancerag.http.get("/api/v1/reader/artifacts/does_not_exist").status_code == 404

    # 3) Sandbox status before & after MCP draft staging and purge
    st_empty = compliancerag.api("GET", "/sandbox/status")
    assert st_empty["session_count"] == 0 and st_empty["doc_count"] == 0 and st_empty["nearest_expire_ts"] is None

    draft_p = tmp_path / "draft_status.txt"
    draft_p.write_text("# 第一章 方案\n1.1 动火监护措施。\n# 第二章 应急\n2.1 灭火器配置。\n", encoding="utf-8")
    compliancerag.tool("stage_ephemeral_audit_doc", {"session_id": "sess-status-1", "file_path": str(draft_p)})
    st_live = compliancerag.api("GET", "/sandbox/status")
    assert st_live["session_count"] == 1
    assert st_live["doc_count"] == 1
    assert st_live["slice_count"] >= 2
    assert isinstance(st_live["nearest_expire_ts"], int)
    assert st_live["ttl_seconds"] == settings.sandbox_ttl_seconds

    compliancerag.api("POST", "/sandbox/purge")
    assert compliancerag.api("GET", "/sandbox/status")["doc_count"] == 0

    # 4) Backup export -> restore via BOTH raw application/zip AND multipart/form-data file upload
    compliancerag.api("PUT", "/notes", json={"note_id": "n_bak_1", "scope_type": "PERSONAL_GENERAL", "note_content": "跨机备份还原验证笔记"})
    exported = compliancerag.http.post("/api/v1/backup/export?scope=PERSONAL_GENERAL_ONLY")
    assert exported.status_code == 200

    with compliancerag.runtime.kb.kb.lock, kb_conn:
        kb_conn.execute("DELETE FROM bookmark_notes")
    assert compliancerag.api("GET", "/notes") == []

    res_raw = compliancerag.http.post(
        "/api/v1/backup/restore",
        content=exported.content,
        headers={"Content-Type": "application/zip"},
    )
    assert res_raw.status_code == 200 and res_raw.json()["notes"] == 1
    assert any(n["note_id"] == "n_bak_1" for n in compliancerag.api("GET", "/notes"))

    with compliancerag.runtime.kb.kb.lock, kb_conn:
        kb_conn.execute("DELETE FROM bookmark_notes")
    res_mp = compliancerag.http.post(
        "/api/v1/backup/restore",
        files={"file": ("compliancerag_personal_general.zip", exported.content, "application/zip")},
    )
    assert res_mp.status_code == 200 and res_mp.json()["notes"] == 1
    assert any(n["note_id"] == "n_bak_1" for n in compliancerag.api("GET", "/notes"))

    bad_zip = compliancerag.http.post(
        "/api/v1/backup/restore",
        content=b"NOT_A_ZIP_ARCHIVE",
        headers={"Content-Type": "application/zip"},
    )
    assert bad_zip.status_code == 400

    # 5) Host pick-paths safe fallback in headless/test environment
    pick_res = compliancerag.api("POST", "/host/pick-paths", json={"mode": "files"})
    assert pick_res["supported"] is False and pick_res["paths"] == [] and pick_res["reason"] != ""
