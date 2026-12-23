# SPDX-License-Identifier: MIT
"""Shared adapter source normalization, deterministic card/probe builders, and plug-in registry."""

from __future__ import annotations

import dataclasses
import hashlib
import re
from typing import Any

from contracts.py.enums import GenreAdapterId, ValidityStatus
from contracts.py.models import CanonicalClauseCard, SearchProbeChunk
from contracts.py.protocols import MechanicalGenreAdapterProtocol

from ..extractors import RawExtractedDoc, RawFigureRef, RawPageBlock, RawTableGrid
from ..hashing import (
    build_clause_anchor_uri,
    compute_card_meta_hash,
    compute_card_normative_digest,
    infer_deontic_level,
    normalize_std_code_safe,
    split_std_family_safe,
)
from ..units import append_metric_reference_brackets

_CN_DIGIT_MAP = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT_MAP = {"十": 10, "百": 100, "千": 1000}


@dataclasses.dataclass(slots=True)
class NormalizedAdapterSource:
    doc_id: str
    title: str
    corpus_layer: str
    norm_std_code: str
    std_code_raw: str
    version_tag: str
    authority_tier: str
    language: str
    blocks: list[RawPageBlock]
    tables: list[RawTableGrid]
    figures: list[RawFigureRef]
    raw_handoff: Any | None = None

    @property
    def full_text(self) -> str:
        return "\n".join(b.text for b in self.blocks if not b.is_image_box and b.text.strip())


def cn_numeral_to_int(token: str) -> int | None:
    s = token.strip()
    if s.isdigit():
        return int(s)
    total = 0
    current = 0
    matched = False
    for ch in s:
        if ch in _CN_DIGIT_MAP:
            current = _CN_DIGIT_MAP[ch]
            matched = True
        elif ch in _CN_UNIT_MAP:
            unit = _CN_UNIT_MAP[ch]
            total += (current or 1) * unit
            current = 0
            matched = True
        else:
            return None
    return (total + current) if matched else None


def coerce_adapter_source(handoff_or_batch: Any) -> NormalizedAdapterSource:
    if isinstance(handoff_or_batch, NormalizedAdapterSource):
        return handoff_or_batch
    if isinstance(handoff_or_batch, RawExtractedDoc):
        if isinstance(handoff_or_batch.handoff_payload, dict):
            return _from_omega_dict(handoff_or_batch.handoff_payload, fallback_blocks=handoff_or_batch.blocks)
        did = f"doc_{handoff_or_batch.file_sha256[:12]}"
        return NormalizedAdapterSource(
            doc_id=did,
            title=handoff_or_batch.title_hint,
            corpus_layer="L3",
            norm_std_code="UNKNOWN_STD",
            std_code_raw="",
            version_tag="v1",
            authority_tier="TECH_RECOMMENDED",
            language=_detect_language(handoff_or_batch.full_text),
            blocks=handoff_or_batch.blocks,
            tables=handoff_or_batch.tables,
            figures=handoff_or_batch.figures,
        )
    if hasattr(handoff_or_batch, "model_dump"):
        return _from_omega_dict(handoff_or_batch.model_dump(), raw_obj=handoff_or_batch)
    if isinstance(handoff_or_batch, dict):
        return _from_omega_dict(handoff_or_batch)
    raise TypeError(f"Unsupported adapter input type: {type(handoff_or_batch)!r}")


def _detect_language(text: str) -> str:
    sample = text[:3000]
    cjk = sum(1 for c in sample if "\u4e00" <= c <= "\u9fff")
    latin = sum(1 for c in sample if ("a" <= c.lower() <= "z"))
    if cjk == 0 and latin > 0:
        return "en"
    if cjk > 0 and latin > cjk * 4:
        return "mixed"
    return "zh"


def _from_omega_dict(
    data: dict[str, Any],
    *,
    fallback_blocks: list[RawPageBlock] | None = None,
    raw_obj: Any | None = None,
) -> NormalizedAdapterSource:
    doc = data.get("document") or {}
    did = str(doc.get("doc_id") or f"doc_{hashlib.sha256(str(data).encode('utf-8')).hexdigest()[:12]}")
    blocks = list(fallback_blocks or [])
    if not blocks:
        for cl in data.get("clauses", []):
            loc = cl.get("locator") or {}
            txt = str(cl.get("body_text") or "").strip()
            cpath = str(cl.get("clause_path") or "").strip()
            if txt:
                prefixed = txt if (not cpath or txt.startswith(cpath)) else f"{cpath} {txt}"
                blocks.append(
                    RawPageBlock(
                        page_no=int(loc.get("page", 1)),
                        text=prefixed,
                        bbox=list(loc.get("bbox", [0.08, 0.1, 0.92, 0.25])),
                        is_bold=bool(cl.get("is_mandatory_bold", False)),
                    )
                )
    tables: list[RawTableGrid] = []
    for t_idx, tb in enumerate(data.get("tables", [])):
        loc = tb.get("locator") or {}
        rows_raw = tb.get("rows") or []
        headers = [str(h) for h in (tb.get("headers") or (rows_raw[0] if rows_raw else []))]
        data_rows = [[str(x) for x in r] for r in (rows_raw[1:] if (not tb.get("headers") and len(rows_raw) > 1) else rows_raw)]
        if headers or data_rows:
            tables.append(
                RawTableGrid(
                    table_id=str(tb.get("table_id") or f"tbl_{t_idx}"),
                    page_no=int(loc.get("page", 1)),
                    caption=str(tb.get("caption") or f"表 {t_idx + 1}"),
                    headers=headers,
                    rows=data_rows,
                )
            )
    figures: list[RawFigureRef] = []
    for f_idx, fg in enumerate(data.get("figures", []) + data.get("artifacts", [])):
        if fg.get("artifact_kind") and fg.get("artifact_kind") != "figure":
            continue
        loc = fg.get("locator") or {}
        figures.append(
            RawFigureRef(
                figure_id=str(fg.get("figure_id") or fg.get("artifact_id") or f"fig_{f_idx}"),
                page_no=int(fg.get("page_no") or loc.get("page", 1)),
                caption=str(fg.get("caption") or f"图 {f_idx + 1}"),
                bbox=list(loc.get("bbox", [0.1, 0.2, 0.9, 0.6])),
                rel_path=str(fg.get("rel_path") or ""),
            )
        )
    full_t = "\n".join(b.text for b in blocks)
    raw_std = str(doc.get("std_code_raw") or doc.get("norm_std_code") or "")
    return NormalizedAdapterSource(
        doc_id=did,
        title=str(doc.get("title") or "Untitled"),
        corpus_layer=str(doc.get("corpus_layer") or "L2"),
        norm_std_code=normalize_std_code_safe(raw_std or str(doc.get("title") or "UNKNOWN_STD")),
        std_code_raw=raw_std,
        version_tag=str(doc.get("version_tag") or "v1"),
        authority_tier=str(doc.get("authority_tier") or "TECH_RECOMMENDED"),
        language=str(doc.get("language") or _detect_language(full_t)),
        blocks=blocks,
        tables=tables,
        figures=figures,
        raw_handoff=raw_obj or data,
    )


def make_card_and_probe(
    src: NormalizedAdapterSource,
    *,
    clause_path: str,
    body_text: str,
    probe_prefix: str,
    title: str | None = None,
    chapter_crumb: str = "",
    explanation_text: str = "",
    page_no: int = 1,
    bbox: list[float] | None = None,
    is_mandatory_bold: bool = False,
    chunk_kind: str = "clause",
    extra_probe_texts: list[tuple[str, str]] | None = None,
    extensions: dict[str, Any] | None = None,
    validity_status: ValidityStatus = ValidityStatus.ACTIVE,
    replaced_by_anchor_uri: str | None = None,
    status_note: str = "",
) -> tuple[CanonicalClauseCard, list[SearchProbeChunk]]:
    safe_path = re.sub(r"\s+", "_", clause_path.strip()) or "root"
    clause_id = f"{src.doc_id}::{safe_path}"
    loc = {"page": max(1, page_no), "bbox": bbox or [0.08, 0.1, 0.92, 0.3], "rot": 0}
    deontic = infer_deontic_level(body_text)
    digest = compute_card_normative_digest(body_text, deontic_level=deontic, is_mandatory_bold=is_mandatory_bold)
    m_hash = compute_card_meta_hash(
        validity_status=validity_status.value,
        replaced_by_anchor_uri=replaced_by_anchor_uri,
        authority_tier=src.authority_tier,
        status_note=status_note,
    )
    uri = build_clause_anchor_uri(
        corpus_layer=src.corpus_layer,
        norm_std_code=src.norm_std_code,
        version_tag=src.version_tag,
        clause_path=safe_path,
        locator_type="pdf_bbox",
        locator=loc,
    )
    # Annotate imperial units with deterministic metric brackets on display/probe when English
    display_body = append_metric_reference_brackets(body_text) if src.language in ("en", "mixed") else body_text
    card = CanonicalClauseCard(
        clause_id=clause_id,
        doc_id=src.doc_id,
        corpus_layer=src.corpus_layer,
        norm_std_code=src.norm_std_code,
        version_tag=src.version_tag,
        clause_path=safe_path,
        title=title,
        chapter_crumb=chapter_crumb,
        body_text=display_body,
        explanation_text=explanation_text,
        deontic_level=deontic,
        is_mandatory_bold=is_mandatory_bold,
        locator_type="pdf_bbox",
        locator=loc,
        anchor_uri=uri,
        normative_digest=digest,
        meta_hash=m_hash,
        validity_status=validity_status,
        replaced_by_anchor_uri=replaced_by_anchor_uri,
        status_note=status_note,
        extensions=extensions or {},
    )
    std_fam, _ = split_std_family_safe(src.std_code_raw or src.norm_std_code)
    main_probe_txt = f"{probe_prefix} {display_body}".strip()
    probes: list[SearchProbeChunk] = [
        SearchProbeChunk(
            chunk_id=f"{clause_id}::p0",
            clause_id=clause_id,
            chunk_kind=chunk_kind,
            doc_id=src.doc_id,
            corpus_layer=src.corpus_layer,
            norm_std_code=src.norm_std_code,
            std_family=std_fam,
            version_tag=src.version_tag,
            clause_path=safe_path,
            anchor_uri=uri,
            status=validity_status.value,
            is_mandatory_bold=is_mandatory_bold,
            deontic_level=deontic,
            text_clean=main_probe_txt,
            context_text=chapter_crumb,
            bm25_body=display_body,
            bm25_crumb=probe_prefix,
            normative_digest=digest,
        )
    ]
    for idx, (sub_kind, sub_txt) in enumerate(extra_probe_texts or [], start=1):
        sub_clean = append_metric_reference_brackets(sub_txt) if src.language in ("en", "mixed") else sub_txt
        probes.append(
            SearchProbeChunk(
                chunk_id=f"{clause_id}::p{idx}",
                clause_id=clause_id,
                parent_chunk_id=f"{clause_id}::p0",
                chunk_kind=sub_kind,
                doc_id=src.doc_id,
                corpus_layer=src.corpus_layer,
                norm_std_code=src.norm_std_code,
                std_family=std_fam,
                version_tag=src.version_tag,
                clause_path=safe_path,
                anchor_uri=uri,
                status=validity_status.value,
                is_mandatory_bold=is_mandatory_bold,
                deontic_level=deontic,
                text_clean=sub_clean,
                context_text=chapter_crumb,
                bm25_body=sub_clean,
                bm25_crumb=probe_prefix,
                normative_digest=digest,
            )
        )
    return card, probes


class AdapterRegistry:
    """Open plug-in registry for MechanicalGenreAdapterProtocol implementations."""

    def __init__(self) -> None:
        self._adapters: dict[GenreAdapterId, MechanicalGenreAdapterProtocol] = {}

    def register(self, adapter: MechanicalGenreAdapterProtocol) -> None:
        self._adapters[adapter.adapter_id] = adapter

    def get(self, adapter_id: GenreAdapterId) -> MechanicalGenreAdapterProtocol:
        return self._adapters[adapter_id]

    def resolve(self, handoff_or_batch: Any, hint: GenreAdapterId = GenreAdapterId.AUTO) -> MechanicalGenreAdapterProtocol:
        if hint != GenreAdapterId.AUTO and hint in self._adapters:
            return self._adapters[hint]
        best_id = GenreAdapterId.GENERIC_FALLBACK
        best_score = -1.0
        for aid, adapter in self._adapters.items():
            if aid == GenreAdapterId.GENERIC_FALLBACK:
                continue
            score = adapter.sniff(handoff_or_batch)
            if score > best_score:
                best_score = score
                best_id = aid
        if best_score < 0.45:
            return self._adapters[GenreAdapterId.GENERIC_FALLBACK]
        return self._adapters[best_id]
