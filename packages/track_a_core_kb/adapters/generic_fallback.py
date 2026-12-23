# SPDX-License-Identifier: MIT
"""GENERIC_FALLBACK mechanical adapter: conservative L1/L2 heading, spreadsheet sheet, & cross-page table card builder."""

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

_EXPLICIT_L1_L2_HEAD_RE = re.compile(
    r"^\s*(?:[一二三四五六七八九十]+[、.]\s*[^\n]{2,60}|（[一二三四五六七八九十]+）\s*[^\n]{2,60}|\d+(?:\.\d+)?\s+[^\n]{2,60})$"
)
_DOC_NO_RE = re.compile(r"\b(Q/[A-Za-z0-9._-]+|[A-Z]{2,}[-_][A-Z0-9_-]{3,})\b")


class GenericFallbackAdapter:
    """Conservative fallback: cuts on explicit 1/2-level headings, spreadsheet sheets, or bounded segments,
    attaching all cross-page/pure-table pages & rich Markdown/HTML table bodies with zero drops."""

    adapter_id = GenreAdapterId.GENERIC_FALLBACK

    def sniff(self, handoff_or_batch: Any) -> float:
        _ = handoff_or_batch
        return 0.15

    def extract_doc_subject(self, handoff_or_batch: Any) -> dict[str, Any]:
        src = coerce_adapter_source(handoff_or_batch)
        head = f"{src.std_code_raw}\n{src.title}\n{src.full_text[:1500]}"
        m_no = _DOC_NO_RE.search(head)
        doc_code = src.std_code_raw or (m_no.group(1) if m_no else "")
        norm_code = normalize_std_code_safe(doc_code) if doc_code else "UNKNOWN_STD"
        return {
            "doc_title": src.title,
            "doc_code": doc_code,
            "norm_std_code": norm_code,
        }

    def compile_cards_and_probes(
        self,
        handoff_or_batch: Any,
        doc_subject: dict[str, Any],
    ) -> tuple[list[CanonicalClauseCard], list[SearchProbeChunk]]:
        src = coerce_adapter_source(handoff_or_batch)
        src.norm_std_code = str(doc_subject.get("norm_std_code") or src.norm_std_code)
        doc_title = str(doc_subject.get("doc_title") or src.title)

        segments: list[dict[str, Any]] = []
        curr: dict[str, Any] | None = None

        for blk in src.blocks:
            if blk.is_image_box:
                continue
            txt = blk.text.strip()
            if not txt:
                continue

            # Group Excel `row_record` blocks cleanly by worksheet name
            if blk.locator_type == "xlsx_cell":
                sheet_name = str(blk.locator.get("sheet") or blk.clause_path_hint.split("/", 1)[0] or "Sheet1")
                if curr is None or curr.get("sheet_name") != sheet_name or sum(len(x) for x in curr["lines"]) > 2400:
                    seg_idx = len(segments) + 1
                    curr = {
                        "idx": seg_idx,
                        "clause_path": f"{sheet_name}_seg_{seg_idx:02d}",
                        "heading": f"工作表 {sheet_name}",
                        "sheet_name": sheet_name,
                        "lines": [txt],
                        "page_no": blk.page_no,
                        "bbox": blk.bbox,
                        "is_bold": blk.is_bold,
                        "locator_type": blk.locator_type,
                        "locator": blk.locator,
                    }
                    segments.append(curr)
                else:
                    curr["lines"].append(txt)
                continue

            first_line = txt.splitlines()[0]
            is_top_heading = blk.is_heading or bool(_EXPLICIT_L1_L2_HEAD_RE.match(first_line))
            if is_top_heading or curr is None or curr.get("sheet_name") is not None or sum(len(x) for x in curr["lines"]) > 900:
                heading_label = first_line[:60] if is_top_heading else (curr["heading"] if curr else doc_title)
                seg_idx = len(segments) + 1
                curr = {
                    "idx": seg_idx,
                    "clause_path": f"seg_{seg_idx:03d}",
                    "heading": heading_label,
                    "sheet_name": None,
                    "lines": [txt],
                    "page_no": blk.page_no,
                    "bbox": blk.bbox,
                    "is_bold": blk.is_bold,
                    "locator_type": blk.locator_type,
                    "locator": blk.locator,
                }
                segments.append(curr)
            else:
                curr["lines"].append(txt)
                if blk.is_bold:
                    curr["is_bold"] = True

        bound_tables, orphan_tables = bind_tables_to_clause_slots(src.tables, segments)
        bound_figures = bind_figures_to_clause_slots(src.figures, segments)

        cards: list[CanonicalClauseCard] = []
        probes: list[SearchProbeChunk] = []

        if orphan_tables:
            o_cards, o_probes = compile_standalone_table_cards(
                src, orphan_tables, doc_label=doc_title, probe_kind="table_row"
            )
            cards.extend(o_cards)
            probes.extend(o_probes)

        for slot_idx, seg in enumerate(segments):
            cpath = str(seg["clause_path"])
            heading = str(seg["heading"])
            base_body = "\n".join(seg["lines"])
            pg = int(seg["page_no"])
            prefix = f"[{doc_title} | {heading}]"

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
                title=heading,
                chapter_crumb=heading,
                page_no=pg,
                bbox=seg["bbox"],
                locator_type=str(seg.get("locator_type") or "pdf_bbox"),
                locator=seg.get("locator") or None,
                is_mandatory_bold=bool(seg["is_bold"]),
                extra_probe_texts=extra_probes,
                extensions={"figure_assets": fig_list} if fig_list else {},
            )
            cards.append(card)
            probes.extend(cl_probes)

        return cards, probes
