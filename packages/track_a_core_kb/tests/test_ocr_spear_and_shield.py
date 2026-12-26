# SPDX-License-Identifier: MIT
"""Red-Team 8-Class Fault-Injection Calibration & Post-Processing Unit Suite for OCR Spear & Shield."""

from __future__ import annotations

import copy
import hashlib
import pathlib
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from packages.track_a_core_kb.bridges.ocr_postprocess import (
    compile_clause_hierarchy_and_semantics,
    compute_native_garble_metrics,
    is_orientation_mechanically_valid,
    is_single_cell_example_or_note_box,
    normalize_and_parse_table_html,
    purify_colored_seals_and_watermarks,
    resolve_document_identity,
    stitch_continuation_tables,
)
from packages.track_a_core_kb.docx_reconstruct import (
    build_reconstructed_docx_from_result,
    render_docx_to_pdf_libreoffice,
)
from packages.track_a_core_kb.ocr_self_check_shield import run_nine_dimension_shield


def _build_reference_baseline(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path, dict[str, Any]]:
    """Synthesize a ground-truth standard PDF via Word->LibreOffice and a matching 100%-clean `result.json`."""
    asset_dir = tmp_path / "clean_assets"
    fig_dir = asset_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    # Create a real in-cell diagram PNG
    icon = Image.new("RGB", (72, 48), (255, 255, 255))
    dr = ImageDraw.Draw(icon)
    dr.rectangle([6, 6, 66, 42], outline=(20, 20, 20), width=2)
    dr.line([10, 38, 36, 10, 62, 38], fill=(20, 20, 20), width=2)
    icon.save(fig_dir / "fig_p001_01.png", format="PNG")

    tbl_bx = [0.10, 0.44, 0.88, 0.62]
    raw_tbl_html = (
        "<table>"
        "<tr><th>序号</th><th>指标项</th><th>示意图与限值</th></tr>"
        '<tr><td>1</td><td>丙酮纯度</td><td><img src="figures/fig_p001_01.png" />≥ 99.5%</td></tr>'
        "</table>"
    )
    canon_html, cells, _, _ = normalize_and_parse_table_html(raw_tbl_html, page_no=1, table_bbox=tbl_bx)

    clauses: list[dict[str, Any]] = [
        {
            "clause_id": "cl_0001",
            "parent_clause_id": None,
            "clause_number": "5",
            "node_type": "SECTION_HEADER",
            "legal_section_role": "NORMATIVE_BODY",
            "title": "5 技术要求",
            "plain_text": "5 技术要求",
            "rich_content_html_or_md": "5 技术要求",
            "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
            "confidence_status": "VERIFIED_CLEAN",
            "primary_bbox": {"coord_origin": "TOPLEFT", "page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.14, 0.45, 0.175]},
            "page_spans": [{"page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.14, 0.45, 0.175], "char_range": [0, 6]}],
        },
        {
            "clause_id": "cl_0002",
            "parent_clause_id": None,
            "clause_number": "5.1",
            "node_type": "CLAUSE",
            "legal_section_role": "NORMATIVE_BODY",
            "title": None,
            "plain_text": "5.1 外观应为无色透明液体，技术指标应符合表 1 的规定。",
            "rich_content_html_or_md": "5.1 外观应为无色透明液体，技术指标应符合表 1 的规定。",
            "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
            "confidence_status": "VERIFIED_CLEAN",
            "primary_bbox": {"coord_origin": "TOPLEFT", "page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.20, 0.88, 0.24]},
            "page_spans": [{"page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.20, 0.88, 0.24], "char_range": [0, 30]}],
        },
        {
            "clause_id": "cl_0003",
            "parent_clause_id": None,
            "clause_number": "5.2",
            "node_type": "CLAUSE",
            "legal_section_role": "NORMATIVE_BODY",
            "title": None,
            "plain_text": "5.2 工作场所最高容许浓度 ≤ 0.50 mg/m³，蒸发残渣 ≤ 0.001%。",
            "rich_content_html_or_md": "5.2 工作场所最高容许浓度 ≤ 0.50 mg/m³，蒸发残渣 ≤ 0.001%。",
            "style_and_legal_force": {"is_mandatory_bold": True, "bold_char_spans": []},
            "confidence_status": "VERIFIED_CLEAN",
            "primary_bbox": {"coord_origin": "TOPLEFT", "page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.26, 0.88, 0.30]},
            "page_spans": [{"page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.26, 0.88, 0.30], "char_range": [0, 42]}],
        },
        {
            "clause_id": "cl_0004",
            "parent_clause_id": None,
            "clause_number": "5.3",
            "node_type": "CLAUSE",
            "legal_section_role": "NORMATIVE_BODY",
            "title": None,
            "plain_text": "5.3 质量浓度按下列公式核算：",
            "rich_content_html_or_md": "5.3 质量浓度按下列公式核算：",
            "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
            "confidence_status": "VERIFIED_CLEAN",
            "primary_bbox": {"coord_origin": "TOPLEFT", "page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.32, 0.65, 0.355]},
            "page_spans": [{"page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.32, 0.65, 0.355], "char_range": [0, 16]}],
        },
        {
            "clause_id": "cl_0005",
            "parent_clause_id": "cl_0004",
            "clause_number": "eq_p1_1",
            "node_type": "FORMULA",
            "legal_section_role": "NORMATIVE_BODY",
            "title": None,
            "plain_text": "$$\\rho = \\frac{m}{V} \\tag{1}$$ (1)",
            "rich_content_html_or_md": "$$\\rho = \\frac{m}{V} \\tag{1}$$ (1)",
            "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
            "confidence_status": "VERIFIED_CLEAN",
            "primary_bbox": {"coord_origin": "TOPLEFT", "page_no": 1, "rotation_deg": 0, "bbox_norm": [0.28, 0.365, 0.72, 0.415]},
            "page_spans": [{"page_no": 1, "rotation_deg": 0, "bbox_norm": [0.28, 0.365, 0.72, 0.415], "char_range": [0, 34]}],
        },
        {
            "clause_id": "cl_0006",
            "parent_clause_id": None,
            "clause_number": "p1_6",
            "node_type": "CLAUSE",
            "legal_section_role": "NORMATIVE_BODY",
            "title": None,
            "plain_text": "注1：基准测定温度为 25 ℃。",
            "rich_content_html_or_md": "注1：基准测定温度为 25 ℃。",
            "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
            "confidence_status": "VERIFIED_CLEAN",
            "primary_bbox": {"coord_origin": "TOPLEFT", "page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.65, 0.65, 0.685]},
            "page_spans": [{"page_no": 1, "rotation_deg": 0, "bbox_norm": [0.10, 0.65, 0.65, 0.685], "char_range": [0, 16]}],
        },
    ]

    tables = [
        {
            "table_id": "tbl_p001_01",
            "owner_clause_id": "cl_0002",
            "table_number": "1",
            "caption": "表 1 理化指标要求",
            "global_conditions": [],
            "spanned_pages": [1],
            "page_spans": [{"page_no": 1, "bbox_norm": tbl_bx, "rotation_deg": 0, "page_html": canon_html}],
            "bbox_norm": tbl_bx,
            "html": canon_html,
            "cells": cells,
            "footnotes": [
                {
                    "marker": "注1",
                    "text": "基准测定温度为 25 ℃。",
                    "page_no": 1,
                    "bbox_norm": [0.10, 0.65, 0.65, 0.685],
                }
            ],
        }
    ]
    figures = [
        {
            "figure_id": "fig_p001_01",
            "owner_clause_id": "cl_0002",
            "host_table_id": "tbl_p001_01",
            "host_cell": {"row_idx": 1, "col_idx": 2},
            "page_no": 1,
            "bbox_norm": [0.62, 0.52, 0.72, 0.60],
            "image_rel_path": "figures/fig_p001_01.png",
            "caption_or_inner_labels": "表内示意图 fig_p001_01",
        }
    ]
    formulas = [
        {
            "formula_id": "eq_p001_01",
            "owner_clause_id": "cl_0004",
            "page_no": 1,
            "bbox_norm": [0.28, 0.365, 0.72, 0.415],
            "latex": r"\rho = \frac{m}{V} \tag{1}",
            "text": r"\rho = \frac{m}{V} \tag{1}",
        }
    ]

    cross_refs = compile_clause_hierarchy_and_semantics(
        clauses, tables, figures, is_recommended_std=False
    )

    result_clean: dict[str, Any] = {
        "schema_version": "1.2",
        "document": {
            "doc_id": "doc_calib_01",
            "file_sha256": "0" * 64,
            "standard_code_raw": "GB 99999-2026",
            "standard_code_normalized": "GB999992026",
            "title": "丙酮安全与理化测试规范",
            "version_tag": "2026",
            "page_count": 1,
            "status": "ACTIVE",
        },
        "pages_meta": [
            {
                "page_no": 1,
                "width_pt": 595.28,
                "height_pt": 841.89,
                "page_rotation_deg": 0,
                "body_rotation_deg": 0,
                "deskew_angle_deg": 0.0,
                "parse_mode": "FULL_PAGE_OCR",
                "garble_ratio_before": 0.0,
                "garble_ratio_after": 0.0,
                "seal_detected": False,
            }
        ],
        "clauses": clauses,
        "tables": tables,
        "figures": figures,
        "formulas": formulas,
        "header_footer_blocks": [
            {"page_no": 1, "bbox_norm": [0.10, 0.06, 0.32, 0.085], "text": "GB 99999—2026", "label": "header"},
            {"page_no": 1, "bbox_norm": [0.48, 0.92, 0.52, 0.945], "text": "1", "label": "page_number"},
        ],
        "cross_references": cross_refs,
        "low_confidence_alerts": [],
        "runtime_telemetry": {"engine": "paddleocr_vl_1_8"},
    }

    recon_docx = asset_dir / "reconstructed_ocr.docx"
    recon_pdf = asset_dir / "reconstructed_ocr.pdf"
    build_reconstructed_docx_from_result(result_clean, recon_docx, asset_dir=asset_dir)
    render_docx_to_pdf_libreoffice(recon_docx, recon_pdf, expected_pages=1, raw_result=result_clean, asset_dir=asset_dir)

    src_pdf = tmp_path / "GB 99999-2026 丙酮安全与理化测试规范.pdf"
    src_pdf.write_bytes(recon_pdf.read_bytes())
    result_clean["document"]["file_sha256"] = hashlib.sha256(src_pdf.read_bytes()).hexdigest()
    return src_pdf, asset_dir, recon_docx, recon_pdf, result_clean


def test_shield_red_team_8_fault_classes_100_percent_detection_recall(tmp_path: pathlib.Path) -> None:
    """Verify the 9-Dimension Mechanical Shield achieves 0 false alarms on clean baseline & 8/8 (100%) recall on injected faults."""
    src_pdf, asset_dir, recon_docx, recon_pdf, clean_res = _build_reference_baseline(tmp_path)

    # 0) Clean baseline must pass with ZERO false-positive defects
    base_rep = run_nine_dimension_shield(
        doc_id="calib_base",
        source_path=src_pdf,
        result_data=clean_res,
        asset_dir=asset_dir,
        recon_docx=recon_docx,
        recon_pdf=recon_pdf,
        run_m2=True,
    )
    assert base_rep["shield_clean"] is True, f"Expected clean baseline to pass Shield, got: {base_rep}"

    # Fault 1: Dropped table footnote (both orphan footnote gap in D9 AND completely missed ink on page in M1)
    f1_res = copy.deepcopy(clean_res)
    f1_res["tables"][0]["footnotes"] = []
    rep_f1a = run_nine_dimension_shield(
        doc_id="calib_f1a", source_path=src_pdf, result_data=f1_res, asset_dir=asset_dir, recon_docx=recon_docx, recon_pdf=recon_pdf, run_m2=False
    )
    assert not rep_f1a["shield_clean"]
    assert rep_f1a["d9_contract_completeness"]["orphan_table_footnotes"] >= 1

    f1b_res = copy.deepcopy(f1_res)
    f1b_res["clauses"] = [c for c in f1b_res["clauses"] if "注1" not in c["plain_text"]]
    f1b_docx = tmp_path / "f1b.docx"
    f1b_pdf = tmp_path / "f1b.pdf"
    build_reconstructed_docx_from_result(f1b_res, f1b_docx, asset_dir=asset_dir)
    render_docx_to_pdf_libreoffice(f1b_docx, f1b_pdf, expected_pages=1, raw_result=f1b_res, asset_dir=asset_dir)
    rep_f1b = run_nine_dimension_shield(
        doc_id="calib_f1b", source_path=src_pdf, result_data=f1b_res, asset_dir=asset_dir, recon_docx=f1b_docx, recon_pdf=f1b_pdf, run_m2=False
    )
    assert not rep_f1b["shield_clean"]
    assert rep_f1b["d3_m1_counts"].get("MISSED_INK", 0) >= 1 or bool(rep_f1b["d2_gt_recall"]["low_recall_pages"])

    # Fault 2: Tampered limit number & comparator (`≤ 0.50` -> `< 98.7`, `0.001%` -> `77.4%`)
    f2_res = copy.deepcopy(clean_res)
    f2_res["clauses"][2]["plain_text"] = "5.2 工作场所最高容许浓度 < 98.7 mg/m³，蒸发残渣 > 77.4%。"
    f2_res["clauses"][2]["rich_content_html_or_md"] = f2_res["clauses"][2]["plain_text"]
    rep_f2 = run_nine_dimension_shield(
        doc_id="calib_f2", source_path=src_pdf, result_data=f2_res, asset_dir=asset_dir, recon_docx=recon_docx, recon_pdf=recon_pdf, run_m2=True
    )
    assert not rep_f2["shield_clean"]
    assert (
        rep_f2["d4_m2_counts"].get("NUMERIC_DISAGREEMENT", 0) >= 1
        or bool(rep_f2["d2_gt_recall"]["low_recall_pages"])
    )

    # Fault 3: Dropped unit exponent / dangling scientific notation (`mg/m³` -> `mg/m`, `1.5×10`)
    f3_res = copy.deepcopy(clean_res)
    f3_res["clauses"][2]["plain_text"] = "5.2 工作场所最高容许浓度 ≤ 0.50 mg/m，排放通量 1.5×10 kg。"
    rep_f3 = run_nine_dimension_shield(
        doc_id="calib_f3", source_path=src_pdf, result_data=f3_res, asset_dir=asset_dir, recon_docx=recon_docx, recon_pdf=recon_pdf, run_m2=False
    )
    assert not rep_f3["shield_clean"]
    assert rep_f3["d6_text_hygiene"]["m4_unit_mojibake"] >= 1

    # Fault 4: Broken table grid topology (span hole + HTML vs cells daff mismatch)
    f4_res = copy.deepcopy(clean_res)
    f4_res["tables"][0]["cells"] = f4_res["tables"][0]["cells"][:-1]
    rep_f4 = run_nine_dimension_shield(
        doc_id="calib_f4", source_path=src_pdf, result_data=f4_res, asset_dir=asset_dir, recon_docx=recon_docx, recon_pdf=recon_pdf, run_m2=False
    )
    assert not rep_f4["shield_clean"]
    assert rep_f4["d5_m3_sub_counts"].get("span_matrix_hole_or_overlap", 0) >= 1 or rep_f4["d5_m3_sub_counts"].get("daff_cells_vs_html_diff", 0) >= 1

    # Fault 5: Unlinked in-cell diagram (`embedded_figure_ids` / `host_table_id` lost)
    f5_res = copy.deepcopy(clean_res)
    for c in f5_res["tables"][0]["cells"]:
        c["embedded_figure_ids"] = []
    f5_res["figures"][0]["host_table_id"] = None
    rep_f5 = run_nine_dimension_shield(
        doc_id="calib_f5", source_path=src_pdf, result_data=f5_res, asset_dir=asset_dir, recon_docx=recon_docx, recon_pdf=recon_pdf, run_m2=False
    )
    assert not rep_f5["shield_clean"]
    assert rep_f5["d9_contract_completeness"]["unlinked_table_figures"] >= 1

    # Fault 6: Inverted 180-degree page orientation (header at bottom, page_number at top)
    f6_res = copy.deepcopy(clean_res)
    f6_res["header_footer_blocks"] = [
        {"page_no": 1, "bbox_norm": [0.10, 0.90, 0.32, 0.93], "text": "GB 99999—2026", "label": "header"},
        {"page_no": 1, "bbox_norm": [0.48, 0.04, 0.52, 0.07], "text": "1", "label": "page_number"},
    ]
    rep_f6 = run_nine_dimension_shield(
        doc_id="calib_f6", source_path=src_pdf, result_data=f6_res, asset_dir=asset_dir, recon_docx=recon_docx, recon_pdf=recon_pdf, run_m2=False
    )
    assert not rep_f6["shield_clean"]
    assert len(rep_f6["d1_orientation_issues"]) >= 2

    # Fault 7: Clause sequence gap (`5.1 -> 5.3` missing `5.2`) & broken internal table reference (`表 9.9`)
    f7_res = copy.deepcopy(clean_res)
    f7_res["clauses"] = [c for c in f7_res["clauses"] if c["clause_number"] != "5.2"]
    f7_res["cross_references"].append(
        {
            "source_clause_id": "cl_0002",
            "reference_type": "REFERS_INTERNAL_TABLE",
            "ref_type": "REFERS_INTERNAL_TABLE",
            "raw_mention": "表 9.9",
            "target_internal_id": None,
        }
    )
    rep_f7 = run_nine_dimension_shield(
        doc_id="calib_f7", source_path=src_pdf, result_data=f7_res, asset_dir=asset_dir, recon_docx=recon_docx, recon_pdf=recon_pdf, run_m2=False
    )
    assert not rep_f7["shield_clean"]
    assert rep_f7["d7_structure_m5"]["m5_reasons"].get("CLAUSE_SEQUENCE_GAP", 0) >= 1
    assert rep_f7["d7_structure_m5"]["m5_reasons"].get("BROKEN_INTERNAL_REF", 0) >= 1

    # Fault 8: Residual Founder CMap mojibake / PUA, leaked HTML `<img>`, & degenerate VLM token repetition
    f8_res = copy.deepcopy(clean_res)
    f8_res["clauses"][1]["plain_text"] = '5.1 ‚ÔE×®¯°Ì、\uE015 <img src="x.jpg"> ' + ("重复片段" * 12)
    rep_f8 = run_nine_dimension_shield(
        doc_id="calib_f8", source_path=src_pdf, result_data=f8_res, asset_dir=asset_dir, recon_docx=recon_docx, recon_pdf=recon_pdf, run_m2=False
    )
    assert not rep_f8["shield_clean"]
    assert rep_f8["d6_text_hygiene"]["garble_residual_clauses"] >= 1
    assert rep_f8["d6_text_hygiene"]["html_leak_clauses"] >= 1
    assert rep_f8["d6_text_hygiene"]["vlm_repeat_clauses"] >= 1


def test_postprocess_garble_purifier_stitching_and_commentary_pairing() -> None:
    """Unit-verify multi-signal CMap garble detector, HSV+Lab seal purifier, cross-page table stitch, & commentary pairing."""
    # 1) Founder Latin-1 + rare CJK CMap garble (`GB/T 1.1` pattern) vs clean scientific Chinese
    g_bad, _ = compute_native_garble_metrics("8 ‚ÔE×`®¯’°Ì、±²ÎÏH€³´µ0@. N 犡 NŠ 犅．３．２")
    g_good, _ = compute_native_garble_metrics("5.2 最高容许浓度 ≤ 0.50 mg/m³，温度 (25 ± 2) ℃。")
    assert g_bad >= 0.25
    assert g_good == 0.0

    # 2) HSV + CIE Lab seal/SAC watermark removal preserves black text strokes underneath red seal
    canvas = np.full((120, 200, 3), 252, dtype=np.uint8)
    canvas[45:55, 30:170] = np.array([18, 18, 18], dtype=np.uint8)  # Dark text stroke
    canvas[20:100, 60:140] = np.where(
        canvas[20:100, 60:140] < 60,
        np.array([45, 12, 12], dtype=np.uint8),  # Stamp ink overlapping black stroke stays low-lightness
        np.array([225, 35, 35], dtype=np.uint8),  # Pure red stamp background
    )
    pur, _, _, det = purify_colored_seals_and_watermarks(canvas)
    assert det is True
    # Pure red stamp area becomes paper white (>= 245), while overlapped dark text stroke stays dark (< 80)
    assert int(pur[25, 80].mean()) >= 245
    assert int(pur[50, 90].mean()) < 80

    # 3) Orientation mechanical self-check rejects upside-down 180° layout
    bad_ori_body = {
        "parsing_res_list": [
            {"block_label": "header", "block_bbox": [100, 910, 260, 930], "block_content": "GB 5768.2—2009"},
            {"block_label": "page_number", "block_bbox": [100, 40, 140, 60], "block_content": "61"},
        ]
    }
    assert is_orientation_mechanically_valid(bad_ori_body, 1000.0, 1000.0) is False

    # 4) 1x1 `示例` box demotion & cross-page `表 A.1` + `表 A.1（续）` stitching
    _, ex_cells, ex_r, ex_c = normalize_and_parse_table_html(
        "<table><tr><td>示例 1：标准化文件的结构要素编排。</td></tr></table>",
        page_no=1,
        table_bbox=[0.1, 0.2, 0.9, 0.3],
    )
    assert is_single_cell_example_or_note_box(ex_cells, ex_r, ex_c) is True

    h1, c1, r1, col1 = normalize_and_parse_table_html(
        "<table><tr><th>物质</th><th>CAS</th></tr><tr><td>苯甲酸</td><td>65-85-0</td></tr></table>",
        page_no=4,
        table_bbox=[0.1, 0.3, 0.9, 0.88],
    )
    h2, c2, r2, col2 = normalize_and_parse_table_html(
        "<table><tr><th>物质</th><th>CAS</th></tr><tr><td>二甲砜</td><td>67-71-0</td></tr></table>",
        page_no=5,
        table_bbox=[0.1, 0.12, 0.9, 0.45],
    )
    t_list = [
        {
            "table_id": "tbl_p004_01",
            "table_number": "A.1",
            "caption": "表 A.1 内标物",
            "spanned_pages": [4],
            "page_spans": [{"page_no": 4, "bbox_norm": [0.1, 0.3, 0.9, 0.88], "page_html": h1}],
            "bbox_norm": [0.1, 0.3, 0.9, 0.88],
            "html": h1,
            "cells": c1,
            "footnotes": [{"marker": "a", "text": "注a", "page_no": 4, "bbox_norm": [0.1, 0.89, 0.8, 0.92]}],
            "_num_rows": r1,
            "_num_cols": col1,
            "_is_continuation": False,
            "_has_explicit_caption": True,
        },
        {
            "table_id": "tbl_p005_02",
            "table_number": "A.1",
            "caption": "表 A.1（续）",
            "spanned_pages": [5],
            "page_spans": [{"page_no": 5, "bbox_norm": [0.1, 0.12, 0.9, 0.45], "page_html": h2}],
            "bbox_norm": [0.1, 0.12, 0.9, 0.45],
            "html": h2,
            "cells": c2,
            "footnotes": [{"marker": "b", "text": "注b", "page_no": 5, "bbox_norm": [0.1, 0.46, 0.8, 0.49]}],
            "_num_rows": r2,
            "_num_cols": col2,
            "_is_continuation": True,
            "_has_explicit_caption": True,
        },
    ]
    stitched = stitch_continuation_tables(t_list, [])
    assert len(stitched) == 1
    assert stitched[0]["spanned_pages"] == [4, 5]
    assert len(stitched[0]["footnotes"]) == 2
    assert [c["text"] for c in stitched[0]["cells"]] == ["物质", "CAS", "苯甲酸", "65-85-0", "二甲砜", "67-71-0"]

    # 5) Bidirectional normative <-> back-commentary pairing + zero false metadata mismatch on pruned excerpts
    cls_pair: list[dict[str, Any]] = [
        {"clause_id": "cl_1", "clause_number": "5", "node_type": "SECTION_HEADER", "plain_text": "5 防火间距"},
        {"clause_id": "cl_2", "clause_number": "5.2", "node_type": "SECTION_HEADER", "plain_text": "5.2 民用建筑"},
        {"clause_id": "cl_3", "clause_number": "5.2.2", "node_type": "CLAUSE", "plain_text": "5.2.2 防火间距不应小于 13 m。"},
        {"clause_id": "cl_4", "clause_number": "条文说明", "node_type": "SECTION_HEADER", "plain_text": "条文说明"},
        {"clause_id": "cl_5", "clause_number": "5.2.2", "node_type": "CLAUSE", "plain_text": "5.2.2 本条为强制性条文说明。"},
    ]
    xrefs = compile_clause_hierarchy_and_semantics(cls_pair, [], [], is_recommended_std=False)
    assert cls_pair[2]["parent_clause_id"] == "cl_2"
    assert cls_pair[2]["linked_commentary_clause_id"] == "cl_5"
    assert cls_pair[4]["linked_normative_clause_id"] == "cl_3"
    assert cls_pair[4]["legal_section_role"] == "BACK_COMMENTARY"
    assert cls_pair[2]["extracted_metrics"][0]["numeric_value"] == 13.0
    assert any(x["reference_type"] == "HAS_BACK_COMMENTARY" for x in xrefs)

    code_ok, title_ok, mm_ok = resolve_document_identity(
        fn_stem="GB_T 46845-2025 音乐曲谱出版 简谱 通用规范",
        header_std_codes=["GB/T 46845-2025"],
        cover_std_codes=[],
        doc_title_candidates=[],
        doc_id="doc_02",
    )
    assert mm_ok is False
    assert "46845" in code_ok
    assert "简谱" in title_ok


def test_tier2_superres_missed_ink_detector_and_tier3_local_vlm_refocus(tmp_path: pathlib.Path) -> None:
    """Verify Tier-2 missed-ink island detector + 500-DPI seal-purified super-res + Tier-3 local VLM micro-focus RPC."""
    from PIL import ImageFont

    from packages.track_a_core_kb.bridges.ocr_postprocess import (
        detect_residual_missed_ink_boxes,
        enhance_superres_micro_crop,
    )
    from packages.track_a_core_kb.bridges.ocr_worker_bridge import OcrWorkerBridge

    # Build a page with a recognized top paragraph AND an unrecognized red-stamp-overlaid footnote at y=0.72
    im = Image.new("RGB", (900, 1200), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    fnt = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size=22) if pathlib.Path("C:/Windows/Fonts/msyh.ttc").is_file() else ImageFont.load_default()
    dr.text((90, 220), "5.1 正常已识别条文内容", fill=(15, 15, 15), font=fnt)
    # Draw bright red stamp background first, then dark text stroke with red-tinted intersection
    dr.rectangle([85, 845, 560, 895], fill=(235, 55, 55))
    dr.text((95, 855), "注1：最高压力 0.50 MPa", fill=(28, 12, 12), font=fnt)

    arr = np.asarray(im, dtype=np.uint8)
    islands = detect_residual_missed_ink_boxes(arr, known_bboxes=[[0.08, 0.16, 0.65, 0.24]], max_islands=2)
    assert len(islands) == 1
    assert 0.68 <= islands[0][1] <= 0.76

    enh = enhance_superres_micro_crop(arr[840:905, 80:575], enable_seal_removal=True)
    assert enh.shape[0] >= 88

    stamp_img_p = tmp_path / "stamped_footnote.png"
    im.save(stamp_img_p, format="PNG")
    bridge = OcrWorkerBridge()
    try:
        rec_txt = bridge.refocus_crop(image_path=stamp_img_p, bbox_norm=islands[0], prompt_label="ocr")
        assert "0.50" in rec_txt and "MPa" in rec_txt
    finally:
        assert bridge.close() == 0.0


def test_dual_track_production_funnel_vs_full_ocr_and_cross_genre_invariants(tmp_path: pathlib.Path) -> None:
    """Verify cross-genre invariants & dual-track `force_full_page_ocr=False` (Tier-0) vs `True` (Full OCR + Word twin)."""
    from packages.track_a_core_kb.bridges.ocr_worker_bridge import OcrWorkerBridge

    # 1) Cross-genre garble invariants: Type3 ASCII cipher caught, LaTeX math & datasheet square bullets clean
    g_cipher, _ = compute_native_garble_metrics("!0QRSF<G56%[:#wEg(zG56%[:#wELNwHL-~#J@ZK?L")
    g_latex, _ = compute_native_garble_metrics(r"$$s[r,c]=in[r+4c]~\mathrm{for}~0\leq r<4~\mathrm{and}~0\leq c<4.$$")
    g_bullet, _ = compute_native_garble_metrics("■ Low input offset voltage: 2 mV")
    assert g_cipher >= 0.25
    assert g_latex == 0.0
    assert g_bullet == 0.0

    # 2) GB 55009 numbered sub-items ending in semicolon stay `LIST_ITEM` under parent clause, never chapter `1`
    cls_gb55: list[dict[str, Any]] = [
        {"clause_id": "cl_1", "clause_number": "3", "node_type": "SECTION_HEADER", "plain_text": "3 燃气质量"},
        {"clause_id": "cl_2", "clause_number": "3.0.1", "node_type": "SUBCLAUSE", "plain_text": "3.0.1 燃气质量应符合下列规定："},
        {"clause_id": "cl_3", "clause_number": "", "node_type": "LIST_ITEM", "plain_text": "1 应符合国家规定的燃气分类和气质标准；"},
    ]
    compile_clause_hierarchy_and_semantics(cls_gb55, [], [], is_recommended_std=False)
    assert cls_gb55[2]["parent_clause_id"] == "cl_2"

    # 3) "外正内歪" 270° landscape layout valid with outer portrait margin page-number (`x <= 0.08`), 90° flipped fig invalid
    valid_270 = {
        "parsing_res_list": [
            {"block_label": "header", "block_bbox": [901, 102, 916, 270], "block_content": "GB/T 20257.3—2017"},
            {"block_label": "number", "block_bbox": [65, 125, 78, 144], "block_content": "68"},
            {"block_label": "image", "block_bbox": [100, 140, 440, 810], "block_content": ""},
            {"block_label": "figure_title", "block_bbox": [220, 840, 325, 862], "block_content": "图 B.3 集镇(一)"},
        ]
    }
    flipped_90 = {
        "parsing_res_list": [
            {"block_label": "figure_title", "block_bbox": [220, 123, 325, 145], "block_content": "图 B.5 集镇(二)"},
            {"block_label": "image", "block_bbox": [100, 165, 440, 840], "block_content": ""},
        ]
    }
    assert is_orientation_mechanically_valid(valid_270, 1000.0, 1000.0, body_rot=270) is True
    assert is_orientation_mechanically_valid(flipped_90, 1000.0, 1000.0, body_rot=90) is False

    # 4) Dual-track production Tier-0 (`force_full_page_ocr=False`) vs anti-cheat full OCR (`force_full_page_ocr=True`)
    from packages.track_a_core_kb.tests._pdf_helpers import write_multipage_vector_pdf

    prose_pdf = tmp_path / "clean_prose.pdf"
    write_multipage_vector_pdf(
        prose_pdf,
        [
            (
                "GB 99998-2026 洁净矢量文本生产分流测试规范\n"
                "1 范围\n"
                "1.1 本文件规定了危险化学品储存场所通风换气次数不应小于 6 次/h，最高容许浓度不大于 0.50 mg/m3，全过程应连续监测并记录保存三年以上。"
            )
        ],
    )

    bridge = OcrWorkerBridge()
    try:
        _, res_fast, _ = bridge.process_pdf(
            prose_pdf, doc_id="dual_fast", output_dir=tmp_path / "out_fast", force_full_page_ocr=False
        )
        assert res_fast["pages_meta"][0]["parse_mode"] == "NATIVE_TEXT"
        assert any("0.50" in c["plain_text"] for c in res_fast["clauses"])

        _, res_full, _ = bridge.process_pdf(
            prose_pdf, doc_id="dual_full", output_dir=tmp_path / "out_full", force_full_page_ocr=True
        )
        assert res_full["pages_meta"][0]["parse_mode"] == "FULL_PAGE_OCR"
        assert (tmp_path / "out_full" / "reconstructed_ocr.docx").is_file()
        assert (tmp_path / "out_full" / "reconstructed_ocr.pdf").is_file()
    finally:
        assert bridge.close() == 0.0


