# SPDX-License-Identifier: MIT
"""SQLite WAL permanent knowledge store (`kb_store.db`) persisting all `schema_kb.sql` + `omega-ir v1.2` tables."""

from __future__ import annotations

import json
import pathlib
import re
import sqlite3
import threading
import time
import uuid
from typing import Any

from omega_ir import CanonicalIRBatch, IngestHandoffEnvelope

from contracts.py.enums import DocRole, ValidityStatus
from contracts.py.models import (
    CanonicalClauseCard,
    DocumentMetaRecord,
    OcrAnomalyItem,
    SearchProbeChunk,
)

from .extractors import RawTableGrid
from .hashing import compute_card_meta_hash, split_std_family_safe

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCHEMA_KB_PATH = _REPO_ROOT / "contracts" / "sql" / "schema_kb.sql"

_METRIC_SPAN_RE = re.compile(
    r"(?P<op>不应小于|不得小于|不小于|不应低于|不得低于|不低于|不应大于|不得大于|不大于|不应超过|不得超过|不超过|大于|小于|≥|≤|>=|<=|>|<|=)\s*"
    r"(?P<val>-?\d+(?:\.\d+)?)\s*"
    r"(?P<unit>mg/m³|mg/m3|ug/m³|μg/m³|m³/h|m3/h|m/s|MPa|kPa|Pa|bar|ppm|ppb|%|℃|°C|°F|cfm|fpm|ft|mm|cm|km|m|kg|mg|g|L|mL|h|min|s)\b",
    re.IGNORECASE,
)
_OP_NORM_MAP: dict[str, str] = {
    "不应小于": ">=",
    "不得小于": ">=",
    "不小于": ">=",
    "不应低于": ">=",
    "不得低于": ">=",
    "不低于": ">=",
    "≥": ">=",
    ">=": ">=",
    "大于": ">",
    ">": ">",
    "不应大于": "<=",
    "不得大于": "<=",
    "不大于": "<=",
    "不应超过": "<=",
    "不得超过": "<=",
    "不超过": "<=",
    "≤": "<=",
    "<=": "<=",
    "小于": "<",
    "<": "<",
    "=": "=",
}


def _extract_fallback_metrics_from_cards(
    doc_id: str,
    cards: list[CanonicalClauseCard],
) -> list[dict[str, Any]]:
    extracted: list[dict[str, Any]] = []
    seq = 0
    for card in cards:
        for m in _METRIC_SPAN_RE.finditer(card.body_text):
            seq += 1
            raw_op = m.group("op")
            extracted.append(
                {
                    "metric_id": f"{doc_id}::metric_{seq:05d}",
                    "owner_clause_id": card.clause_id,
                    "raw_span": m.group(0),
                    "operator": _OP_NORM_MAP.get(raw_op, raw_op),
                    "numeric_value": float(m.group("val")),
                    "unit": m.group("unit"),
                    "extensions": {},
                }
            )
    return extracted


class SqliteKbStore:
    """Transactional SQLite WAL store for documents, canonical cards, probes, 9 omega-ir tables, alerts, & notes."""

    def __init__(self, db_path: pathlib.Path | str) -> None:
        self.db_path = pathlib.Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode = WAL;")
            self.conn.execute("PRAGMA busy_timeout = 15000;")
            self.conn.execute("PRAGMA foreign_keys = ON;")
            self.conn.executescript(_SCHEMA_KB_PATH.read_text(encoding="utf-8"))
            self._migrate_existing_schema()

    def _migrate_existing_schema(self) -> None:
        """Idempotent additive v2.2 DDL migration for pre-existing v2.1 kb_store.db files."""
        doc_cols = {str(r["name"]) for r in self.conn.execute("PRAGMA table_info(documents)").fetchall()}
        if doc_cols and "is_enabled" not in doc_cols:
            self.conn.execute(
                "ALTER TABLE documents ADD COLUMN is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1))"
            )
        clause_cols = {str(r["name"]) for r in self.conn.execute("PRAGMA table_info(clauses)").fetchall()}
        if clause_cols and "is_muted" not in clause_cols:
            self.conn.execute(
                "ALTER TABLE clauses ADD COLUMN is_muted INTEGER NOT NULL DEFAULT 0 CHECK (is_muted IN (0, 1))"
            )
        cit_info = {str(r["name"]): r for r in self.conn.execute("PRAGMA table_info(citations)").fetchall()}
        if "dst_clause_path" in cit_info and (
            int(cit_info["dst_clause_path"]["notnull"]) == 0
            or cit_info["dst_clause_path"]["dflt_value"] is None
        ):
            with self.conn:
                self.conn.execute(
                    "CREATE TABLE citations_v22 ("
                    "src_clause_id TEXT NOT NULL, "
                    "dst_norm_code TEXT NOT NULL, "
                    "dst_clause_path TEXT NOT NULL DEFAULT '', "
                    "edge_type TEXT NOT NULL CHECK (length(trim(edge_type)) > 0), "
                    "extensions_json TEXT NOT NULL DEFAULT '{}', "
                    "PRIMARY KEY (src_clause_id, dst_norm_code, dst_clause_path, edge_type)"
                    ") WITHOUT ROWID"
                )
                self.conn.execute(
                    "INSERT OR REPLACE INTO citations_v22 (src_clause_id, dst_norm_code, dst_clause_path, edge_type, extensions_json) "
                    "SELECT src_clause_id, dst_norm_code, COALESCE(dst_clause_path, ''), edge_type, extensions_json FROM citations"
                )
                self.conn.execute("DROP TABLE citations")
                self.conn.execute("ALTER TABLE citations_v22 RENAME TO citations")

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def upsert_enterprise(
        self,
        *,
        enterprise_name: str,
        region_code: str,
        enterprise_id: str | None = None,
        industry_tag: str = "",
        background_note: str = "",
        activate: bool = False,
    ) -> dict[str, Any]:
        eid = enterprise_id or f"ent_{uuid.uuid4().hex[:8]}"
        now_ts = int(time.time())
        with self.lock:
            with self.conn:
                cur = self.conn.execute("SELECT is_active FROM enterprises WHERE enterprise_id = ?", (eid,)).fetchone()
                is_act = 1 if activate else (int(cur["is_active"]) if cur else 0)
                if activate:
                    self.conn.execute("UPDATE enterprises SET is_active = 0")
                self.conn.execute(
                    "INSERT OR REPLACE INTO enterprises (enterprise_id, enterprise_name, region_code, "
                    "industry_tag, background_note, is_active, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (eid, enterprise_name, region_code, industry_tag, background_note, is_act, now_ts),
                )
            row = self.conn.execute("SELECT * FROM enterprises WHERE enterprise_id = ?", (eid,)).fetchone()
            return dict(row) if row else {}

    def activate_enterprise(self, enterprise_id: str) -> dict[str, Any]:
        with self.lock:
            row = self.conn.execute("SELECT * FROM enterprises WHERE enterprise_id = ?", (enterprise_id,)).fetchone()
            if not row:
                raise KeyError(f"enterprise_id not found: {enterprise_id}")
            with self.conn:
                self.conn.execute(
                    "UPDATE enterprises SET is_active = CASE WHEN enterprise_id = ? THEN 1 ELSE 0 END",
                    (enterprise_id,),
                )
            updated = self.conn.execute("SELECT * FROM enterprises WHERE enterprise_id = ?", (enterprise_id,)).fetchone()
            return dict(updated)

    def get_active_enterprise(self, explicit_enterprise_id: str | None = None) -> dict[str, Any] | None:
        with self.lock:
            if explicit_enterprise_id:
                r = self.conn.execute(
                    "SELECT * FROM enterprises WHERE enterprise_id = ?", (explicit_enterprise_id,)
                ).fetchone()
                return dict(r) if r else None
            r = self.conn.execute("SELECT * FROM enterprises WHERE is_active = 1 LIMIT 1").fetchone()
            return dict(r) if r else None

    def upsert_document_bundle(
        self,
        doc: DocumentMetaRecord,
        cards: list[CanonicalClauseCard],
        probes: list[SearchProbeChunk],
        *,
        alerts: list[OcrAnomalyItem] | None = None,
        citations: list[dict[str, Any]] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        canonical_batch: CanonicalIRBatch | None = None,
        handoff_envelope: IngestHandoffEnvelope | None = None,
        raw_tables: list[RawTableGrid] | None = None,
        total_pages: int = 1,
        job_id: str | None = None,
    ) -> None:
        if doc.doc_role == DocRole.CORP_ACTIVE_RULE and not doc.enterprise_id:
            raise ValueError("CORP_ACTIVE_RULE document MUST specify a non-null enterprise_id")

        now_ts = int(time.time())
        std_family, std_year = split_std_family_safe(doc.std_code_raw or doc.norm_std_code)

        card_id_set = {c.clause_id for c in cards}
        card_by_path = {c.clause_path: c.clause_id for c in cards}
        card_by_page: dict[int, str] = {}
        for c in cards:
            pg = int(c.locator.get("page", 1))
            card_by_page.setdefault(pg, c.clause_id)

        upstream_cid_to_card_cid: dict[str, str] = {}
        if canonical_batch is not None:
            for u_cl in canonical_batch.clauses:
                if u_cl.clause_id in card_id_set:
                    upstream_cid_to_card_cid[u_cl.clause_id] = u_cl.clause_id
                elif u_cl.clause_path in card_by_path:
                    upstream_cid_to_card_cid[u_cl.clause_id] = card_by_path[u_cl.clause_path]
                else:
                    u_pg = int((u_cl.locator or {}).get("page", 1))
                    if u_pg in card_by_page:
                        upstream_cid_to_card_cid[u_cl.clause_id] = card_by_page[u_pg]

        def _remap_owner_cid(raw_owner: str | None, fallback_page: int = 1) -> str | None:
            if not raw_owner:
                return card_by_page.get(fallback_page)
            if raw_owner in card_id_set:
                return raw_owner
            if raw_owner in upstream_cid_to_card_cid:
                return upstream_cid_to_card_cid[raw_owner]
            tail = raw_owner.split("::", 1)[-1]
            if tail in card_by_path:
                return card_by_path[tail]
            return card_by_page.get(fallback_page)

        with self.lock, self.conn:
            # Detect version replacement of an existing standard family/doc & flag bookmark notes
            prev_docs = self.conn.execute(
                "SELECT d.doc_id, d.title, d.version_tag FROM documents d "
                "LEFT JOIN document_families f ON d.doc_id = f.doc_id "
                "WHERE (d.doc_id = ? OR (f.std_family = ? AND ? != 'UNKNOWN_STD' AND d.doc_role = ? "
                "AND COALESCE(d.enterprise_id, '') = COALESCE(?, '')))",
                (doc.doc_id, std_family, std_family, doc.doc_role.value, doc.enterprise_id),
            ).fetchall()
            if prev_docs:
                prev_ids = [str(r["doc_id"]) for r in prev_docs]
                self._flag_bookmark_notes_for_doc_change(
                    prev_ids,
                    norm_std_code=doc.norm_std_code,
                    hint=f"关联法源《{doc.title}》已更新/换版（{doc.version_tag}）",
                )

            # Purge dependent rows for doc_id before replace
            self.conn.execute(
                "DELETE FROM citations WHERE src_clause_id IN (SELECT clause_id FROM clauses WHERE doc_id = ?)",
                (doc.doc_id,),
            )
            self.conn.execute(
                "DELETE FROM jtms_rev_adj WHERE downstream_clause_id IN (SELECT clause_id FROM clauses WHERE doc_id = ?)",
                (doc.doc_id,),
            )
            self.conn.execute("DELETE FROM clauses_fts_trigram WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM probes_fts_trigram WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM table_cells WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM table_assets WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM metrics WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM page_manifests WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM handoff_manifests WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM quality_alerts WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM artifacts WHERE doc_id = ?", (doc.doc_id,))
            self.conn.execute("DELETE FROM clauses WHERE doc_id = ?", (doc.doc_id,))

            self.conn.execute(
                "INSERT OR REPLACE INTO documents (doc_id, corpus_layer, norm_std_code, title, version_tag, "
                "status, effective_from, effective_to, file_sha256, source_tier, canonical_url, updated_at, "
                "extensions_json, std_code_raw, doc_role, enterprise_id, genre_adapter, doc_subject_meta_json, "
                "authority_tier, language, region_code, source_file_path, ocr_quality_score, ingest_quality_flag, is_enabled) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    doc.doc_id,
                    doc.corpus_layer,
                    doc.norm_std_code,
                    doc.title,
                    doc.version_tag,
                    doc.status,
                    doc.effective_from,
                    doc.effective_to,
                    doc.file_sha256,
                    doc.source_tier,
                    None,
                    now_ts,
                    json.dumps(doc.extensions, ensure_ascii=False),
                    doc.std_code_raw,
                    doc.doc_role.value,
                    doc.enterprise_id,
                    doc.genre_adapter.value,
                    json.dumps(doc.doc_subject_meta, ensure_ascii=False),
                    doc.authority_tier.value,
                    doc.language,
                    doc.region_code,
                    doc.source_file_path,
                    doc.ocr_quality_score,
                    doc.ingest_quality_flag.value,
                    int(bool(doc.is_enabled)),
                ),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO document_families (doc_id, std_family, std_year, authority_rank) VALUES (?, ?, ?, ?)",
                (doc.doc_id, std_family, std_year, 90 if doc.authority_tier.value == "STATUTE_MANDATORY" else 50),
            )

            for c in cards:
                m_hash = c.meta_hash or compute_card_meta_hash(
                    validity_status=c.validity_status.value,
                    replaced_by_anchor_uri=c.replaced_by_anchor_uri,
                    authority_tier=doc.authority_tier.value,
                    effective_from=c.effective_from,
                    effective_to=c.effective_to,
                    status_note=c.status_note,
                )
                self.conn.execute(
                    "INSERT INTO clauses (clause_id, doc_id, anchor_uri, clause_path, parent_clause_id, title, "
                    "body_text, deontic_level, is_mandatory_bold, locator_type, locator_json, normative_digest, "
                    "verification_state, node_kind, rich_content, extensions_json, chapter_crumb, validity_status, "
                    "effective_from, effective_to, replaced_by_anchor_uri, status_note, explanation_text, meta_hash, is_muted) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        c.clause_id,
                        c.doc_id,
                        c.anchor_uri,
                        c.clause_path,
                        c.parent_clause_id,
                        c.title,
                        c.body_text,
                        int(c.deontic_level),
                        int(bool(c.is_mandatory_bold)),
                        c.locator_type,
                        json.dumps(c.locator, ensure_ascii=False),
                        c.normative_digest,
                        c.verification_state,
                        c.node_kind,
                        c.rich_content,
                        json.dumps(c.extensions, ensure_ascii=False),
                        c.chapter_crumb,
                        c.validity_status.value,
                        int(c.effective_from),
                        int(c.effective_to),
                        c.replaced_by_anchor_uri,
                        c.status_note,
                        c.explanation_text,
                        m_hash,
                        int(bool(c.is_muted)),
                    ),
                )
                self.conn.execute(
                    "INSERT INTO clauses_fts_trigram (clause_id, doc_id, norm_std_code, clause_path, title, context_text) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        c.clause_id,
                        c.doc_id,
                        c.norm_std_code,
                        c.clause_path,
                        c.title or "",
                        f"{c.chapter_crumb} {c.body_text}",
                    ),
                )

            self._insert_probes_in_tx(probes)

            # 1) `citations` (adapter citations + upstream `canonical_batch.citations`)
            all_citations = list(citations or [])
            if canonical_batch is not None:
                for edge in canonical_batch.citations:
                    mapped_src = _remap_owner_cid(edge.src_clause_id)
                    if mapped_src:
                        all_citations.append(
                            {
                                "src_clause_id": mapped_src,
                                "dst_norm_code": edge.dst_norm_code,
                                "dst_clause_path": edge.dst_clause_path,
                                "edge_type": edge.edge_type,
                                "extensions": edge.extensions,
                            }
                        )
            for cit in all_citations:
                self.conn.execute(
                    "INSERT OR REPLACE INTO citations (src_clause_id, dst_norm_code, dst_clause_path, edge_type, extensions_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        cit["src_clause_id"],
                        cit["dst_norm_code"],
                        str(cit.get("dst_clause_path") or ""),
                        cit.get("edge_type", "CROSS_REF"),
                        json.dumps(cit.get("extensions", {}), ensure_ascii=False),
                    ),
                )

            # 2) `jtms_rev_adj`
            if canonical_batch is not None:
                for dep in canonical_batch.jtms_edges:
                    mapped_down = _remap_owner_cid(dep.downstream_clause_id) or dep.downstream_clause_id
                    self.conn.execute(
                        "INSERT OR REPLACE INTO jtms_rev_adj "
                        "(upstream_norm_code, upstream_clause_path, downstream_clause_id, invalidation_state) "
                        "VALUES (?, ?, ?, ?)",
                        (
                            dep.upstream_norm_code,
                            dep.upstream_clause_path,
                            mapped_down,
                            dep.invalidation_state,
                        ),
                    )

            # 3) `table_assets` & `table_cells`
            if canonical_batch is not None and canonical_batch.tables:
                for tb in canonical_batch.tables:
                    first_pg = int(tb.spanned_pages[0]) if tb.spanned_pages else 1
                    scoped_tid = tb.table_id if tb.table_id.startswith(f"{doc.doc_id}::") else f"{doc.doc_id}::{tb.table_id}"
                    owner_cid = _remap_owner_cid(tb.owner_clause_id, fallback_page=first_pg)
                    self.conn.execute(
                        "INSERT OR REPLACE INTO table_assets (table_id, doc_id, owner_clause_id, table_number, caption, "
                        "clause_path, global_conditions_json, spanned_pages_json, page_spans_json, html, "
                        "footnotes_json, locator_json, extensions_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            scoped_tid,
                            doc.doc_id,
                            owner_cid,
                            tb.table_number,
                            tb.caption,
                            tb.clause_path,
                            json.dumps(tb.global_conditions, ensure_ascii=False),
                            json.dumps(tb.spanned_pages, ensure_ascii=False),
                            json.dumps(tb.page_spans, ensure_ascii=False),
                            tb.html,
                            json.dumps([fn.model_dump(mode="json") for fn in tb.footnotes], ensure_ascii=False),
                            json.dumps(tb.locator, ensure_ascii=False),
                            json.dumps(tb.extensions, ensure_ascii=False),
                        ),
                    )
                    for cell in tb.cells:
                        self.conn.execute(
                            "INSERT OR REPLACE INTO table_cells (table_id, doc_id, row_idx, col_idx, row_span, col_span, "
                            "is_header, col_header_path_json, row_header_path_json, parent_category_path_json, text, "
                            "footnote_markers_json, embedded_figure_ids_json, confidence_status, page_no, bbox_json, "
                            "smiles, extensions_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                scoped_tid,
                                doc.doc_id,
                                int(cell.row_idx),
                                int(cell.col_idx),
                                int(cell.row_span),
                                int(cell.col_span),
                                1 if cell.is_header else 0,
                                json.dumps(cell.col_header_path, ensure_ascii=False),
                                json.dumps(cell.row_header_path, ensure_ascii=False),
                                json.dumps(cell.parent_category_path, ensure_ascii=False),
                                cell.text,
                                json.dumps(cell.footnote_markers, ensure_ascii=False),
                                json.dumps(cell.embedded_figure_ids, ensure_ascii=False),
                                cell.confidence_status,
                                int(cell.page_no),
                                json.dumps(cell.bbox, ensure_ascii=False),
                                cell.smiles,
                                json.dumps(cell.extensions, ensure_ascii=False),
                            ),
                        )
            elif raw_tables:
                for t_idx, rtb in enumerate(raw_tables):
                    scoped_tid = (
                        rtb.table_id
                        if rtb.table_id.startswith(f"{doc.doc_id}::")
                        else f"{doc.doc_id}::{rtb.table_id or f'tbl_{t_idx}'}"
                    )
                    owner_cid = card_by_path.get(rtb.owner_clause_path) or card_by_page.get(rtb.page_no)
                    self.conn.execute(
                        "INSERT OR REPLACE INTO table_assets (table_id, doc_id, owner_clause_id, table_number, caption, "
                        "clause_path, global_conditions_json, spanned_pages_json, page_spans_json, html, "
                        "footnotes_json, locator_json, extensions_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            scoped_tid,
                            doc.doc_id,
                            owner_cid,
                            rtb.table_number,
                            rtb.caption,
                            f"table/{rtb.table_number or t_idx + 1}",
                            json.dumps(rtb.global_conditions, ensure_ascii=False),
                            json.dumps(rtb.spanned_pages or [rtb.page_no], ensure_ascii=False),
                            "[]",
                            rtb.to_html(),
                            json.dumps([{"marker": "", "text": fn, "page_no": rtb.page_no, "bbox": []} for fn in rtb.footnotes], ensure_ascii=False),
                            json.dumps(rtb.locator or {"page": rtb.page_no, "bbox": rtb.bbox}, ensure_ascii=False),
                            "{}",
                        ),
                    )
                    for c_i, h_txt in enumerate(rtb.headers):
                        self.conn.execute(
                            "INSERT OR REPLACE INTO table_cells (table_id, doc_id, row_idx, col_idx, is_header, "
                            "col_header_path_json, text, page_no) VALUES (?, ?, 0, ?, 1, ?, ?, ?)",
                            (scoped_tid, doc.doc_id, c_i, json.dumps([h_txt], ensure_ascii=False), h_txt, rtb.page_no),
                        )
                    for r_i, row_vals in enumerate(rtb.rows, start=1):
                        for c_i, val_txt in enumerate(row_vals):
                            hdr_p = [rtb.headers[c_i]] if c_i < len(rtb.headers) and rtb.headers[c_i] else []
                            self.conn.execute(
                                "INSERT OR REPLACE INTO table_cells (table_id, doc_id, row_idx, col_idx, is_header, "
                                "col_header_path_json, text, page_no) VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
                                (scoped_tid, doc.doc_id, r_i, c_i, json.dumps(hdr_p, ensure_ascii=False), str(val_txt), rtb.page_no),
                            )

            # 4) `metrics`
            if canonical_batch is not None and canonical_batch.metrics:
                for m_idx, m in enumerate(canonical_batch.metrics):
                    ext_mid = m.extensions.get("metric_id") if isinstance(m.extensions, dict) else None
                    mid = str(ext_mid).strip() if ext_mid and str(ext_mid).strip() else f"{doc.doc_id}::metric_{m_idx:05d}"
                    if not mid.startswith(f"{doc.doc_id}::"):
                        mid = f"{doc.doc_id}::{mid}"
                    owner_cid = _remap_owner_cid(m.owner_clause_id)
                    self.conn.execute(
                        "INSERT OR REPLACE INTO metrics (metric_id, doc_id, owner_clause_id, raw_span, operator, "
                        "numeric_value, unit, extensions_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            mid,
                            doc.doc_id,
                            owner_cid,
                            m.raw_span,
                            m.operator,
                            float(m.numeric_value),
                            m.unit,
                            json.dumps(m.extensions, ensure_ascii=False),
                        ),
                    )
            else:
                for fm in _extract_fallback_metrics_from_cards(doc.doc_id, cards):
                    self.conn.execute(
                        "INSERT OR REPLACE INTO metrics (metric_id, doc_id, owner_clause_id, raw_span, operator, "
                        "numeric_value, unit, extensions_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            fm["metric_id"],
                            doc.doc_id,
                            fm["owner_clause_id"],
                            fm["raw_span"],
                            fm["operator"],
                            float(fm["numeric_value"]),
                            fm["unit"],
                            json.dumps(fm["extensions"], ensure_ascii=False),
                        ),
                    )

            # 5) `page_manifests`
            if canonical_batch is not None and canonical_batch.pages:
                for pm in canonical_batch.pages:
                    self.conn.execute(
                        "INSERT OR REPLACE INTO page_manifests (doc_id, page_no, width_pt, height_pt, rotation_deg, "
                        "deskew_angle_deg, parse_mode, garble_ratio_before, garble_ratio_after, seal_detected, "
                        "page_image_rel_path, purified_image_rel_path, visual_embeddings_ref, extensions_json) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            doc.doc_id,
                            int(pm.page_no),
                            pm.width_pt,
                            pm.height_pt,
                            int(pm.rotation_deg),
                            float(pm.deskew_angle_deg),
                            pm.parse_mode,
                            float(pm.garble_ratio_before),
                            float(pm.garble_ratio_after),
                            1 if pm.seal_detected else 0,
                            pm.page_image_rel_path,
                            pm.purified_image_rel_path,
                            pm.visual_embeddings_ref,
                            json.dumps(pm.extensions, ensure_ascii=False),
                        ),
                    )
            else:
                eff_pages = max(1, int(total_pages))
                for p_i in range(1, eff_pages + 1):
                    self.conn.execute(
                        "INSERT OR REPLACE INTO page_manifests (doc_id, page_no, parse_mode) VALUES (?, ?, 'NATIVE_DIGITAL')",
                        (doc.doc_id, p_i),
                    )

            # 6) `handoff_manifests`
            if canonical_batch is not None and canonical_batch.handoff_manifest is not None:
                hm = canonical_batch.handoff_manifest
                hid = hm.handoff_id if hm.handoff_id.startswith(f"{doc.doc_id}::") else f"{doc.doc_id}::{hm.handoff_id}"
                self.conn.execute(
                    "INSERT OR REPLACE INTO handoff_manifests (handoff_id, doc_id, schema_version, producer_name, "
                    "producer_version, capabilities_json, telemetry_json, retrieval_hints_json, extensions_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        hid,
                        doc.doc_id,
                        hm.schema_version,
                        hm.producer_name,
                        hm.producer_version,
                        json.dumps(hm.capabilities, ensure_ascii=False),
                        json.dumps(hm.telemetry, ensure_ascii=False),
                        json.dumps(hm.retrieval_hints, ensure_ascii=False),
                        json.dumps(hm.extensions, ensure_ascii=False),
                        int(hm.created_at or now_ts),
                    ),
                )
            elif handoff_envelope is not None:
                self.conn.execute(
                    "INSERT OR REPLACE INTO handoff_manifests (handoff_id, doc_id, schema_version, producer_name, "
                    "producer_version, capabilities_json, telemetry_json, retrieval_hints_json, extensions_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        f"{doc.doc_id}::{handoff_envelope.handoff_id}",
                        doc.doc_id,
                        handoff_envelope.schema_version,
                        handoff_envelope.producer.name,
                        handoff_envelope.producer.version,
                        json.dumps(handoff_envelope.producer.capabilities, ensure_ascii=False),
                        json.dumps(handoff_envelope.telemetry, ensure_ascii=False),
                        json.dumps(handoff_envelope.retrieval_hints.model_dump(mode="json"), ensure_ascii=False),
                        json.dumps(handoff_envelope.extensions, ensure_ascii=False),
                        now_ts,
                    ),
                )
            else:
                self.conn.execute(
                    "INSERT OR REPLACE INTO handoff_manifests (handoff_id, doc_id, schema_version, producer_name, "
                    "producer_version, capabilities_json, telemetry_json, retrieval_hints_json, extensions_json, created_at) "
                    "VALUES (?, ?, '1.2', 'compliancerag-track-a', '2.2.0', ?, '{}', '{}', '{}', ?)",
                    (
                        f"{doc.doc_id}::hoff_native",
                        doc.doc_id,
                        json.dumps(["clauses", "probes", doc.genre_adapter.value], ensure_ascii=False),
                        now_ts,
                    ),
                )

            # 7) `artifacts` (merge adapter artifacts + upstream `canonical_batch.artifacts`)
            merged_artifacts: dict[str, dict[str, Any]] = {}
            for art in artifacts or []:
                merged_artifacts[str(art["artifact_id"])] = art
            if canonical_batch is not None:
                seen_rel_kinds = {
                    (str(a.get("rel_path") or ""), str(a.get("artifact_kind") or ""))
                    for a in merged_artifacts.values()
                    if a.get("rel_path")
                }
                for u_art in canonical_batch.artifacts:
                    rel_str = str(u_art.rel_path or "")
                    norm_kind = "figure" if u_art.artifact_kind == "figure_crop" else u_art.artifact_kind
                    if rel_str and ((rel_str, norm_kind) in seen_rel_kinds or (rel_str, "figure") in seen_rel_kinds):
                        continue
                    aid = (
                        u_art.artifact_id
                        if u_art.artifact_id.startswith(f"{doc.doc_id}::")
                        else f"{doc.doc_id}::{u_art.artifact_id}"
                    )
                    if aid in merged_artifacts:
                        continue
                    pg = int(u_art.page_no or 1)
                    merged_artifacts[aid] = {
                        "artifact_id": aid,
                        "owner_clause_id": _remap_owner_cid(u_art.owner_clause_id, fallback_page=pg),
                        "artifact_kind": norm_kind,
                        "rel_path": rel_str,
                        "media_type": u_art.media_type or "application/octet-stream",
                        "sha256": u_art.sha256 or "",
                        "page_no": pg,
                        "locator": u_art.locator or {"page": pg},
                        "metadata": u_art.metadata or {},
                    }

            for art in merged_artifacts.values():
                self.conn.execute(
                    "INSERT OR REPLACE INTO artifacts (artifact_id, doc_id, owner_clause_id, artifact_kind, "
                    "rel_path, media_type, sha256, page_no, locator_json, metadata_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        art["artifact_id"],
                        doc.doc_id,
                        art.get("owner_clause_id"),
                        art.get("artifact_kind", "figure"),
                        art.get("rel_path", ""),
                        art.get("media_type", "image/png"),
                        art.get("sha256", ""),
                        int(art.get("page_no", 1)),
                        json.dumps(art.get("locator", {}), ensure_ascii=False),
                        json.dumps(art.get("metadata", {}), ensure_ascii=False),
                        now_ts,
                    ),
                )

            # 8) `quality_alerts`
            for al in alerts or []:
                mapped_owner = _remap_owner_cid(al.owner_clause_id, fallback_page=al.page_no)
                self.conn.execute(
                    "INSERT OR REPLACE INTO quality_alerts (alert_id, doc_id, owner_clause_id, owner_table_id, "
                    "reason, suspect_text, confidence_score, page_no, bbox_json, raw_crop_image_rel_path, "
                    "extensions_json, job_id, severity_score, diagnostic_detail, review_status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        al.alert_id,
                        doc.doc_id,
                        mapped_owner,
                        al.owner_table_id,
                        al.reason,
                        al.suspect_text,
                        float(al.confidence_score),
                        int(al.page_no),
                        json.dumps(al.bbox, ensure_ascii=False),
                        al.raw_crop_image_rel_path,
                        json.dumps(al.extensions, ensure_ascii=False),
                        job_id,
                        float(al.severity_score),
                        al.diagnostic_detail,
                        al.review_status,
                        now_ts,
                    ),
                )

    def record_outbox_and_watermark(
        self,
        *,
        op_type: str,
        payload: dict[str, Any],
        lance_version: int,
        probes: list[SearchProbeChunk] | None = None,
        status: str = "COMMITTED",
    ) -> str:
        """Persist `index_outbox` MVCC record, advance `sync_watermark`, and sync probe embedding status."""
        batch_id = f"outbox_{uuid.uuid4().hex[:12]}"
        now_ts = int(time.time())
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO index_outbox (batch_id, op_type, payload_json, status, target_lance_version, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    batch_id,
                    op_type,
                    json.dumps(payload, ensure_ascii=False),
                    status,
                    int(lance_version),
                    now_ts,
                ),
            )
            if status == "COMMITTED" and int(lance_version) >= 0:
                self.conn.execute(
                    "INSERT INTO sync_watermark (singleton_id, committed_lance_version, updated_at) "
                    "VALUES (1, ?, ?) "
                    "ON CONFLICT(singleton_id) DO UPDATE SET "
                    "committed_lance_version = excluded.committed_lance_version, "
                    "updated_at = excluded.updated_at",
                    (int(lance_version), now_ts),
                )
            if probes:
                for p in probes:
                    self.conn.execute(
                        "UPDATE search_probes SET embedding_status = ?, embedding_model = ? WHERE chunk_id = ?",
                        (p.embedding_status, p.embedding_model, p.chunk_id),
                    )
        return batch_id

    def _insert_probes_in_tx(self, probes: list[SearchProbeChunk]) -> None:
        for p in probes:
            self.conn.execute(
                "INSERT OR REPLACE INTO search_probes (chunk_id, clause_id, parent_chunk_id, chunk_kind, "
                "doc_id, corpus_layer, norm_std_code, std_family, version_tag, clause_path, anchor_uri, "
                "effective_from, effective_to, status, is_mandatory_bold, deontic_level, verification_state, "
                "text_clean, bm25_body, bm25_crumb, normative_digest, embedding_status, embedding_model) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    p.chunk_id,
                    p.clause_id,
                    p.parent_chunk_id,
                    p.chunk_kind,
                    p.doc_id,
                    p.corpus_layer,
                    p.norm_std_code,
                    p.std_family,
                    p.version_tag,
                    p.clause_path,
                    p.anchor_uri,
                    int(p.effective_from),
                    int(p.effective_to),
                    p.status,
                    int(bool(p.is_mandatory_bold)),
                    int(p.deontic_level),
                    p.verification_state,
                    p.text_clean,
                    p.bm25_body or p.text_clean,
                    p.bm25_crumb,
                    p.normative_digest,
                    p.embedding_status,
                    p.embedding_model,
                ),
            )
            self.conn.execute(
                "INSERT INTO probes_fts_trigram (chunk_id, clause_id, doc_id, norm_std_code, clause_path, text_clean) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (p.chunk_id, p.clause_id, p.doc_id, p.norm_std_code, p.clause_path, p.text_clean),
            )

    def update_clause_validity_metadata_only(
        self,
        clause_id: str,
        *,
        validity_status: ValidityStatus,
        replaced_by_anchor_uri: str | None = None,
        status_note: str = "",
    ) -> tuple[str, str]:
        """Flip clause validity_status & meta_hash WITHOUT changing normative_digest."""
        with self.lock:
            row = self.conn.execute(
                "SELECT c.*, d.authority_tier FROM clauses c JOIN documents d ON c.doc_id = d.doc_id WHERE c.clause_id = ?",
                (clause_id,),
            ).fetchone()
            if not row:
                raise KeyError(f"clause_id not found: {clause_id}")
            new_meta = compute_card_meta_hash(
                validity_status=validity_status.value,
                replaced_by_anchor_uri=replaced_by_anchor_uri,
                authority_tier=str(row["authority_tier"]),
                effective_from=int(row["effective_from"] or 0),
                effective_to=int(row["effective_to"] or 9999999999),
                status_note=status_note,
            )
            with self.conn:
                self.conn.execute(
                    "UPDATE clauses SET validity_status = ?, replaced_by_anchor_uri = ?, status_note = ?, meta_hash = ? "
                    "WHERE clause_id = ?",
                    (validity_status.value, replaced_by_anchor_uri, status_note, new_meta, clause_id),
                )
                self.conn.execute(
                    "UPDATE search_probes SET status = ? WHERE clause_id = ?",
                    (validity_status.value, clause_id),
                )
                self._flag_bookmark_notes_for_tokens(
                    [clause_id, str(row["anchor_uri"])],
                    hint=f"书签条款 {row['clause_path']} 状态变更为 {validity_status.value}",
                )
            return str(row["normative_digest"]), new_meta

    def set_document_enabled(self, doc_id: str, *, is_enabled: bool) -> dict[str, Any]:
        now_ts = int(time.time())
        with self.lock:
            row = self.conn.execute("SELECT doc_id FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
            if not row:
                raise KeyError(f"doc_id not found: {doc_id}")
            with self.conn:
                self.conn.execute(
                    "UPDATE documents SET is_enabled = ?, updated_at = ? WHERE doc_id = ?",
                    (1 if is_enabled else 0, now_ts, doc_id),
                )
            updated = self.conn.execute("SELECT * FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
            out = dict(updated)
            out["is_enabled"] = bool(out.get("is_enabled", 1))
            return out

    def set_clause_muted(self, clause_id: str, *, is_muted: bool) -> dict[str, Any]:
        with self.lock:
            row = self.conn.execute(
                "SELECT clause_id, doc_id FROM clauses WHERE clause_id = ? OR anchor_uri = ? LIMIT 1",
                (clause_id, clause_id),
            ).fetchone()
            if not row:
                raise KeyError(f"clause_id not found: {clause_id}")
            cid = str(row["clause_id"])
            with self.conn:
                self.conn.execute("UPDATE clauses SET is_muted = ? WHERE clause_id = ?", (1 if is_muted else 0, cid))
            return {"clause_id": cid, "doc_id": str(row["doc_id"]), "is_muted": bool(is_muted)}

    def delete_document_with_tombstone(self, doc_id: str) -> dict[str, Any]:
        """Physically remove document while recording tombstone & preserving bookmark_notes (BM-07)."""
        with self.lock:
            doc_row = self.conn.execute(
                "SELECT doc_id, title, norm_std_code, doc_role, enterprise_id FROM documents WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()
            if not doc_row:
                raise KeyError(f"doc_id not found: {doc_id}")
            clause_rows = self.conn.execute(
                "SELECT clause_id, anchor_uri FROM clauses WHERE doc_id = ?", (doc_id,)
            ).fetchall()
            tokens = [doc_id, str(doc_row["norm_std_code"])] + [
                x for r in clause_rows for x in (str(r["clause_id"]), str(r["anchor_uri"]))
            ]
            now_ts = int(time.time())
            with self.conn:
                self.conn.execute(
                    "INSERT OR REPLACE INTO tombstone_docs (doc_id, title, norm_std_code, deleted_at) VALUES (?, ?, ?, ?)",
                    (doc_id, str(doc_row["title"]), str(doc_row["norm_std_code"]), now_ts),
                )
                self._flag_bookmark_notes_for_tokens(
                    tokens,
                    hint=f"关联源文档《{doc_row['title']}》已由用户移除",
                )
                if doc_row["enterprise_id"] is not None or doc_row["doc_role"] == "CORP_ACTIVE_RULE":
                    self.conn.execute("DELETE FROM override_ops WHERE doc_id = ?", (doc_id,))
                self.conn.execute(
                    "DELETE FROM citations WHERE src_clause_id IN (SELECT clause_id FROM clauses WHERE doc_id = ?)",
                    (doc_id,),
                )
                self.conn.execute(
                    "DELETE FROM jtms_rev_adj WHERE downstream_clause_id IN (SELECT clause_id FROM clauses WHERE doc_id = ?)",
                    (doc_id,),
                )
                self.conn.execute("DELETE FROM clauses_fts_trigram WHERE doc_id = ?", (doc_id,))
                self.conn.execute("DELETE FROM probes_fts_trigram WHERE doc_id = ?", (doc_id,))
                self.conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
            return {"deleted": True, "deleted_doc_id": doc_id, "tombstone_recorded": True}

    def upsert_bookmark_note(
        self,
        *,
        scope_type: str,
        note_content: str,
        enterprise_id: str | None = None,
        note_id: str | None = None,
        todo_status: str = "NONE",
        bookmarked_uris: list[str] | None = None,
        ack_change_alert: bool = False,
    ) -> dict[str, Any]:
        if scope_type == "ENTERPRISE_PRIVATE" and not enterprise_id:
            raise ValueError("ENTERPRISE_PRIVATE bookmark note MUST specify enterprise_id")
        nid = note_id or f"note_{uuid.uuid4().hex[:8]}"
        now_ts = int(time.time())
        uris_json = json.dumps(bookmarked_uris or [], ensure_ascii=False)
        with self.lock:
            prev = (
                self.conn.execute(
                    "SELECT has_doc_change_alert, change_alert_hint FROM bookmark_notes WHERE note_id = ?",
                    (nid,),
                ).fetchone()
                if note_id
                else None
            )
            has_alert = 0 if (ack_change_alert or prev is None) else int(prev["has_doc_change_alert"] or 0)
            alert_hint = "" if (ack_change_alert or prev is None) else str(prev["change_alert_hint"] or "")
            with self.conn:
                self.conn.execute(
                    "INSERT OR REPLACE INTO bookmark_notes (note_id, scope_type, enterprise_id, note_content, "
                    "todo_status, bookmarked_uris_json, has_doc_change_alert, change_alert_hint, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        nid,
                        scope_type,
                        enterprise_id if scope_type == "ENTERPRISE_PRIVATE" else None,
                        note_content,
                        todo_status,
                        uris_json,
                        has_alert,
                        alert_hint,
                        now_ts,
                    ),
                )
            row = self.conn.execute("SELECT * FROM bookmark_notes WHERE note_id = ?", (nid,)).fetchone()
            out = dict(row)
            out["bookmarked_uris"] = json.loads(str(out.get("bookmarked_uris_json") or "[]"))
            out["has_doc_change_alert"] = bool(out.get("has_doc_change_alert", 0))
            return out

    def list_bookmark_notes(self, enterprise_id: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM bookmark_notes WHERE scope_type = 'PERSONAL_GENERAL' "
                "OR (scope_type = 'ENTERPRISE_PRIVATE' AND enterprise_id = ?) ORDER BY updated_at DESC, note_id",
                (enterprise_id,),
            ).fetchall()
            return [
                {
                    **dict(r),
                    "bookmarked_uris": json.loads(str(r["bookmarked_uris_json"] or "[]")),
                    "has_doc_change_alert": bool(r["has_doc_change_alert"]),
                }
                for r in rows
            ]

    def _flag_bookmark_notes_for_doc_change(self, doc_ids: list[str], *, norm_std_code: str, hint: str) -> None:
        tokens = list(doc_ids)
        if norm_std_code and norm_std_code != "UNKNOWN_STD":
            tokens.append(norm_std_code)
        for did in doc_ids:
            for r in self.conn.execute("SELECT clause_id, anchor_uri FROM clauses WHERE doc_id = ?", (did,)).fetchall():
                tokens.extend([str(r["clause_id"]), str(r["anchor_uri"])])
        self._flag_bookmark_notes_for_tokens(tokens, hint=hint)

    def _flag_bookmark_notes_for_tokens(self, tokens: list[str], *, hint: str) -> None:
        clean_tokens = [t for t in set(tokens) if t]
        if not clean_tokens:
            return
        notes = self.conn.execute("SELECT note_id, bookmarked_uris_json FROM bookmark_notes").fetchall()
        for n in notes:
            raw_json = str(n["bookmarked_uris_json"] or "[]")
            if any(tok in raw_json for tok in clean_tokens):
                self.conn.execute(
                    "UPDATE bookmark_notes SET has_doc_change_alert = 1, change_alert_hint = ? WHERE note_id = ?",
                    (hint, str(n["note_id"])),
                )
