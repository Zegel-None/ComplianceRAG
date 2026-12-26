# SPDX-License-Identifier: MIT
"""Dual-mode in-place OCR hotfix (`TEXT_FIX` / `IMAGE_TO_TEXT`) with single-card incremental re-indexing & MVCC outbox."""

from __future__ import annotations

import json
import pathlib
import time
import uuid
from typing import Any

from contracts.py.models import SearchProbeChunk

from .hashing import (
    compute_affix_hashes,
    compute_card_normative_digest,
    infer_deontic_level,
    split_std_family_safe,
)
from .lance_index import LanceProbeIndex
from .sqlite_kb import SqliteKbStore
from .twin_manifest import sync_twin_manifest_box_state
from .units import append_metric_reference_brackets


class InPlaceHotfixEngine:
    """Applies `TEXT_FIX` / `IMAGE_TO_TEXT` `override_ops` and refreshes only the touched card's primary probe."""

    def __init__(
        self,
        sqlite_kb: SqliteKbStore,
        lance_index: LanceProbeIndex,
        vault_dir: pathlib.Path | None = None,
    ) -> None:
        self.kb = sqlite_kb
        self.lance = lance_index
        if vault_dir is not None:
            self.vault_dir: pathlib.Path | None = vault_dir
        else:
            db_p = getattr(sqlite_kb, "db_path", None)
            self.vault_dir = (pathlib.Path(db_p).parent / "vault") if db_p and str(db_p) != ":memory:" else None

    def apply(
        self,
        clause_id_or_anchor_uri: str,
        *,
        op_type: str = "TEXT_FIX",
        patched_text: str,
        crop_bbox: list[float] | None = None,
        operator_note: str = "",
    ) -> dict[str, Any]:
        if op_type not in ("TEXT_FIX", "IMAGE_TO_TEXT"):
            raise ValueError(f"Unsupported hotfix op_type: {op_type!r}")
        clean_patch = patched_text.strip()
        if not clean_patch:
            raise ValueError("patched_text must not be empty")

        with self.kb.lock:
            row = self.kb.conn.execute(
                "SELECT c.*, d.norm_std_code, d.corpus_layer, d.version_tag, d.file_sha256, "
                "d.language, d.std_code_raw, d.title AS doc_title, d.genre_adapter, d.doc_subject_meta_json "
                "FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                "WHERE c.clause_id = ? OR c.anchor_uri = ? LIMIT 1",
                (clause_id_or_anchor_uri, clause_id_or_anchor_uri),
            ).fetchone()
        if not row and op_type == "IMAGE_TO_TEXT" and "::" in clause_id_or_anchor_uri:
            doc_guess = clause_id_or_anchor_uri.split("::", 1)[0]
            with self.kb.lock:
                row = self.kb.conn.execute(
                    "SELECT c.*, d.norm_std_code, d.corpus_layer, d.version_tag, d.file_sha256, "
                    "d.language, d.std_code_raw, d.title AS doc_title, d.genre_adapter, d.doc_subject_meta_json "
                    "FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                    "WHERE c.doc_id = ? ORDER BY c.rowid ASC LIMIT 1",
                    (doc_guess,),
                ).fetchone()
        if not row:
            raise KeyError(f"Clause not found for hotfix: {clause_id_or_anchor_uri!r}")

        clause_id = str(row["clause_id"])
        primary_chunk_id = f"{clause_id}::p0"
        doc_id = str(row["doc_id"])
        anchor_uri = str(row["anchor_uri"])
        loc = json.loads(str(row["locator_json"] or "{}"))
        page_no = int(loc.get("page", 1))
        old_digest = str(row["normative_digest"])
        meta_hash_before = str(row["meta_hash"])
        is_bold = bool(row["is_mandatory_bold"])
        lang = str(row["language"] or "zh")

        display_body = append_metric_reference_brackets(clean_patch) if lang in ("en", "mixed") else clean_patch
        new_deontic = infer_deontic_level(display_body)
        new_digest = compute_card_normative_digest(display_body, deontic_level=new_deontic, is_mandatory_bold=is_bold)
        p_hash, s_hash = compute_affix_hashes(display_body)

        with self.kb.lock:
            old_probe = self.kb.conn.execute(
                "SELECT bm25_crumb, chunk_kind FROM search_probes WHERE chunk_id = ?",
                (primary_chunk_id,),
            ).fetchone()
            if not old_probe:
                old_probe = self.kb.conn.execute(
                    "SELECT bm25_crumb, chunk_kind FROM search_probes WHERE clause_id = ? ORDER BY chunk_id LIMIT 1",
                    (clause_id,),
                ).fetchone()
        crumb_prefix = (
            str(old_probe["bm25_crumb"])
            if old_probe and old_probe["bm25_crumb"]
            else f"[{row['doc_title']} | {row['clause_path']}]"
        )
        chunk_kind = str(old_probe["chunk_kind"]) if old_probe else "clause"
        std_fam, _ = split_std_family_safe(str(row["std_code_raw"] or row["norm_std_code"]))

        new_probe = SearchProbeChunk(
            chunk_id=primary_chunk_id,
            clause_id=clause_id,
            chunk_kind=chunk_kind,
            doc_id=doc_id,
            corpus_layer=str(row["corpus_layer"] or "L2"),
            norm_std_code=str(row["norm_std_code"]),
            std_family=std_fam,
            version_tag=str(row["version_tag"] or "v1"),
            clause_path=str(row["clause_path"]),
            anchor_uri=anchor_uri,
            effective_from=int(row["effective_from"] or 0),
            effective_to=int(row["effective_to"] or 9999999999),
            status=str(row["validity_status"]),
            is_mandatory_bold=is_bold,
            deontic_level=new_deontic,
            verification_state="HUMAN_VERIFIED",
            text_clean=f"{crumb_prefix} {display_body}".strip(),
            context_text=str(row["chapter_crumb"] or ""),
            bm25_body=display_body,
            bm25_crumb=crumb_prefix,
            normative_digest=new_digest,
        )

        op_id = f"op_{uuid.uuid4().hex[:12]}"
        now_ts = int(time.time())
        bbox_list = list(crop_bbox or [])

        with self.kb.lock, self.kb.conn:
            self.kb.conn.execute(
                "INSERT INTO override_ops (op_id, file_sha256, doc_id, clause_id, anchor_uri, page_no, "
                "op_type, locator_fingerprint, crop_bbox_json, prefix_hash, suffix_hash, "
                "original_normative_digest, patched_text, operator_note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    op_id,
                    str(row["file_sha256"]),
                    doc_id,
                    clause_id,
                    anchor_uri,
                    page_no,
                    op_type,
                    json.dumps(loc, ensure_ascii=False, sort_keys=True),
                    json.dumps(bbox_list),
                    p_hash,
                    s_hash,
                    old_digest,
                    display_body,
                    operator_note,
                    now_ts,
                ),
            )
            self.kb.conn.execute(
                "UPDATE clauses SET body_text = ?, deontic_level = ?, normative_digest = ?, "
                "verification_state = 'HUMAN_VERIFIED' WHERE clause_id = ?",
                (display_body, new_deontic, new_digest, clause_id),
            )
            self.kb.conn.execute("DELETE FROM clauses_fts_trigram WHERE clause_id = ?", (clause_id,))
            self.kb.conn.execute(
                "INSERT INTO clauses_fts_trigram (clause_id, doc_id, norm_std_code, clause_path, title, context_text) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    clause_id,
                    doc_id,
                    str(row["norm_std_code"]),
                    str(row["clause_path"]),
                    str(row["title"] or ""),
                    f"{row['chapter_crumb']} {display_body}",
                ),
            )
            self.kb.conn.execute("DELETE FROM probes_fts_trigram WHERE chunk_id = ?", (primary_chunk_id,))
            self.kb.conn.execute("DELETE FROM search_probes WHERE chunk_id = ?", (primary_chunk_id,))
            self.kb._insert_probes_in_tx([new_probe])
            self.kb.conn.execute(
                "UPDATE quality_alerts SET review_status = 'FIXED' "
                "WHERE review_status = 'PENDING' AND (owner_clause_id = ? OR (doc_id = ? AND page_no = ?))",
                (clause_id, doc_id, page_no),
            )

        self.lance.upsert_probes([new_probe])
        self.kb.record_outbox_and_watermark(
            op_type="REPLAY_PATCH",
            payload={"op_id": op_id, "clause_id": clause_id},
            lance_version=self.lance.table_version,
            probes=[new_probe],
            status="COMMITTED",
        )
        if self.vault_dir is not None:
            sync_twin_manifest_box_state(
                self.vault_dir / doc_id / "ocr_twin_manifest.json",
                clause_id=clause_id,
                page_no=page_no,
                crop_bbox=bbox_list,
                patched_text=display_body,
                qa_state="HUMAN_VERIFIED",
                op_type=op_type,
            )
        return {
            "status": "SYNCED",
            "op_id": op_id,
            "op_type": op_type,
            "clause_id": clause_id,
            "anchor_uri": anchor_uri,
            "normative_digest": new_digest,
            "meta_hash": meta_hash_before,
        }

    def replay_existing_overrides(self) -> int:
        """Replay restored `override_ops` onto matching clauses in `kb_store` & LanceDB (BM-08)."""
        with self.kb.lock:
            ops = self.kb.conn.execute(
                "SELECT op_id, clause_id, anchor_uri, file_sha256, op_type, patched_text, crop_bbox_json "
                "FROM override_ops ORDER BY created_at ASC, op_id ASC"
            ).fetchall()
        applied = 0
        for op in ops:
            target = op["clause_id"] or op["anchor_uri"]
            if not target:
                continue
            with self.kb.lock:
                exists = self.kb.conn.execute(
                    "SELECT clause_id, body_text FROM clauses WHERE clause_id = ? OR anchor_uri = ? LIMIT 1",
                    (target, target),
                ).fetchone()
            if exists and str(exists["body_text"]) != str(op["patched_text"]):
                cid = str(exists["clause_id"])
                self._sync_restored_clause_text(cid, str(op["patched_text"]), op_id=str(op["op_id"]))
                applied += 1
        return applied

    def _sync_restored_clause_text(self, clause_id: str, patched_text: str, *, op_id: str = "") -> None:
        primary_chunk_id = f"{clause_id}::p0"
        with self.kb.lock:
            row = self.kb.conn.execute(
                "SELECT c.*, d.norm_std_code, d.corpus_layer, d.version_tag, d.title AS doc_title, d.std_code_raw "
                "FROM clauses c JOIN documents d ON c.doc_id = d.doc_id WHERE c.clause_id = ?",
                (clause_id,),
            ).fetchone()
            if not row:
                return
            is_bold = bool(row["is_mandatory_bold"])
            deontic = infer_deontic_level(patched_text)
            digest = compute_card_normative_digest(patched_text, deontic_level=deontic, is_mandatory_bold=is_bold)
            old_probe = self.kb.conn.execute(
                "SELECT bm25_crumb, chunk_kind, corpus_layer FROM search_probes WHERE chunk_id = ?",
                (primary_chunk_id,),
            ).fetchone()
            if not old_probe:
                old_probe = self.kb.conn.execute(
                    "SELECT bm25_crumb, chunk_kind, corpus_layer FROM search_probes WHERE clause_id = ? ORDER BY chunk_id LIMIT 1",
                    (clause_id,),
                ).fetchone()
        crumb = str(old_probe["bm25_crumb"]) if old_probe and old_probe["bm25_crumb"] else f"[{row['doc_title']}]"
        std_fam, _ = split_std_family_safe(str(row["std_code_raw"] or row["norm_std_code"]))
        probe = SearchProbeChunk(
            chunk_id=primary_chunk_id,
            clause_id=clause_id,
            chunk_kind=str(old_probe["chunk_kind"]) if old_probe else "clause",
            doc_id=str(row["doc_id"]),
            corpus_layer=str(old_probe["corpus_layer"]) if old_probe else "L2",
            norm_std_code=str(row["norm_std_code"]),
            std_family=std_fam,
            version_tag=str(row["version_tag"] or "v1"),
            clause_path=str(row["clause_path"]),
            anchor_uri=str(row["anchor_uri"]),
            effective_from=int(row["effective_from"] or 0),
            effective_to=int(row["effective_to"] or 9999999999),
            status=str(row["validity_status"]),
            is_mandatory_bold=is_bold,
            deontic_level=deontic,
            verification_state="HUMAN_VERIFIED",
            text_clean=f"{crumb} {patched_text}".strip(),
            context_text=str(row["chapter_crumb"] or ""),
            bm25_body=patched_text,
            bm25_crumb=crumb,
            normative_digest=digest,
        )
        with self.kb.lock, self.kb.conn:
            self.kb.conn.execute(
                "UPDATE clauses SET body_text = ?, deontic_level = ?, normative_digest = ?, "
                "verification_state = 'HUMAN_VERIFIED' WHERE clause_id = ?",
                (patched_text, deontic, digest, clause_id),
            )
            self.kb.conn.execute("DELETE FROM clauses_fts_trigram WHERE clause_id = ?", (clause_id,))
            self.kb.conn.execute(
                "INSERT INTO clauses_fts_trigram (clause_id, doc_id, norm_std_code, clause_path, title, context_text) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    clause_id,
                    str(row["doc_id"]),
                    str(row["norm_std_code"]),
                    str(row["clause_path"]),
                    str(row["title"] or ""),
                    f"{row['chapter_crumb']} {patched_text}",
                ),
            )
            self.kb.conn.execute("DELETE FROM probes_fts_trigram WHERE chunk_id = ?", (primary_chunk_id,))
            self.kb.conn.execute("DELETE FROM search_probes WHERE chunk_id = ?", (primary_chunk_id,))
            self.kb._insert_probes_in_tx([probe])
        self.lance.upsert_probes([probe])
        self.kb.record_outbox_and_watermark(
            op_type="REPLAY_PATCH",
            payload={"op_id": op_id, "clause_id": clause_id},
            lance_version=self.lance.table_version,
            probes=[probe],
            status="COMMITTED",
        )
