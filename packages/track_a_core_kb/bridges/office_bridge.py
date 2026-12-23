# SPDX-License-Identifier: MIT
"""Native `RAG-Office` bridge for `.docx` (`docx-scalpel` + `omml_latex`) and `.xlsx/.xls/.xlsb/.ods` (`betteroffice-xlsx` + `python-calamine`)."""

from __future__ import annotations

import html
import pathlib
from typing import Any

from omega_ir import IngestHandoffEnvelope, TableAsset, TableCellAsset, scope_id
from rag_office.excel.engine import parse_spreadsheet_to_handoff
from rag_office.word.parser import parse_docx_to_handoff

SPREADSHEET_EXTENSIONS = frozenset({".xlsx", ".xls", ".xlsb", ".ods"})
OFFICE_EXTENSIONS = frozenset({".docx", *SPREADSHEET_EXTENSIONS})


def _synthesize_sheet_tables(env: IngestHandoffEnvelope) -> list[TableAsset]:
    """Build structured `TableAsset`s from spreadsheet `row_record` clauses so `table_assets`/`table_cells`
    are persisted in `kb_store.db` and full Markdown/HTML sheet tables appear in parent card `body_text`."""
    if env.tables:
        return list(env.tables)

    rows_by_sheet: dict[str, list[Any]] = {}
    for cl in env.clauses:
        sheet_name = str(cl.locator.get("sheet") or cl.clause_path.split("/", 1)[0] or "Sheet1")
        rows_by_sheet.setdefault(sheet_name, []).append(cl)

    synthesized: list[TableAsset] = []
    for s_idx, (sheet_name, sheet_clauses) in enumerate(rows_by_sheet.items(), start=1):
        ordered_headers: list[str] = []
        parsed_rows: list[tuple[int, dict[str, str], Any]] = []

        for r_pos, cl in enumerate(sheet_clauses, start=1):
            kv_map: dict[str, str] = {}
            raw_body = cl.body_text
            drift_note = ""
            if " [CACHE_STALE_DRIFT:" in raw_body:
                raw_body, drift_tail = raw_body.split(" [CACHE_STALE_DRIFT:", 1)
                drift_note = f"[CACHE_STALE_DRIFT:{drift_tail}"
            for seg in raw_body.split(" | "):
                part = seg.strip()
                if not part:
                    continue
                if ": " in part:
                    h_key, val = part.split(": ", 1)
                    h_clean = h_key.strip()
                    if h_clean not in ordered_headers:
                        ordered_headers.append(h_clean)
                    kv_map[h_clean] = val.strip()
                else:
                    fallback_h = "内容"
                    if fallback_h not in ordered_headers:
                        ordered_headers.append(fallback_h)
                    kv_map[fallback_h] = part
            if drift_note:
                warn_h = "公式重算校验"
                if warn_h not in ordered_headers:
                    ordered_headers.append(warn_h)
                kv_map[warn_h] = drift_note
            parsed_rows.append((r_pos, kv_map, cl))

        if not ordered_headers or not parsed_rows:
            continue

        cells: list[TableCellAsset] = []
        html_rows: list[str] = [
            "<tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in ordered_headers) + "</tr>"
        ]
        for c_idx, h_name in enumerate(ordered_headers):
            h_parts = [p.strip() for p in h_name.split(" / ") if p.strip()] or [h_name]
            cells.append(
                TableCellAsset(
                    row_idx=0,
                    col_idx=c_idx,
                    is_header=True,
                    col_header_path=h_parts,
                    text=h_name,
                    page_no=s_idx,
                )
            )

        for row_idx, (_, kv_map, cl) in enumerate(parsed_rows, start=1):
            td_parts: list[str] = []
            conf_state = "CACHE_STALE_DRIFT" if cl.verification_state == "CACHE_STALE_DRIFT" else "VERIFIED_CLEAN"
            for c_idx, h_name in enumerate(ordered_headers):
                val = kv_map.get(h_name, "")
                h_parts = [p.strip() for p in h_name.split(" / ") if p.strip()] or [h_name]
                td_parts.append(f"<td>{html.escape(val)}</td>")
                cells.append(
                    TableCellAsset(
                        row_idx=row_idx,
                        col_idx=c_idx,
                        is_header=False,
                        col_header_path=h_parts,
                        text=val,
                        confidence_status=conf_state,
                        page_no=s_idx,
                    )
                )
            html_rows.append(f"<tr>{''.join(td_parts)}</tr>")

        first_cl = sheet_clauses[0]
        synthesized.append(
            TableAsset(
                table_id=scope_id(env.document.doc_id, f"sheet_tbl_{s_idx:02d}"),
                owner_clause_id=first_cl.clause_id,
                table_number=str(s_idx),
                caption=f"工作表 {sheet_name}",
                clause_path=f"table/{sheet_name}",
                spanned_pages=[s_idx],
                html=f"<table>{''.join(html_rows)}</table>",
                cells=cells,
                locator={
                    "locator_type": "xlsx_cell",
                    "sheet": sheet_name,
                    "a1": "A1",
                    "page": s_idx,
                },
            )
        )
    return synthesized


def parse_office_document_to_handoff(
    file_path: pathlib.Path | str,
    *,
    doc_id: str,
    asset_dir: pathlib.Path | str,
    corpus_layer: str = "L3",
    title_hint: str | None = None,
) -> IngestHandoffEnvelope:
    """Parse `.docx` or `.xlsx/.xls/.xlsb/.ods` via `RAG-Office` into an `omega_ir.IngestHandoffEnvelope`."""
    from ..extractors import DocumentParseFailure

    src = pathlib.Path(file_path).resolve()
    out_dir = pathlib.Path(asset_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = src.suffix.lower()

    try:
        if ext == ".docx":
            env = parse_docx_to_handoff(
                src,
                asset_root=out_dir,
                doc_id=doc_id,
                corpus_layer=corpus_layer,
                title=title_hint,
                render_preview_html=True,
                render_preview_png_pages=1,
            )
        elif ext in SPREADSHEET_EXTENSIONS:
            env = parse_spreadsheet_to_handoff(
                src,
                asset_root=out_dir,
                doc_id=doc_id,
                corpus_layer=corpus_layer,
                title=title_hint,
                render_preview_png=(ext == ".xlsx"),
            )
            env.tables = _synthesize_sheet_tables(env)
        else:
            raise DocumentParseFailure(f"Unsupported Office extension: {ext}")
    except DocumentParseFailure:
        raise
    except Exception as exc:
        raise DocumentParseFailure(f"Corrupted or unreadable Office file {src}: {exc}") from exc

    if not env.clauses and not env.tables:
        raise DocumentParseFailure(f"Blank Office document with zero extractable content: {src}")

    return env
