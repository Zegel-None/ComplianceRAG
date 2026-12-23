# SPDX-License-Identifier: MIT
"""Single-ruler 3-path hybrid probe retrieval & O(1) parent card deduplication engine."""

from __future__ import annotations

import contextlib
import os
import sqlite3
from typing import Any

from contracts.py.enums import DocRole, TrackScope, ValidityStatus
from contracts.py.models import EvidenceClauseHit, SearchKbRequest, SearchKbResponse

from .lance_index import LanceProbeIndex
from .region import (
    expand_region_ancestors,
    is_international_doc,
    region_matches_enterprise,
    sanitize_online_search_suggestion,
)
from .search_assembly import (
    assemble_evidence_hit,
    compute_hybrid_rerank_score,
    extract_query_concepts,
    extract_query_tokens,
    optional_http_rerank,
    parse_query_identifiers,
)
from .sqlite_kb import SqliteKbStore


class HybridKbSearchEngine:
    """Unified 3-path probe recall + O(1) canonical card deduplication + dual-track isolation."""

    def __init__(
        self,
        kb: SqliteKbStore,
        lance: LanceProbeIndex,
        *,
        workbench_port: int = 18765,
        rerank_url: str | None = None,
    ) -> None:
        self.kb = kb
        self.lance = lance
        self.workbench_port = workbench_port
        self.rerank_url = rerank_url or os.environ.get("RAG8_RERANK_URL")

    def _build_enterprise_summary(
        self,
        active_ent: dict[str, Any] | None,
        eff_ent_id: str | None,
        ent_region: str,
        ancestor_chain: list[str],
    ) -> dict[str, Any] | None:
        if not active_ent:
            return None
        visible_notes = [
            {
                "note_id": str(n["note_id"]),
                "scope_type": str(n["scope_type"]),
                "enterprise_id": n.get("enterprise_id"),
                "note_content": str(n["note_content"]),
                "todo_status": str(n.get("todo_status") or "NONE"),
                "bookmarked_uris": list(n.get("bookmarked_uris") or []),
                "has_doc_change_alert": bool(n.get("has_doc_change_alert", 0)),
                "change_alert_hint": str(n.get("change_alert_hint") or ""),
                "updated_at": int(n.get("updated_at") or 0),
            }
            for n in self.kb.list_bookmark_notes(eff_ent_id)
        ]
        open_todos = [n for n in visible_notes if n["todo_status"] == "OPEN_TODO"]
        return {
            "enterprise_id": str(active_ent["enterprise_id"]),
            "enterprise_name": str(active_ent["enterprise_name"]),
            "region_code": ent_region,
            "industry_tag": str(active_ent.get("industry_tag") or ""),
            "background_note": str(active_ent.get("background_note") or ""),
            "region_ancestor_chain": ancestor_chain,
            "open_todos": open_todos,
            "recent_notes": visible_notes[:20],
        }

    def search(self, req: SearchKbRequest) -> SearchKbResponse:
        active_ent = self._resolve_enterprise(req.enterprise_id)
        eff_ent_id = str(active_ent["enterprise_id"]) if active_ent else req.enterprise_id
        ent_region = str(active_ent["region_code"]) if active_ent else "CN"
        ancestor_chain = expand_region_ancestors(ent_region)
        ent_summary = self._build_enterprise_summary(active_ent, eff_ent_id, ent_region, ancestor_chain)
        has_intl = self._check_has_intl_stds()

        if req.query == "__CONTEXT_PING__":
            return SearchKbResponse(
                active_enterprise_summary=ent_summary,
                has_intl_stds_in_kb=has_intl,
                extra_meta={"region_ancestor_chain": ancestor_chain, "context_ping": True},
            )

        score_map: dict[str, dict[str, float]] = {}
        explicit_repealed_allow: set[str] = set()

        self._recall_exact_identifiers(req.query, score_map, explicit_repealed_allow, req.include_superseded)
        self._recall_fts_and_lexical(req.query, score_map, limit=max(req.top_k * 5, 50))
        self._recall_dense_vectors(
            req, score_map, limit=max(req.top_k * 5, 50), widen_superseded=bool(explicit_repealed_allow)
        )

        if not score_map:
            return self._build_response(req, ent_summary, active_ent, ancestor_chain, has_intl, [], [], [])

        rows = self._fetch_candidate_cards(list(score_map.keys()))
        q_tokens = extract_query_tokens(req.query)
        q_concepts = extract_query_concepts(req.query)

        domestic_cands: list[tuple[float, dict[str, Any]]] = []
        intl_cands: list[tuple[float, dict[str, Any]]] = []
        diff_cands: list[tuple[float, dict[str, Any]]] = []

        for r in rows:
            cid = str(r["clause_id"])
            did = str(r["doc_id"])
            doc_role = str(r["doc_role"])
            doc_ent = r["enterprise_id"]
            val_status = str(r["validity_status"])

            # 0) v2.2 Document enable/disable toggle (RFC-C01) & per-clause noise mute (拷问 49)
            if not bool(r.get("is_enabled", 1)) or bool(r.get("is_muted", 0)):
                continue

            # 1) Strict enterprise isolation (CORP_ACTIVE_RULE & private docs never cross enterprise_id)
            if (doc_ent is not None or doc_role == DocRole.CORP_ACTIVE_RULE.value) and (
                not eff_ent_id or str(doc_ent) != eff_ent_id
            ):
                continue

            # 2) Revision diff routing (BM-06) + HISTORICAL_ARCHIVE default silence (BM-05)
            is_diff_target = bool(req.exclude_corp_doc_id_to_diff and did == req.exclude_corp_doc_id_to_diff)
            if not is_diff_target and doc_role == DocRole.HISTORICAL_ARCHIVE.value and not req.include_historical_archive:
                continue

            # 3) Dual-state ACTIVE/SUPERSEDED gate + explicit repealed std fallback (BM-02)
            if (
                not req.include_superseded
                and val_status != ValidityStatus.ACTIVE.value
                and cid not in explicit_repealed_allow
            ):
                continue

            # 4) Point-in-time effective window
            if req.as_of_ts is not None:
                eff_from = int(r["effective_from"] or 0)
                eff_to = int(r["effective_to"] or 9999999999)
                if not (eff_from <= req.as_of_ts <= eff_to):
                    continue

            # 5) Domestic vs International & upward administrative region cascade (BM-03 / BM-04)
            is_intl = is_international_doc(r["region_code"], r["language"], str(r["norm_std_code"]))
            if not is_intl and not region_matches_enterprise(r["region_code"], ent_region):
                continue

            raw_sc = score_map[cid]
            sc = compute_hybrid_rerank_score(q_tokens, q_concepts, r, raw_sc, req.rerank_tier)
            min_floor = 0.14 if req.rerank_tier == "none" else 0.25
            if raw_sc["exact"] <= 0.0 and sc < min_floor:
                continue
            if is_diff_target:
                diff_cands.append((sc, r))
            elif is_intl:
                intl_cands.append((sc, r))
            else:
                domestic_cands.append((sc, r))

        domestic_cands = optional_http_rerank(req.query, domestic_cands, req.rerank_tier, self.rerank_url)
        intl_cands = optional_http_rerank(req.query, intl_cands, req.rerank_tier, self.rerank_url)
        diff_cands.sort(key=lambda x: x[0], reverse=True)

        if req.track_scope == TrackScope.CN_ONLY:
            intl_cands = []
        elif req.track_scope == TrackScope.INTL_ONLY:
            domestic_cands = []

        cite_idx = 1
        dom_hits: list[EvidenceClauseHit] = []
        for sc, rec in domestic_cands[: req.top_k]:
            dom_hits.append(
                self.assemble_single_clause_hit(rec, enterprise_id=eff_ent_id, citation_index=cite_idx, final_score=sc)
            )
            cite_idx += 1

        intl_hits: list[EvidenceClauseHit] = []
        for sc, rec in intl_cands[: req.top_k]:
            intl_hits.append(
                self.assemble_single_clause_hit(rec, enterprise_id=eff_ent_id, citation_index=cite_idx, final_score=sc)
            )
            cite_idx += 1

        diff_hits: list[EvidenceClauseHit] = []
        for sc, rec in diff_cands[: req.top_k]:
            diff_hits.append(
                self.assemble_single_clause_hit(rec, enterprise_id=eff_ent_id, citation_index=cite_idx, final_score=sc)
            )
            cite_idx += 1

        return self._build_response(
            req, ent_summary, active_ent, ancestor_chain, has_intl, dom_hits, intl_hits, diff_hits
        )

    def assemble_single_clause_hit(
        self,
        rec: dict[str, Any],
        *,
        enterprise_id: str | None = None,
        citation_index: int = 1,
        final_score: float = 1.0,
    ) -> EvidenceClauseHit:
        return assemble_evidence_hit(
            self.kb,
            rec,
            enterprise_id=enterprise_id,
            citation_index=citation_index,
            final_score=final_score,
            workbench_port=self.workbench_port,
        )

    def _resolve_enterprise(self, enterprise_id: str | None) -> dict[str, Any] | None:
        if enterprise_id:
            with self.kb.lock:
                row = self.kb.conn.execute(
                    "SELECT * FROM enterprises WHERE enterprise_id = ?", (enterprise_id,)
                ).fetchone()
            return dict(row) if row else None
        return self.kb.get_active_enterprise()

    def _check_has_intl_stds(self) -> bool:
        with self.kb.lock:
            rows = self.kb.conn.execute(
                "SELECT region_code, language, norm_std_code FROM documents WHERE is_enabled = 1 LIMIT 500"
            ).fetchall()
        return any(is_international_doc(r["region_code"], r["language"], str(r["norm_std_code"])) for r in rows)

    @staticmethod
    def _bump(score_map: dict[str, dict[str, float]], cid: str, channel: str, val: float) -> None:
        slot = score_map.setdefault(cid, {"exact": 0.0, "lex": 0.0, "dense": 0.0})
        slot[channel] = max(slot[channel], val)

    def _recall_exact_identifiers(
        self,
        query: str,
        score_map: dict[str, dict[str, float]],
        explicit_repealed_allow: set[str],
        include_superseded: bool,
    ) -> None:
        std_codes, clause_paths, cas_list = parse_query_identifiers(query)
        with self.kb.lock:
            for sc in std_codes:
                if clause_paths:
                    ph = ",".join("?" * len(clause_paths))
                    rows = self.kb.conn.execute(
                        f"SELECT c.clause_id, c.validity_status FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                        f"WHERE d.is_enabled = 1 AND c.is_muted = 0 "
                        f"AND (d.norm_std_code = ? OR d.norm_std_code LIKE ?) AND c.clause_path IN ({ph})",
                        (sc, f"{sc}%", *clause_paths),
                    ).fetchall()
                else:
                    rows = self.kb.conn.execute(
                        "SELECT c.clause_id, c.validity_status FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                        "WHERE d.is_enabled = 1 AND c.is_muted = 0 "
                        "AND (d.norm_std_code = ? OR d.norm_std_code LIKE ?) LIMIT 25",
                        (sc, f"{sc}%"),
                    ).fetchall()
                has_active = any(str(r["validity_status"]) == "ACTIVE" for r in rows)
                for r in rows:
                    cid = str(r["clause_id"])
                    self._bump(score_map, cid, "exact", 1.0 if clause_paths else 0.85)
                    if not include_superseded and not has_active:
                        explicit_repealed_allow.add(cid)

            if clause_paths and not std_codes:
                ph = ",".join("?" * len(clause_paths))
                for r in self.kb.conn.execute(
                    f"SELECT c.clause_id FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                    f"WHERE d.is_enabled = 1 AND c.is_muted = 0 AND c.clause_path IN ({ph}) LIMIT 30",
                    clause_paths,
                ).fetchall():
                    self._bump(score_map, str(r["clause_id"]), "exact", 0.8)

            for cas in cas_list:
                for r in self.kb.conn.execute(
                    "SELECT c.clause_id FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                    "WHERE d.is_enabled = 1 AND c.is_muted = 0 "
                    "AND (d.doc_subject_meta_json LIKE ? OR c.body_text LIKE ?) LIMIT 30",
                    (f"%{cas}%", f"%{cas}%"),
                ).fetchall():
                    self._bump(score_map, str(r["clause_id"]), "exact", 0.95)

    def _recall_fts_and_lexical(
        self, query: str, score_map: dict[str, dict[str, float]], *, limit: int
    ) -> None:
        tokens = extract_query_tokens(query)
        trigram_terms = [t for t in tokens if len(t) >= 3 and '"' not in t][:8]
        with self.kb.lock:
            if trigram_terms:
                fts_expr = " OR ".join(f'"{t}"' for t in trigram_terms)
                with contextlib.suppress(sqlite3.OperationalError):
                    rows = self.kb.conn.execute(
                        "SELECT clause_id, bm25(probes_fts_trigram) AS rk FROM probes_fts_trigram "
                        "WHERE probes_fts_trigram MATCH ? ORDER BY rk LIMIT ?",
                        (fts_expr, limit),
                    ).fetchall()
                    for idx, r in enumerate(rows):
                        self._bump(score_map, str(r["clause_id"]), "lex", max(0.25, 0.9 - idx * 0.015))

            short_terms = [t for t in tokens if len(t) >= 2][:10]
            if short_terms:
                conds = " OR ".join("p.text_clean LIKE ?" for _ in short_terms)
                params = [f"%{t}%" for t in short_terms] + [limit]
                for r in self.kb.conn.execute(
                    f"SELECT p.clause_id, p.text_clean FROM search_probes p "
                    f"JOIN clauses c ON p.clause_id = c.clause_id "
                    f"JOIN documents d ON p.doc_id = d.doc_id "
                    f"WHERE d.is_enabled = 1 AND c.is_muted = 0 AND ({conds}) LIMIT ?",
                    params,
                ).fetchall():
                    txt_low = str(r["text_clean"]).lower()
                    hits = sum(1 for t in short_terms if t.lower() in txt_low)
                    self._bump(score_map, str(r["clause_id"]), "lex", min(0.95, 0.22 * hits))

    def _recall_dense_vectors(
        self,
        req: SearchKbRequest,
        score_map: dict[str, dict[str, float]],
        *,
        limit: int,
        widen_superseded: bool = False,
    ) -> None:
        for hit in self.lance.vector_search(
            req.query, limit=limit, include_superseded=(req.include_superseded or widen_superseded)
        ):
            ds = float(hit.get("dense_score", 0.0))
            if ds >= 0.18:
                self._bump(score_map, str(hit["clause_id"]), "dense", ds)

    def _fetch_candidate_cards(self, clause_ids: list[str]) -> list[dict[str, Any]]:
        ph = ",".join("?" * len(clause_ids))
        with self.kb.lock:
            rows = self.kb.conn.execute(
                f"SELECT c.*, d.title AS doc_title, d.std_code_raw, d.norm_std_code, d.version_tag, "
                f"d.doc_role, d.enterprise_id, d.genre_adapter, d.language, d.region_code, "
                f"d.authority_tier, d.is_enabled "
                f"FROM clauses c JOIN documents d ON c.doc_id = d.doc_id WHERE c.clause_id IN ({ph})",
                clause_ids,
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _build_response(
        req: SearchKbRequest,
        ent_summary: dict[str, Any] | None,
        active_ent: dict[str, Any] | None,
        ancestor_chain: list[str],
        has_intl: bool,
        dom_hits: list[EvidenceClauseHit],
        intl_hits: list[EvidenceClauseHit],
        diff_hits: list[EvidenceClauseHit],
    ) -> SearchKbResponse:
        total_hits = len(dom_hits) + len(intl_hits)
        sanitized_q = sanitize_online_search_suggestion(req.query, active_ent)
        local_notice = (
            "本地合规知识库未检索到匹配的现行依据；如需联网补查公开政务/标准源，请使用已脱敏检索词。"
            if total_hits == 0
            else ""
        )
        return SearchKbResponse(
            active_enterprise_summary=ent_summary,
            has_intl_stds_in_kb=has_intl,
            domestic_hits=dom_hits,
            intl_hits=intl_hits,
            baseline_diff_hits=diff_hits,
            extra_meta={
                "region_ancestor_chain": ancestor_chain,
                "rerank_tier_used": "0.6b" if req.rerank_tier == "auto" else req.rerank_tier,
                "local_kb_hit_count": total_hits,
                "local_not_found_notice": local_notice,
                "sanitized_online_search_query": sanitized_q,
            },
        )
