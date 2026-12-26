# SPDX-License-Identifier: MIT
"""1:1 Reconstructed PDF Object Provenance Extractor (`pypdfium2`, zero AGPL).

Extracts ground-truth stitched raster graphic patches (`FPDF_PAGEOBJ_IMAGE`), vector rules/diagrams
(`FPDF_PAGEOBJ_PATH`), and CTM-transformed selectable text lines (`FPDF_TEXTPAGE`) from
`reconstructed_ocr.pdf` across `0° / 90° / 180° / 270°` pages so every stitched element receives
an exact semantic bounding box in `ocr_twin_manifest.json`.
"""

from __future__ import annotations

import pathlib
import re
from dataclasses import dataclass, field

CAPTION_LINE_RE = re.compile(r"^(?:图|表)\s*[A-ZＡ-Ｚ]?\s*\d+(?:[.．-]\d+)*(?:\s*[（(]续[)）])?\b")
CLAUSE_HEAD_LINE_RE = re.compile(
    r"^(?:\*\s*)?(?:[A-ZＡ-Ｚ][.．]\d+(?:[.．]\d+)*|\d+[.．]\d+(?:[.．]\d+)*)(?:\s+|$|[\u4e00-\u9fff])"
)
CHAPTER_HEAD_LINE_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百\d]+[章篇节]|附录\s*[A-ZＡ-Ｚ]\b|前\s*言$|引\s*言$|目\s*次$|[1-9]\d?\s+[\u4e00-\u9fff]{2,14}$)"
)
LIST_BULLET_LINE_RE = re.compile(
    r"^(?:[—―\-]{1,3}\s*第\s*\d+\s*部分|[a-zA-Z]\s*[)）]|\d+\s*[)）]|[（(][a-zA-Z\d]+[)）])"
)
PROVISO_LINE_RE = re.compile(
    r"^(?:注\s*\d*\s*[：:\s]|表注\s*[：:]|说明\s*[：:]|示例\s*\d*\s*[：:\s]|但(?:书|下列|符合).*?(?:除外|不在此限))"
)
EQ_LINE_RE = re.compile(
    r"(?:[=≈≤≥].*[（(][A-Z]?\d+(?:[.-]\d+)*[)）]\s*$|按式\s*[（(][A-Z]?\d+(?:[.-]\d+)*[)）]|[…\.]{2,}\s*[（(][A-Z]?\d+(?:[.-]\d+)*[)）]|^式中[：:])"
)


@dataclass
class ReconPageAtoms:
    rot_deg: int = 0
    img_boxes: list[list[float]] = field(default_factory=list)
    path_boxes: list[list[float]] = field(default_factory=list)
    text_lines: list[tuple[list[float], str]] = field(default_factory=list)
    margin_0deg_lines: list[tuple[list[float], str]] = field(default_factory=list)


def clamp_box(bx: list[float]) -> list[float]:
    x0 = max(0.0, min(1.0, float(bx[0])))
    y0 = max(0.0, min(1.0, float(bx[1])))
    x1 = max(0.0, min(1.0, float(bx[2])))
    y1 = max(0.0, min(1.0, float(bx[3])))
    return [round(min(x0, x1), 4), round(min(y0, y1), 4), round(max(x0, x1), 4), round(max(y0, y1), 4)]


def box_area(bx: list[float]) -> float:
    if len(bx) < 4:
        return 0.0
    return max(0.0, float(bx[2]) - float(bx[0])) * max(0.0, float(bx[3]) - float(bx[1]))


def bbox_containment(inner: list[float], outer: list[float]) -> float:
    """Fraction of `inner` area covered by `outer`."""
    if len(inner) < 4 or len(outer) < 4:
        return 0.0
    ix0, iy0 = max(float(inner[0]), float(outer[0])), max(float(inner[1]), float(outer[1]))
    ix1, iy1 = min(float(inner[2]), float(outer[2])), min(float(inner[3]), float(outer[3]))
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0
    return inter / max(1e-6, box_area(inner))


def union_boxes(boxes: list[list[float]]) -> list[float]:
    return clamp_box([
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ])


def to_upright(bx: list[float], rot_deg: int) -> list[float]:
    x0, y0, x1, y1 = float(bx[0]), float(bx[1]), float(bx[2]), float(bx[3])
    rot = int(rot_deg) % 360
    if rot == 90:
        return clamp_box([1.0 - y1, x0, 1.0 - y0, x1])
    if rot == 180:
        return clamp_box([1.0 - x1, 1.0 - y1, 1.0 - x0, 1.0 - y0])
    if rot == 270:
        return clamp_box([y0, 1.0 - x1, y1, 1.0 - x0])
    return clamp_box([x0, y0, x1, y1])


def from_upright(ub: list[float], rot_deg: int) -> list[float]:
    ux0, uy0, ux1, uy1 = float(ub[0]), float(ub[1]), float(ub[2]), float(ub[3])
    rot = int(rot_deg) % 360
    if rot == 90:
        return clamp_box([uy0, 1.0 - ux1, uy1, 1.0 - ux0])
    if rot == 180:
        return clamp_box([1.0 - ux1, 1.0 - uy1, 1.0 - ux0, 1.0 - uy0])
    if rot == 270:
        return clamp_box([1.0 - uy1, ux0, 1.0 - uy0, ux1])
    return clamp_box([ux0, uy0, ux1, uy1])


def cluster_touching_boxes(boxes: list[list[float]], *, pad: float = 0.0035) -> list[list[float]]:
    """Connected-component union of boxes that physically overlap or touch within `pad`."""
    if not boxes:
        return []
    n = len(boxes)
    used = [False] * n
    merged: list[list[float]] = []
    for i in range(n):
        if used[i]:
            continue
        used[i] = True
        cur = list(boxes[i])
        changed = True
        while changed:
            changed = False
            for j in range(n):
                if used[j]:
                    continue
                bj = boxes[j]
                if (
                    bj[0] <= cur[2] + pad
                    and bj[2] >= cur[0] - pad
                    and bj[1] <= cur[3] + pad
                    and bj[3] >= cur[1] - pad
                ):
                    cur = [
                        min(cur[0], bj[0]),
                        min(cur[1], bj[1]),
                        max(cur[2], bj[2]),
                        max(cur[3], bj[3]),
                    ]
                    used[j] = True
                    changed = True
        merged.append(clamp_box(cur))
    return merged


def _merge_horizontal_line_tokens(
    tokens: list[tuple[list[float], str]],
    *,
    max_x_gap: float = 0.052,
) -> list[tuple[list[float], str]]:
    """Merge horizontally collinear text rects (`[ux0, uy0, ux1, uy1]`) into logical physical lines."""
    if not tokens:
        return []
    sorted_toks = sorted(tokens, key=lambda t: (round(0.5 * (t[0][1] + t[0][3]), 3), t[0][0]))
    lines_raw: list[list[tuple[list[float], str]]] = []
    for bx, txt in sorted_toks:
        if not txt:
            continue
        h = max(1e-4, bx[3] - bx[1])
        cy = 0.5 * (bx[1] + bx[3])
        placed = False
        for grp in reversed(lines_raw[-6:]):
            gy0 = min(g[0][1] for g in grp)
            gy1 = max(g[0][3] for g in grp)
            gh = max(1e-4, gy1 - gy0)
            gcy = 0.5 * (gy0 + gy1)
            v_ov = min(bx[3], gy1) - max(bx[1], gy0)
            if v_ov >= 0.32 * min(h, gh) or abs(cy - gcy) <= 0.48 * max(h, gh):
                grp.append((bx, txt))
                placed = True
                break
        if not placed:
            lines_raw.append([(bx, txt)])

    out_lines: list[tuple[list[float], str]] = []
    for grp in lines_raw:
        grp.sort(key=lambda g: g[0][0])
        sub_clusters: list[list[tuple[list[float], str]]] = [[grp[0]]]
        for item in grp[1:]:
            prev_x1 = max(x[0][2] for x in sub_clusters[-1])
            prev_x0 = min(x[0][0] for x in sub_clusters[-1])
            bx, txt = item
            if bx[2] <= prev_x1 + 0.002 and bx[0] >= prev_x0 - 0.002:
                prev_txt = "".join(x[1] for x in sub_clusters[-1])
                if txt in prev_txt:
                    continue
            if bx[0] - prev_x1 <= max_x_gap:
                sub_clusters[-1].append(item)
            else:
                sub_clusters.append([item])
        for sc in sub_clusters:
            ubx = union_boxes([x[0] for x in sc])
            parts: list[str] = []
            last_x1: float | None = None
            for sbx, stxt in sc:
                if (
                    parts
                    and last_x1 is not None
                    and (sbx[0] - last_x1) > 0.012
                    and parts[-1][-1:].isascii()
                    and stxt[:1].isascii()
                ):
                    parts.append(" ")
                if parts and len(stxt) <= 4 and stxt in parts[-1]:
                    last_x1 = max(last_x1 or 0.0, sbx[2])
                    continue
                parts.append(stxt)
                last_x1 = max(last_x1 or 0.0, sbx[2])
            joined = re.sub(r"\s+", " ", "".join(parts)).strip()
            if joined:
                out_lines.append((ubx, joined))
    out_lines.sort(key=lambda it: (it[0][1], it[0][0]))
    return out_lines


def extract_recon_pdf_atoms_by_page(
    recon_pdf_path: pathlib.Path | None,
    rot_by_page: dict[int, int],
) -> dict[int, ReconPageAtoms]:
    """Extract ground-truth stitched image, vector path, and text line bboxes from `reconstructed_ocr.pdf`."""
    if recon_pdf_path is None or not recon_pdf_path.is_file():
        return {}
    import pypdfium2 as pdfium

    out: dict[int, ReconPageAtoms] = {}
    try:
        doc = pdfium.PdfDocument(str(recon_pdf_path))
    except (OSError, ValueError, RuntimeError, pdfium.PdfiumError):
        return {}
    try:
        for idx in range(len(doc)):
            pno = idx + 1
            rot = int(rot_by_page.get(pno, 0) or 0) % 360
            atoms = ReconPageAtoms(rot_deg=rot)
            page = doc[idx]
            try:
                w, h = page.get_size()
                if w <= 1.0 or h <= 1.0:
                    continue
                top_sigs: set[tuple[int, tuple[float, ...]]] = set()
                has_form = False
                for o in page.get_objects(max_depth=1):
                    if o.type == 5:
                        has_form = True
                    else:
                        top_sigs.add((o.type, tuple(round(v, 1) for v in o.get_bounds())))

                up_w, up_h = (h, w) if rot in (90, 270) else (w, h)
                for o in page.get_objects(max_depth=2):
                    if o.type not in (2, 3):
                        continue
                    l, b, r, t = o.get_bounds()
                    sig = (o.type, (round(l, 1), round(b, 1), round(r, 1), round(t, 1)))
                    if has_form and rot in (90, 180, 270) and sig not in top_sigs:
                        ub = clamp_box([l / up_w, 1.0 - t / up_h, r / up_w, 1.0 - b / up_h])
                        nb = from_upright(ub, rot)
                    else:
                        nb = clamp_box([l / w, 1.0 - t / h, r / w, 1.0 - b / h])
                    if nb[2] - nb[0] <= 0.0004 and nb[3] - nb[1] <= 0.0004:
                        continue
                    if o.type == 3:
                        atoms.img_boxes.append(nb)
                    else:
                        atoms.path_boxes.append(nb)

                tp = page.get_textpage()
                try:
                    margin_0deg_toks: list[tuple[list[float], str]] = []
                    body_up_toks: list[tuple[list[float], str]] = []
                    n_rects = tp.count_rects()
                    for ri in range(n_rects):
                        l, b, r, t = tp.get_rect(ri)
                        if r < 0 or t < 0 or l > w or b > h:
                            continue
                        nb = clamp_box([l / w, 1.0 - t / h, r / w, 1.0 - b / h])
                        raw_t = tp.get_text_bounded(l - 0.4, b - 0.4, r + 0.4, t + 0.4)
                        clean_t = re.sub(r"[\r\n\t]+", " ", raw_t).strip()
                        if not clean_t:
                            continue
                        if (
                            rot in (90, 270)
                            and (nb[3] <= 0.108 or nb[1] >= 0.892)
                            and (nb[2] - nb[0]) >= (nb[3] - nb[1])
                        ):
                            margin_0deg_toks.append((nb, clean_t))
                        else:
                            body_up_toks.append((to_upright(nb, rot), clean_t))
                    atoms.margin_0deg_lines = _merge_horizontal_line_tokens(margin_0deg_toks)
                    merged_up = _merge_horizontal_line_tokens(body_up_toks)
                    atoms.text_lines = [(from_upright(ub, rot), txt) for ub, txt in merged_up]
                finally:
                    tp.close()
            finally:
                page.close()
            out[pno] = atoms
    finally:
        doc.close()
    return out


def segment_upright_lines_into_blocks(
    up_lines: list[tuple[list[float], str]],
    obstacle_up_boxes: list[list[float]],
) -> list[tuple[list[float], str]]:
    """Group upright physical text lines into coherent semantic paragraph/heading/caption blocks."""
    if not up_lines:
        return []
    ordered = sorted(up_lines, key=lambda x: (x[0][1], x[0][0]))
    heights = sorted(max(0.006, b[3] - b[1]) for b, _ in ordered)
    med_h = heights[len(heights) // 2]
    lefts = sorted(b[0] for b, t in ordered if len(t) >= 8)
    base_left = lefts[max(0, len(lefts) // 5)] if lefts else ordered[0][0][0]

    blocks: list[list[tuple[list[float], str]]] = [[ordered[0]]]
    for cur_bx, cur_txt in ordered[1:]:
        prev_grp = blocks[-1]
        prev_bx, prev_txt = prev_grp[-1]
        gap_y = cur_bx[1] - prev_bx[3]
        crossed_obstacle = any(
            ob[3] > prev_bx[1] + 0.004
            and ob[1] < cur_bx[3] - 0.004
            and ob[1] >= prev_bx[1] - 0.01
            and ob[3] <= cur_bx[3] + 0.01
            and min(ob[2], max(prev_bx[2], cur_bx[2])) - max(ob[0], min(prev_bx[0], cur_bx[0])) > 0.04
            for ob in obstacle_up_boxes
        )
        is_new_structural_head = bool(
            CHAPTER_HEAD_LINE_RE.match(cur_txt)
            or CLAUSE_HEAD_LINE_RE.match(cur_txt)
            or PROVISO_LINE_RE.match(cur_txt)
            or CAPTION_LINE_RE.match(cur_txt)
            or LIST_BULLET_LINE_RE.match(cur_txt)
            or EQ_LINE_RE.search(cur_txt)
        )
        prev_was_heading_or_caption = bool(
            len(prev_grp) == 1
            and (
                CHAPTER_HEAD_LINE_RE.match(prev_txt)
                or CAPTION_LINE_RE.match(prev_txt)
                or (
                    len(prev_txt) <= 28
                    and not prev_txt.endswith(("。", "；", "，", "、", "："))
                    and gap_y > 0.45 * med_h
                )
            )
        )
        is_para_indent = (
            (cur_bx[0] >= base_left + 0.022 and prev_txt.endswith(("。", "；", "！", "）", ")", ":", "：")))
            or gap_y > max(0.014, 1.05 * med_h)
        )
        if crossed_obstacle or is_new_structural_head or prev_was_heading_or_caption or is_para_indent:
            blocks.append([(cur_bx, cur_txt)])
        else:
            prev_grp.append((cur_bx, cur_txt))

    return [(union_boxes([b for b, _ in grp]), "\n".join(t for _, t in grp)) for grp in blocks]
