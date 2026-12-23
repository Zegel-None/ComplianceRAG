# SPDX-License-Identifier: MIT
"""NAT_STANDARD mechanical adapter: GB/GBZ/SEMI/NFPA technical standards."""

from __future__ import annotations

import re
from typing import Any

from contracts.py.enums import GenreAdapterId
from contracts.py.models import CanonicalClauseCard, SearchProbeChunk

from ..hashing import normalize_std_code_safe
from .base import coerce_adapter_source, make_card_and_probe

_STD_CODE_RE = re.compile(
    r"\b((?:GB/T|GBZ/T|GBZ|GB|AQ/T|AQ|HG/T|HG|SH/T|SH|DL/T|DL|JB/T|JGJ|CJJ|DB\d+/T|DB\d+|SEMI|NFPA|ISO|IEC|OSHA|ASTM)\s*[A-Z0-9.-]+(?:[-—]\d{4})?)",
    re.IGNORECASE,
)
_CHAPTER_RE = re.compile(r"^\s*(?:(\d+)\s+([^\d\n]{2,60})|第[一二三四五六七八九十\d]+章\s*(.{2,60})|(?:Chapter|Section)\s+(\d+)\s*[:.-]?\s*(.{2,60}))$", re.IGNORECASE)
_CLAUSE_HEAD_RE = re.compile(r"^\s*(\d+\.\d+(?:\.\d+)+|\d+\.\d+)\s+(.+)$")
_EXPLANATION_BANNER_RE = re.compile(r"^\s*(?:附[:：]?\s*)?条文说明\s*$")
_AMENDMENT_RE = re.compile(r"第\s*(\d+|[一二三四五])\s*号修改单|Amendment\s*(\d+)", re.IGNORECASE)


class NatStandardAdapter:
    """Locks lead-in stem + a/b/c list items into one card, binds post-matter 条文说明 & table row probes."""

    adapter_id = GenreAdapterId.NAT_STANDARD

    def sniff(self, handoff_or_batch: Any) -> float:
        src = coerce_adapter_source(handoff_or_batch)
        text = f"{src.std_code_raw}\n{src.title}\n{src.full_text[:4000]}"
        # SDS takes priority when 16-section SDS markers appear
        if re.search(r"安全技术说明书|Safety Data Sheet", text, re.IGNORECASE) and re.search(r"CAS", text, re.IGNORECASE):
            return 0.1
        score = 0.0
        if _STD_CODE_RE.search(text):
            score += 0.55
        dotted_hits = len(re.findall(r"(?m)^\s*\d+\.\d+\.\d+\s+", text))
        if dotted_hits >= 2:
            score += 0.35
        elif re.search(r"(?m)^\s*\d+\.\d+\s+", text):
            score += 0.2
        if "条文说明" in src.full_text:
            score += 0.15
        return min(1.0, score)

    def extract_doc_subject(self, handoff_or_batch: Any) -> dict[str, Any]:
        src = coerce_adapter_source(handoff_or_batch)
        head_text = f"{src.std_code_raw}\n{src.title}\n{src.full_text[:2500]}"
        m_code = _STD_CODE_RE.search(head_text)
        raw_code = (src.std_code_raw or (m_code.group(1).strip() if m_code else "")).strip()
        norm_code = normalize_std_code_safe(raw_code or src.norm_std_code or src.title)
        m_amend = _AMENDMENT_RE.search(head_text)
        scope_match = re.search(r"(?:1\s*范围|适用范围|1\.0\.2|Scope)[\s:：]*([^\n]{6,220})", head_text, re.IGNORECASE)
        return {
            "std_code_raw": raw_code or norm_code,
            "norm_std_code": norm_code,
            "std_title": src.title,
            "scope_summary": scope_match.group(1).strip() if scope_match else "",
            "is_amendment": bool(m_amend),
            "amendment_no": (m_amend.group(1) or m_amend.group(2)) if m_amend else None,
        }

    def compile_cards_and_probes(
        self,
        handoff_or_batch: Any,
        doc_subject: dict[str, Any],
    ) -> tuple[list[CanonicalClauseCard], list[SearchProbeChunk]]:
        src = coerce_adapter_source(handoff_or_batch)
        raw_code = str(doc_subject.get("std_code_raw") or src.std_code_raw or src.norm_std_code)
        src.norm_std_code = str(doc_subject.get("norm_std_code") or src.norm_std_code)
        src.std_code_raw = raw_code

        in_explanation = False
        explanations: dict[str, list[str]] = {}
        curr_expl_path: str | None = None

        chapter_crumb = ""
        raw_clauses: list[dict[str, Any]] = []
        known_clause_paths: set[str] = set()
        current: dict[str, Any] | None = None

        for blk in src.blocks:
            if blk.is_image_box:
                continue
            for raw_ln in blk.text.splitlines():
                ln = raw_ln.strip()
                if not ln:
                    continue
                if _EXPLANATION_BANNER_RE.match(ln):
                    in_explanation = True
                    current = None
                    continue
                if in_explanation:
                    m_ex = _CLAUSE_HEAD_RE.match(ln)
                    if m_ex:
                        cand_path = m_ex.group(1)
                        if cand_path in known_clause_paths:
                            curr_expl_path = cand_path
                            explanations.setdefault(curr_expl_path, []).append(ln)
                            continue
                        # New unseen clause number after inline commentary -> resume normative parsing
                        in_explanation = False
                        curr_expl_path = None
                    else:
                        if curr_expl_path:
                            explanations[curr_expl_path].append(ln)
                        continue

                m_ch = _CHAPTER_RE.match(ln)
                if m_ch and not _CLAUSE_HEAD_RE.match(ln):
                    chapter_crumb = ln
                    continue

                m_cl = _CLAUSE_HEAD_RE.match(ln)
                if m_cl:
                    cpath = m_cl.group(1)
                    known_clause_paths.add(cpath)
                    current = {
                        "clause_path": cpath,
                        "lines": [ln],
                        "chapter_crumb": chapter_crumb,
                        "page_no": blk.page_no,
                        "bbox": blk.bbox,
                        "is_bold": blk.is_bold,
                    }
                    raw_clauses.append(current)
                elif current is not None:
                    # Keep subordinate list items (a/b/c, 1/2/3, dashes, notes) locked inside parent clause!
                    current["lines"].append(ln)
                    if blk.is_bold:
                        current["is_bold"] = True

        if not raw_clauses and src.blocks:
            non_img = [b for b in src.blocks if not b.is_image_box and b.text.strip()]
            if non_img:
                raw_clauses.append({
                    "clause_path": "1.0",
                    "lines": [b.text.strip() for b in non_img],
                    "chapter_crumb": chapter_crumb,
                    "page_no": non_img[0].page_no,
                    "bbox": non_img[0].bbox,
                    "is_bold": any(b.is_bold for b in non_img),
                })

        # Index tables & figures by page_no for mechanical binding
        tables_by_page: dict[int, list[Any]] = {}
        for tb in src.tables:
            tables_by_page.setdefault(tb.page_no, []).append(tb)
        figs_by_page: dict[int, list[dict[str, Any]]] = {}
        for fg in src.figures:
            figs_by_page.setdefault(fg.page_no, []).append({
                "figure_id": fg.figure_id,
                "page_no": fg.page_no,
                "caption": fg.caption,
                "bbox": fg.bbox,
                "rel_path": fg.rel_path,
            })

        cards: list[CanonicalClauseCard] = []
        probes: list[SearchProbeChunk] = []
        seen_paths: dict[str, int] = {}

        for item in raw_clauses:
            base_path = str(item["clause_path"])
            cnt = seen_paths.get(base_path, 0) + 1
            seen_paths[base_path] = cnt
            cpath = base_path if cnt == 1 else f"{base_path}_v{cnt}"
            body = "\n".join(item["lines"])
            expl = "\n".join(explanations.get(base_path, []))
            crumb = str(item["chapter_crumb"])
            prefix = f"[{raw_code} {src.title} | {crumb or cpath}]"
            pg = int(item["page_no"])

            extra_probes: list[tuple[str, str]] = []
            for tb in tables_by_page.pop(pg, []):
                for r in tb.rows:
                    if not any(r):
                        continue
                    row_head = r[0] if r else ""
                    kv = ", ".join(
                        f"{tb.headers[i] if i < len(tb.headers) else f'col{i}'}={val}"
                        for i, val in enumerate(r)
                        if val
                    )
                    extra_probes.append(("table_row", f"[{raw_code} {src.title} {tb.caption} | {row_head}] {kv}"))

            fig_list = list(figs_by_page.get(pg, []))
            card, cl_probes = make_card_and_probe(
                src,
                clause_path=cpath,
                body_text=body,
                probe_prefix=prefix,
                chapter_crumb=crumb,
                explanation_text=expl,
                page_no=pg,
                bbox=item["bbox"],
                is_mandatory_bold=bool(item["is_bold"]),
                extra_probe_texts=extra_probes,
                extensions={"figure_assets": fig_list} if fig_list else {},
            )
            cards.append(card)
            probes.extend(cl_probes)

        return cards, probes
