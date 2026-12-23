# SPDX-License-Identifier: MIT
"""SDS_16SEC mechanical adapter: GHS / GB/T 16483 16-section Safety Data Sheet (China statutory default)."""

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

CN_SDS_STATUTORY_BASIS = "CN_GB_T_16483_GBZ_2_1"

_STANDARD_16_TITLES: dict[int, str] = {
    1: "化学品及企业标识",
    2: "危险性概述",
    3: "成分/组成信息",
    4: "急救措施",
    5: "消防措施",
    6: "泄漏应急处理",
    7: "操作处置与储存",
    8: "接触控制和个体防护",
    9: "理化特性",
    10: "稳定性和反应性",
    11: "毒理学信息",
    12: "生态学信息",
    13: "废弃处置",
    14: "运输信息",
    15: "法规信息",
    16: "其他信息",
}
_SDS_SEC_HEAD_RE = re.compile(
    r"^\s*(?:第\s*([一二三四五六七八九十\d]{1,3})\s*部分|Section\s+(\d{1,2}))\s*[:：.\-\s]*([^\n]{0,60})$",
    re.IGNORECASE,
)
_CAS_RE = re.compile(r"\b(\d{2,7})-(\d{2})-(\d)\b")
_CHEM_ZH_RE = re.compile(r"(?:化学品中文名|中文名称|产品中文名|品名|物质名称)\s*[:：]\s*([^\n|｜;；]{2,60})")
_CHEM_EN_RE = re.compile(
    r"(?:化学品英文名|英文名称|Product\s+name|Substance\s+name|Chemical\s+name)\s*[:：]\s*([^\n|｜;；]{2,80})",
    re.IGNORECASE,
)
_ALIAS_RE = re.compile(r"(?:别名|俗名|俗称|商品名|Synonyms?)\s*[:：]\s*([^\n]{2,100})", re.IGNORECASE)


def is_valid_cas_number(cas: str) -> bool:
    """Verify IUPAC CAS Registry Number check digit to reject standard dates/codes."""
    m = _CAS_RE.fullmatch(cas.strip())
    if not m:
        return False
    digits = m.group(1) + m.group(2)
    check = int(m.group(3))
    total = sum(int(ch) * (idx + 1) for idx, ch in enumerate(reversed(digits)))
    return (total % 10) == check


class Sds16SecAdapter:
    """Segments 16-section SDS & stamps [ChemName | CAS | China Statutory Basis | Sec N] on every card & table."""

    adapter_id = GenreAdapterId.SDS_16SEC

    def sniff(self, handoff_or_batch: Any) -> float:
        src = coerce_adapter_source(handoff_or_batch)
        text = f"{src.title}\n{src.full_text[:6000]}"
        score = 0.0
        if re.search(
            r"化学品安全技术说明书|安全技术说明书|Safety\s+Data\s+Sheet|\bSDS\b|\bMSDS\b",
            text,
            re.IGNORECASE,
        ):
            score += 0.55
        sec_matches = len(
            re.findall(r"(?m)^\s*(?:第\s*[一二三四五六七八九十\d]{1,3}\s*部分|Section\s+\d{1,2})\b", text, re.IGNORECASE)
        )
        if sec_matches >= 3:
            score += 0.35
        elif sec_matches >= 1:
            score += 0.15
        if any(is_valid_cas_number(m.group(0)) for m in _CAS_RE.finditer(text)) or "CAS" in text.upper():
            score += 0.2
        return min(1.0, score)

    def extract_doc_subject(self, handoff_or_batch: Any) -> dict[str, Any]:
        src = coerce_adapter_source(handoff_or_batch)
        head = f"{src.title}\n{src.full_text[:5000]}"
        m_zh = _CHEM_ZH_RE.search(head)
        m_en = _CHEM_EN_RE.search(head)
        m_al = _ALIAS_RE.search(head)

        chem_zh = m_zh.group(1).strip() if m_zh else ""
        if not chem_zh:
            cleaned_title = re.sub(
                r"(?:化学品)?安全技术说明书|Safety\s+Data\s+Sheet|\bMSDS\b|\bSDS\b",
                "",
                src.title,
                flags=re.IGNORECASE,
            ).strip(" -_—()（）《》")
            if any("\u4e00" <= c <= "\u9fff" for c in cleaned_title):
                chem_zh = cleaned_title
        chem_en = m_en.group(1).strip() if m_en else ""
        if not chem_zh and not chem_en:
            chem_en = src.title.strip()

        cas_list: list[str] = []
        for m in _CAS_RE.finditer(head):
            cand = m.group(0)
            if is_valid_cas_number(cand) and cand not in cas_list:
                cas_list.append(cand)
        if not cas_list:
            for m_exp in re.finditer(r"CAS(?:\s*No\.?|号)?\s*[:：]?\s*(\d{2,7}-\d{2}-\d)", head, re.IGNORECASE):
                if m_exp.group(1) not in cas_list:
                    cas_list.append(m_exp.group(1))

        aliases = [a.strip() for a in re.split(r"[,，;；/、]", m_al.group(1)) if a.strip()] if m_al else []
        primary_name = chem_zh or chem_en or src.title
        cas_token = cas_list[0].replace("-", "") if cas_list else normalize_std_code_safe(primary_name)
        norm_code = normalize_std_code_safe(src.std_code_raw or f"SDS_{primary_name}_{cas_token}")
        return {
            "chemical_name_zh": chem_zh,
            "chemical_name_en": chem_en,
            "aliases": aliases,
            "cas_numbers": cas_list,
            "jurisdiction_standard": CN_SDS_STATUTORY_BASIS,
            "statutory_oel_standard": "GBZ 2.1 (MAC / PC-TWA / PC-STEL)",
            "norm_std_code": norm_code,
        }

    def compile_cards_and_probes(
        self,
        handoff_or_batch: Any,
        doc_subject: dict[str, Any],
    ) -> tuple[list[CanonicalClauseCard], list[SearchProbeChunk]]:
        src = coerce_adapter_source(handoff_or_batch)
        src.norm_std_code = str(doc_subject.get("norm_std_code") or src.norm_std_code)
        chem_zh = str(doc_subject.get("chemical_name_zh") or "").strip()
        chem_en = str(doc_subject.get("chemical_name_en") or "").strip()
        chem_label = f"{chem_zh} ({chem_en})" if (chem_zh and chem_en) else (chem_zh or chem_en or src.title)
        cas_list: list[str] = list(doc_subject.get("cas_numbers") or [])
        cas_str = ",".join(cas_list) if cas_list else "未列明"
        aliases_list: list[str] = list(doc_subject.get("aliases") or [])
        alias_tag = f" | 俗称:{','.join(aliases_list)}" if aliases_list else ""

        sections: dict[int, dict[str, Any]] = {}
        curr_sec: int | None = None

        for blk in src.blocks:
            if blk.is_image_box:
                continue
            for raw_ln in blk.text.splitlines():
                ln = raw_ln.strip()
                if not ln:
                    continue
                m_sec = _SDS_SEC_HEAD_RE.match(ln)
                if m_sec:
                    raw_num = m_sec.group(1) or m_sec.group(2)
                    sec_no = cn_numeral_to_int(raw_num)
                    if sec_no is not None and 1 <= sec_no <= 16:
                        curr_sec = sec_no
                        sec_title = m_sec.group(3).strip() or _STANDARD_16_TITLES.get(sec_no, f"Section {sec_no}")
                        sections.setdefault(
                            sec_no,
                            {
                                "sec_no": sec_no,
                                "clause_path": f"sec_{sec_no:02d}",
                                "sec_title": sec_title,
                                "lines": [ln],
                                "page_no": blk.page_no,
                                "bbox": blk.bbox,
                                "locator_type": blk.locator_type,
                                "locator": blk.locator,
                            },
                        )
                        continue
                if curr_sec is None:
                    curr_sec = 1
                    sections.setdefault(
                        1,
                        {
                            "sec_no": 1,
                            "clause_path": "sec_01",
                            "sec_title": _STANDARD_16_TITLES[1],
                            "lines": [],
                            "page_no": blk.page_no,
                            "bbox": blk.bbox,
                            "locator_type": blk.locator_type,
                            "locator": blk.locator,
                        },
                    )
                sections[curr_sec]["lines"].append(ln)

        ordered_secs = [sections[k] for k in sorted(sections.keys())]
        bound_tables, orphan_tables = bind_tables_to_clause_slots(src.tables, ordered_secs)
        bound_figures = bind_figures_to_clause_slots(src.figures, ordered_secs)

        cards: list[CanonicalClauseCard] = []
        probes: list[SearchProbeChunk] = []

        if orphan_tables:
            o_cards, o_probes = compile_standalone_table_cards(
                src,
                orphan_tables,
                doc_label=f"{chem_label} | CAS:{cas_str} | 中国法定口径(GB/T 16483 & GBZ 2.1)",
                probe_kind="sds_table_row",
            )
            cards.extend(o_cards)
            probes.extend(o_probes)

        for slot_idx, sec in enumerate(ordered_secs):
            sec_no = int(sec["sec_no"])
            cpath = f"sec_{sec_no:02d}"
            sec_title = str(sec["sec_title"])
            base_body = "\n".join(sec["lines"])
            pg = int(sec["page_no"])
            stamp = f"[{chem_label}{alias_tag} | CAS:{cas_str} | 中国法定口径(GB/T 16483 & GBZ 2.1) | 第{sec_no}部分:{sec_title}]"

            sub_probes: list[tuple[str, str]] = []
            if len(sec["lines"]) > 2:
                for ln_txt in sec["lines"][1:]:
                    if len(ln_txt) >= 6:
                        sub_probes.append(("sds_section_prop", f"{stamp} {ln_txt}"))

            body_with_tables, rich_html, tbl_probes = format_tables_for_card_and_probes(
                base_body,
                bound_tables.get(slot_idx, []),
                probe_prefix=stamp,
                probe_kind="sds_table_row",
            )
            sub_probes.extend(tbl_probes)

            ext_dict: dict[str, Any] = {"sds_subject": doc_subject}
            fig_list = bound_figures.get(slot_idx, [])
            if fig_list:
                ext_dict["figure_assets"] = fig_list

            card, cl_probes = make_card_and_probe(
                src,
                clause_path=cpath,
                body_text=body_with_tables,
                rich_content=rich_html,
                probe_prefix=stamp,
                title=f"第{sec_no}部分 {sec_title}",
                chapter_crumb=f"{chem_label} | CAS:{cas_str} | 第{sec_no}部分 {sec_title}",
                page_no=pg,
                bbox=sec["bbox"],
                locator_type=str(sec.get("locator_type") or "pdf_bbox"),
                locator=sec.get("locator") or None,
                chunk_kind="sds_section",
                extra_probe_texts=sub_probes,
                extensions=ext_dict,
            )
            cards.append(card)
            probes.extend(cl_probes)

        return cards, probes
