# SPDX-License-Identifier: MIT
"""Privacy-partitioned backup export & restore (BM-08 zero-enterprise-leakage guarantee)."""

from __future__ import annotations

import io
import json
import sqlite3
import time
import zipfile
from typing import Any

from contracts.py.enums import BackupExportScope

BACKUP_FORMAT_VERSION = "2.1.0"


def export_kb_backup_zip(
    conn: sqlite3.Connection,
    scope: BackupExportScope,
    enterprise_id: str | None = None,
) -> tuple[str, bytes]:
    """Export personal general assets (or with enterprise private assets) as an in-memory ZIP."""
    conn.row_factory = sqlite3.Row
    now_ts = int(time.time())

    # 1. Personal general notes (always included, strictly scope_type='PERSONAL_GENERAL' & enterprise_id IS NULL)
    general_notes = [
        dict(r)
        for r in conn.execute(
            "SELECT note_id, scope_type, NULL AS enterprise_id, note_content, todo_status, "
            "bookmarked_uris_json, has_doc_change_alert, change_alert_hint, updated_at "
            "FROM bookmark_notes WHERE scope_type = 'PERSONAL_GENERAL' AND enterprise_id IS NULL "
            "ORDER BY note_id"
        ).fetchall()
    ]

    # 2. Personal OCR override_ops strictly on non-enterprise public/external documents
    # Excludes any override_op tied to a CORP_ACTIVE_RULE or enterprise-owned document!
    general_overrides = [
        dict(r)
        for r in conn.execute(
            "SELECT o.op_id, o.file_sha256, o.doc_id, o.clause_id, o.anchor_uri, o.page_no, "
            "o.op_type, o.locator_fingerprint, o.crop_bbox_json, o.prefix_hash, o.suffix_hash, "
            "o.original_normative_digest, o.patched_text, o.operator_note, o.created_at "
            "FROM override_ops o "
            "JOIN documents d ON o.doc_id = d.doc_id "
            "WHERE d.enterprise_id IS NULL AND d.doc_role = 'EXTERNAL_NORM' "
            "ORDER BY o.created_at, o.op_id"
        ).fetchall()
    ]

    enterprises_payload: list[dict[str, Any]] = []
    private_notes: list[dict[str, Any]] = []
    enterprise_overrides: list[dict[str, Any]] = []

    if scope == BackupExportScope.WITH_ENTERPRISE_PRIVATE:
        if enterprise_id:
            enterprises_payload = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM enterprises WHERE enterprise_id = ?", (enterprise_id,)
                ).fetchall()
            ]
            private_notes = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM bookmark_notes WHERE scope_type = 'ENTERPRISE_PRIVATE' AND enterprise_id = ?",
                    (enterprise_id,),
                ).fetchall()
            ]
            enterprise_overrides = [
                dict(r)
                for r in conn.execute(
                    "SELECT o.* FROM override_ops o JOIN documents d ON o.doc_id = d.doc_id "
                    "WHERE d.enterprise_id = ?",
                    (enterprise_id,),
                ).fetchall()
            ]
        else:
            enterprises_payload = [dict(r) for r in conn.execute("SELECT * FROM enterprises ORDER BY enterprise_id").fetchall()]
            private_notes = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM bookmark_notes WHERE scope_type = 'ENTERPRISE_PRIVATE' ORDER BY note_id"
                ).fetchall()
            ]
            enterprise_overrides = [
                dict(r)
                for r in conn.execute(
                    "SELECT o.* FROM override_ops o JOIN documents d ON o.doc_id = d.doc_id "
                    "WHERE d.enterprise_id IS NOT NULL ORDER BY o.created_at, o.op_id"
                ).fetchall()
            ]

    manifest = {
        "format_version": BACKUP_FORMAT_VERSION,
        "scope": scope.value,
        "exported_at": now_ts,
        "counts": {
            "general_notes": len(general_notes),
            "general_overrides": len(general_overrides),
            "enterprises": len(enterprises_payload),
            "private_notes": len(private_notes),
            "enterprise_overrides": len(enterprise_overrides),
        },
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("personal_general_notes.json", json.dumps(general_notes, ensure_ascii=False, indent=2))
        zf.writestr("override_ops.json", json.dumps(general_overrides + enterprise_overrides, ensure_ascii=False, indent=2))
        if scope == BackupExportScope.WITH_ENTERPRISE_PRIVATE:
            zf.writestr("enterprises.json", json.dumps(enterprises_payload, ensure_ascii=False, indent=2))
            zf.writestr("enterprise_private_notes.json", json.dumps(private_notes, ensure_ascii=False, indent=2))

    filename = (
        "compliancerag_personal_general.zip"
        if scope == BackupExportScope.PERSONAL_GENERAL_ONLY
        else f"compliancerag_full_{enterprise_id or 'all'}.zip"
    )
    return filename, buf.getvalue()


def restore_kb_backup_zip(conn: sqlite3.Connection, zip_bytes: bytes) -> dict[str, int]:
    """Restore backup archive into target kb_store SQLite DB."""
    buf = io.BytesIO(zip_bytes)
    restored = {"enterprises": 0, "notes": 0, "override_ops": 0}
    with zipfile.ZipFile(buf, mode="r") as zf:
        names = set(zf.namelist())
        with conn:
            if "enterprises.json" in names:
                for ent in json.loads(zf.read("enterprises.json").decode("utf-8")):
                    conn.execute(
                        "INSERT OR REPLACE INTO enterprises (enterprise_id, enterprise_name, region_code, "
                        "industry_tag, background_note, is_active, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            ent["enterprise_id"], ent["enterprise_name"], ent["region_code"],
                            ent.get("industry_tag", ""), ent.get("background_note", ""),
                            int(ent.get("is_active", 0)), int(ent.get("updated_at", 0)),
                        ),
                    )
                    restored["enterprises"] += 1
            for note_file in ("personal_general_notes.json", "enterprise_private_notes.json"):
                if note_file in names:
                    for n in json.loads(zf.read(note_file).decode("utf-8")):
                        conn.execute(
                            "INSERT OR REPLACE INTO bookmark_notes (note_id, scope_type, enterprise_id, "
                            "note_content, todo_status, bookmarked_uris_json, has_doc_change_alert, "
                            "change_alert_hint, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                n["note_id"], n["scope_type"], n.get("enterprise_id"),
                                n["note_content"], n.get("todo_status", "NONE"),
                                n.get("bookmarked_uris_json", "[]"), int(n.get("has_doc_change_alert", 0)),
                                n.get("change_alert_hint", ""), int(n.get("updated_at", 0)),
                            ),
                        )
                        restored["notes"] += 1
            if "override_ops.json" in names:
                for op in json.loads(zf.read("override_ops.json").decode("utf-8")):
                    conn.execute(
                        "INSERT OR REPLACE INTO override_ops (op_id, file_sha256, doc_id, clause_id, anchor_uri, "
                        "page_no, op_type, locator_fingerprint, crop_bbox_json, prefix_hash, suffix_hash, "
                        "original_normative_digest, patched_text, operator_note, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            op["op_id"], op["file_sha256"], op.get("doc_id"), op.get("clause_id"),
                            op.get("anchor_uri"), op.get("page_no"), op.get("op_type", "TEXT_FIX"),
                            op.get("locator_fingerprint", "{}"), op.get("crop_bbox_json", "[]"),
                            op.get("prefix_hash", ""), op.get("suffix_hash", ""),
                            op.get("original_normative_digest"), op["patched_text"],
                            op.get("operator_note"), int(op.get("created_at", 0)),
                        ),
                    )
                    restored["override_ops"] += 1
    return restored
