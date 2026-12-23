# SPDX-License-Identifier: MIT
"""NAT_STANDARD mechanical adapter: GB/GBZ/SEMI/NFPA technical standards with cross-page table binding."""

from __future__ import annotations

import re
from typing import Any

from contracts.py.enums import GenreAdapterId
from contracts.py.models import CanonicalClauseCard, SearchProbeChunk

from ..hashing import normalize_std_code_safe
from .base import (
    bind_figures_to_clause_slots,
    bind_tables_to_clause_slots,
    coerce_adapter_source,
    compile_standalone_table_cards,
    format_tables_for_card_and_probes,
    make_card_and_probe,
)

_STD_CODE_RE = re.compile(
    r"(?:^|(?<![A-Za-z0-9]))((?:GB[/／][TZ]|GBZ[/／]T|GBZ|GB|AQ[/／]T|AQ|HG[/／]T|HG|SH[/／]T|SH|DL[/／]T|DL|JB[/／]T|JGJ|CJJ|HJ[/／]T|HJ|TSG|DB\d+[/／]T|DB\d+|SEMI|NFPA|ISO|IEC|OSHA|ASTM|ANSI)"
    r"\s*[A-Z0-9.-]+(?:\s*[-—–－]\s*\d{4})?)",
    re.IGNORECASE,
)
_CHAPTER_RE = re.compile(
    r"^\s*(?:(\d+)\s+([^\d\n]{2,60})|第[一二三四五六七八九十\d]+章\s*(.{2,60})|(?:Chapter|Section)\s+(\d+)\s*[:.-]?\s*(.{2,60})|附\s*录\s*([A-Z])(?:\s*.*)?)$",
    re.IGNORECASE,
)
_CLAUSE_HEAD_RE = re.compile(
    r"^\s*([A-Z]\.\d+(?:\.\d+)*|\d+\.\d+(?:\.\d+)+|\d+\.\d+)(?:\s+(.+)|(?=[\u4e00-\u9fff（(《“])(.+))$"
)
_UNIT_HEAD_REJECT_RE = re.compile(
    r"^(?:米|毫米|厘米|千米|平方米|立方米|千克|公斤|毫克|微克|吨|小时|分钟|秒|摄氏度|帕|千帕|兆帕|伏|千伏|瓦|千瓦|倍|次|年|天)\b"
)
_EXPLANATION_BANNER_RE = re.compile(r"^\s*(?:附[:：]?\s*)?条文说明\s*$")
_AMENDMENT_RE = re.compile(r"第\s*(\d+|[一二三四五])\s*号修改单|Amendment\s*(\d+)", re.IGNORECASE)


_FULLWIDTH_CLAUSE_TRANS = str.maketrans("０１２３４５６７８９．ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ", "0123456789.ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _match_clause_heading(line: str) -> tuple[str, str] | None:
    stripped = line.lstrip()
    head_prefix = stripped[:24].translate(_FULLWIDTH_CLAUSE_TRANS) + stripped[24:]
    m = _CLAUSE_HEAD_RE.match(head_prefix)
    if not m:
        return None
    cpath = m.group(1)
    rest = (m.group(2) if m.group(2) is not None else m.group(3) or "").strip()
    if not rest:
        return None
    # Guard against bare decimals followed immediately by Chinese physical unit names (e.g. "3.00小时")
    if m.group(2) is None and cpath.count(".") == 1 and _UNIT_HEAD_REJECT_RE.match(rest):
        return None
    return cpath, f"{cpath} {rest}" if m.group(2) is not None else f"{cpath}{rest}"


class NatStandardAdapter:
    """Locks lead-in stem + a/b/c list items into one card, binds post-matter 条文说明 & cross-page tables."""

    adapter_id = GenreAdapterId.NAT_STANDARD

    def sniff(self, handoff_or_batch: Any) -> float:
        src = coerce_adapter_source(handoff_or_batch)
        text = f"{src.std_code_raw}\n{src.title}\n{src.full_text[:4000]}".replace("／", "/")
        if re.search(r"安全技术说明书|Safety Data Sheet", text, re.IGNORECASE) and re.search(
            r"CAS", text, re.IGNORECASE
        ):
            return 0.1
        score = 0.0
        if _STD_CODE_RE.search(text):
            score += 0.55
        dotted_hits = len(re.findall(r"(?m)^\s*(?:[A-Z]\.\d+|\d+\.\d+\.\d+)(?:\s+|[\u4e00-\u9fff])", text))
        if dotted_hits >= 2:
            score += 0.35
        elif re.search(r"(?m)^\s*\d+\.\d+(?:\s+|[\u4e00-\u9fff])", text):
            score += 0.2
        if "条文说明" in src.full_text:
            score += 0.15
        return min(1.0, score)

    def extract_doc_subject(self, handoff_or_batch: Any) -> dict[str, Any]:
        src = coerce_adapter_source(handoff_or_batch)
        head_text = f"{src.std_code_raw}\n{src.title}\n{src.full_text[:2500]}".replace("／", "/")
        m_code = _STD_CODE_RE.search(head_text)
        raw_code = (src.std_code_raw.replace("／", "/") or (m_code.group(1).strip() if m_code else "")).strip()
        if raw_code.upper() in ("UNKNOWN", "UNKNOWN_STD") and m_code:
            raw_code = m_code.group(1).strip()
        norm_code = normalize_std_code_safe(raw_code or src.norm_std_code or src.title)
        m_amend = _AMENDMENT_RE.search(head_text)
        scope_match = re.search(
            r"(?:1\s*范围|适用范围|1\.0\.2|Scope)[\s:：]*([^\n]{6,220})", head_text, re.IGNORECASE
        )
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
                    m_ex = _match_clause_heading(ln)
                    if m_ex is not None:
                        cand_path, _ = m_ex
                        if cand_path in known_clause_paths:
                            curr_expl_path = cand_path
                            explanations.setdefault(curr_expl_path, []).append(ln)
                            continue
                        in_explanation = False
                        curr_expl_path = None
                    else:
                        if curr_expl_path:
                            explanations[curr_expl_path].append(ln)
                        continue

                m_ch = _CHAPTER_RE.match(ln)
                if m_ch and _match_clause_heading(ln) is None:
                    chapter_crumb = ln
                    continue

                m_cl = _match_clause_heading(ln)
                if m_cl is not None:
                    cpath, _ = m_cl
                    known_clause_paths.add(cpath)
                    current = {
                        "clause_path": cpath,
                        "lines": [ln],
                        "chapter_crumb": chapter_crumb,
                        "page_no": blk.page_no,
                        "bbox": blk.bbox,
                        "is_bold": blk.is_bold,
                        "locator_type": blk.locator_type,
                        "locator": blk.locator,
                    }
                    raw_clauses.append(current)
                elif current is not None:
                    current["lines"].append(ln)
                    if blk.is_bold:
                        current["is_bold"] = True

        if not raw_clauses and src.blocks:
            non_img = [b for b in src.blocks if not b.is_image_box and b.text.strip()]
            if non_img:
                raw_clauses.append(
                    {
                        "clause_path": "1.0",
                        "lines": [b.text.strip() for b in non_img],
                        "chapter_crumb": chapter_crumb,
                        "page_no": non_img[0].page_no,
                        "bbox": non_img[0].bbox,
                        "is_bold": any(b.is_bold for b in non_img),
                        "locator_type": non_img[0].locator_type,
                        "locator": non_img[0].locator,
                    }
                )

        bound_tables, orphan_tables = bind_tables_to_clause_slots(src.tables, raw_clauses)
        bound_figures = bind_figures_to_clause_slots(src.figures, raw_clauses)

        cards: list[CanonicalClauseCard] = []
        probes: list[SearchProbeChunk] = []
        seen_paths: dict[str, int] = {}

        if orphan_tables:
            o_cards, o_probes = compile_standalone_table_cards(
                src, orphan_tables, doc_label=f"{raw_code} {src.title}".strip(), probe_kind="table_row"
            )
            cards.extend(o_cards)
            probes.extend(o_probes)

        for slot_idx, item in enumerate(raw_clauses):
            base_path = str(item["clause_path"])
            cnt = seen_paths.get(base_path, 0) + 1
            seen_paths[base_path] = cnt
            cpath = base_path if cnt == 1 else f"{base_path}_v{cnt}"
            base_body = "\n".join(item["lines"])
            expl = "\n".join(explanations.get(base_path, []))
            crumb = str(item["chapter_crumb"])
            prefix = f"[{raw_code} {src.title} | {crumb or cpath}]"
            pg = int(item["page_no"])

            body_with_tables, rich_html, extra_probes = format_tables_for_card_and_probes(
                base_body,
                bound_tables.get(slot_idx, []),
                probe_prefix=prefix,
                probe_kind="table_row",
            )
            fig_list = bound_figures.get(slot_idx, [])

            card, cl_probes = make_card_and_probe(
                src,
                clause_path=cpath,
                body_text=body_with_tables,
                rich_content=rich_html,
                probe_prefix=prefix,
                chapter_crumb=crumb,
                explanation_text=expl,
                page_no=pg,
                bbox=item["bbox"],
                locator_type=str(item.get("locator_type") or "pdf_bbox"),
                locator=item.get("locator") or None,
                is_mandatory_bold=bool(item["is_bold"]),
                extra_probe_texts=extra_probes,
                extensions={"figure_assets": fig_list} if fig_list else {},
            )
            cards.append(card)
            probes.extend(cl_probes)

        return cards, probes
