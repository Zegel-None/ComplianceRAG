# SPDX-License-Identifier: MIT
"""GENERIC_FALLBACK mechanical adapter: conservative L1/L2 heading or page-segment card builder."""

from __future__ import annotations

import re
from typing import Any

from contracts.py.enums import GenreAdapterId
from contracts.py.models import CanonicalClauseCard, SearchProbeChunk

from ..hashing import normalize_std_code_safe
from .base import coerce_adapter_source, make_card_and_probe

_EXPLICIT_L1_L2_HEAD_RE = re.compile(
    r"^\s*(?:[一二三四五六七八九十]+[、.]\s*[^\n]{2,50}|（[一二三四五六七八九十]+）\s*[^\n]{2,50}|\d+(?:\.\d+)?\s+[^\n]{2,50})$"
)
_DOC_NO_RE = re.compile(r"\b(Q/[A-Za-z0-9._-]+|[A-Z]{2,}[-_][A-Z0-9_-]{3,})\b")


class GenericFallbackAdapter:
    """Conservative fallback: cuts only on explicit 1/2-level headings or bounded segments without guessing deep trees."""

    adapter_id = GenreAdapterId.GENERIC_FALLBACK

    def sniff(self, handoff_or_batch: Any) -> float:
        _ = handoff_or_batch
        return 0.15

    def extract_doc_subject(self, handoff_or_batch: Any) -> dict[str, Any]:
        src = coerce_adapter_source(handoff_or_batch)
        head = f"{src.std_code_raw}\n{src.title}\n{src.full_text[:1500]}"
        m_no = _DOC_NO_RE.search(head)
        doc_code = src.std_code_raw or (m_no.group(1) if m_no else "")
        norm_code = normalize_std_code_safe(doc_code or src.title)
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
            is_top_heading = blk.is_heading or bool(_EXPLICIT_L1_L2_HEAD_RE.match(txt.splitlines()[0]))
            if is_top_heading or curr is None or sum(len(x) for x in curr["lines"]) > 900:
                heading_label = txt.splitlines()[0][:60] if is_top_heading else (curr["heading"] if curr else doc_title)
                curr = {
                    "idx": len(segments) + 1,
                    "heading": heading_label,
                    "lines": [txt],
                    "page_no": blk.page_no,
                    "bbox": blk.bbox,
                    "is_bold": blk.is_bold,
                }
                segments.append(curr)
            else:
                curr["lines"].append(txt)

        tables_by_page: dict[int, list[Any]] = {}
        for tb in src.tables:
            tables_by_page.setdefault(tb.page_no, []).append(tb)

        cards: list[CanonicalClauseCard] = []
        probes: list[SearchProbeChunk] = []

        for seg in segments:
            cpath = f"seg_{int(seg['idx']):03d}"
            heading = str(seg["heading"])
            body = "\n".join(seg["lines"])
            pg = int(seg["page_no"])
            prefix = f"[{doc_title} | {heading}]"
            extra: list[tuple[str, str]] = []
            for tb in tables_by_page.pop(pg, []):
                for r in tb.rows:
                    if any(r):
                        kv = ", ".join(
                            f"{tb.headers[i] if i < len(tb.headers) else f'col{i}'}={v}"
                            for i, v in enumerate(r)
                            if v
                        )
                        extra.append(("table_row", f"{prefix} {tb.caption}: {kv}"))

            card, cl_probes = make_card_and_probe(
                src,
                clause_path=cpath,
                body_text=body,
                probe_prefix=prefix,
                title=heading,
                chapter_crumb=heading,
                page_no=pg,
                bbox=seg["bbox"],
                is_mandatory_bold=bool(seg["is_bold"]),
                extra_probe_texts=extra,
            )
            cards.append(card)
            probes.extend(cl_probes)

        return cards, probes
