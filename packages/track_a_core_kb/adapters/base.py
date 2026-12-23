# SPDX-License-Identifier: MIT
"""Shared adapter source normalization, cross-page table/figure binders, card/probe builders, and registry."""

from __future__ import annotations

import dataclasses
import hashlib
import re
from typing import Any

from contracts.py.enums import GenreAdapterId, ValidityStatus
from contracts.py.models import CanonicalClauseCard, SearchProbeChunk
from contracts.py.protocols import MechanicalGenreAdapterProtocol

from ..extractors import (
    RawExtractedDoc,
    RawFigureRef,
    RawPageBlock,
    RawTableGrid,
    table_asset_to_raw_grid,
)
from ..hashing import (
    build_clause_anchor_uri,
    compute_card_meta_hash,
    compute_card_normative_digest,
    infer_deontic_level,
    normalize_std_code_safe,
    split_std_family_safe,
)
from ..units import append_metric_reference_brackets

_CN_DIGIT_MAP = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_UNIT_MAP = {"十": 10, "百": 100, "千": 1000}
_SYNTH_PATH_RE = re.compile(r"^(?:body|hdr|ftr|fn|en)/\d+(?:~\d+)?$|^[^/]+/R\d+$|^table/|^figure/", re.IGNORECASE)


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
        parts = [b.text for b in self.blocks if not b.is_image_box and b.text.strip()]
        if not parts and self.tables:
            parts = [tb.to_markdown() for tb in self.tables]
        return "\n".join(parts)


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
            return _from_omega_dict(
                handoff_or_batch.handoff_payload,
                fallback_blocks=handoff_or_batch.blocks,
                fallback_tables=handoff_or_batch.tables,
                fallback_figures=handoff_or_batch.figures,
            )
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
        return _from_omega_dict(handoff_or_batch.model_dump(mode="json"), raw_obj=handoff_or_batch)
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
    fallback_tables: list[RawTableGrid] | None = None,
    fallback_figures: list[RawFigureRef] | None = None,
    raw_obj: Any | None = None,
) -> NormalizedAdapterSource:
    raw_doc = data.get("document")
    doc: dict[str, Any] = raw_doc if isinstance(raw_doc, dict) else {}
    did = str(doc.get("doc_id") or f"doc_{hashlib.sha256(str(data).encode('utf-8')).hexdigest()[:12]}")
    clause_path_by_id = {
        str(cl.get("clause_id") or ""): str(cl.get("clause_path") or "")
        for cl in data.get("clauses", [])
        if cl.get("clause_id")
    }

    blocks = list(fallback_blocks or [])
    if not blocks:
        emitted_comm_banner = False
        raw_cl_list = list(data.get("clauses", []))
        has_body_cl = any(
            str(c.get("body_text") or "").strip()
            and not str((c.get("locator") or {}).get("scope") or "").startswith(("hdr", "ftr"))
            for c in raw_cl_list
        )
        for cl in raw_cl_list:
            loc = dict(cl.get("locator") or {})
            if has_body_cl and str(loc.get("scope") or "").startswith(("hdr", "ftr")):
                continue
            loc_type = str(cl.get("locator_type") or loc.get("locator_type") or "pdf_bbox")
            txt = str(cl.get("body_text") or "").strip()
            cpath = str(cl.get("clause_path") or "").strip()
            nkind = str(cl.get("node_kind") or "clause")
            ext_raw = cl.get("extensions")
            ext: dict[str, Any] = ext_raw if isinstance(ext_raw, dict) else {}
            ocr_raw = ext.get("rag_ocr")
            rag_ocr_ext: dict[str, Any] = ocr_raw if isinstance(ocr_raw, dict) else {}
            is_comm = nkind == "commentary" or rag_ocr_ext.get("legal_section_role") == "BACK_COMMENTARY"
            pno = int(loc.get("page") or loc.get("page_no") or 1)
            bx = list(loc.get("bbox", [0.08, 0.1, 0.92, 0.25]))
            if is_comm and not emitted_comm_banner:
                emitted_comm_banner = True
                if cpath != "条文说明" and not txt.startswith("条文说明"):
                    blocks.append(
                        RawPageBlock(
                            page_no=pno,
                            text="条文说明",
                            bbox=bx,
                            is_heading=True,
                            heading_level=1,
                            locator_type=loc_type,
                            locator=loc,
                        )
                    )
            if txt:
                if cpath and not _SYNTH_PATH_RE.match(cpath) and not txt.startswith(cpath) and nkind not in ("section_header", "row_record"):
                    prefixed = f"{cpath} {txt}"
                else:
                    prefixed = txt
                blocks.append(
                    RawPageBlock(
                        page_no=pno,
                        text=prefixed,
                        bbox=bx,
                        is_bold=bool(cl.get("is_mandatory_bold", False)),
                        is_heading=(nkind == "section_header"),
                        heading_level=1 if nkind == "section_header" else 0,
                        locator_type=loc_type,
                        locator=loc,
                        clause_path_hint=cpath,
                        node_kind_hint=nkind,
                    )
                )

    tables = list(fallback_tables or [])
    if not tables:
        for t_idx, tb in enumerate(data.get("tables", [])):
            tables.append(table_asset_to_raw_grid(tb, clause_path_by_id=clause_path_by_id, fallback_idx=t_idx))

    figures = list(fallback_figures or [])
    if not figures:
        seen_fids: set[str] = set()
        for f_idx, fg in enumerate(list(data.get("figures", [])) + list(data.get("artifacts", []))):
            ak = fg.get("artifact_kind")
            if ak and ak not in ("figure", "figure_crop"):
                continue
            fid = str(fg.get("figure_id") or (fg.get("metadata") or {}).get("figure_id") or fg.get("artifact_id") or f"fig_{f_idx}")
            if fid in seen_fids:
                continue
            seen_fids.add(fid)
            loc = fg.get("locator") or {}
            rel = str(fg.get("image_rel_path") or fg.get("rel_path") or "")
            cap = str(fg.get("caption") or (fg.get("metadata") or {}).get("caption") or f"图 {f_idx + 1}")
            owner_cid = str(fg.get("owner_clause_id") or "")
            figures.append(
                RawFigureRef(
                    figure_id=fid,
                    page_no=int(fg.get("page_no") or loc.get("page", 1)),
                    caption=cap,
                    bbox=list(fg.get("bbox") or loc.get("bbox", [0.1, 0.2, 0.9, 0.6])),
                    rel_path=rel,
                    owner_clause_path=clause_path_by_id.get(owner_cid, ""),
                )
            )

    full_t = "\n".join(b.text for b in blocks) or "\n".join(t.to_markdown() for t in tables)
    doc_ext_raw = doc.get("extensions")
    doc_ext: dict[str, Any] = doc_ext_raw if isinstance(doc_ext_raw, dict) else {}
    ocr_ext_raw = doc_ext.get("rag_ocr")
    ocr_ext: dict[str, Any] = ocr_ext_raw if isinstance(ocr_ext_raw, dict) else {}
    raw_std = str(
        doc.get("std_code_raw")
        or ocr_ext.get("standard_code_raw")
        or doc.get("norm_std_code")
        or ""
    )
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


def bind_tables_to_clause_slots(
    tables: list[RawTableGrid],
    slots: list[dict[str, Any]],
) -> tuple[dict[int, list[RawTableGrid]], list[RawTableGrid]]:
    """Bind every `RawTableGrid` across pages (including pure-table continuation pages) to its owning clause slot,
    returning `(tables_by_slot_idx, orphan_tables_for_standalone_cards)` with ZERO tables ever dropped."""
    bound: dict[int, list[RawTableGrid]] = {}
    orphans: list[RawTableGrid] = []
    if not tables:
        return bound, orphans
    if not slots:
        return bound, list(tables)

    slot_idx_by_path: dict[str, int] = {}
    for idx, sl in enumerate(slots):
        cp = str(sl.get("clause_path") or "").strip()
        if cp and cp not in slot_idx_by_path:
            slot_idx_by_path[cp] = idx

    for tb in tables:
        # 1) Explicit owner_clause_path match from upstream IR
        if tb.owner_clause_path and tb.owner_clause_path in slot_idx_by_path:
            bound.setdefault(slot_idx_by_path[tb.owner_clause_path], []).append(tb)
            continue

        # 2) Explicit mention of `表 <table_number>` in clause text (prefer same or adjacent preceding page)
        if tb.table_number:
            tnum_re = re.compile(rf"表\s*{re.escape(tb.table_number)}(?![0-9.])", re.IGNORECASE)
            mention_candidates = [
                idx
                for idx, sl in enumerate(slots)
                if tnum_re.search("\n".join(sl.get("lines") or [str(sl.get("body") or "")]))
            ]
            if mention_candidates:
                best_m = min(
                    mention_candidates,
                    key=lambda idx: abs(int(slots[idx].get("page_no", 1)) - tb.page_no),
                )
                bound.setdefault(best_m, []).append(tb)
                continue

        # 3) Same-page or continuation-page attachment: pick the last clause slot starting on or before `tb.page_no`
        preceding = [idx for idx, sl in enumerate(slots) if int(sl.get("page_no", 1)) <= tb.page_no]
        if preceding:
            same_page = [idx for idx in preceding if int(slots[idx].get("page_no", 1)) == tb.page_no]
            if len(same_page) > 1 and len(tb.bbox) >= 2:
                tb_y0 = float(tb.bbox[1])
                above = [
                    idx
                    for idx in same_page
                    if float((slots[idx].get("bbox") or [0.0, 0.0])[1]) <= tb_y0 + 0.05
                ]
                chosen = above[-1] if above else same_page[-1]
            elif same_page:
                chosen = same_page[-1]
            else:
                chosen = preceding[-1]
            bound.setdefault(chosen, []).append(tb)
        else:
            # Table precedes all text clauses -> emit standalone table card
            orphans.append(tb)

    return bound, orphans


def bind_figures_to_clause_slots(
    figures: list[RawFigureRef],
    slots: list[dict[str, Any]],
) -> dict[int, list[dict[str, Any]]]:
    """Bind figures to same-page or continuation-page preceding clause slots without dropping continuation figures."""
    bound: dict[int, list[dict[str, Any]]] = {}
    if not figures or not slots:
        return bound

    slot_idx_by_path = {
        str(sl.get("clause_path") or "").strip(): idx
        for idx, sl in enumerate(slots)
        if str(sl.get("clause_path") or "").strip()
    }

    for fg in figures:
        fg_dict = {
            "figure_id": fg.figure_id,
            "page_no": fg.page_no,
            "caption": fg.caption,
            "bbox": fg.bbox,
            "rel_path": fg.rel_path,
        }
        if fg.owner_clause_path and fg.owner_clause_path in slot_idx_by_path:
            bound.setdefault(slot_idx_by_path[fg.owner_clause_path], []).append(fg_dict)
            continue
        same_page = [idx for idx, sl in enumerate(slots) if int(sl.get("page_no", 1)) == fg.page_no]
        if same_page:
            for idx in same_page:
                bound.setdefault(idx, []).append(fg_dict)
            continue
        preceding = [idx for idx, sl in enumerate(slots) if int(sl.get("page_no", 1)) <= fg.page_no]
        target_idx = preceding[-1] if preceding else 0
        bound.setdefault(target_idx, []).append(fg_dict)

    return bound


def format_tables_for_card_and_probes(
    base_body: str,
    bound_tables: list[RawTableGrid],
    *,
    probe_prefix: str,
    probe_kind: str = "table_row",
) -> tuple[str, str | None, list[tuple[str, str]]]:
    """Append structured Markdown tables (+ footnotes) to `body_text`, assemble HTML `rich_content`,
    and generate row-level search probes so hitting a `table_row` probe always surfaces full cell values & footnotes."""
    if not bound_tables:
        return base_body, None, []

    body_parts = [base_body.strip()] if base_body.strip() else []
    html_parts: list[str] = []
    extra_probes: list[tuple[str, str]] = []

    for tb in bound_tables:
        md_tbl = tb.to_markdown()
        if md_tbl and md_tbl not in base_body:
            body_parts.append(md_tbl)
        ht = tb.to_html()
        if ht:
            html_parts.append(ht)

        fn_suffix = f" | 表注: {'; '.join(tb.footnotes)}" if tb.footnotes else ""
        cond_suffix = f" | 条件: {'; '.join(tb.global_conditions)}" if tb.global_conditions else ""
        row_entries: list[str] = []
        for r in tb.rows:
            if not any(str(v).strip() for v in r):
                continue
            row_head = str(r[0]).strip() if r else ""
            kv = ", ".join(
                f"{tb.headers[i] if i < len(tb.headers) and tb.headers[i] else f'col{i + 1}'}={str(val).strip()}"
                for i, val in enumerate(r)
                if str(val).strip()
            )
            row_entries.append(f"{row_head}: {kv}" if row_head else kv)

        if len(row_entries) <= 24:
            for entry in row_entries:
                probe_txt = f"{probe_prefix} {tb.caption} | {entry}{cond_suffix}{fn_suffix}".strip()
                extra_probes.append((probe_kind, probe_txt))
        else:
            # Group dense catalog tables (> 24 rows) into bounded multi-row probes (<= 6 rows / <= 750 chars)
            # preserving 100% of cell values while avoiding redundant prefix explosion.
            group_buf: list[str] = []
            group_chars = 0
            for entry in row_entries:
                if group_buf and (len(group_buf) >= 6 or group_chars + len(entry) > 750):
                    joined = " ; ".join(group_buf)
                    extra_probes.append(
                        (probe_kind, f"{probe_prefix} {tb.caption} | {joined}{cond_suffix}{fn_suffix}".strip())
                    )
                    group_buf = []
                    group_chars = 0
                group_buf.append(entry)
                group_chars += len(entry)
            if group_buf:
                joined = " ; ".join(group_buf)
                extra_probes.append(
                    (probe_kind, f"{probe_prefix} {tb.caption} | {joined}{cond_suffix}{fn_suffix}".strip())
                )
        if tb.footnotes:
            extra_probes.append(
                (probe_kind, f"{probe_prefix} {tb.caption} 表注: {' ; '.join(tb.footnotes)}".strip())
            )

    merged_body = "\n\n".join(p for p in body_parts if p)
    merged_html = "\n".join(html_parts) if html_parts else None
    return merged_body, merged_html, extra_probes


def compile_standalone_table_cards(
    src: NormalizedAdapterSource,
    orphan_tables: list[RawTableGrid],
    *,
    doc_label: str,
    probe_kind: str = "table_row",
) -> tuple[list[CanonicalClauseCard], list[SearchProbeChunk]]:
    """Emit standalone table cards (`node_kind='table'`) for tables that precede any text clause or pure-table docs."""
    cards: list[CanonicalClauseCard] = []
    probes: list[SearchProbeChunk] = []
    for idx, tb in enumerate(orphan_tables, start=1):
        t_slug = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff._-]+", "_", tb.table_number or tb.table_id or str(idx)).strip("_") or str(idx)
        cpath = f"table/{t_slug}"
        prefix = f"[{doc_label} | {tb.caption or cpath}]"
        body_md, rich_html, extra_p = format_tables_for_card_and_probes(
            "",
            [tb],
            probe_prefix=prefix,
            probe_kind=probe_kind,
        )
        card, cl_probes = make_card_and_probe(
            src,
            clause_path=cpath,
            body_text=body_md or tb.caption or cpath,
            rich_content=rich_html,
            node_kind="table",
            probe_prefix=prefix,
            title=tb.caption or cpath,
            chapter_crumb=tb.caption or cpath,
            page_no=tb.page_no,
            bbox=tb.bbox,
            locator_type=tb.locator_type,
            locator=tb.locator or None,
            chunk_kind="table",
            extra_probe_texts=extra_p,
        )
        cards.append(card)
        probes.extend(cl_probes)
    return cards, probes


def make_card_and_probe(
    src: NormalizedAdapterSource,
    *,
    clause_path: str,
    body_text: str,
    probe_prefix: str,
    title: str | None = None,
    chapter_crumb: str = "",
    explanation_text: str = "",
    rich_content: str | None = None,
    node_kind: str = "clause",
    page_no: int = 1,
    bbox: list[float] | None = None,
    locator_type: str = "pdf_bbox",
    locator: dict[str, Any] | None = None,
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
    eff_loc_type = str(locator_type or "pdf_bbox").strip() or "pdf_bbox"
    if eff_loc_type == "pdf_bbox":
        loc: dict[str, Any] = dict(locator) if locator else {}
        loc["page"] = max(1, int(loc.get("page", page_no) or page_no))
        loc["bbox"] = loc.get("bbox") or bbox or [0.08, 0.1, 0.92, 0.3]
        loc.setdefault("rot", 0)
    else:
        loc = dict(locator) if locator else {"page": max(1, page_no), "anchor_id": safe_path}
        loc.setdefault("page", max(1, page_no))

    # Annotate imperial units with deterministic metric brackets on display/probe when English
    display_body = append_metric_reference_brackets(body_text) if src.language in ("en", "mixed") else body_text
    deontic = infer_deontic_level(display_body)
    digest = compute_card_normative_digest(display_body, deontic_level=deontic, is_mandatory_bold=is_mandatory_bold)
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
        locator_type=eff_loc_type,
        locator=loc,
    )
    card = CanonicalClauseCard(
        clause_id=clause_id,
        doc_id=src.doc_id,
        corpus_layer=src.corpus_layer,
        norm_std_code=src.norm_std_code,
        version_tag=src.version_tag,
        clause_path=safe_path,
        title=title,
        chapter_crumb=chapter_crumb,
        node_kind=node_kind,
        body_text=display_body,
        rich_content=rich_content,
        explanation_text=explanation_text,
        deontic_level=deontic,
        is_mandatory_bold=is_mandatory_bold,
        locator_type=eff_loc_type,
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

    def resolve(
        self, handoff_or_batch: Any, hint: GenreAdapterId = GenreAdapterId.AUTO
    ) -> MechanicalGenreAdapterProtocol:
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
