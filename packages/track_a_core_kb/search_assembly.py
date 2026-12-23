# SPDX-License-Identifier: MIT
"""Query identifier parsers and zero-N+1 batched 1-hop evidence assembly helpers for Track A search."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import jieba

from contracts.py.enums import DocRole, GenreAdapterId, ValidityStatus
from contracts.py.models import EvidenceClauseHit

from .adapters.base import cn_numeral_to_int
from .hashing import (
    build_clause_anchor_uri,
    normalize_std_code_safe,
    split_std_family_safe,
)
from .lance_index import ensure_jieba_ready
from .sqlite_kb import SqliteKbStore

STD_QUERY_RE = re.compile(
    r"(?:^|(?<![A-Za-z0-9]))((?:GB[/／][TZ]|GBZ[/／]T|GBZ|GB|AQ[/／]T|AQ|HG[/／]T|HG|SH[/／]T|SH|JB[/／]T|JGJ|SY[/／]T|DL[/／]T|TSG|HJ[/／]T|HJ|DB\d+[/／]T|DB\d+|Q/[A-Za-z0-9._-]+|NFPA|SEMI|OSHA|ISO|IEC|ASTM|ANSI)"
    r"(?:\s*[A-Z0-9.-]+(?:\s*[-—–－]\s*\d{4})?)?)",
    re.IGNORECASE,
)
CAS_QUERY_RE = re.compile(r"\b\d{2,7}-\d{2}-\d\b")
CLAUSE_PATH_RE = re.compile(r"(?<![0-9A-Za-z.])(?:[A-Z]\.\d+(?:\.\d+)*|\d+(?:\.\d+){1,4})(?![0-9A-Za-z.%])")
CN_ARTICLE_RE = re.compile(r"第([零〇一二两三四五六七八九十百千0-9]+)条")
QUERY_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-./][a-z0-9]+)*|[\u4e00-\u9fff]+", re.IGNORECASE)

AUTHORITY_PRIOR_BONUS: dict[str, float] = {
    "STATUTE_MANDATORY": 0.06,
    "CORP_BINDING": 0.045,
    "TECH_RECOMMENDED": 0.02,
    "PRACTICE_REFERENCE": 0.005,
}


def make_reader_deeplink(anchor_uri: str, workbench_port: int = 18765) -> str:
    return f"http://127.0.0.1:{workbench_port}/workbench/reader?anchor_uri={quote(anchor_uri, safe='')}"


def parse_query_identifiers(query: str) -> tuple[list[str], list[str], list[str], list[str]]:
    """Extract `(normalized_std_codes, std_families, clause_paths_and_articles, cas_numbers)` from raw query."""
    norm_q = query.replace("／", "/")
    std_codes: list[str] = []
    std_families: list[str] = []
    for m in STD_QUERY_RE.finditer(norm_q):
        raw_tok = m.group(1).strip()
        if not any(ch.isdigit() for ch in raw_tok) and not raw_tok.upper().startswith("Q/"):
            continue
        nc = normalize_std_code_safe(raw_tok)
        if nc and nc != "UNKNOWN_STD" and nc not in std_codes:
            std_codes.append(nc)
        fam, _ = split_std_family_safe(raw_tok)
        fam_up = fam.strip().upper()
        if fam_up and fam_up != "UNKNOWN_STD" and fam_up not in std_families:
            std_families.append(fam_up)

    q_without_std = STD_QUERY_RE.sub(" ", norm_q)
    clause_paths = [m.group(0) for m in CLAUSE_PATH_RE.finditer(q_without_std)]
    for art_m in CN_ARTICLE_RE.finditer(norm_q):
        num = cn_numeral_to_int(art_m.group(1))
        if num is not None:
            for cp in (f"第{num}条", f"art_{num}"):
                if cp not in clause_paths:
                    clause_paths.append(cp)

    cas_list: list[str] = []
    for cm in CAS_QUERY_RE.finditer(norm_q):
        if cm.group(0) not in cas_list:
            cas_list.append(cm.group(0))
    return std_codes, std_families, clause_paths, cas_list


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


@dataclass(slots=True)
class BatchedAssemblyContext:
    """Preloaded 1-hop citations, figure artifacts, and bookmark notes eliminating all per-hit N+1 SQL queries."""

    cross_refs_by_cid: dict[str, list[str]] = field(default_factory=dict)
    figures_by_cid: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    notes_by_target: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


def preload_assembly_context(
    kb: SqliteKbStore,
    records: list[dict[str, Any]],
    *,
    enterprise_id: str | None,
    workbench_port: int,
    preloaded_notes: list[dict[str, Any]] | None = None,
) -> BatchedAssemblyContext:
    """Batch-preload citations, figure artifacts, and bookmark notes for `records` in O(1) SQL queries."""
    ctx = BatchedAssemblyContext()
    if not records:
        return ctx

    cids = list(dict.fromkeys(str(r["clause_id"]) for r in records))
    cids_json = json.dumps(cids, ensure_ascii=False)
    rec_by_cid = {str(r["clause_id"]): r for r in records}

    with kb.lock:
        # 1. Batch preload outgoing citations & resolve destination anchor_uris in bulk
        cit_rows = kb.conn.execute(
            "SELECT src_clause_id, dst_norm_code, dst_clause_path FROM citations "
            "WHERE src_clause_id IN (SELECT value FROM json_each(?))",
            (cids_json,),
        ).fetchall()
        dst_codes = sorted({str(r["dst_norm_code"] or "") for r in cit_rows if r["dst_norm_code"]})
        target_uri_map: dict[tuple[str, str], str] = {}
        if dst_codes:
            dst_json = json.dumps(dst_codes, ensure_ascii=False)
            t_rows = kb.conn.execute(
                "SELECT d.norm_std_code, c.clause_path, c.anchor_uri, c.validity_status "
                "FROM clauses c JOIN documents d ON c.doc_id = d.doc_id "
                "WHERE d.norm_std_code IN (SELECT value FROM json_each(?)) ORDER BY c.validity_status ASC",
                (dst_json,),
            ).fetchall()
            for tr in t_rows:
                key = (str(tr["norm_std_code"]), str(tr["clause_path"]))
                target_uri_map.setdefault(key, str(tr["anchor_uri"]))

        for cr in cit_rows:
            src_cid = str(cr["src_clause_id"])
            d_code = str(cr["dst_norm_code"] or "")
            d_path = str(cr["dst_clause_path"] or "")
            resolved_uri = target_uri_map.get((d_code, d_path))
            if resolved_uri:
                ctx.cross_refs_by_cid.setdefault(src_cid, []).append(resolved_uri)
            elif d_code and d_path:
                ctx.cross_refs_by_cid.setdefault(src_cid, []).append(
                    build_clause_anchor_uri(
                        corpus_layer="L2",
                        norm_std_code=d_code,
                        version_tag="v1",
                        clause_path=d_path,
                        locator_type="pdf_bbox",
                        locator={"page": 1, "bbox": [0.0, 0.0, 1.0, 1.0]},
                    )
                )

        # 2. Batch preload figure artifacts
        fig_rows = kb.conn.execute(
            "SELECT owner_clause_id, artifact_id, rel_path, page_no, locator_json, metadata_json "
            "FROM artifacts WHERE owner_clause_id IN (SELECT value FROM json_each(?)) "
            "AND artifact_kind IN ('figure', 'figure_crop')",
            (cids_json,),
        ).fetchall()

    for fr in fig_rows:
        owner_cid = str(fr["owner_clause_id"])
        rec = rec_by_cid.get(owner_cid)
        if rec is None:
            continue
        loc = json.loads(str(fr["locator_json"] or "{}"))
        meta = json.loads(str(fr["metadata_json"] or "{}"))
        pg = int(fr["page_no"] or loc.get("page", 1))
        fig_uri = build_clause_anchor_uri(
            corpus_layer=str(rec.get("corpus_layer") or "L2"),
            norm_std_code=str(rec["norm_std_code"]),
            version_tag=str(rec.get("version_tag") or "v1"),
            clause_path=f"{rec['clause_path']}_fig",
            locator_type="pdf_bbox",
            locator=loc or {"page": pg, "bbox": [0.1, 0.2, 0.9, 0.7]},
        )
        ctx.figures_by_cid.setdefault(owner_cid, []).append(
            {
                "figure_id": str(fr["artifact_id"]),
                "artifact_id": str(fr["artifact_id"]),
                "doc_id": str(rec["doc_id"]),
                "caption": str(meta.get("caption") or "附图"),
                "page_no": pg,
                "bbox": loc.get("bbox", [0.1, 0.2, 0.9, 0.7]),
                "rel_path": str(fr["rel_path"] or ""),
                "artifact_url": f"/api/v1/reader/artifacts/{fr['artifact_id']}",
                "anchor_uri": fig_uri,
                "reader_deeplink_url": make_reader_deeplink(fig_uri, workbench_port),
            }
        )

    # 3. Single bookmark note query (or reuse already-fetched enterprise notes)
    notes_list = preloaded_notes if preloaded_notes is not None else kb.list_bookmark_notes(enterprise_id)
    for n in notes_list:
        for tok in n.get("bookmarked_uris") or []:
            tok_s = str(tok)
            if tok_s:
                ctx.notes_by_target.setdefault(tok_s, []).append(n)

    return ctx


def assemble_evidence_hit(
    kb: SqliteKbStore,
    rec: dict[str, Any],
    *,
    enterprise_id: str | None,
    citation_index: int,
    final_score: float,
    workbench_port: int,
    batch_ctx: BatchedAssemblyContext | None = None,
) -> EvidenceClauseHit:
    """Assemble 1-hop `EvidenceClauseHit` using preloaded `BatchedAssemblyContext` (zero N+1 queries)."""
    eff_ctx = batch_ctx or preload_assembly_context(
        kb, [rec], enterprise_id=enterprise_id, workbench_port=workbench_port
    )
    cid = str(rec["clause_id"])
    anchor_uri = str(rec["anchor_uri"])
    doc_id = str(rec["doc_id"])
    norm_code = str(rec["norm_std_code"])
    c_path = str(rec["clause_path"])
    locator = json.loads(str(rec.get("locator_json") or "{}"))

    cross_refs = list(dict.fromkeys(eff_ctx.cross_refs_by_cid.get(cid, [])))
    figures = list(eff_ctx.figures_by_cid.get(cid, []))

    attached_notes: list[dict[str, Any]] = []
    seen_nids: set[str] = set()
    for n in [*eff_ctx.notes_by_target.get(cid, []), *eff_ctx.notes_by_target.get(anchor_uri, [])]:
        nid = str(n.get("note_id") or "")
        if nid not in seen_nids:
            seen_nids.add(nid)
            attached_notes.append(n)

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
        rich_content=rec.get("rich_content"),
        explanation_text=str(rec.get("explanation_text") or ""),
        cross_ref_uris=cross_refs,
        figure_assets=figures,
        attached_notes=attached_notes,
        locator_type=str(rec.get("locator_type") or "pdf_bbox"),
        locator=locator,
        normative_digest=str(rec.get("normative_digest") or ""),
        verification_state=str(rec.get("verification_state") or "AUTO_PARSED"),
        is_muted=bool(rec.get("is_muted") or 0),
        final_score=round(float(final_score), 4),
        reader_deeplink_url=make_reader_deeplink(anchor_uri, workbench_port),
    )
