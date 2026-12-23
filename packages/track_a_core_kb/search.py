# SPDX-License-Identifier: MIT
"""`RAG-Retrieval` Rank-Core v2 4-route hybrid search + 1024-dim Qwen3 + `AbstainGate` + chemical alias bridge.

REDLINES:
- Zero SQL `LIKE '%...%'` full-table scans!
- Zero `list_bookmark_notes` / `citations` / `artifacts` N+1 queries!
- Full `RAG-Retrieval` Rank-Core v2 (`analyze_query`, `PROFILES`, `fuse_rrf`, `rerank_stage`,
  `TieredQwen3Reranker`, `_compute_structural_prior`, `decide_abstain` `AbstainGate`) while
  preserving all ComplianceRAG compliance gates (`is_enabled`, `is_muted`, `doc_role`, tenant isolation,
  `ACTIVE/SUPERSEDED` + explicit repealed fallback, GB/T 2260 region cascade, `CN_ONLY/INTL_ONLY/DUAL_COMPARE`).
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
from dataclasses import replace
from typing import Any

from rag_retrieval.hybrid_search import _DOMAIN_SINGLE_CHARS, _passes_lexical_floor
from rag_retrieval.llama_runtime import (
    TieredQwen3Reranker,
    parse_query_structural_signals,
)
from rag_retrieval.ranking.abstain import decide_abstain
from rag_retrieval.ranking.contracts import Candidate, RouteHit
from rag_retrieval.ranking.fusion import fuse_rrf
from rag_retrieval.ranking.pipeline import (
    _compute_structural_prior,
    _extract_literal_symbol_tokens,
)
from rag_retrieval.ranking.profiles import PROFILES, RankingProfile
from rag_retrieval.ranking.query_analysis import (
    DOMAIN_SYNONYMS,
    QueryAnalysis,
    analyze_query,
)
from rag_retrieval.ranking.rerank import rerank_stage
from rag_retrieval.ranking.table_units import aggregate_tables

from contracts.py.enums import DocRole, TrackScope, ValidityStatus
from contracts.py.models import EvidenceClauseHit, SearchKbRequest, SearchKbResponse

from .bridges.gpu_rerank_bridge import (
    get_managed_gpu_reranker,
    is_local_gpu_reranker_available,
)
from .chemical_aliases import ChemicalAliasResolution, resolve_query_chemical_aliases
from .hashing import split_std_family_safe
from .lance_index import LanceProbeIndex, get_embed_backend_device
from .region import (
    expand_region_ancestors,
    is_international_doc,
    region_matches_enterprise,
    sanitize_online_search_suggestion,
)
from .runtime_flags import (
    get_retrieval_profile_override,
    normalize_openai_base_url,
    require_real_engines,
)
from .search_assembly import (
    AUTHORITY_PRIOR_BONUS,
    assemble_evidence_hit,
    extract_query_tokens,
    parse_query_identifiers,
    preload_assembly_context,
)
from .sqlite_kb import SqliteKbStore


def _clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def _prefix_upper_bound(prefix: str) -> str:
    """B-Tree range scan upper bound (`code >= prefix AND code < upper`), replacing `LIKE 'prefix%'`."""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1) if prefix else "\uffff"


class HybridKbSearchEngine:
    """Rank-Core v2 4-route hybrid probe retrieval + O(1) parent card assembly + `AbstainGate`."""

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
        raw_rr = rerank_url or os.environ.get("COMPLIANCE_RAG_RERANK_URL")
        self.rerank_base_url = normalize_openai_base_url(raw_rr)

    def _build_enterprise_summary(
        self,
        active_ent: dict[str, Any] | None,
        eff_ent_id: str | None,
        ent_region: str,
        ancestor_chain: list[str],
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        raw_notes = self.kb.list_bookmark_notes(eff_ent_id)
        if not active_ent:
            return None, raw_notes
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
            for n in raw_notes
        ]
        open_todos = [n for n in visible_notes if n["todo_status"] == "OPEN_TODO"]
        return (
            {
                "enterprise_id": str(active_ent["enterprise_id"]),
                "enterprise_name": str(active_ent["enterprise_name"]),
                "region_code": ent_region,
                "industry_tag": str(active_ent.get("industry_tag") or ""),
                "background_note": str(active_ent.get("background_note") or ""),
                "region_ancestor_chain": ancestor_chain,
                "open_todos": open_todos,
                "recent_notes": visible_notes[:20],
            },
            raw_notes,
        )

    def _resolve_ranking_profile_and_reranker(
        self,
        req: SearchKbRequest,
    ) -> tuple[RankingProfile, TieredQwen3Reranker | None]:
        override = get_retrieval_profile_override()
        is_lex_embedder = bool(getattr(self.lance.embedder, "is_lexical_only", False))

        if override == "cpu_lexical" or is_lex_embedder:
            prof = PROFILES["cpu_lexical"]
            if req.rerank_tier == "none":
                prof = replace(prof, rerank_mode="none")
                return prof, None
            return prof, TieredQwen3Reranker(base_url=None)

        if self.rerank_base_url and req.rerank_tier != "none":
            base_prof = PROFILES["gpu_dense"]
            mode_map = {"auto": "auto", "0.6b": "fast", "4b": "strong"}
            eff_mode = mode_map.get(req.rerank_tier, "fast")
            return replace(base_prof, rerank_mode=eff_mode), TieredQwen3Reranker(base_url=self.rerank_base_url)

        if req.rerank_tier != "none" and override != "cpu_dense" and is_local_gpu_reranker_available():
            base_prof = PROFILES["gpu_dense"]
            return replace(base_prof, rerank_mode="fast"), get_managed_gpu_reranker()

        base_prof = PROFILES["cpu_dense"] if override in (None, "cpu_dense") else PROFILES[override]
        if not self.rerank_base_url and base_prof.rerank_mode not in ("none", "cpu_heuristic"):
            base_prof = replace(base_prof, rerank_mode="none")
        if req.rerank_tier == "none":
            base_prof = replace(base_prof, rerank_mode="none")
        return base_prof, None

    def search(self, req: SearchKbRequest) -> SearchKbResponse:
        active_ent = self._resolve_enterprise(req.enterprise_id)
        eff_ent_id = str(active_ent["enterprise_id"]) if active_ent else req.enterprise_id
        ent_region = str(active_ent["region_code"]) if active_ent else "CN"
        ancestor_chain = expand_region_ancestors(ent_region)
        ent_summary, preloaded_notes = self._build_enterprise_summary(
            active_ent, eff_ent_id, ent_region, ancestor_chain
        )
        has_intl = self._check_has_intl_stds()

        if req.query == "__CONTEXT_PING__":
            return SearchKbResponse(
                active_enterprise_summary=ent_summary,
                has_intl_stds_in_kb=has_intl,
                extra_meta={
                    "region_ancestor_chain": ancestor_chain,
                    "context_ping": True,
                    "matched_chemical_aliases": [],
                },
            )

        q_stripped = (req.query or "").strip()
        if not q_stripped:
            return self._build_response(
                req,
                ent_summary,
                active_ent,
                ancestor_chain,
                has_intl,
                [],
                [],
                [],
                matched_aliases=[],
                ranking_profile="cpu_lexical",
                abstained=False,
                abstain_reasons=[],
            )

        # 1. Chemical / semiconductor special-gas colloquial alias bridge (拷问 51B)
        alias_res = resolve_query_chemical_aliases(q_stripped, kb=self.kb, enterprise_id=eff_ent_id)
        profile, reranker = self._resolve_ranking_profile_and_reranker(req)

        # 2. Rank-Core v2 query analysis (+ extended std_families including SEMI/NFPA/OSHA/Q-codes)
        base_analysis = analyze_query(
            q_stripped,
            long_query_chars=int(profile.long_query_chars),
            long_query_keywords=int(profile.long_query_keywords),
        )
        std_codes, ext_std_families, clause_paths, cas_list = parse_query_identifiers(q_stripped)
        for exp_cas in alias_res.expansion_cas:
            if exp_cas not in cas_list:
                cas_list.append(exp_cas)

        merged_std_fams = tuple(dict.fromkeys([*base_analysis.std_families, *ext_std_families]))
        analysis = replace(base_analysis, std_families=merged_std_fams)

        # 3. Execute 4 Rank-Core v2 routes: `exact`, `bm25` (LanceDB Tantivy dual-field Jieba), `trigram` (FTS5), `dense` (1024-dim Qwen3)
        route_results: dict[str, list[tuple[RouteHit, dict[str, Any]]]] = {}
        explicit_repealed_allow: set[str] = set()

        lex_limit = max(req.top_k * int(profile.lexical_pool_mult), int(profile.lexical_pool_min), 48)
        dense_limit = max(req.top_k * int(profile.dense_pool_mult), int(profile.dense_pool_min), 120)

        sig_top = parse_query_structural_signals(q_stripped)
        table_nums = [str(tn).strip() for tn in (sig_top.get("table_nums") or []) if str(tn).strip()]

        if "exact" in profile.routes:
            exact_hits = self._route_exact(
                std_codes=std_codes,
                std_families=ext_std_families,
                clause_paths=clause_paths,
                table_nums=table_nums,
                cas_list=cas_list,
                include_superseded=req.include_superseded,
                explicit_repealed_allow=explicit_repealed_allow,
            )
            if exact_hits:
                route_results["exact"] = exact_hits

        widen_superseded = bool(req.include_superseded or explicit_repealed_allow)

        if "bm25" in profile.routes:
            bm25_hits = self._route_lance_bm25(
                analysis=analysis,
                alias_res=alias_res,
                crumb_boost=float(profile.bm25_crumb_boost),
                limit=lex_limit,
                include_superseded=widen_superseded,
            )
            if bm25_hits:
                route_results["bm25"] = bm25_hits

        if "trigram" in profile.routes:
            tri_hits = self._route_fts_trigram(
                query=q_stripped,
                alias_res=alias_res,
                limit=lex_limit,
            )
            if tri_hits:
                route_results["trigram"] = tri_hits

        dense_used = False
        if "dense" in profile.routes:
            dense_hits = self._route_dense_qwen3(
                query=q_stripped,
                alias_res=alias_res,
                limit=dense_limit,
                include_superseded=widen_superseded,
            )
            if dense_hits:
                route_results["dense"] = dense_hits
                dense_used = True

        if not route_results:
            catalog_families = self._fetch_visible_catalog_families(
                eff_ent_id, include_superseded=widen_superseded
            )
            abstain_dec = decide_abstain(
                analysis,
                [],
                catalog_families=catalog_families,
                profile=profile,
                dense_used=dense_used,
            )
            return self._build_response(
                req,
                ent_summary,
                active_ent,
                ancestor_chain,
                has_intl,
                [],
                [],
                [],
                matched_aliases=alias_res.matched_records,
                ranking_profile=profile.name,
                abstained=abstain_dec.abstain,
                abstain_reasons=list(abstain_dec.reasons),
            )

        # 4. Rank-Core v2 weighted RRF / dense_score_peak fusion + table slice aggregation
        exact_short_circuit = bool(
            route_results.get("exact")
            and any(r.get("_exact_clause_hit") for _, r in route_results.get("exact", ()))
        )
        fused_cands = fuse_rrf(route_results, profile, exact_short_circuit=exact_short_circuit)
        fused_cands = aggregate_tables(fused_cands, profile)
        if not fused_cands:
            return self._build_response(
                req,
                ent_summary,
                active_ent,
                ancestor_chain,
                has_intl,
                [],
                [],
                [],
                matched_aliases=alias_res.matched_records,
                ranking_profile=profile.name,
                abstained=False,
                abstain_reasons=[],
            )

        # 5. Hydrate candidate parent cards in ONE batched SQL query & apply ComplianceRAG upper-layer compliance gates
        card_map = self._fetch_candidate_cards([c.clause_id for c in fused_cands])
        domestic_cands: list[Candidate] = []
        intl_cands: list[Candidate] = []
        diff_cands: list[Candidate] = []

        for cand in fused_cands:
            rec = card_map.get(cand.clause_id)
            if rec is None:
                continue
            cid = str(rec["clause_id"])
            did = str(rec["doc_id"])
            doc_role = str(rec["doc_role"])
            doc_ent = rec["enterprise_id"]
            val_status = str(rec["validity_status"])

            # 0) v2.2 Document enable/disable toggle (RFC-C01) & per-clause noise mute (拷问 49)
            if not bool(rec.get("is_enabled", 1)) or bool(rec.get("is_muted", 0)):
                continue

            # 1) Strict enterprise tenant isolation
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
                eff_from = int(rec["effective_from"] or 0)
                eff_to = int(rec["effective_to"] or 9999999999)
                if not (eff_from <= req.as_of_ts <= eff_to):
                    continue

            # 5) Domestic vs International & upward GB/T 2260 administrative region cascade (BM-03 / BM-04)
            is_intl = is_international_doc(rec["region_code"], rec["language"], str(rec["norm_std_code"]))
            if not is_intl and not region_matches_enterprise(rec["region_code"], ent_region):
                continue

            self._populate_candidate_row(cand, rec, alias_res=alias_res)
            if is_diff_target:
                diff_cands.append(cand)
            elif is_intl:
                intl_cands.append(cand)
            else:
                domestic_cands.append(cand)

        if req.track_scope == TrackScope.CN_ONLY:
            intl_cands = []
        elif req.track_scope == TrackScope.INTL_ONLY:
            domestic_cands = []

        # 6. Rank-Core v2 L2 reranking, temperature calibration, structural prior, and AbstainGate per track
        catalog_families = self._fetch_visible_catalog_families(
            eff_ent_id, include_superseded=widen_superseded
        )

        ranked_dom, dom_abstain, dom_reasons = self._rank_and_gate_track(
            domestic_cands,
            analysis=analysis,
            profile=profile,
            reranker=reranker,
            catalog_families=catalog_families,
            dense_used=dense_used,
            top_k=req.top_k,
        )
        ranked_intl, intl_abstain, intl_reasons = self._rank_and_gate_track(
            intl_cands,
            analysis=analysis,
            profile=profile,
            reranker=reranker,
            catalog_families=catalog_families,
            dense_used=dense_used,
            top_k=req.top_k,
        )
        ranked_diff, _, _ = self._rank_and_gate_track(
            diff_cands,
            analysis=analysis,
            profile=profile,
            reranker=reranker,
            catalog_families=catalog_families,
            dense_used=dense_used,
            top_k=req.top_k,
            bypass_abstain=True,
        )

        has_specific_target = bool(std_codes or ext_std_families or clause_paths or cas_list)
        selected_dom = self._select_diverse_top_k(
            ranked_dom, req.top_k, has_specific_target=has_specific_target
        )
        selected_intl = self._select_diverse_top_k(
            ranked_intl, req.top_k, has_specific_target=has_specific_target
        )
        selected_diff = ranked_diff[: req.top_k]

        # 7. Zero-N+1 batched 1-hop evidence assembly
        all_selected_recs = [
            card_map[c.clause_id]
            for c in (*selected_dom, *selected_intl, *selected_diff)
            if c.clause_id in card_map
        ]
        batch_ctx = preload_assembly_context(
            self.kb,
            all_selected_recs,
            enterprise_id=eff_ent_id,
            workbench_port=self.workbench_port,
            preloaded_notes=preloaded_notes,
        )

        cite_idx = 1
        dom_hits: list[EvidenceClauseHit] = []
        for cand in selected_dom:
            dom_hits.append(
                assemble_evidence_hit(
                    self.kb,
                    card_map[cand.clause_id],
                    enterprise_id=eff_ent_id,
                    citation_index=cite_idx,
                    final_score=cand.final,
                    workbench_port=self.workbench_port,
                    batch_ctx=batch_ctx,
                )
            )
            cite_idx += 1

        intl_hits: list[EvidenceClauseHit] = []
        for cand in selected_intl:
            intl_hits.append(
                assemble_evidence_hit(
                    self.kb,
                    card_map[cand.clause_id],
                    enterprise_id=eff_ent_id,
                    citation_index=cite_idx,
                    final_score=cand.final,
                    workbench_port=self.workbench_port,
                    batch_ctx=batch_ctx,
                )
            )
            cite_idx += 1

        diff_hits: list[EvidenceClauseHit] = []
        for cand in selected_diff:
            diff_hits.append(
                assemble_evidence_hit(
                    self.kb,
                    card_map[cand.clause_id],
                    enterprise_id=eff_ent_id,
                    citation_index=cite_idx,
                    final_score=cand.final,
                    workbench_port=self.workbench_port,
                    batch_ctx=batch_ctx,
                )
            )
            cite_idx += 1

        abstained = bool((not dom_hits and not intl_hits) and (dom_abstain or intl_abstain))
        abstain_reasons = list(dict.fromkeys([*dom_reasons, *intl_reasons])) if abstained else []

        return self._build_response(
            req,
            ent_summary,
            active_ent,
            ancestor_chain,
            has_intl,
            dom_hits,
            intl_hits,
            diff_hits,
            matched_aliases=alias_res.matched_records,
            ranking_profile=profile.name,
            abstained=abstained,
            abstain_reasons=abstain_reasons,
        )

    @staticmethod
    def _populate_candidate_row(
        cand: Candidate,
        rec: dict[str, Any],
        *,
        alias_res: ChemicalAliasResolution,
    ) -> None:
        pre = dict(cand.row) if isinstance(cand.row, dict) else {}
        std_fam, _ = split_std_family_safe(str(rec.get("std_code_raw") or rec["norm_std_code"]))
        body_txt = str(rec["body_text"])
        doc_title = str(rec["doc_title"])
        crumb = str(rec.get("chapter_crumb") or "")
        probe_clean = str(pre.get("text_clean") or f"[{doc_title} | {rec['clause_path']}] {body_txt}")

        # Deterministic chemical alias bridge: if candidate contains the canonical target/CAS,
        # attach matched colloquial alias into `pragmatic_text` so Rank-Core v2 AbstainGate & CPU reranker
        # recognize deterministic chemical identity without altering `body_text`!
        pragmatic_parts: list[str] = []
        surf_low = f"{doc_title} {body_txt} {probe_clean}".lower()
        for m_rec in alias_res.matched_records:
            exp_list = [str(x).lower() for x in (m_rec.get("expanded_terms") or []) if str(x)]
            if any(et in surf_low for et in exp_list):
                pragmatic_parts.append(str(m_rec["matched_term"]))
        pragmatic_txt = " ".join(pragmatic_parts)
        ctx_txt = f"{crumb} {body_txt}".strip()
        if pragmatic_txt:
            ctx_txt = f"{ctx_txt} {pragmatic_txt}".strip()

        cand.row = {
            **pre,
            "clause_id": str(rec["clause_id"]),
            "doc_id": str(rec["doc_id"]),
            "doc_title": doc_title,
            "corpus_layer": str(rec.get("corpus_layer") or "L2"),
            "norm_std_code": str(rec["norm_std_code"]),
            "std_family": std_fam,
            "version_tag": str(rec.get("version_tag") or "v1"),
            "clause_path": str(rec["clause_path"]),
            "title": rec.get("title") or crumb or None,
            "body_text": body_txt,
            "context_text": ctx_txt,
            "text_clean": f"{probe_clean} {pragmatic_txt}".strip() if pragmatic_txt else probe_clean,
            "pragmatic_text": pragmatic_txt,
            "deontic_level": int(rec.get("deontic_level") or 0),
            "is_mandatory_bold": bool(rec.get("is_mandatory_bold") or 0),
            "node_kind": str(rec.get("node_kind") or "clause"),
            "authority_tier": str(rec.get("authority_tier") or "TECH_RECOMMENDED"),
        }

    @staticmethod
    def _select_diverse_top_k(
        ranked: list[Candidate],
        top_k: int,
        *,
        has_specific_target: bool,
    ) -> list[Candidate]:
        """Prevent a single multi-hundred-clause book from monopolizing all `top_k` slots on open topic queries (I-3)."""
        if has_specific_target or top_k <= 2 or len(ranked) <= top_k:
            return ranked[:top_k]
        distinct_docs = {str(c.row.get("doc_id") or "") for c in ranked if c.row.get("doc_id")}
        if len(distinct_docs) < 3:
            return ranked[:top_k]

        max_per_doc = 2
        doc_counts: dict[str, int] = {}
        selected: list[Candidate] = []
        overflow: list[Candidate] = []
        for cand in ranked:
            did = str(cand.row.get("doc_id") or "")
            if doc_counts.get(did, 0) < max_per_doc:
                selected.append(cand)
                doc_counts[did] = doc_counts.get(did, 0) + 1
                if len(selected) >= top_k:
                    return selected
            else:
                overflow.append(cand)

        for cand in overflow:
            selected.append(cand)
            if len(selected) >= top_k:
                break
        return selected

    @staticmethod
    def _verify_cited_std_in_candidates(
        analysis: QueryAnalysis,
        ranked: list[Candidate],
        catalog_families: frozenset[str],
    ) -> bool:
        """Return True when every query std_family absent as a standalone book is cited verbatim inside top candidates."""
        if not ranked or not analysis.std_families:
            return False
        cat_upper = {str(f).strip().upper() for f in catalog_families if str(f).strip()}
        absent_fams = {
            str(f).strip().upper()
            for f in analysis.std_families
            if str(f).strip() and str(f).strip().upper() not in cat_upper
        }
        if not absent_fams:
            return False

        for cand in ranked[:3]:
            if cand.rerank_raw is not None and float(cand.rerank_raw) <= 0.0:
                continue
            parts = [str(cand.row.get("body_text") or ""), str(cand.row.get("text_clean") or "")]
            slice_texts = cand.row.get("_slice_texts")
            if isinstance(slice_texts, dict):
                parts.extend(str(v) for v in slice_texts.values() if v)
            surface = "\n".join(p for p in parts if p)
            _, cited_fams, _, _ = parse_query_identifiers(surface)
            cited_upper = {cf.strip().upper() for cf in cited_fams if cf.strip()}
            if absent_fams.issubset(cited_upper):
                return True
        return False

    @staticmethod
    def _rank_and_gate_track(
        cands: list[Candidate],
        *,
        analysis: QueryAnalysis,
        profile: RankingProfile,
        reranker: TieredQwen3Reranker | None,
        catalog_families: frozenset[str],
        dense_used: bool,
        top_k: int,
        bypass_abstain: bool = False,
    ) -> tuple[list[Candidate], bool, list[str]]:
        if not cands:
            if bypass_abstain:
                return [], False, []
            dec = decide_abstain(
                analysis,
                [],
                catalog_families=catalog_families,
                profile=profile,
                dense_used=dense_used,
            )
            return [], dec.abstain, list(dec.reasons)

        reranked, rerank_tel = rerank_stage(cands, analysis, profile, reranker, top_k=top_k)
        if rerank_tel.get("degraded") and require_real_engines():
            raise RuntimeError(f"TieredQwen3Reranker failed under COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1: {rerank_tel.get('notice')}")

        sig = parse_query_structural_signals(analysis.raw or analysis.normalized)
        lit_tokens = _extract_literal_symbol_tokens(analysis.raw or analysis.normalized)
        beta = max(0.0, float(profile.prior_beta))
        alpha = _clamp01(float(profile.fusion_alpha))

        raw_finals: list[float] = []
        for cand in reranked:
            cand.prior = _compute_structural_prior(
                cand,
                analysis,
                sig,
                profile=profile,
                literal_tokens=lit_tokens,
            )
            auth_bonus = AUTHORITY_PRIOR_BONUS.get(str(cand.row.get("authority_tier") or ""), 0.01)
            if cand.rerank_prob is not None:
                base_f = alpha * _clamp01(float(cand.rerank_prob)) + (1.0 - alpha) * float(cand.l1_mm)
            else:
                base_f = float(cand.l1_mm)
            rf = max(0.0, base_f + beta * float(cand.prior) + auth_bonus)
            cand.final = rf
            raw_finals.append(rf)

        hi = max(1.0, max(raw_finals, default=0.0))
        for cand, rf in zip(reranked, raw_finals):
            cand.final = _clamp01(rf / hi)
            cand.row["final_score"] = round(cand.final, 6)

        reranked.sort(key=lambda c: (-float(c.final), -float(c.l1_mm), -float(c.rrf), str(c.clause_id)))

        if not bypass_abstain:
            track_has_dense = bool(dense_used and any(c.dense_cos is not None for c in reranked))
            cited_rescue = HybridKbSearchEngine._verify_cited_std_in_candidates(
                analysis, reranked, catalog_families
            )
            abstain_dec = decide_abstain(
                analysis,
                reranked,
                catalog_families=catalog_families,
                profile=profile,
                dense_used=track_has_dense,
                top_n=5,
                code_absent_content_verified=cited_rescue,
            )
            if abstain_dec.abstain:
                return [], True, list(abstain_dec.reasons)

        # Filter individual tail candidates that lack BOTH lexical floor match AND semantic cosine >= 0.50
        q_terms = set(analysis.search_terms)
        q_singles = {t for t in analysis.search_terms if len(t) == 1 and t in _DOMAIN_SINGLE_CHARS}
        filtered: list[Candidate] = []
        for cand in reranked:
            if cand.row.get("_exact_structured_hit") or cand.row.get("_exact_clause_hit") or "exact" in cand.route_hits:
                filtered.append(cand)
                continue
            lex_ok = _passes_lexical_floor(
                analysis.raw,
                q_terms,
                q_singles,
                cand.row,
                primary_terms=analysis.primary_terms,
            )
            if lex_ok:
                filtered.append(cand)
                continue
            if cand.dense_cos is not None and float(cand.dense_cos) >= 0.50:
                filtered.append(cand)
        return filtered, False, []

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

    def _fetch_visible_catalog_families(
        self,
        eff_ent_id: str | None,
        *,
        include_superseded: bool,
    ) -> frozenset[str]:
        fams: set[str] = set()
        with self.kb.lock:
            if eff_ent_id:
                rows = self.kb.conn.execute(
                    "SELECT d.norm_std_code, d.std_code_raw, df.std_family "
                    "FROM documents d LEFT JOIN document_families df ON d.doc_id = df.doc_id "
                    "WHERE d.is_enabled = 1 AND (d.enterprise_id IS NULL OR d.enterprise_id = ?)",
                    (eff_ent_id,),
                ).fetchall()
            else:
                rows = self.kb.conn.execute(
                    "SELECT d.norm_std_code, d.std_code_raw, df.std_family "
                    "FROM documents d LEFT JOIN document_families df ON d.doc_id = df.doc_id "
                    "WHERE d.is_enabled = 1 AND d.enterprise_id IS NULL"
                ).fetchall()
        _ = include_superseded
        for r in rows:
            for val in (r["std_family"], r["norm_std_code"]):
                s = str(val or "").strip().upper()
                if s and s != "UNKNOWN_STD":
                    fams.add(s)
            if r["std_code_raw"]:
                sf, _ = split_std_family_safe(str(r["std_code_raw"]))
                if sf and sf != "UNKNOWN_STD":
                    fams.add(sf.upper())
        return frozenset(fams)

    def _route_exact(
        self,
        *,
        std_codes: list[str],
        std_families: list[str],
        clause_paths: list[str],
        table_nums: list[str] | None = None,
        cas_list: list[str],
        include_superseded: bool,
        explicit_repealed_allow: set[str],
    ) -> list[tuple[RouteHit, dict[str, Any]]]:
        """Exact B-Tree & FTS5 trigram identifier route (zero SQL `LIKE`!)."""
        ordered_cids: list[tuple[str, float, bool]] = []
        seen_cids: dict[str, tuple[float, bool]] = {}
        eff_table_nums = [t.strip() for t in (table_nums or []) if t.strip()]

        def _record(cid: str, sc: float, exact_clause: bool) -> None:
            prev = seen_cids.get(cid)
            if prev is None:
                seen_cids[cid] = (sc, exact_clause)
                ordered_cids.append((cid, sc, exact_clause))
            else:
                seen_cids[cid] = (max(prev[0], sc), prev[1] or exact_clause)

        def _row_owns_table_num(clause_path_val: str, body_val: str, tnums: list[str]) -> bool:
            cp_low = clause_path_val.strip().lower()
            b_low = body_val.lower()
            for tn in tnums:
                tn_low = tn.lower()
                if cp_low in (f"表{tn_low}", f"表 {tn_low}", f"table/{tn_low}", f"tbl_{tn_low}"):
                    return True
                if f"【表 {tn_low}" in b_low or f"【表{tn_low}" in b_low:
                    return True
            return False

        with self.kb.lock:
            for idx, sc_code in enumerate(std_codes):
                fam_code = std_families[idx] if idx < len(std_families) else split_std_family_safe(sc_code)[0]
                upper_bound = _prefix_upper_bound(sc_code)
                doc_rows = self.kb.conn.execute(
                    "SELECT c.clause_id, c.clause_path, c.validity_status, c.body_text FROM clauses c "
                    "JOIN documents d ON c.doc_id = d.doc_id "
                    "LEFT JOIN document_families f ON d.doc_id = f.doc_id "
                    "WHERE d.is_enabled = 1 AND c.is_muted = 0 "
                    "AND (d.norm_std_code = ? OR f.std_family = ? "
                    "OR (d.norm_std_code >= ? AND d.norm_std_code < ?))",
                    (sc_code, fam_code, sc_code, upper_bound),
                ).fetchall()
                has_active = any(str(r["validity_status"]) == "ACTIVE" for r in doc_rows)
                if not include_superseded and not has_active:
                    for r in doc_rows:
                        explicit_repealed_allow.add(str(r["clause_id"]))

                if clause_paths:
                    cp_set = {cp.strip() for cp in clause_paths if cp.strip()}
                    for r in doc_rows:
                        if str(r["clause_path"]).strip() in cp_set:
                            _record(str(r["clause_id"]), 1.0, True)
                elif eff_table_nums:
                    for r in doc_rows:
                        if _row_owns_table_num(str(r["clause_path"]), str(r["body_text"]), eff_table_nums):
                            _record(str(r["clause_id"]), 0.98, True)
                elif len(doc_rows) <= 12:
                    # Only emit whole-doc exact hits for compact notices/amendments; never flood the top-30
                    # rerank pool with arbitrary Chapter 1 rows of a multi-hundred-clause standard.
                    for r in doc_rows:
                        _record(str(r["clause_id"]), 0.85, False)

            if clause_paths and not std_codes:
                ph = ",".join("?" for _ in clause_paths)
                for r in self.kb.conn.execute(
                    f"SELECT c.clause_id FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                    f"WHERE d.is_enabled = 1 AND c.is_muted = 0 AND c.clause_path IN ({ph}) LIMIT 30",
                    clause_paths,
                ).fetchall():
                    _record(str(r["clause_id"]), 0.82, True)

            # Exact CAS registry lookup via FTS5 trigram inverted index (zero SQL LIKE full-table scan!)
            for cas in cas_list:
                safe_cas = cas.replace('"', "")
                if len(safe_cas) >= 5:
                    with contextlib.suppress(sqlite3.OperationalError):
                        cas_rows = self.kb.conn.execute(
                            "SELECT DISTINCT p.clause_id FROM probes_fts_trigram p "
                            "JOIN clauses c ON p.clause_id = c.clause_id "
                            "JOIN documents d ON p.doc_id = d.doc_id "
                            "WHERE probes_fts_trigram MATCH ? AND d.is_enabled = 1 AND c.is_muted = 0 LIMIT 30",
                            (f'"{safe_cas}"',),
                        ).fetchall()
                        for r in cas_rows:
                            _record(str(r["clause_id"]), 0.96, True)

        out: list[tuple[RouteHit, dict[str, Any]]] = []
        ordered_final = sorted(
            seen_cids.items(),
            key=lambda kv: (-kv[1][0], kv[0]),
        )
        for rank, (cid, (sc, is_ex_cl)) in enumerate(ordered_final, start=1):
            out.append(
                (
                    RouteHit(route="exact", rank=rank, raw_score=sc, chunk_id=cid, chunk_kind="clause"),
                    {
                        "clause_id": cid,
                        "_exact_structured_hit": True,
                        "_exact_clause_hit": is_ex_cl,
                    },
                )
            )
        return out

    def _route_lance_bm25(
        self,
        *,
        analysis: QueryAnalysis,
        alias_res: ChemicalAliasResolution,
        crumb_boost: float,
        limit: int,
        include_superseded: bool,
    ) -> list[tuple[RouteHit, dict[str, Any]]]:
        terms: list[str] = []
        if analysis.length_class == "long":
            terms.extend(analysis.keywords)
        else:
            raw_q = analysis.raw.strip()
            if raw_q:
                terms.append(raw_q)
            for key, syns in DOMAIN_SYNONYMS.items():
                if key in analysis.normalized:
                    for s in syns:
                        if s not in terms:
                            terms.append(s)
        for exp_t in alias_res.expansion_terms:
            if exp_t and exp_t not in terms:
                terms.append(exp_t)

        rows = self.lance.bm25_search(
            terms,
            crumb_boost=crumb_boost,
            limit=limit,
            include_superseded=include_superseded,
        )
        hits: list[tuple[RouteHit, dict[str, Any]]] = []
        for rank, row in enumerate(rows, start=1):
            cid = str(row.get("clause_id") or "")
            if not cid:
                continue
            raw_sc = row.get("_score", row.get("score"))
            raw_kind = str(row.get("chunk_kind") or "clause")
            eff_kind = "table_row_slice" if raw_kind == "table_row" else raw_kind
            hits.append(
                (
                    RouteHit(
                        route="bm25",
                        rank=rank,
                        raw_score=float(raw_sc) if raw_sc is not None else None,
                        chunk_id=str(row.get("chunk_id") or cid),
                        chunk_kind=eff_kind,
                    ),
                    dict(row),
                )
            )
        return hits

    def _route_fts_trigram(
        self,
        *,
        query: str,
        alias_res: ChemicalAliasResolution,
        limit: int,
    ) -> list[tuple[RouteHit, dict[str, Any]]]:
        """SQLite FTS5 `trigram` route over `probes_fts_trigram` (zero SQL `LIKE` full-table scan!)."""
        tokens = extract_query_tokens(query)
        for exp_t in alias_res.expansion_terms:
            if exp_t not in tokens:
                tokens.append(exp_t)
        trigram_terms = [t.replace('"', "") for t in tokens if len(t.replace('"', "")) >= 3][:12]
        if not trigram_terms:
            return []

        fts_expr = " OR ".join(f'"{t}"' for t in trigram_terms)
        hits: list[tuple[RouteHit, dict[str, Any]]] = []
        with self.kb.lock, contextlib.suppress(sqlite3.OperationalError):
            rows = self.kb.conn.execute(
                "SELECT chunk_id, clause_id, text_clean, bm25(probes_fts_trigram) AS rk "
                "FROM probes_fts_trigram WHERE probes_fts_trigram MATCH ? ORDER BY rk LIMIT ?",
                (fts_expr, limit),
            ).fetchall()
            for rank, r in enumerate(rows, start=1):
                cid = str(r["clause_id"])
                chk_id = str(r["chunk_id"] or cid)
                is_sub_probe = "::" in chk_id and not chk_id.endswith("::p0")
                eff_kind = "table_row_slice" if is_sub_probe else "clause"
                hits.append(
                    (
                        RouteHit(
                            route="trigram",
                            rank=rank,
                            raw_score=float(-float(r["rk"])),
                            chunk_id=chk_id,
                            chunk_kind=eff_kind,
                        ),
                        {
                            "clause_id": cid,
                            "chunk_id": chk_id,
                            "chunk_kind": eff_kind,
                            "text_clean": str(r["text_clean"]),
                        },
                    )
                )
        return hits

    def _route_dense_qwen3(
        self,
        *,
        query: str,
        alias_res: ChemicalAliasResolution,
        limit: int,
        include_superseded: bool,
    ) -> list[tuple[RouteHit, dict[str, Any]]]:
        eff_q = query
        if alias_res.expansion_terms:
            eff_q = f"{query} ({' '.join(alias_res.expansion_terms[:3])})"
        raw_hits = self.lance.vector_search(
            eff_q,
            limit=limit,
            include_superseded=include_superseded,
        )
        hits: list[tuple[RouteHit, dict[str, Any]]] = []
        for rank, row in enumerate(raw_hits, start=1):
            cid = str(row.get("clause_id") or "")
            if not cid:
                continue
            cos = float(row.get("dense_score", 0.0))
            row_copy = dict(row)
            row_copy["_vector_similarity"] = cos
            raw_kind = str(row.get("chunk_kind") or "clause")
            eff_kind = "table_row_slice" if raw_kind == "table_row" else raw_kind
            hits.append(
                (
                    RouteHit(
                        route="dense",
                        rank=rank,
                        raw_score=cos,
                        chunk_id=str(row.get("chunk_id") or cid),
                        chunk_kind=eff_kind,
                    ),
                    row_copy,
                )
            )
        return hits

    def _fetch_candidate_cards(self, clause_ids: list[str]) -> dict[str, dict[str, Any]]:
        unique_cids = list(dict.fromkeys(c for c in clause_ids if c))
        if not unique_cids:
            return {}
        ph = ",".join("?" for _ in unique_cids)
        with self.kb.lock:
            rows = self.kb.conn.execute(
                f"SELECT c.*, d.title AS doc_title, d.std_code_raw, d.norm_std_code, d.version_tag, "
                f"d.corpus_layer, d.doc_role, d.enterprise_id, d.genre_adapter, d.language, d.region_code, "
                f"d.authority_tier, d.is_enabled "
                f"FROM clauses c JOIN documents d ON c.doc_id = d.doc_id WHERE c.clause_id IN ({ph})",
                unique_cids,
            ).fetchall()
        return {str(r["clause_id"]): dict(r) for r in rows}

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
        *,
        matched_aliases: list[dict[str, Any]],
        ranking_profile: str,
        abstained: bool,
        abstain_reasons: list[str],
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
                "ranking_profile": ranking_profile,
                "embed_device": get_embed_backend_device(),
                "rerank_device": "cuda:0" if (ranking_profile == "gpu_dense" and req.rerank_tier != "none") else "cpu",
                "abstained": abstained,
                "abstain_reasons": abstain_reasons,
                "matched_chemical_aliases": matched_aliases,
                "local_kb_hit_count": total_hits,
                "local_not_found_notice": local_notice,
                "sanitized_online_search_query": sanitized_q,
            },
        )
