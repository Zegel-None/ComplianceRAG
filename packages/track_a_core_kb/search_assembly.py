# SPDX-License-Identifier: MIT
"""Query tokenizers, hybrid rerank scoring, and 1-hop evidence assembly helpers for Track A search."""

from __future__ import annotations

import contextlib
import json
import re
from typing import Any
from urllib.parse import quote

import httpx
import jieba

from contracts.py.enums import DocRole, GenreAdapterId, ValidityStatus
from contracts.py.models import EvidenceClauseHit

from .adapters.base import cn_numeral_to_int
from .hashing import build_clause_anchor_uri, normalize_std_code_safe
from .lance_index import _BILINGUAL_CONCEPT_PAIRS, ensure_jieba_ready
from .sqlite_kb import SqliteKbStore

STD_QUERY_RE = re.compile(
    r"\b(?:GB/T|GBZ/T|GBZ|GB|AQ/T|AQ|HG/T|HG|SH/T|SH|JB/T|SY/T|DL/T|HJ|NFPA|SEMI|OSHA|ISO|IEC|ASTM|ANSI)"
    r"\s*[A-Z0-9.-]+(?:[-—]\d{4})?\b",
    re.IGNORECASE,
)
CAS_QUERY_RE = re.compile(r"\b\d{2,7}-\d{2}-\d\b")
CLAUSE_PATH_RE = re.compile(r"\b\d+(?:\.\d+){1,4}\b")
CN_ARTICLE_RE = re.compile(r"第([零〇一二两三四五六七八九十百千0-9]+)条")
QUERY_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-./][a-z0-9]+)*|[\u4e00-\u9fff]+", re.IGNORECASE)

_AUTHORITY_BOOST = {
    "STATUTE_MANDATORY": 0.08,
    "CORP_BINDING": 0.06,
    "TECH_RECOMMENDED": 0.03,
    "PRACTICE_REFERENCE": 0.01,
}


def make_reader_deeplink(anchor_uri: str, workbench_port: int = 18765) -> str:
    # Contract (PRD 06 / mock_server / Track C reader / Track B CitationPostChecker): /workbench/reader?anchor_uri=...
    return f"http://127.0.0.1:{workbench_port}/workbench/reader?anchor_uri={quote(anchor_uri, safe='')}"


def parse_query_identifiers(query: str) -> tuple[list[str], list[str], list[str]]:
    """Extract (normalized_std_codes, clause_paths_and_articles, cas_numbers) from raw query."""
    std_codes = [normalize_std_code_safe(m.group(0)) for m in STD_QUERY_RE.finditer(query)]
    std_codes = [c for c in std_codes if c and c != "UNKNOWN_STD"]
    clause_paths = [m.group(0) for m in CLAUSE_PATH_RE.finditer(query)]
    for art_m in CN_ARTICLE_RE.finditer(query):
        num = cn_numeral_to_int(art_m.group(1))
        if num is not None:
            clause_paths.extend([f"第{num}条", f"art_{num}"])
    cas_list = [m.group(0) for m in CAS_QUERY_RE.finditer(query)]
    return std_codes, clause_paths, cas_list


def extract_query_tokens(query: str) -> list[str]:
    out: list[str] = []
    for seg in QUERY_TOKEN_RE.findall(query):
        if any("\u4e00" <= c <= "\u9fff" for c in seg):
            if len(seg) <= 6:
                out.append(seg)
            ensure_jieba_ready()
            for w in jieba.cut_for_search(seg):
                if len(w.strip()) >= 2:
                    out.append(w.strip())
        elif len(seg) >= 2:
            out.append(seg)
    return list(dict.fromkeys(out))


def extract_query_concepts(query: str) -> set[str]:
    low = query.lower()
    return {cid for cid, triggers in _BILINGUAL_CONCEPT_PAIRS if any(tr in low for tr in triggers)}


def compute_hybrid_rerank_score(
    q_tokens: list[str],
    q_concepts: set[str],
    rec: dict[str, Any],
    raw_sc: dict[str, float],
    rerank_tier: str,
) -> float:
    base = raw_sc["exact"] * 0.55 + raw_sc["lex"] * 0.35 + raw_sc["dense"] * 0.45
    if rerank_tier == "none":
        return base
    hay = (
        f"{rec['doc_title']} {rec.get('std_code_raw', '')} {rec['clause_path']} "
        f"{rec['body_text']} {rec.get('chapter_crumb', '')}"
    ).lower()
    tok_cov = sum(1 for t in q_tokens if t.lower() in hay) / max(1, len(q_tokens))
    concept_hits = 0
    if q_concepts:
        concept_hits = sum(
            1 for cid, trs in _BILINGUAL_CONCEPT_PAIRS if cid in q_concepts and any(tr in hay for tr in trs)
        )
    concept_boost = 0.18 * (concept_hits / max(1, len(q_concepts))) if q_concepts else 0.0
    auth_boost = _AUTHORITY_BOOST.get(str(rec.get("authority_tier") or ""), 0.02)
    return base + tok_cov * 0.28 + concept_boost + auth_boost


def optional_http_rerank(
    query: str,
    cands: list[tuple[float, dict[str, Any]]],
    rerank_tier: str,
    rerank_url: str | None,
) -> list[tuple[float, dict[str, Any]]]:
    cands.sort(key=lambda x: x[0], reverse=True)
    if not cands or rerank_tier == "none" or not rerank_url:
        return cands
    model_name = "Qwen3-Reranker-4B" if rerank_tier == "4b" else "Qwen3-Reranker-0.6B"
    top_slice = cands[:24]
    with contextlib.suppress(httpx.HTTPError, ValueError, KeyError):
        resp = httpx.post(
            rerank_url,
            json={"model": model_name, "query": query, "documents": [r["body_text"] for _, r in top_slice]},
            timeout=15.0,
        )
        resp.raise_for_status()
        scores = resp.json().get("scores", [])
        if len(scores) == len(top_slice):
            reranked = [(float(s), top_slice[i][1]) for i, s in enumerate(scores)]
            reranked.sort(key=lambda x: x[0], reverse=True)
            return reranked + cands[24:]
    return cands


def assemble_evidence_hit(
    kb: SqliteKbStore,
    rec: dict[str, Any],
    *,
    enterprise_id: str | None,
    citation_index: int,
    final_score: float,
    workbench_port: int,
) -> EvidenceClauseHit:
    """O(1) 1-hop evidence assembly: explanation_text, cross_ref_uris, figure_assets, attached_notes, deeplink."""
    cid = str(rec["clause_id"])
    anchor_uri = str(rec["anchor_uri"])
    doc_id = str(rec["doc_id"])
    norm_code = str(rec["norm_std_code"])
    v_tag = str(rec.get("version_tag") or "v1")
    c_path = str(rec["clause_path"])
    locator = json.loads(str(rec.get("locator_json") or "{}"))

    cross_refs: list[str] = []
    with kb.lock:
        cit_rows = kb.conn.execute(
            "SELECT dst_norm_code, dst_clause_path FROM citations WHERE src_clause_id = ?", (cid,)
        ).fetchall()
        for r in cit_rows:
            d_code, d_path = str(r["dst_norm_code"] or ""), str(r["dst_clause_path"] or "")
            target = kb.conn.execute(
                "SELECT c.anchor_uri FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                "WHERE d.norm_std_code = ? AND c.clause_path = ? ORDER BY c.validity_status ASC LIMIT 1",
                (d_code, d_path),
            ).fetchone()
            if target:
                cross_refs.append(str(target["anchor_uri"]))
            elif d_code and d_path:
                cross_refs.append(
                    build_clause_anchor_uri(
                        corpus_layer="L2",
                        norm_std_code=d_code,
                        version_tag="v1",
                        clause_path=d_path,
                        locator_type="pdf_bbox",
                        locator={"page": 1, "bbox": [0.0, 0.0, 1.0, 1.0]},
                    )
                )

        fig_rows = kb.conn.execute(
            "SELECT artifact_id, rel_path, page_no, locator_json, metadata_json FROM artifacts "
            "WHERE owner_clause_id = ? AND artifact_kind = 'figure'",
            (cid,),
        ).fetchall()

    figures: list[dict[str, Any]] = []
    for r in fig_rows:
        loc = json.loads(str(r["locator_json"] or "{}"))
        meta = json.loads(str(r["metadata_json"] or "{}"))
        pg = int(r["page_no"] or loc.get("page", 1))
        fig_uri = build_clause_anchor_uri(
            corpus_layer="L2",
            norm_std_code=norm_code,
            version_tag=v_tag,
            clause_path=f"{c_path}_fig",
            locator_type="pdf_bbox",
            locator=loc or {"page": pg, "bbox": [0.1, 0.2, 0.9, 0.7]},
        )
        figures.append({
            "figure_id": str(r["artifact_id"]),
            "doc_id": doc_id,
            "caption": str(meta.get("caption") or "附图"),
            "page_no": pg,
            "bbox": loc.get("bbox", [0.1, 0.2, 0.9, 0.7]),
            "rel_path": str(r["rel_path"] or ""),
            "artifact_url": f"/api/v1/reader/artifacts/{r['artifact_id']}",
            "anchor_uri": fig_uri,
            "reader_deeplink_url": make_reader_deeplink(fig_uri, workbench_port),
        })

    notes = [
        n
        for n in kb.list_bookmark_notes(enterprise_id)
        if cid in n.get("bookmarked_uris", []) or anchor_uri in n.get("bookmarked_uris", [])
    ]

    return EvidenceClauseHit(
        citation_index=citation_index,
        clause_id=cid,
        anchor_uri=anchor_uri,
        doc_id=doc_id,
        doc_title=str(rec["doc_title"]),
        norm_std_code=norm_code,
        std_code_raw=str(rec.get("std_code_raw") or ""),
        clause_path=c_path,
        doc_role=DocRole(str(rec["doc_role"])),
        genre_adapter=GenreAdapterId(str(rec["genre_adapter"])),
        language=str(rec.get("language") or "zh"),
        validity_status=ValidityStatus(str(rec["validity_status"])),
        effective_from=int(rec.get("effective_from") or 0),
        effective_to=int(rec.get("effective_to") or 9999999999),
        replaced_by_anchor_uri=rec.get("replaced_by_anchor_uri"),
        status_note=str(rec.get("status_note") or ""),
        deontic_level=int(rec.get("deontic_level") or 0),
        is_mandatory_bold=bool(rec.get("is_mandatory_bold") or 0),
        body_text=str(rec["body_text"]),
        explanation_text=str(rec.get("explanation_text") or ""),
        cross_ref_uris=list(dict.fromkeys(cross_refs)),
        figure_assets=figures,
        attached_notes=notes,
        locator_type=str(rec.get("locator_type") or "pdf_bbox"),
        locator=locator,
        normative_digest=str(rec.get("normative_digest") or ""),
        verification_state=str(rec.get("verification_state") or "AUTO_PARSED"),
        is_muted=bool(rec.get("is_muted") or 0),
        final_score=round(float(final_score), 4),
        reader_deeplink_url=make_reader_deeplink(anchor_uri, workbench_port),
    )
