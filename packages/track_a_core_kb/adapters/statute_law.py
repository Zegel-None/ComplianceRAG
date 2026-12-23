# SPDX-License-Identifier: MIT
"""STATUTE_LAW mechanical adapter: Article-level ('第X条') cards, paragraph probes, cross-page tables, & citations."""

from __future__ import annotations

import re
from typing import Any

from contracts.py.enums import GenreAdapterId
from contracts.py.models import CanonicalClauseCard, SearchProbeChunk

from ..hashing import normalize_std_code_safe
from .base import (
    bind_figures_to_clause_slots,
    bind_tables_to_clause_slots,
    cn_numeral_to_int,
    coerce_adapter_source,
    compile_standalone_table_cards,
    format_tables_for_card_and_probes,
    make_card_and_probe,
)

_PART_OR_CHAPTER_RE = re.compile(r"^\s*(第[一二三四五六七八九十百零\d]+[编章节]\s*[^\n]{0,50})$")
_ARTICLE_HEAD_RE = re.compile(r"^\s*(第([一二三四五六七八九十百千零〇两\d]+)条)(?:\s+|[:：]|(?=\S))(.*)$")
_CROSS_REF_ART_RE = re.compile(r"(?:本法|本条例|本规定|本办法|依照|违反)?第([一二三四五六七八九十百千零〇两\d]+)条")
_LAW_TITLE_HINT_RE = re.compile(r"(中华人民共和国[^\n《》]{2,30}法|[^\n《》]{2,30}(?:条例|办法|规定|细则))")


def _canonical_article_path(num_token: str) -> str:
    n = cn_numeral_to_int(num_token)
    return f"第{n}条" if n is not None else f"第{num_token}条"


class StatuteLawAdapter:
    """Consolidates multi-paragraph '款' & '(一)(二)项' + schedule tables into '第X条' parent card & extracts citations."""

    adapter_id = GenreAdapterId.STATUTE_LAW

    def sniff(self, handoff_or_batch: Any) -> float:
        src = coerce_adapter_source(handoff_or_batch)
        text = f"{src.title}\n{src.full_text[:4500]}"
        if re.search(r"安全技术说明书|Safety Data Sheet", text, re.IGNORECASE):
            return 0.05
        art_hits = len(re.findall(r"(?m)^\s*第[一二三四五六七八九十百千零〇两\d]+条(?:\s+|[:：]|[\u4e00-\u9fff])", text))
        score = 0.0
        if art_hits >= 2:
            score += 0.6
        elif art_hits == 1:
            score += 0.35
        if _LAW_TITLE_HINT_RE.search(src.title) or "主席令" in text or "公布" in text or "施行" in text:
            score += 0.3
        return min(1.0, score)

    def extract_doc_subject(self, handoff_or_batch: Any) -> dict[str, Any]:
        src = coerce_adapter_source(handoff_or_batch)
        head = f"{src.title}\n{src.full_text[:2000]}"
        m_law = _LAW_TITLE_HINT_RE.search(head)
        law_title = (m_law.group(1).strip() if m_law else src.title).strip("《》 ")
        m_prom = re.search(r"((?:中华人民共和国主席令|国务院令|[^\n，。；]{2,16}令)\s*第?[^\n，。；]{1,15}号)", head)
        m_eff = re.search(r"自\s*(\d{4}年\d{1,2}月\d{1,2}日)\s*起施行", head)
        norm_code = normalize_std_code_safe(src.std_code_raw or law_title)
        return {
            "law_title": law_title,
            "norm_std_code": norm_code,
            "promulgation_no": m_prom.group(1).strip() if m_prom else "",
            "effective_date": m_eff.group(1).strip() if m_eff else "",
        }

    def compile_cards_and_probes(
        self,
        handoff_or_batch: Any,
        doc_subject: dict[str, Any],
    ) -> tuple[list[CanonicalClauseCard], list[SearchProbeChunk]]:
        src = coerce_adapter_source(handoff_or_batch)
        law_title = str(doc_subject.get("law_title") or src.title)
        src.norm_std_code = str(doc_subject.get("norm_std_code") or src.norm_std_code)

        chapter_crumb = ""
        articles: list[dict[str, Any]] = []
        curr: dict[str, Any] | None = None

        for blk in src.blocks:
            if blk.is_image_box:
                continue
            for raw_ln in blk.text.splitlines():
                ln = raw_ln.strip()
                if not ln:
                    continue
                if _PART_OR_CHAPTER_RE.match(ln) and not _ARTICLE_HEAD_RE.match(ln):
                    chapter_crumb = ln
                    continue
                m_art = _ARTICLE_HEAD_RE.match(ln)
                if m_art:
                    raw_art_label, num_tok, rest = m_art.group(1), m_art.group(2), m_art.group(3).strip()
                    cpath = _canonical_article_path(num_tok)
                    first_para = f"{raw_art_label} {rest}".strip()
                    curr = {
                        "clause_path": cpath,
                        "raw_art_label": raw_art_label,
                        "paragraphs": [first_para],
                        "lines": [first_para],
                        "chapter_crumb": chapter_crumb,
                        "page_no": blk.page_no,
                        "bbox": blk.bbox,
                        "is_bold": blk.is_bold,
                        "locator_type": blk.locator_type,
                        "locator": blk.locator,
                    }
                    articles.append(curr)
                elif curr is not None:
                    curr["lines"].append(ln)
                    if re.match(r"^[（(][一二三四五六七八九十\d]+[)）]", ln):
                        curr["paragraphs"][-1] = f"{curr['paragraphs'][-1]}\n{ln}"
                    else:
                        curr["paragraphs"].append(ln)

        if not articles and src.blocks:
            non_img = [b for b in src.blocks if not b.is_image_box and b.text.strip()]
            if non_img:
                articles.append(
                    {
                        "clause_path": "第1条",
                        "raw_art_label": "第一条",
                        "paragraphs": [b.text.strip() for b in non_img],
                        "lines": [b.text.strip() for b in non_img],
                        "chapter_crumb": chapter_crumb,
                        "page_no": non_img[0].page_no,
                        "bbox": non_img[0].bbox,
                        "is_bold": False,
                        "locator_type": non_img[0].locator_type,
                        "locator": non_img[0].locator,
                    }
                )

        bound_tables, orphan_tables = bind_tables_to_clause_slots(src.tables, articles)
        bound_figures = bind_figures_to_clause_slots(src.figures, articles)

        cards: list[CanonicalClauseCard] = []
        probes: list[SearchProbeChunk] = []

        if orphan_tables:
            o_cards, o_probes = compile_standalone_table_cards(
                src, orphan_tables, doc_label=law_title, probe_kind="table_row"
            )
            cards.extend(o_cards)
            probes.extend(o_probes)

        for slot_idx, art in enumerate(articles):
            cpath = str(art["clause_path"])
            paras: list[str] = art["paragraphs"]
            base_body = "\n".join(paras)
            crumb = str(art["chapter_crumb"])
            prefix = f"[{law_title} | {crumb or '正文'} | {cpath}]"

            ref_paths: list[str] = []
            for m_ref in _CROSS_REF_ART_RE.finditer(base_body):
                target_path = _canonical_article_path(m_ref.group(1))
                if target_path != cpath and target_path not in ref_paths:
                    ref_paths.append(target_path)

            citation_edges = [
                {
                    "dst_norm_code": src.norm_std_code,
                    "dst_clause_path": tp,
                    "edge_type": "STATUTE_CROSS_REF",
                }
                for tp in ref_paths
            ]

            sub_probes: list[tuple[str, str]] = []
            if len(paras) >= 2:
                for k_idx, para_txt in enumerate(paras, start=1):
                    sub_probes.append(
                        ("statute_paragraph", f"[{law_title} | {crumb or '正文'} | {cpath} 第{k_idx}款] {para_txt}")
                    )

            body_with_tables, rich_html, tbl_probes = format_tables_for_card_and_probes(
                base_body,
                bound_tables.get(slot_idx, []),
                probe_prefix=prefix,
                probe_kind="table_row",
            )
            sub_probes.extend(tbl_probes)

            ext_dict: dict[str, Any] = {}
            if citation_edges:
                ext_dict["citations"] = citation_edges
            fig_list = bound_figures.get(slot_idx, [])
            if fig_list:
                ext_dict["figure_assets"] = fig_list

            card, cl_probes = make_card_and_probe(
                src,
                clause_path=cpath,
                body_text=body_with_tables,
                rich_content=rich_html,
                probe_prefix=prefix,
                title=f"{law_title} {cpath}",
                chapter_crumb=crumb,
                page_no=int(art["page_no"]),
                bbox=art["bbox"],
                locator_type=str(art.get("locator_type") or "pdf_bbox"),
                locator=art.get("locator") or None,
                is_mandatory_bold=bool(art["is_bold"]),
                chunk_kind="statute_article",
                extra_probe_texts=sub_probes,
                extensions=ext_dict,
            )
            cards.append(card)
            probes.extend(cl_probes)

        return cards, probes
