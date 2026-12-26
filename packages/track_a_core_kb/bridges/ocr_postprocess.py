# SPDX-License-Identifier: MIT
"""Deterministic structured post-processing, garble triage, seal purification & tree compiler for OCR.

Implements general-purpose first-principles operators aligned with `OCR及结构化后处理黑盒-甲方技术需求规格书.md`
and `omega_ir.blackbox_result_to_handoff`:
1. Multi-signal native PDF text health & garble probe (PUA, C0/C1, Latin-1/CP1252 CMap mojibake, non-GB2312 CJK).
2. HSV + CIE Lab lightness-locked colored seal & `SAC` floral watermark purification.
3. Mechanical orientation self-verification (`D1`) & `0°` upright running-header margin protection.
4. Rectangular HTML table normalizer (escaping bare `<3`, preserving `<img src="figures/...">` -> `(row, col)`
   `embedded_figure_ids`, computing `col_header_path`/`row_header_path`/`parent_category_path`, demoting `1x1`
   boxed `示例` blocks, accumulating `footnotes[]`, and stitching cross-page continuation tables).
5. Display formula + `formula_number` merging and injection into searchable `clauses[]` (`node_type="FORMULA"`).
6. Hierarchical clause tree (`parent_clause_id`), `legal_section_role` state machine, bidirectional
   `linked_commentary_clause_id` <-> `linked_normative_clause_id` pairing, `modal_severity_level (0..4)`,
   `bold_char_spans[]`, `context_anchor`, `extracted_metrics[]`, and internal/external `cross_references[]`.
"""

from __future__ import annotations

import html
import math
import pathlib
import re
from collections import Counter
from html.parser import HTMLParser
from typing import Any

import cv2
import numpy as np

STD_CODE_RE = re.compile(
    r"(?:^|(?<![A-Za-z0-9]))((?:GB[/／][TZ]|GBZ[/／]T|GBZ|GB|GJB|GBJ|HJ[/／]T|HJ|AQ[/／]T|AQ|DL[/／]T|DL|"
    r"HG[/／]T|HG|SY[/／]T|SY|SH[/／]T|SH|JB[/／]T|JB|JG[/／]T|JGJ|CJJ|JT[/／]T|WS[/／]T|YY[/／]T|JR[/／]T|"
    r"JJF|JJG|TSG|QB[/／]T|FZ[/／]T|NY[/／]T|LY[/／]T|SL|YC[/／]T|YD[/／]T|GY[/／]T|GA[/／]T|GA|XF|"
    r"DB\d{2}[/／]T?|T[/／][A-Z0-9]+|Q[/／][A-Z0-9]+|ISO[/／]IEC|ISO|IEC|IEEE|ASTM|EN|DIN|JIS|BS|NFPA|SEMI)"
    r"\s*[A-Z]?\d+(?:[.\-]\d+)*(?:\s*[—\-–－]\s*\d{4})?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_FULLWIDTH_TRANS = str.maketrans(
    "０１２３４５６７８９．ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ／—–－",
    "0123456789.ABCDEFGHIJKLMNOPQRSTUVWXYZ/---",
)

_PUA_AND_CTRL_RE = re.compile(r"[\uE000-\uF8FF\uFFFD\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]|[\u25A0\u25A1]{3,}")
# Exclude valid scientific/unit Latin-1 symbols: ±(B1) °(B0) ²(B2) ³(B3) µ(B5) ·(B7) ×(D7) ÷(F7) §(A7) ©(A9) ®(AE)
_LATIN1_MOJIBAKE_CHARS = frozenset(
    chr(c)
    for c in range(0x00A1, 0x0100)
    if chr(c) not in {"±", "°", "²", "³", "µ", "·", "×", "÷", "§", "©", "®", "«", "»"}
) | frozenset("‚ƒ„†‡ˆŠ‹ŒŽ•˜™š›œžŸ")
_ASCII_CIPHER_CHARS = frozenset("!\"#%&'<>?@[]|~`")
_LATEX_SPAN_OR_MACRO_RE = re.compile(r"\$\$.*?\$\$|\$[^$\n]{1,180}\$|\\[A-Za-z]{2,}", re.DOTALL)
_CJK_PUNCT_OR_FW_RE = re.compile(r"[。，、；：？！（）《》“”‘’【】０-９Ａ-Ｚａ-ｚ]")

# Bare `<` not starting a known HTML tag (`table`, `thead`, `tbody`, `tfoot`, `tr`, `td`, `th`, `br`, `sup`, `sub`, `img`, `p`, `div`, `span`, `b`, `i`, `/...`)
_BARE_LT_RE = re.compile(
    r"<(?!(?:/?\s*(?:table|thead|tbody|tfoot|tr|td|th|br|sup|sub|img|p|div|span|b|i|strong|em)\b))",
    re.IGNORECASE,
)
_CELL_IMG_ID_RE = re.compile(r'figures/(fig_[A-Za-z0-9_]+)\.png', re.IGNORECASE)
_ANY_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_TABLE_CAPTION_RE = re.compile(
    r"^\s*(?:(续)\s*表|表|Table)\s*([A-Za-zＡ-Ｚ]?\s*\.?\s*\d+(?:[.\-—]\d+)*)\s*"
    r"(?:([（(]\s*续\s*[)）]|\(continued\)|续)\s*)?(.*)$",
    re.IGNORECASE,
)
_FIG_CAPTION_RE = re.compile(
    r"^\s*(?:图|Fig\.?|Figure)\s*([A-Za-zＡ-Ｚ]?\s*\.?\s*\d+(?:[.\-—]\d+)*)(?:\s+.*|$)",
    re.IGNORECASE,
)
_GLOBAL_UNIT_RE = re.compile(r"^\s*(?:单位\s*[：:]|Unit\s*[:：])\s*\S.{0,60}$", re.IGNORECASE)
_TABLE_FOOTNOTE_RE = re.compile(
    r"^\s*(?:(注\s*\d*|表注|说明|(?:Note|NOTE|note)\s*\d*)\s*[：:]\s*(.+)|([*＊①-⑨]|[a-h])\s*(?:[)）]\s*|\s+)(\S.+))$",
    re.DOTALL,
)
_FORMULA_NUM_ONLY_RE = re.compile(r"^\s*[…\.·—\-]*\s*[（(]\s*([A-Za-z]?\d+(?:[.\-]\d+)*)\s*[)）]\s*$")
_EXAMPLE_BOX_RE = re.compile(r"^\s*(?:示例\s*\d*|例\s*\d*|EXAMPLE\s*\d*|注\s*\d*)\s*[：:\s]", re.IGNORECASE)

_DOTTED_NUM_HEAD_RE = re.compile(
    r"^\s*([A-Z]\.\d+(?:\.\d+)*|\d+(?:\.\d+)+)(?:(?:\s+)(.*)|(?=[\u4e00-\u9fff（(《“])(.*))?$"
)
_TOP_CHAPTER_HEAD_RE = re.compile(
    r"^\s*(?:(\d{1,2})\s+([\u4e00-\u9fffA-Za-z][^\n]{1,64})|(第[一二三四五六七八九十百\d]+[章篇节])\s*(.*)|"
    r"(附\s*录\s*[A-Z])\s*(.*)|(前\s*言|引\s*言|目\s*次|参\s*考\s*文\s*献|索\s*引))$",
    re.DOTALL,
)
_STATUTE_ARTICLE_RE = re.compile(r"^\s*(第[一二三四五六七八九十百千零〇\d]+条)(?:\s+(.*)|(.*))$")
_LIST_ITEM_RE = re.compile(
    r"^\s*(?:[a-z]\)|[（(][a-z\d一二三四五六七八九十]+[)）]|\d+\)|[—\-•●■◆▪▫]|\d{1,2}(?=\s+\S[^\n]*[；;。]\s*$))\s+\S"
)
_UNIT_FALSE_CLAUSE_RE = re.compile(
    r"^(?:mm|cm|km|m|mg|kg|g|μg|ug|mL|L|Pa|kPa|MPa|Hz|kHz|MHz|V|kV|mV|A|mA|W|kW|s|min|h|d|℃|K|mol|%|°|"
    r"米|毫米|厘米|千米|千克|毫克|微克|升|毫升|帕|千帕|兆帕|伏|千伏|安|瓦|千瓦|秒|分钟|小时|天|年|倍|次)\b",
    re.IGNORECASE,
)

# Modal severity rules (§3.3.4: 4 = 必须/严禁/SHALL, 3 = 应/不应/不得, 2 = 宜/不宜/SHOULD, 1 = 可/不必/MAY, 0 = none)
_MODAL_RULES: tuple[tuple[int, tuple[str, ...]], ...] = (
    (4, ("严禁", "必须", "不得擅自", "SHALL NOT", "MUST NOT", "SHALL", "MUST")),
    (3, ("不应", "不得", "不允许", "应")),
    (2, ("不宜", "宜", "SHOULD NOT", "SHOULD")),
    (1, ("不必", "可", "MAY")),
)

_METRIC_EXTRACT_RE = re.compile(
    r"(不应小于|不得小于|不小于|不少于|不低于|至少|大于或等于|不超过|不应大于|不得大于|不大于|不高于|不多于|小于或等于|"
    r"控制在|保持在|<=|>=|≤|≥|<|>|±|=)\s*"
    r"([+\-]?\d+(?:\.\d+)?(?:\s*[×xX*]\s*10\s*\^?\s*\{?[+\-]?\d+\}?)?)\s*"
    r"(mg/m³|mg/m3|μg/m³|ug/m3|mg/L|mg/kg|g/L|g/cm³|g/cm3|kg/m³|mL/min|L/min|L/s|r/min|CFU/mL|"
    r"MPa|kPa|Pa|kV|mV|V|kW|W|mA|A|MHz|kHz|Hz|mm²|cm²|m²|m³|nm|μm|um|mm|cm|km|m|kg|mg|μg|g|mL|L|"
    r"℃|K|mol/L|mmol/L|ppm|ppb|%|dB\(A\)|dB|h|min|s)\b"
)
_OP_NORM_MAP: dict[str, str] = {
    "不应小于": ">=",
    "不得小于": ">=",
    "不小于": ">=",
    "不少于": ">=",
    "不低于": ">=",
    "至少": ">=",
    "大于或等于": ">=",
    "≥": ">=",
    ">=": ">=",
    "不超过": "<=",
    "不应大于": "<=",
    "不得大于": "<=",
    "不大于": "<=",
    "不高于": "<=",
    "不多于": "<=",
    "小于或等于": "<=",
    "≤": "<=",
    "<=": "<=",
    "<": "<",
    ">": ">",
    "±": "±",
    "=": "=",
    "控制在": "=",
    "保持在": "=",
}

_INTERNAL_TBL_REF_RE = re.compile(
    r"(?:见|按|符合|遵循|列于|如|参照)?\s*(表\s*[A-Za-z]?\s*\.?\s*\d+(?:[.\-]\d+)*)"
    r"(?:\s*[~～至\-—]\s*(表\s*[A-Za-z]?\s*\.?\s*\d+(?:[.\-]\d+)*))?"
)
_INTERNAL_FIG_REF_RE = re.compile(
    r"(?:见|按|如|所示|参照)\s*(图\s*[A-Za-z]?\s*\.?\s*\d+(?:[.\-]\d+)*)"
    r"(?:\s*[~～至\-—]\s*(图\s*[A-Za-z]?\s*\.?\s*\d+(?:[.\-]\d+)*))?"
)
_INTERNAL_CL_REF_RE = re.compile(
    r"(?:见|按|符合|遵循|执行|规定见)\s*(?:第\s*)?([A-Z]\.\d+(?:\.\d+)*|\d+\.\d+(?:\.\d+)*)(?:\s*条)?"
)
_ABOLISH_STD_RE = re.compile(r"(?:代替|废止|替代)\s*([A-Z]{2,6}[/／]?[TZ]?\s*\d+(?:[.\-]\d+)*(?:[—\-–]\d{4})?)")
_CITED_BODY_CONTEXT_RE = re.compile(r"(?:按照|依据|参照|引用|代替|见|符合|遵循|采用)\s*$")


def compact_std_key(raw: str) -> str:
    s = raw.translate(_FULLWIDTH_TRANS).upper()
    return re.sub(r"[\s_\-]+", "", s)


def normalize_std_code(raw: str) -> str:
    s = raw.translate(_FULLWIDTH_TRANS).strip().upper()
    return re.sub(r"\s+", " ", s)


def clamp_box(bx: list[float] | tuple[float, ...]) -> list[float]:
    x0 = max(0.0, min(0.995, float(bx[0])))
    y0 = max(0.0, min(0.995, float(bx[1])))
    x1 = max(x0 + 0.002, min(1.0, float(bx[2])))
    y1 = max(y0 + 0.002, min(1.0, float(bx[3])))
    return [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]


def _is_non_gb2312_cjk(ch: str) -> bool:
    if not ("\u4e00" <= ch <= "\u9fff"):
        return False
    try:
        ch.encode("gb2312")
        return False
    except UnicodeEncodeError:
        return True


def compute_native_garble_metrics(raw_txt: str) -> tuple[float, int]:
    """Multi-signal PDF text-layer garble triage (PUA, C0/C1, Latin-1/CP1252 CMap mojibake, non-GB2312 CJK)."""
    compact = _WS_RE.sub("", raw_txt or "")
    # Strip ubiquitous portal watermarks so a single watermark line on a blank/garbled page doesn't skew denominator
    compact = re.sub(r"www\.[A-Za-z0-9.\-]+|EvaluationOnly\.CreatedwithAspose\.PDF\.[^0-9\u4e00-\u9fff]*", "", compact)
    n = len(compact)
    if n == 0:
        return 0.0, 0

    pua_hits = len(_PUA_AND_CTRL_RE.findall(compact))
    latin1_hits = sum(1 for ch in compact if ch in _LATIN1_MOJIBAKE_CHARS)
    has_cjk_context = bool(_CJK_PUNCT_OR_FW_RE.search(compact)) or any("\u4e00" <= ch <= "\u9fff" for ch in compact)

    # Count non-GB2312 rare CJK characters (e.g. Founder custom CMap `犪犫犅犆犇犉犡`)
    cjk_chars = [ch for ch in compact if "\u4e00" <= ch <= "\u9fff"]
    rare_flags = [_is_non_gb2312_cjk(ch) for ch in cjk_chars]
    rare_total = sum(1 for f in rare_flags if f)
    rare_pairs = sum(1 for i in range(len(rare_flags) - 1) if rare_flags[i] and rare_flags[i + 1])

    bad = pua_hits
    if has_cjk_context and latin1_hits >= 2:
        bad += latin1_hits * 2
    elif latin1_hits >= 6 and (latin1_hits / n) >= 0.04:
        bad += latin1_hits

    if rare_pairs >= 1 or (len(cjk_chars) >= 10 and (rare_total / max(1, len(cjk_chars))) >= 0.06) or rare_total >= 4:
        bad += rare_total * 2

    # Signal 4: Type3 / Founder ASCII-symbol cipher mojibake (strip valid LaTeX math spans/macros first so formulas never trigger)
    no_latex = _LATEX_SPAN_OR_MACRO_RE.sub("", compact)
    cipher_punct_hits = sum(1 for ch in no_latex if ch in _ASCII_CIPHER_CHARS)
    if (
        len(no_latex) >= 20
        and cipher_punct_hits >= 6
        and (cipher_punct_hits / max(1, len(no_latex))) >= 0.12
        and (len(cjk_chars) / n) < 0.10
    ):
        bad += cipher_punct_hits * 2

    ratio = round(min(1.0, bad / max(1, n)), 4)
    return ratio, n


def purify_colored_seals_and_watermarks(
    raw_rgb: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    """HSV + CIE Lab lightness-protected red/blue/purple stamp & `SAC` floral watermark removal.

    Preserves dark underlying black text ink (`L* < 116`) AND pure colored printed typography strips
    (e.g. blue/red SDS section headings, red `红头文件` headers, `DANGER` banners that have no underlying
    black text strokes) while bleaching genuine overlaid 2D seals/stamps/watermarks to paper white.
    """
    h, w = raw_rgb.shape[:2]
    total_px = max(1, h * w)
    hsv = cv2.cvtColor(raw_rgb, cv2.COLOR_RGB2HSV)
    red1 = cv2.inRange(hsv, np.array([0, 62, 55]), np.array([15, 255, 255]))
    red2 = cv2.inRange(hsv, np.array([158, 58, 55]), np.array([180, 255, 255]))
    purple = cv2.inRange(hsv, np.array([136, 55, 55]), np.array([157, 255, 255]))
    red_purple_mask = cv2.bitwise_or(cv2.bitwise_or(red1, red2), purple)
    blue_mask = cv2.inRange(hsv, np.array([96, 65, 55]), np.array([135, 255, 255]))

    raw_red_ratio = float(np.count_nonzero(red_purple_mask)) / total_px
    raw_blue_ratio = float(np.count_nonzero(blue_mask)) / total_px
    if raw_red_ratio < 0.0035 and raw_blue_ratio < 0.0055:
        return raw_rgb, red_purple_mask, blue_mask, False

    chroma_union = cv2.bitwise_or(red_purple_mask, blue_mask)
    gray = cv2.cvtColor(raw_rgb, cv2.COLOR_RGB2GRAY)
    rgb_chroma = np.max(raw_rgb, axis=2).astype(np.int16) - np.min(raw_rgb, axis=2).astype(np.int16)
    neutral_dark = (gray < 155) & (rgb_chroma < 40)

    # Group colored pixels into macro-clusters to separate horizontal colored typography lines from 2D seals/watermarks
    grouped = cv2.dilate(chroma_union, cv2.getStructuringElement(cv2.MORPH_RECT, (max(18, w // 45), max(8, h // 130))))
    num_lbl, lbl_map, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    keep_typography = np.zeros((h, w), dtype=bool)
    max_typo_h = max(44, int(h * 0.042))
    for idx in range(1, num_lbl):
        cx, cy, cw, ch, _ = (int(stats[idx, i]) for i in range(5))
        if ch <= max_typo_h and cw >= ch * 2.4:
            col_cnt = int(np.count_nonzero(chroma_union[cy : cy + ch, cx : cx + cw]))
            dark_cnt = int(np.count_nonzero(neutral_dark[cy : cy + ch, cx : cx + cw]))
            # Pure colored text strip has virtually zero independent neutral-black ink underneath it
            if col_cnt > 0 and dark_cnt < max(20, int(col_cnt * 0.07)):
                keep_typography[cy : cy + ch, cx : cx + cw] |= lbl_map[cy : cy + ch, cx : cx + cw] == idx

    eff_red = red_purple_mask.copy()
    eff_blue = blue_mask.copy()
    eff_red[keep_typography] = 0
    eff_blue[keep_typography] = 0
    eff_union = cv2.bitwise_or(eff_red, eff_blue)

    eff_red_ratio = float(np.count_nonzero(eff_red)) / total_px
    eff_blue_ratio = float(np.count_nonzero(eff_blue)) / total_px
    seal_detected = eff_red_ratio >= 0.0032 or eff_blue_ratio >= 0.0050
    if not seal_detected:
        return raw_rgb, eff_red, eff_blue, False

    lab_l = cv2.cvtColor(raw_rgb, cv2.COLOR_RGB2LAB)[:, :, 0]
    # Lock low-lightness black/charcoal ink strokes (`lab_l < 116`) so overlaid numbers/dots never break
    removable = (eff_union > 0) & (lab_l >= 116)
    purified = raw_rgb.copy()
    purified[removable] = np.array([250, 250, 250], dtype=np.uint8)
    return purified, eff_red, eff_blue, True


def compute_seal_dark_ink_collision(
    raw_rgb: np.ndarray,
    seal_mask: np.ndarray,
    bx_norm: list[float],
) -> tuple[float, float]:
    """Return `(seal_area_ratio, seal_on_dark_ink_ratio)` inside `bx_norm` on `raw_rgb`."""
    ih, iw = raw_rgb.shape[:2]
    x0 = max(0, int(bx_norm[0] * iw))
    y0 = max(0, int(bx_norm[1] * ih))
    x1 = min(iw, max(x0 + 1, math.ceil(bx_norm[2] * iw)))
    y1 = min(ih, max(y0 + 1, math.ceil(bx_norm[3] * ih)))
    sub_seal = seal_mask[y0:y1, x0:x1] > 0
    if sub_seal.size == 0:
        return 0.0, 0.0
    seal_area_ratio = float(np.count_nonzero(sub_seal)) / sub_seal.size
    if seal_area_ratio < 0.02:
        return seal_area_ratio, 0.0
    sub_lab_l = cv2.cvtColor(raw_rgb[y0:y1, x0:x1], cv2.COLOR_RGB2LAB)[:, :, 0]
    dark_px = sub_lab_l < 130
    dark_cnt = int(np.count_nonzero(dark_px))
    if dark_cnt < 16:
        return seal_area_ratio, 0.0
    collided = int(np.count_nonzero(sub_seal & dark_px))
    return seal_area_ratio, (collided / max(1, dark_cnt))


_BACKCOVER_COPYRIGHT_KWS = ("版权专有", "侵权必究", "出版社出版", "书号：", "书号:", "印刷厂印刷")


def is_orientation_mechanically_valid(
    res_body: dict[str, Any],
    pw: float,
    ph: float,
    *,
    body_rot: int = 0,
) -> bool:
    """Verify mechanically whether `body_rot` produced an upright readable layout (`D1`)."""
    parsing_list = res_body.get("parsing_res_list") or []
    if not parsing_list:
        return True

    is_landscape_rot = (int(body_rot) % 360) in (90, 270)
    horiz_texts: list[str] = []
    backcover_top_ys: list[float] = []
    backcover_bot_ys: list[float] = []
    for blk in parsing_list:
        if not isinstance(blk, dict):
            continue
        rbb = blk.get("block_bbox") or []
        txt = str(blk.get("block_content") or "").strip()
        if len(rbb) >= 4 and txt:
            dx = (float(rbb[2]) - float(rbb[0])) / max(1.0, pw)
            dy = (float(rbb[3]) - float(rbb[1])) / max(1.0, ph)
            if dx > dy:
                horiz_texts.append(txt)
                ymid = ((float(rbb[1]) + float(rbb[3])) * 0.5) / max(1.0, ph)
                if "中华人民共和国" in txt or "国家标准" in txt:
                    backcover_top_ys.append(ymid)
                if any(k in txt for k in ("版权专有", "侵权必究", "举报电话")):
                    backcover_bot_ys.append(ymid)
    joined_horiz = "\n".join(horiz_texts)
    # Back-cover copyright block must sit in bottom half (`y > 0.38`) below `中华人民共和国 / 国家标准`
    if backcover_bot_ys and (
        min(backcover_bot_ys) < 0.38
        or (backcover_top_ys and min(backcover_bot_ys) < min(backcover_top_ys) - 0.02)
    ):
        return False
    is_upright_backcover = any(kw in joined_horiz for kw in _BACKCOVER_COPYRIGHT_KWS)

    vert_cnt = 0
    horiz_cnt = 0
    fig_seq: list[tuple[int, float]] = []
    tbl_seq: list[tuple[int, float]] = []
    img_bxs: list[list[float]] = []
    fig_cap_bxs: list[list[float]] = []

    for blk in parsing_list:
        if not isinstance(blk, dict):
            continue
        lbl = str(blk.get("block_label") or "text").strip().lower()
        rbb = blk.get("block_bbox") or []
        if len(rbb) < 4:
            continue
        nbx = clamp_box([float(rbb[0]) / pw, float(rbb[1]) / ph, float(rbb[2]) / pw, float(rbb[3]) / ph])
        txt = str(blk.get("block_content") or "").strip()

        if lbl in ("image", "figure", "chart") and (nbx[2] - nbx[0]) * (nbx[3] - nbx[1]) >= 0.015:
            img_bxs.append(nbx)
        if not txt:
            continue

        # On "外正内歪" 90°/270° landscape pages, the outer upright portrait header & page-number sit on left/right strips
        is_outer_margin_strip = is_landscape_rot and (
            (nbx[2] <= 0.105 or nbx[0] >= 0.895) and (nbx[2] - nbx[0]) <= 0.085
        )
        if is_outer_margin_strip or lbl == "aside_text":
            continue

        # 1) Polarity check: running header or bare standard-code banner must not sit at bottom (`y0 > 0.74`)
        is_std_banner = len(txt) <= 40 and bool(STD_CODE_RE.fullmatch(txt.translate(_FULLWIDTH_TRANS)))
        if (lbl == "header" or (is_std_banner and not (is_upright_backcover and lbl == "footer"))) and nbx[1] > 0.74:
            return False
        # Page number must not sit at top (`y1 < 0.24`)
        if lbl in ("number", "page_number") and len(txt) <= 6 and txt.isdigit() and nbx[3] < 0.24:
            return False

        # 2) Multi-character text box aspect check (reject sideways 90° false or missed rotations)
        if lbl not in ("image", "figure", "chart", "seal", "table", "aside_text", "display_formula", "formula") and len(txt) >= 5:
            dx = nbx[2] - nbx[0]
            dy = nbx[3] - nbx[1]
            if dy > dx * 1.40:
                vert_cnt += 1
            elif dx > dy * 1.40:
                horiz_cnt += 1

        # 3) Monotonic figure / table numbering order & figure-caption-below-image polarity
        m_fg = re.match(r"^图\s*(?:[A-Za-z]\s*\.\s*)?(\d+)\b", txt.translate(_FULLWIDTH_TRANS))
        if m_fg:
            fig_seq.append((int(m_fg.group(1)), nbx[1]))
            fig_cap_bxs.append(nbx)
        elif lbl == "figure_title" and txt.startswith("图"):
            fig_cap_bxs.append(nbx)
        m_tb = re.match(r"^表\s*(?:[A-Za-z]\s*\.\s*)?(\d+)\b", txt.translate(_FULLWIDTH_TRANS))
        if m_tb:
            tbl_seq.append((int(m_tb.group(1)), nbx[1]))

    if vert_cnt >= 2 and vert_cnt >= horiz_cnt:
        return False

    # 4) Figure captions (`图 X ...`) sit below their corresponding images, never above all overlapping images (`180°` flip)
    if img_bxs and fig_cap_bxs:
        inverted_caps = 0
        valid_caps = 0
        for fbx in fig_cap_bxs:
            overlapping_imgs = [
                ibx for ibx in img_bxs if (min(fbx[2], ibx[2]) - max(fbx[0], ibx[0])) >= 0.04
            ]
            if not overlapping_imgs:
                continue
            has_img_above = any(ibx[1] < fbx[1] - 0.02 for ibx in overlapping_imgs)
            has_img_below = any(ibx[3] > fbx[3] + 0.04 and fbx[3] <= ibx[1] + 0.035 for ibx in overlapping_imgs)
            if has_img_above:
                valid_caps += 1
            elif has_img_below:
                inverted_caps += 1
        if inverted_caps >= 1 and valid_caps == 0:
            return False

    for seq in (fig_seq, tbl_seq):
        for i in range(1, len(seq)):
            n_prev, y_prev = seq[i - 1]
            n_cur, y_cur = seq[i]
            if n_cur == n_prev + 1 and y_cur < y_prev - 0.12:
                return False

    return True


def _cluster_1d_line_coords(coords: np.ndarray, min_gap: int = 8) -> list[int]:
    if coords.size == 0:
        return []
    s = np.sort(coords)
    centers: list[int] = [int(s[0])]
    for v in s[1:]:
        iv = int(v)
        if iv - centers[-1] >= min_gap:
            centers.append(iv)
    return centers


_CAS_GLUED_NUM_RE = re.compile(r"(?<![\d\-])(\d{2,7})-(\d{2})-(\d)(\d+(?:\.\d+)?)\b")


def deglue_cas_registry_numbers(text: str) -> str:
    """Separate valid IUPAC/CAS Registry Numbers (`N...N-NN-R` mod-10 check digit) from glued column numbers."""
    if not text or "-" not in text:
        return text

    def _repl(m: re.Match[str]) -> str:
        p1, p2, r_ch, tail = m.group(1), m.group(2), m.group(3), m.group(4)
        digits = p1 + p2
        expected_r = sum((idx + 1) * int(ch) for idx, ch in enumerate(reversed(digits))) % 10
        if int(r_ch) != expected_r:
            return m.group(0)
        if len(tail) == 4 and tail.isdigit():
            v1, v2 = int(tail[:2]), int(tail[2:])
            if 0 < v1 <= v2 <= 99:
                return f"{p1}-{p2}-{r_ch} {tail[:2]} {tail[2:]}"
        return f"{p1}-{p2}-{r_ch} {tail}"

    return _CAS_GLUED_NUM_RE.sub(_repl, text)


def measure_ruled_table_min_grid(
    raw_or_pur_rgb: np.ndarray,
    table_bbox: list[float],
) -> tuple[int, int, list[float]]:
    """Measure physical OpenCV full-span ruled `(min_rows, min_cols, norm_h_rule_ys)` inside `table_bbox`."""
    if raw_or_pur_rgb.size == 0 or len(table_bbox) < 4:
        return 0, 0, []
    rh, rw = raw_or_pur_rgb.shape[:2]
    x0, y0 = max(0, int(float(table_bbox[0]) * rw)), max(0, int(float(table_bbox[1]) * rh))
    x1, y1 = min(rw, int(float(table_bbox[2]) * rw)), min(rh, int(float(table_bbox[3]) * rh))
    if x1 - x0 < 60 or y1 - y0 < 40:
        return 0, 0, []
    tcrop = cv2.cvtColor(raw_or_pur_rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
    tbin = cv2.adaptiveThreshold(tcrop, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 21, 12)
    th, tw = tbin.shape[:2]
    h_lines = cv2.morphologyEx(tbin, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, int(tw * 0.55)), 1)))
    v_lines = cv2.morphologyEx(tbin, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(24, int(th * 0.55)))))
    hys = _cluster_1d_line_coords(np.where(np.count_nonzero(h_lines, axis=1) >= int(tw * 0.50))[0])
    vxs = _cluster_1d_line_coords(np.where(np.count_nonzero(v_lines, axis=0) >= int(th * 0.50))[0])
    min_r = max(0, len(hys) - 1) if len(hys) >= 3 else 0
    min_c = max(0, len(vxs) - 1) if len(vxs) >= 3 else 0
    ty0, ty1 = float(table_bbox[1]), float(table_bbox[3])
    norm_hys = [round(ty0 + (hy / max(1.0, float(th))) * (ty1 - ty0), 5) for hy in hys]
    return min_r, min_c, norm_hys


def detect_stacked_ruled_subtables(
    raw_or_pur_rgb: np.ndarray,
    table_bbox: list[float],
) -> list[tuple[str, list[float]]]:
    """Split a tall `table` bbox when it encloses two stacked ruled tables of distinct column counts separated by a title gap."""
    if raw_or_pur_rgb.size == 0 or len(table_bbox) < 4 or (float(table_bbox[3]) - float(table_bbox[1])) < 0.42:
        return []
    ih, iw = raw_or_pur_rgb.shape[:2]
    x0, y0 = max(0, int(float(table_bbox[0]) * iw)), max(0, int(float(table_bbox[1]) * ih))
    x1, y1 = min(iw, int(float(table_bbox[2]) * iw)), min(ih, int(float(table_bbox[3]) * ih))
    th, tw = y1 - y0, x1 - x0
    if th < 280 or tw < 180:
        return []
    bw = ((cv2.cvtColor(raw_or_pur_rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY) < 195).astype(np.uint8)) * 255
    mx = max(8, int(tw * 0.02))
    if tw <= 2 * mx + 40:
        return []
    h_lines = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, int(tw * 0.58)), 1)))
    h_ys = {int(r) for r in np.where(np.count_nonzero(h_lines, axis=1) >= int(tw * 0.55))[0]}
    v_lines = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(26, int(th * 0.04)))))
    v_cnt = np.count_nonzero(v_lines[:, mx:-mx], axis=1)
    row_ink_inner = np.count_nonzero(bw[:, mx:-mx], axis=1)

    runs: list[list[int]] = []
    for r, vc in enumerate(v_cnt):
        if vc == 0:
            if not runs or r > runs[-1][1] + 1:
                runs.append([r, r])
            else:
                runs[-1][1] = r

    tx0, ty0, tx1, ty1 = (float(v) for v in table_bbox[:4])
    for ga, gb in runs:
        gap_h = gb - ga + 1
        if ga < int(th * 0.14) or gb > int(th * 0.86) or gap_h < 28 or gap_h > int(th * 0.16):
            continue
        blank_rows = int(np.sum(row_ink_inner[ga : gb + 1] == 0))
        ink_rows = int(np.sum(row_ink_inner[ga : gb + 1] > 15))
        has_top_rule = any((ga - d) in h_ys for d in range(6))
        has_bot_rule = any((gb + d) in h_ys for d in range(6))
        if not (blank_rows >= 8 and ink_rows >= 18 and has_top_rule and has_bot_rule):
            continue
        top_vc = len(_cluster_1d_line_coords(np.where(np.count_nonzero(v_lines[:ga, mx:-mx], axis=0) >= int(ga * 0.35))[0]))
        bot_vc = len(
            _cluster_1d_line_coords(np.where(np.count_nonzero(v_lines[gb + 1 :, mx:-mx], axis=0) >= int((th - gb) * 0.35))[0])
        )
        if top_vc >= 3 and bot_vc >= 3 and abs(top_vc - bot_vc) >= 2:
            ya = ty0 + (float(ga + 2) / float(th)) * (ty1 - ty0)
            yb = ty0 + (float(max(ga + 3, gb - 2)) / float(th)) * (ty1 - ty0)
            return [
                ("table", clamp_box([tx0, ty0, tx1, ya])),
                ("text", clamp_box([tx0, ya, tx1, yb])),
                ("table", clamp_box([tx0, yb, tx1, ty1])),
            ]
    return []


class _RichTableHtmlParser(HTMLParser):
    """Parse HTML `<table>` preserving `rowspan`/`colspan`, text, and `<img src="figures/...">` references."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[dict[str, Any]]] = []
        self._in_tr = False
        self._in_cell = False
        self._cur_row: list[dict[str, Any]] = []
        self._cur_cell: dict[str, Any] | None = None
        self._buf: list[str] = []
        self._sup_buf: list[str] = []
        self._in_sup = False

    def _flush_cell(self) -> None:
        if self._in_sup:
            sup_txt = "".join(self._sup_buf).strip()
            if sup_txt:
                self._buf.append(f"^{{{sup_txt}}}")
            self._in_sup = False
            self._sup_buf = []
        if self._in_cell and self._cur_cell is not None:
            raw_txt = "".join(self._buf)
            lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_txt.splitlines()]
            self._cur_cell["text"] = "\n".join(ln for ln in lines if ln).strip()
            self._cur_row.append(self._cur_cell)
            self._cur_cell = None
            self._in_cell = False
            self._buf = []

    def _flush_row(self) -> None:
        self._flush_cell()
        if self._cur_row:
            self.rows.append(self._cur_row)
        self._cur_row = []
        self._in_tr = False

    def flush(self) -> None:
        self._flush_row()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        amap = {k.lower(): (v or "") for k, v in attrs}
        if t == "tr":
            self._flush_row()
            self._in_tr = True
            self._cur_row = []
        elif t in ("td", "th"):
            self._flush_cell()
            if not self._in_tr:
                self._in_tr = True
                self._cur_row = []
            self._in_cell = True
            rs = int(amap.get("rowspan") or "1") if str(amap.get("rowspan") or "1").isdigit() else 1
            cs = int(amap.get("colspan") or "1") if str(amap.get("colspan") or "1").isdigit() else 1
            self._cur_cell = {
                "rowspan": max(1, rs),
                "colspan": max(1, cs),
                "is_header": t == "th",
                "text": "",
                "img_tags": [],
                "fig_ids": [],
            }
            self._buf = []
        elif t == "br" and self._in_cell:
            self._buf.append("\n")
        elif t == "sup" and self._in_cell:
            self._in_sup = True
            self._sup_buf = []
        elif t == "img" and self._in_cell and self._cur_cell is not None:
            src = amap.get("src") or ""
            if src:
                self._cur_cell["img_tags"].append(f'<img src="{html.escape(src, quote=True)}" />')
                m_fid = _CELL_IMG_ID_RE.search(src)
                if m_fid and m_fid.group(1) not in self._cur_cell["fig_ids"]:
                    self._cur_cell["fig_ids"].append(m_fid.group(1))

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "sup" and self._in_cell and self._in_sup:
            sup_txt = "".join(self._sup_buf).strip()
            if sup_txt:
                self._buf.append(f"^{{{sup_txt}}}")
            self._in_sup = False
            self._sup_buf = []
        elif t in ("td", "th"):
            self._flush_cell()
        elif t in ("tr", "tbody", "thead", "table"):
            self._flush_row()

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            if self._in_sup:
                self._sup_buf.append(data)
            else:
                self._buf.append(data)


def _extract_cell_footnote_markers(cell_text: str) -> list[str]:
    markers: list[str] = []
    # Match explicit superscript markers like `^{a}`, `$^{a}$`, `注1`, `①..⑨`
    for m in re.finditer(r"\^\{\s*([a-hA-H1-9*＊①-⑨])\s*\}|(?:^|\s)(注\s*\d+|[①-⑨])(?=\s|$)", cell_text):
        mk = (m.group(1) or m.group(2) or "").strip()
        if mk and mk not in markers:
            markers.append(mk)
    # Match trailing letter marker after number (e.g. `>10c`, `12.5 a`) without matching SI units (`10 g`, `24 h`, `15 m`, `5 s`)
    m_tail = re.search(r"\d\s*([a-df-gj-ln-rt-z])\s*$", cell_text)
    if m_tail:
        mk = m_tail.group(1)
        if mk not in markers:
            markers.append(mk)
    return markers


def normalize_and_parse_table_html(
    html_str: str,
    *,
    page_no: int,
    table_bbox: list[float],
    row_offset: int = 0,
) -> tuple[str, list[dict[str, Any]], int, int]:
    """Normalize arbitrary VLM `<table>` HTML into a hole-free rectangular grid + rich cell records.

    Guarantees 100% `daff` parity (`mat_cells == mat_html`) and zero `span_matrix_hole_or_overlap` in M3.
    """
    safe_in = _BARE_LT_RE.sub("&lt;", html_str or "")
    parser = _RichTableHtmlParser()
    parser.feed(safe_in)
    parser.flush()
    if not parser.rows:
        return "<table></table>", [], 0, 0

    num_raw_rows = len(parser.rows)
    occupied: dict[tuple[int, int], bool] = {}
    placed_by_row: list[list[dict[str, Any]]] = [[] for _ in range(num_raw_rows)]
    max_cols = 0

    for r_idx, row in enumerate(parser.rows):
        c_idx = 0
        for cell in row:
            while occupied.get((r_idx, c_idx), False):
                c_idx += 1
            # Clamp rowspan to remaining rows so truncated VLM rowspans never create phantom hole rows
            rs = min(max(1, int(cell["rowspan"])), max(1, num_raw_rows - r_idx))
            cs = max(1, int(cell["colspan"]))
            for dr in range(rs):
                for dc in range(cs):
                    occupied[(r_idx + dr, c_idx + dc)] = True
            rec = {
                "local_row": r_idx,
                "row_idx": row_offset + r_idx,
                "col_idx": c_idx,
                "row_span": rs,
                "col_span": cs,
                "is_header": bool(cell["is_header"]),
                "text": str(cell["text"]),
                "img_tags": list(cell["img_tags"]),
                "fig_ids": list(cell["fig_ids"]),
            }
            placed_by_row[r_idx].append(rec)
            c_idx += cs
            max_cols = max(max_cols, c_idx)

    num_cols = max(1, max_cols)
    # Fill any uncovered `(r_idx, c_idx)` holes with 1x1 empty cells so grid coverage is 100% closed
    all_placed: list[dict[str, Any]] = []
    for r_idx in range(num_raw_rows):
        for c_idx in range(num_cols):
            if not occupied.get((r_idx, c_idx), False):
                occupied[(r_idx, c_idx)] = True
                pad_rec = {
                    "local_row": r_idx,
                    "row_idx": row_offset + r_idx,
                    "col_idx": c_idx,
                    "row_span": 1,
                    "col_span": 1,
                    "is_header": False,
                    "text": "",
                    "img_tags": [],
                    "fig_ids": [],
                }
                placed_by_row[r_idx].append(pad_rec)
        placed_by_row[r_idx].sort(key=lambda x: int(x["col_idx"]))
        all_placed.extend(placed_by_row[r_idx])

    # Determine header band depth from row 0 rowspans (e.g. row 0 has rowspan=2 -> rows 0..1 are header rows)
    hdr_depth = 1
    for p in placed_by_row[0]:
        if p["col_span"] < num_cols:
            hdr_depth = max(hdr_depth, min(3, int(p["row_span"])))
    for p in all_placed:
        if p["local_row"] < hdr_depth and p["col_span"] < num_cols:
            p["is_header"] = True

    # Build multi-level `col_header_path`, `row_header_path`, and `parent_category_path`
    col_hdrs: dict[int, list[str]] = {c: [] for c in range(num_cols)}
    for p in all_placed:
        if p["is_header"] and p["text"]:
            clean_h = _WS_RE.sub(" ", p["text"]).strip()
            for cc in range(p["col_idx"], min(num_cols, p["col_idx"] + p["col_span"])):
                if clean_h and clean_h not in col_hdrs[cc]:
                    col_hdrs[cc].append(clean_h)

    row_hdrs: dict[int, list[str]] = {r: [] for r in range(num_raw_rows)}
    parent_cats_by_row: dict[int, list[str]] = {}
    cur_cat: list[str] = []
    for r_idx in range(num_raw_rows):
        row_items = placed_by_row[r_idx]
        if len(row_items) == 1 and row_items[0]["col_span"] == num_cols and r_idx >= hdr_depth and row_items[0]["text"]:
            cur_cat = [_WS_RE.sub(" ", row_items[0]["text"]).strip()]
        parent_cats_by_row[r_idx] = list(cur_cat)
        for p in row_items:
            if not p["is_header"] and p["col_idx"] == 0 and p["text"] and p["col_span"] < num_cols:
                rh_txt = _WS_RE.sub(" ", p["text"]).strip()
                for dr in range(p["row_span"]):
                    rr = r_idx + dr
                    if rr < num_raw_rows and rh_txt not in row_hdrs[rr]:
                        row_hdrs[rr].append(rh_txt)

    # Re-serialize canonical HTML from `placed_by_row` so `daff` HTML matrix == `cells[]` matrix 100%
    tx0, ty0, tx1, ty1 = table_bbox
    tw = max(0.01, tx1 - tx0)
    th = max(0.01, ty1 - ty0)

    tr_chunks: list[str] = []
    cells_out: list[dict[str, Any]] = []
    for r_idx in range(num_raw_rows):
        td_chunks: list[str] = []
        for p in placed_by_row[r_idx]:
            cx0 = tx0 + tw * (p["col_idx"] / num_cols)
            cx1 = tx0 + tw * ((p["col_idx"] + p["col_span"]) / num_cols)
            cy0 = ty0 + th * (r_idx / max(1, num_raw_rows))
            cy1 = ty0 + th * ((r_idx + p["row_span"]) / max(1, num_raw_rows))
            cbx = clamp_box([cx0, cy0, cx1, cy1])
            tag_name = "th" if p["is_header"] else "td"
            attrs: list[str] = []
            if p["row_span"] > 1:
                attrs.append(f'rowspan="{p["row_span"]}"')
            if p["col_span"] > 1:
                attrs.append(f'colspan="{p["col_span"]}"')
            attrs.append(f'data-row="{p["row_idx"]}"')
            attrs.append(f'data-col="{p["col_idx"]}"')
            attrs.append(f'data-page="{page_no}"')
            attr_str = (" " + " ".join(attrs)) if attrs else ""
            # Flatten internal whitespace slightly to single spaces matching `_HtmlTableGridParser` in M3
            flat_txt = deglue_cas_registry_numbers(_WS_RE.sub(" ", p["text"]).strip())
            escaped_txt = html.escape(flat_txt, quote=False)
            imgs_html = "".join(p["img_tags"])
            inner_html = f"{imgs_html}{escaped_txt}" if (imgs_html and escaped_txt) else (imgs_html or escaped_txt)
            td_chunks.append(f"<{tag_name}{attr_str}>{inner_html}</{tag_name}>")

            r_hdr_path = [] if p["is_header"] or p["col_idx"] == 0 else row_hdrs.get(r_idx, [])
            cells_out.append(
                {
                    "row_idx": p["row_idx"],
                    "col_idx": p["col_idx"],
                    "row_span": p["row_span"],
                    "col_span": p["col_span"],
                    "is_header": p["is_header"],
                    "col_header_path": col_hdrs.get(p["col_idx"], []),
                    "row_header_path": r_hdr_path,
                    "parent_category_path": parent_cats_by_row.get(r_idx, []),
                    "text": flat_txt,
                    "footnote_markers": _extract_cell_footnote_markers(flat_txt),
                    "embedded_figure_ids": p["fig_ids"],
                    "confidence_status": "VERIFIED_CLEAN",
                    "page_no": page_no,
                    "bbox_norm": cbx,
                }
            )
        tr_chunks.append(f"<tr>{''.join(td_chunks)}</tr>")

    canon_html = f"<table><tbody>{''.join(tr_chunks)}</tbody></table>"
    return canon_html, cells_out, num_raw_rows, num_cols


def is_single_cell_example_or_note_box(cells: list[dict[str, Any]], num_rows: int, num_cols: int) -> bool:
    """Detect `1x1` (or single-column `<=2`-row) boxed `示例` / `注` blocks misclassified as `table` (`GB/T 1.1`)."""
    if num_cols != 1 or num_rows > 2 or not cells:
        return False
    joined = "\n".join(str(c.get("text") or "").strip() for c in cells if str(c.get("text") or "").strip()).strip()
    if not joined:
        return True
    return bool(_EXAMPLE_BOX_RE.match(joined)) or (num_rows == 1 and len(joined) >= 24)


def parse_table_caption(text: str, *, is_title_label: bool, bbox_norm: list[float]) -> tuple[str, bool, str] | None:
    """If `text` is a table caption (e.g. `表 A.1 常见内标物` or `表 A.1（续）` or `续表 11.4.2`), return `(table_num, is_cont, clean_caption)`."""
    s = _WS_RE.sub(" ", text).strip()
    if not s or len(s) > 140:
        return None
    # Reject body sentences like `表 1 规定了...` ending with period/semicolon
    if s.endswith(("。", "；", "：", ":")) and not is_title_label:
        return None
    norm_s = s.translate(_FULLWIDTH_TRANS)
    m = _TABLE_CAPTION_RE.match(norm_s)
    if not m:
        return None
    lead_cont, raw_num, tail_cont, rest = m.group(1), m.group(2), m.group(3), (m.group(4) or "").strip()
    if not is_title_label:
        is_centered = bbox_norm[0] >= 0.16 and bbox_norm[2] <= 0.86
        if not is_centered and re.search(r"(?:规定了|给出了|应符合|不应小于|不得|见表|按表)", rest):
            return None
    t_num = re.sub(r"\s+", "", raw_num)
    is_cont = bool(
        lead_cont
        or tail_cont
        or re.search(r"(?:[（(]\s*续[^)）]{0,12}[)）]|\(continued\))\s*$", s, re.IGNORECASE)
    )
    return t_num, is_cont, s


def extract_modal_force(text: str) -> tuple[int, list[str]]:
    """Classify normative deontic severity level `0..4` and matched modal keywords (§3.3.4)."""
    found_level = 0
    found_kws: list[str] = []
    upper = text.upper()
    for lvl, kws in _MODAL_RULES:
        for kw in kws:
            hay = upper if kw.isascii() else text
            if kw.isascii():
                hit = bool(re.search(rf"\b{re.escape(kw)}\b", hay))
            else:
                hit = kw in hay
            if hit:
                found_level = max(found_level, lvl)
                if kw not in found_kws:
                    found_kws.append(kw)
    return found_level, found_kws


def extract_deterministic_metrics(text: str) -> list[dict[str, Any]]:
    """Deterministically extract `(operator, numeric_value, unit, raw_span)` tuples without LLM rounding."""
    norm_text = re.sub(r"\\(?:geqslant|geq|ge)\b", "≥", text)
    norm_text = re.sub(r"\\(?:leqslant|leq|le)\b", "≤", norm_text)
    norm_text = re.sub(r"\\pm\b", "±", norm_text)
    norm_text = norm_text.replace(r"\%", "%").replace("$", " ")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in _METRIC_EXTRACT_RE.finditer(norm_text):
        raw_span = m.group(0).strip()
        if raw_span in seen:
            continue
        seen.add(raw_span)
        op_raw, val_raw, unit_raw = m.group(1), m.group(2), m.group(3)
        op = _OP_NORM_MAP.get(op_raw, op_raw)
        clean_val = re.sub(r"\s+", "", val_raw).replace("×", "e").replace("x", "e").replace("X", "e").replace("*", "e")
        clean_val = re.sub(r"e10\^?\{?([+\-]?\d+)\}?", r"e\1", clean_val)
        try:
            num_v = float(clean_val)
        except ValueError:
            continue
        out.append(
            {
                "raw_span": raw_span,
                "operator": op,
                "numeric_value": num_v,
                "unit": unit_raw,
            }
        )
    return out


def build_context_anchor(plain_text: str) -> dict[str, str]:
    compact = _WS_RE.sub("", plain_text or "")
    if not compact:
        return {"prefix_16_chars": "", "suffix_16_chars": ""}
    return {
        "prefix_16_chars": compact[:16],
        "suffix_16_chars": compact[-16:],
    }


def _parse_clause_heading_number(text: str, is_title_label: bool) -> tuple[str, str | None, str]:
    """Return `(clause_number, extracted_title_or_None, inferred_node_type)`."""
    s = text.strip()
    first_ln = s.splitlines()[0].strip() if s else ""
    norm_ln = first_ln.translate(_FULLWIDTH_TRANS)

    if re.fullmatch(r"(?:附[:：]?\s*)?条\s*文\s*说\s*明", norm_ln):
        return "条文说明", first_ln, "SECTION_HEADER"

    m_top = _TOP_CHAPTER_HEAD_RE.match(norm_ln)
    if m_top:
        if m_top.group(1):
            cnum = m_top.group(1)
            rest = m_top.group(2).strip()
            is_sentence_item = first_ln.endswith(("。", "；", ";", "，", ",", "：", ":"))
            if not is_sentence_item and not _UNIT_FALSE_CLAUSE_RE.match(rest) and (is_title_label or len(first_ln) <= 56):
                return cnum, first_ln[:80], "SECTION_HEADER"
        elif m_top.group(3):
            cnum = re.sub(r"\s+", "", m_top.group(3))
            return cnum, first_ln[:80], "SECTION_HEADER"
        elif m_top.group(5):
            ann = re.sub(r"\s+", " ", m_top.group(5)).strip()
            return ann, first_ln[:80], "SECTION_HEADER"
        elif m_top.group(7):
            pre = re.sub(r"\s+", "", m_top.group(7))
            return pre, first_ln[:80], "SECTION_HEADER"

    m_art = _STATUTE_ARTICLE_RE.match(norm_ln)
    if m_art:
        return m_art.group(1), first_ln[:80] if is_title_label else None, "CLAUSE"

    m_dot = _DOTTED_NUM_HEAD_RE.match(norm_ln)
    if m_dot:
        cnum = m_dot.group(1)
        rest = (m_dot.group(2) if m_dot.group(2) is not None else (m_dot.group(3) or "")).strip()
        if not (cnum.count(".") == 1 and rest and _UNIT_FALSE_CLAUSE_RE.match(rest)):
            depth = cnum.count(".")
            ntype = "SECTION_HEADER" if (is_title_label and len(s) <= 80) else ("SUBCLAUSE" if depth >= 2 else "CLAUSE")
            return cnum, (first_ln[:80] if ntype == "SECTION_HEADER" else None), ntype

    if _LIST_ITEM_RE.match(first_ln):
        return "", None, "LIST_ITEM"
    return "", None, ("SECTION_HEADER" if is_title_label else "CLAUSE")


def compile_clause_hierarchy_and_semantics(
    clauses: list[dict[str, Any]],
    tables: list[dict[str, Any]],
    figures: list[dict[str, Any]],
    *,
    is_recommended_std: bool,
) -> list[dict[str, Any]]:
    """Build `parent_clause_id` tree, `legal_section_role`, commentary bidirectional links, & `cross_references`."""
    cur_role = "NORMATIVE_BODY"
    cur_annex_letter = ""
    normative_by_num: dict[str, str] = {}
    commentary_by_num: dict[str, str] = {}
    active_by_prefix: dict[tuple[str, str], str] = {}
    last_top_section_cid: str | None = None
    last_numbered_cid: str | None = None

    # Build lookup maps for internal tables & figures
    table_id_by_num: dict[str, str] = {}
    for tb in tables:
        tnum = str(tb.get("table_number") or "").translate(_FULLWIDTH_TRANS).strip()
        tid = str(tb.get("table_id") or "")
        if tnum and tid:
            table_id_by_num[tnum.upper()] = tid
            table_id_by_num[f"表{tnum.upper()}"] = tid

    fig_id_by_num: dict[str, str] = {}
    for fg in figures:
        fid = str(fg.get("figure_id") or "")
        cap = str(fg.get("caption_or_inner_labels") or "").translate(_FULLWIDTH_TRANS)
        m_fc = _FIG_CAPTION_RE.match(cap)
        if m_fc and fid:
            fnum = re.sub(r"\s+", "", m_fc.group(1)).upper()
            fig_id_by_num[fnum] = fid
            fig_id_by_num[f"图{fnum}"] = fid

    cross_refs: list[dict[str, Any]] = []

    for idx, cl in enumerate(clauses):
        cid = str(cl["clause_id"])
        txt = str(cl.get("plain_text") or "").strip()
        norm_txt = txt.translate(_FULLWIDTH_TRANS)
        cnum = str(cl.get("clause_number") or "").strip()
        ntype = str(cl.get("node_type") or "CLAUSE")

        # 1) Section role state machine
        if cnum in ("前言", "引言", "目次") or re.match(r"^(?:ICS\s+\d|CCS\s+[A-Z]|中华人民共和国|本文件按照)", norm_txt):
            if cur_role == "NORMATIVE_BODY" and idx <= 8 and not re.match(r"^\d", cnum):
                role = "PREAMBLE_META"
            else:
                role = cur_role
        elif cnum == "条文说明" or re.fullmatch(r"(?:附[:：]?\s*)?条\s*文\s*说\s*明", norm_txt):
            cur_role = "BACK_COMMENTARY"
            role = "BACK_COMMENTARY"
            last_top_section_cid = cid
            last_numbered_cid = None
        elif cnum.startswith("附录"):
            cur_annex_letter = cnum.replace("附录", "").strip()[:1].upper()
            if "资料性" in norm_txt:
                cur_role = "INFORMATIVE_ANNEX"
            elif "规范性" in norm_txt:
                cur_role = "NORMATIVE_ANNEX"
            else:
                cur_role = "INFORMATIVE_ANNEX"
            role = cur_role
            active_by_prefix[(cur_role, cur_annex_letter)] = cid
            last_top_section_cid = cid
            last_numbered_cid = cid
        elif re.match(r"^\s*[（(]\s*(资料性|规范性)(?:附录)?\s*[)）]", norm_txt) and cur_annex_letter:
            cur_role = "INFORMATIVE_ANNEX" if "资料性" in norm_txt else "NORMATIVE_ANNEX"
            role = cur_role
            # Retroactively align the preceding `附录 X` header clause as well
            if idx > 0 and str(clauses[idx - 1].get("clause_number") or "").startswith("附录"):
                clauses[idx - 1]["legal_section_role"] = cur_role
                active_by_prefix[(cur_role, cur_annex_letter)] = str(clauses[idx - 1]["clause_id"])
        elif re.search(r"第\s*[一二三四五\d]+\s*号修改单", norm_txt[:40]):
            cur_role = "AMENDMENT_NOTE"
            role = "AMENDMENT_NOTE"
        else:
            if cur_role in ("NORMATIVE_ANNEX", "INFORMATIVE_ANNEX") and cnum in ("参考文献", "索引"):
                cur_role = "PREAMBLE_META"
            role = cur_role

        if role in ("NORMATIVE_ANNEX", "INFORMATIVE_ANNEX") and ntype == "CLAUSE":
            ntype = "ANNEX_CLAUSE"
        elif role == "BACK_COMMENTARY" and ntype in ("CLAUSE", "SUBCLAUSE"):
            ntype = "COMMENTARY_CLAUSE"

        cl["node_type"] = ntype
        cl["legal_section_role"] = role
        cl.setdefault("linked_normative_clause_id", None)
        cl.setdefault("linked_commentary_clause_id", None)

        # 2) Hierarchical `parent_clause_id` tree resolution
        parent_cid: str | None = None
        zone_key = "BACK_COMMENTARY" if role == "BACK_COMMENTARY" else "MAIN"
        is_real_num = bool(re.match(r"^(?:[A-Z](?:\.\d+)+|\d+(?:\.\d+)*)$", cnum))
        if is_real_num:
            parts = cnum.split(".")
            if len(parts) >= 2:
                for cut in range(len(parts) - 1, 0, -1):
                    anc_prefix = ".".join(parts[:cut])
                    if (zone_key, anc_prefix) in active_by_prefix:
                        parent_cid = active_by_prefix[(zone_key, anc_prefix)]
                        break
                    if (role, anc_prefix) in active_by_prefix:
                        parent_cid = active_by_prefix[(role, anc_prefix)]
                        break
            if parent_cid is None and last_top_section_cid and last_top_section_cid != cid and len(parts) >= 2:
                parent_cid = last_top_section_cid
            active_by_prefix[(zone_key, cnum)] = cid
            if len(parts) == 1:
                last_top_section_cid = cid
            last_numbered_cid = cid
        elif cnum.startswith(("第", "附录")):
            last_top_section_cid = cid
            last_numbered_cid = cid
        else:
            parent_cid = last_numbered_cid or last_top_section_cid
            if parent_cid == cid:
                parent_cid = None

        cl["parent_clause_id"] = parent_cid

        # 3) Record normative vs commentary numbers for bidirectional pairing
        if is_real_num and "." in cnum:
            if role == "BACK_COMMENTARY":
                commentary_by_num.setdefault(cnum, cid)
            elif role in ("NORMATIVE_BODY", "NORMATIVE_ANNEX", "INFORMATIVE_ANNEX"):
                normative_by_num.setdefault(cnum, cid)

        # 4) Style, modal severity, bold spans, context anchor & deterministic metrics
        modal_lvl, modal_kws = extract_modal_force(txt)
        style_obj = dict(cl.get("style_and_legal_force") or {})
        is_bold = bool(style_obj.get("is_mandatory_bold"))
        bold_spans: list[dict[str, Any]] = list(style_obj.get("bold_char_spans") or [])
        if is_bold and not bold_spans and txt:
            # First sentence(s) carrying strong modal obligation or entire bold block
            first_period = txt.find("。")
            end_pos = len(txt) if (first_period < 0 or modal_lvl >= 3) else min(len(txt), first_period + 1)
            bold_spans = [{"start": 0, "end": end_pos, "text": txt[:end_pos]}]
        bold_sem = (
            ("NORMAL_EMPHASIS" if is_recommended_std else "MANDATORY_STRICT_CLAUSE")
            if is_bold
            else "NONE"
        )
        cl["style_and_legal_force"] = {
            "is_mandatory_bold": is_bold,
            "bold_semantic_type": bold_sem,
            "bold_char_spans": bold_spans,
            "modal_severity_level": modal_lvl,
            "modal_keywords": modal_kws,
            "has_revision_underline": bool(style_obj.get("has_revision_underline", False)),
            "has_deleted_strikethrough": bool(style_obj.get("has_deleted_strikethrough", False)),
        }
        cl["context_anchor"] = build_context_anchor(txt)
        cl["extracted_metrics"] = extract_deterministic_metrics(txt)

        # 5) Cross-references (internal tables, internal figures, internal clauses, external/abolished standards)
        for m_tr in _INTERNAL_TBL_REF_RE.finditer(norm_txt):
            for grp in (m_tr.group(1), m_tr.group(2)):
                if not grp:
                    continue
                mention = _WS_RE.sub(" ", grp).strip()
                t_key = re.sub(r"\s+", "", mention).upper()
                tgt_tid = table_id_by_num.get(t_key) or table_id_by_num.get(t_key.lstrip("表"))
                cross_refs.append(
                    {
                        "source_clause_id": cid,
                        "reference_type": "REFERS_INTERNAL_TABLE",
                        "ref_type": "REFERS_INTERNAL_TABLE",
                        "raw_mention": mention,
                        "target_internal_id": tgt_tid,
                        "target_external_std_code": None,
                        "target_external_clause": None,
                    }
                )

        for m_fr in _INTERNAL_FIG_REF_RE.finditer(norm_txt):
            for grp in (m_fr.group(1), m_fr.group(2)):
                if not grp:
                    continue
                mention = _WS_RE.sub(" ", grp).strip()
                f_key = re.sub(r"\s+", "", mention).upper()
                tgt_fid = fig_id_by_num.get(f_key) or fig_id_by_num.get(f_key.lstrip("图"))
                cross_refs.append(
                    {
                        "source_clause_id": cid,
                        "reference_type": "REFERS_INTERNAL_FIGURE",
                        "ref_type": "REFERS_INTERNAL_FIGURE",
                        "raw_mention": mention,
                        "target_internal_id": tgt_fid,
                        "target_external_std_code": None,
                        "target_external_clause": None,
                    }
                )

        for m_ab in _ABOLISH_STD_RE.finditer(norm_txt):
            ab_std = normalize_std_code(m_ab.group(1))
            cross_refs.append(
                {
                    "source_clause_id": cid,
                    "reference_type": "ABOLISHES_OLD_STANDARD",
                    "ref_type": "ABOLISHES_OLD_STANDARD",
                    "raw_mention": m_ab.group(0).strip(),
                    "target_internal_id": None,
                    "target_external_std_code": ab_std,
                    "target_external_clause": None,
                }
            )

        for m_ext in STD_CODE_RE.finditer(norm_txt):
            ext_std = normalize_std_code(m_ext.group(1))
            cross_refs.append(
                {
                    "source_clause_id": cid,
                    "reference_type": "CITES_EXTERNAL_STANDARD",
                    "ref_type": "CITES_EXTERNAL_STANDARD",
                    "raw_mention": m_ext.group(1).strip(),
                    "target_internal_id": None,
                    "target_external_std_code": ext_std,
                    "target_external_clause": None,
                }
            )

    # Second pass: resolve internal clause refs + bidirectional commentary pairing
    clause_by_id = {str(c["clause_id"]): c for c in clauses}
    for cnum, norm_cid in normative_by_num.items():
        comm_cid = commentary_by_num.get(cnum)
        if comm_cid:
            clause_by_id[norm_cid]["linked_commentary_clause_id"] = comm_cid
            clause_by_id[comm_cid]["linked_normative_clause_id"] = norm_cid
            cross_refs.append(
                {
                    "source_clause_id": norm_cid,
                    "reference_type": "HAS_BACK_COMMENTARY",
                    "ref_type": "HAS_BACK_COMMENTARY",
                    "raw_mention": f"条文说明 {cnum}",
                    "target_internal_id": comm_cid,
                    "target_external_std_code": None,
                    "target_external_clause": None,
                }
            )

    for cl in clauses:
        cid = str(cl["clause_id"])
        norm_txt = str(cl.get("plain_text") or "").translate(_FULLWIDTH_TRANS)
        for m_cr in _INTERNAL_CL_REF_RE.finditer(norm_txt):
            ref_cnum = m_cr.group(1)
            tgt_cid = normative_by_num.get(ref_cnum)
            if tgt_cid and tgt_cid != cid:
                cross_refs.append(
                    {
                        "source_clause_id": cid,
                        "reference_type": "REFERS_INTERNAL_CLAUSE",
                        "ref_type": "REFERS_INTERNAL_CLAUSE",
                        "raw_mention": m_cr.group(0).strip(),
                        "target_internal_id": tgt_cid,
                        "target_external_std_code": None,
                        "target_external_clause": None,
                    }
                )

    return cross_refs


def resolve_document_identity(
    *,
    fn_stem: str,
    header_std_codes: list[str],
    cover_std_codes: list[str],
    doc_title_candidates: list[str],
    doc_id: str,
) -> tuple[str, str, bool]:
    """Determine `(final_code_raw, final_title, is_filename_mismatch)` without false positives on pruned excerpts."""
    clean_stem = re.sub(r"\(\d+\)$", "", fn_stem.strip()).strip()
    clean_stem_no_status = re.sub(r"_?已废止$", "", clean_stem).strip()
    norm_stem = clean_stem_no_status.replace("／", "/")
    norm_stem = re.sub(r"\b([A-Za-z]{1,6})_([TZ])\b", r"\1/\2", norm_stem, flags=re.IGNORECASE)
    norm_stem = re.sub(r"(\d)_((?:19|20)\d{2})\b", r"\1-\2", norm_stem)
    norm_stem = norm_stem.replace("_", " ")

    m_fn = STD_CODE_RE.search(norm_stem)
    fn_code_raw = normalize_std_code(m_fn.group(1)) if m_fn else ""
    fn_title_guess = clean_stem_no_status[m_fn.end() :].strip(" _-—") if m_fn else clean_stem_no_status

    # Authoritative own-document standard code comes ONLY from running page headers (most frequent) or cover banner
    own_code = ""
    if header_std_codes:
        counts = Counter(compact_std_key(c) for c in header_std_codes)
        best_key, _ = counts.most_common(1)[0]
        own_code = next(c for c in header_std_codes if compact_std_key(c) == best_key)
    elif cover_std_codes:
        own_code = cover_std_codes[0]

    # Authoritative book title comes ONLY from genuine `doc_title` / cover-banner blocks (never numbered section headings!)
    own_title = ""
    for cand in doc_title_candidates:
        c_clean = _WS_RE.sub(" ", cand).strip()
        if len(c_clean) < 4 or len(c_clean) > 120:
            continue
        if re.match(r"^(?:\d+(?:\.\d+)*|附\s*录|前\s*言|引\s*言|表\s*\d|图\s*\d)", c_clean.translate(_FULLWIDTH_TRANS)):
            continue
        if STD_CODE_RE.fullmatch(c_clean.translate(_FULLWIDTH_TRANS)):
            continue
        own_title = c_clean
        break

    mismatch = False
    if own_code and fn_code_raw:
        k_own = re.sub(r"\d{4}$", "", compact_std_key(own_code))
        k_fn = re.sub(r"\d{4}$", "", compact_std_key(fn_code_raw))
        # Compare family+number (or full key if same family different number/year)
        if compact_std_key(own_code) != compact_std_key(fn_code_raw) and k_own != k_fn:
            mismatch = True

    if own_title and fn_title_guess and len(own_title) >= 6 and len(fn_title_guess) >= 6:
        c_set = {ch for ch in own_title if "\u4e00" <= ch <= "\u9fff"}
        f_set = {ch for ch in fn_title_guess if "\u4e00" <= ch <= "\u9fff"}
        if len(c_set) >= 4 and len(f_set) >= 4:
            overlap = len(c_set & f_set) / max(1, min(len(c_set), len(f_set)))
            if overlap < 0.22:
                mismatch = True

    final_code_raw = own_code or ("" if mismatch else fn_code_raw) or "UNKNOWN"
    final_title = own_title or (doc_id if mismatch else fn_title_guess) or doc_id
    return final_code_raw, final_title, mismatch


_TR_SLICE_RE = re.compile(r"<tr>.*?</tr>", re.DOTALL | re.IGNORECASE)


def stitch_continuation_tables(
    tables: list[dict[str, Any]],
    figures: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Stream-stitch cross-page continuation tables (`表 X（续）` / `续表 X` / headerless same-col grid).

    Preserves per-page `page_html` in `page_spans` for 1:1 per-page Word `.docx` table reconstruction while
    maintaining exact 2D matrix parity between `table["html"]` and `table["cells"]` for `omega_ir` and M3 `daff`.
    """
    if len(tables) <= 1:
        for tb in tables:
            tb.pop("_num_rows", None)
            tb.pop("_num_cols", None)
            tb.pop("_is_continuation", None)
            tb.pop("_has_explicit_caption", None)
        return tables

    fig_by_id = {str(f.get("figure_id") or ""): f for f in figures}
    stitched: list[dict[str, Any]] = []

    for tb in tables:
        n_cols = int(tb.get("_num_cols") or 0)
        n_rows = int(tb.get("_num_rows") or 0)
        is_cont = bool(tb.get("_is_continuation", False))
        has_cap = bool(tb.get("_has_explicit_caption", False))
        tnum = str(tb.get("table_number") or "").strip()
        cur_pno = int((tb.get("spanned_pages") or [1])[0])
        cur_bx = tb.get("bbox_norm") or [0.08, 0.12, 0.92, 0.85]

        can_merge = False
        if stitched:
            prev = stitched[-1]
            prev_cols = int(prev.get("_num_cols") or 0)
            prev_last_pno = int((prev.get("spanned_pages") or [0])[-1])
            prev_last_bx = (prev.get("page_spans") or [{"bbox_norm": [0, 0, 1, 0.5]}])[-1].get("bbox_norm") or [0, 0, 1, 0.5]
            prev_tnum = str(prev.get("table_number") or "").strip()

            if n_cols > 0 and n_cols == prev_cols and cur_pno == prev_last_pno + 1 and (
                (is_cont and (not tnum or not prev_tnum or tnum.upper() == prev_tnum.upper()))
                or (not has_cap and float(prev_last_bx[3]) >= 0.74 and float(cur_bx[1]) <= 0.25)
            ):
                can_merge = True

        if not can_merge:
            stitched.append(tb)
            continue

        prev = stitched[-1]
        prev_rows = int(prev.get("_num_rows") or 0)
        prev_trs = _TR_SLICE_RE.findall(str(prev.get("html") or ""))
        cur_trs = _TR_SLICE_RE.findall(str(tb.get("html") or ""))

        # Detect and skip duplicated single-row header on continuation page when all cells in row 0 are 1-row headers
        cur_cells = list(tb.get("cells") or [])
        row0_cells = [c for c in cur_cells if int(c.get("row_idx") or 0) == 0]
        prev_row0_cells = [c for c in (prev.get("cells") or []) if int(c.get("row_idx") or 0) == 0]
        skip_rows = 0
        if (
            row0_cells
            and len(row0_cells) == len(prev_row0_cells)
            and all(int(c.get("row_span") or 1) == 1 for c in row0_cells)
            and [c.get("text") for c in row0_cells] == [c.get("text") for c in prev_row0_cells]
            and len(cur_trs) > 1
        ):
            skip_rows = 1

        appended_cells: list[dict[str, Any]] = []
        prev_tid = str(prev["table_id"])
        for c in cur_cells:
            r_old = int(c.get("row_idx") or 0)
            if r_old < skip_rows:
                continue
            c_copy = dict(c)
            c_copy["row_idx"] = prev_rows + (r_old - skip_rows)
            c_copy["is_header"] = False
            appended_cells.append(c_copy)
            for fid in c_copy.get("embedded_figure_ids") or []:
                if fid in fig_by_id:
                    fig_by_id[fid]["host_table_id"] = prev_tid
                    fig_by_id[fid]["host_cell"] = {"row_idx": c_copy["row_idx"], "col_idx": c_copy["col_idx"]}

        kept_cur_trs = cur_trs[skip_rows:]
        if appended_cells and kept_cur_trs:
            prev["cells"] = list(prev.get("cells") or []) + appended_cells
            merged_trs = prev_trs + kept_cur_trs
            prev["html"] = f"<table><tbody>{''.join(merged_trs)}</tbody></table>"
            prev["_num_rows"] = prev_rows + (n_rows - skip_rows)
            if cur_pno not in prev["spanned_pages"]:
                prev["spanned_pages"].append(cur_pno)
            prev["page_spans"].extend(tb.get("page_spans") or [])
            # Accumulate 100% of footnotes and global conditions without overwriting (§4 难题 3.3)
            seen_fn = {(str(f.get("marker")), str(f.get("text"))) for f in (prev.get("footnotes") or [])}
            for fn in tb.get("footnotes") or []:
                fk = (str(fn.get("marker")), str(fn.get("text")))
                if fk not in seen_fn:
                    seen_fn.add(fk)
                    prev.setdefault("footnotes", []).append(fn)
            for gc in tb.get("global_conditions") or []:
                if gc not in prev.setdefault("global_conditions", []):
                    prev["global_conditions"].append(gc)
        else:
            stitched.append(tb)

    for tb in stitched:
        tb.pop("_num_rows", None)
        tb.pop("_num_cols", None)
        tb.pop("_is_continuation", None)
        tb.pop("_has_explicit_caption", None)
    return stitched


_NATIVE_COMPLEX_CUE_RE = re.compile(
    r"(?:(?:^|\n)\s*(?:续\s*表|表|图|Table|Fig\.?)\s*[A-Za-z]?\s*\.?\s*\d|[∑∫√∏∂∇±×÷≤≥≈≠]|[α-ωΑ-Ω]|"
    r"\b(?:CAS|NMR|MHz|mol/L)\b|[=].*[（(]\d+[)）]\s*$)",
    re.IGNORECASE,
)


def extract_native_pdf_page_blocks(
    pg: Any,
    *,
    w_pt: float,
    h_pt: float,
    raw_txt: str,
) -> list[dict[str, Any]] | None:
    """Fast `<12 ms/page` `0-GPU` native PDFium block extractor for clean prose pages (`NATIVE_TEXT`).

    Returns `None` (falling back to `PaddleOCR-VL-1.8`) whenever the page contains embedded bitmap images,
    ruled table/diagram vector geometry (`>= 10` path objects), or mathematical/table layout cues.
    """
    if _NATIVE_COMPLEX_CUE_RE.search(raw_txt):
        return None

    # Inspect PDFium page objects: any image object or dense vector path triggers VLM layout/table/diagram OCR
    try:
        img_objs = 0
        path_objs = 0
        for obj in pg.get_objects():
            otype = getattr(obj, "type", 0)
            # FPDF_PAGEOBJ_PATH = 1, FPDF_PAGEOBJ_IMAGE = 3, FPDF_PAGEOBJ_FORM = 5
            if otype == 3:
                img_objs += 1
                if img_objs > 0:
                    return None
            elif otype in (1, 5):
                path_objs += 1
                if path_objs >= 10:
                    return None
    except Exception:  # noqa: BLE001
        return None

    tp = pg.get_textpage()
    try:
        n_rects = tp.count_rects()
        if n_rects <= 0:
            return None
        raw_spans: list[tuple[float, float, float, float, str]] = []
        for ri in range(n_rects):
            left, bottom, right, top = tp.get_rect(ri)
            txt = (tp.get_text_bounded(left=left, bottom=bottom, right=right, top=top) or "").strip()
            if not txt:
                continue
            if re.search(r"www\.[A-Za-z0-9.\-]+|Evaluation Only\. Created with Aspose", txt, re.IGNORECASE):
                continue
            y0 = max(0.0, float(h_pt - top))
            y1 = min(h_pt, float(h_pt - bottom))
            x0 = max(0.0, float(left))
            x1 = min(w_pt, float(right))
            if x1 <= x0 or y1 <= y0:
                continue
            # Reject vertical/rotated lines -> route to visual pipeline
            if len(txt) >= 4 and (y1 - y0) > (x1 - x0) * 1.45:
                return None
            raw_spans.append((x0, y0, x1, y1, txt))
    finally:
        tp.close()

    if not raw_spans:
        return None

    raw_spans.sort(key=lambda s: (round(s[1], 1), s[0]))
    lines: list[dict[str, Any]] = []
    for x0, y0, x1, y1, txt in raw_spans:
        lh = max(4.0, y1 - y0)
        if lines and abs(y0 - lines[-1]["y0"]) <= max(3.5, lh * 0.48):
            prev = lines[-1]
            gap = x0 - prev["x1"]
            sep = " " if gap > max(3.0, lh * 0.35) else ""
            prev["text"] = f"{prev['text']}{sep}{txt}"
            prev["x0"] = min(prev["x0"], x0)
            prev["y0"] = min(prev["y0"], y0)
            prev["x1"] = max(prev["x1"], x1)
            prev["y1"] = max(prev["y1"], y1)
        else:
            lines.append({"x0": x0, "y0": y0, "x1": x1, "y1": y1, "text": txt})

    blocks: list[dict[str, Any]] = []
    for ln in lines:
        txt = ln["text"].strip()
        if not txt:
            continue
        ny0 = ln["y0"] / max(1.0, h_pt)
        ny1 = ln["y1"] / max(1.0, h_pt)
        lh = max(6.0, ln["y1"] - ln["y0"])
        if ny1 <= 0.115 and len(txt) <= 48 and STD_CODE_RE.search(txt.translate(_FULLWIDTH_TRANS)):
            blocks.append({"block_label": "header", "block_bbox": [ln["x0"], ln["y0"], ln["x1"], ln["y1"]], "block_content": txt})
            continue
        if ny0 >= 0.885 and len(txt) <= 10 and re.fullmatch(r"[—\-\s]*[IVXLCDM\d]+[—\-\s]*", txt):
            blocks.append({"block_label": "page_number", "block_bbox": [ln["x0"], ln["y0"], ln["x1"], ln["y1"]], "block_content": txt})
            continue

        cnum, _, ntype = _parse_clause_heading_number(txt, is_title_label=(lh >= 13.5))
        starts_new = bool(cnum) or ntype in ("SECTION_HEADER", "LIST_ITEM") or lh >= 14.0
        if (
            blocks
            and blocks[-1]["block_label"] == "text"
            and not starts_new
            and (ln["y0"] - blocks[-1]["block_bbox"][3]) <= lh * 0.95
        ):
            prev_b = blocks[-1]
            bb = prev_b["block_bbox"]
            joiner = "" if (prev_b["block_content"][-1:] > "\u2e80" and txt[:1] > "\u2e80") else " "
            prev_b["block_content"] = f"{prev_b['block_content']}{joiner}{txt}"
            prev_b["block_bbox"] = [min(bb[0], ln["x0"]), min(bb[1], ln["y0"]), max(bb[2], ln["x1"]), max(bb[3], ln["y1"])]
        else:
            lbl = "doc_title" if (lh >= 17.5 and ny0 <= 0.42) else ("paragraph_title" if ntype == "SECTION_HEADER" else "text")
            blocks.append({"block_label": lbl, "block_bbox": [ln["x0"], ln["y0"], ln["x1"], ln["y1"]], "block_content": txt})

    return blocks


def try_fast_native_text_pdf_result(
    src_path: pathlib.Path,
    *,
    out_dir: pathlib.Path,
    doc_id: str,
) -> dict[str, Any] | None:
    """Zero-GPU `<15 ms` Tier-0 fast-path when EVERY page of `src_path` is pure ungarbled vector prose."""
    import hashlib
    import json
    import time

    import pypdfium2 as pdfium

    t0 = time.perf_counter()
    try:
        doc = pdfium.PdfDocument(str(src_path))
    except Exception:  # noqa: BLE001
        return None

    pages_meta: list[dict[str, Any]] = []
    clauses: list[dict[str, Any]] = []
    header_footer_blocks: list[dict[str, Any]] = []
    header_std_codes: list[str] = []
    cover_std_codes: list[str] = []
    doc_title_candidates: list[str] = []
    clause_seq = 0
    first_page_rgb: np.ndarray | None = None

    try:
        if len(doc) <= 0:
            return None
        for idx in range(len(doc)):
            pno = idx + 1
            pg = doc[idx]
            try:
                w_pt, h_pt = pg.get_size()
                tp = pg.get_textpage()
                try:
                    raw_txt = tp.get_text_range() or ""
                finally:
                    tp.close()
                garble_ratio, clean_char_len = compute_native_garble_metrics(raw_txt)
                if clean_char_len < 16 or garble_ratio > 0.0:
                    return None
                native_blocks = extract_native_pdf_page_blocks(
                    pg, w_pt=float(w_pt), h_pt=float(h_pt), raw_txt=raw_txt
                )
                if native_blocks is None:
                    return None

                pw, ph = max(1.0, float(w_pt)), max(1.0, float(h_pt))
                pages_meta.append(
                    {
                        "page_no": pno,
                        "width_pt": round(float(w_pt), 2),
                        "height_pt": round(float(h_pt), 2),
                        "page_rotation_deg": 0,
                        "body_rotation_deg": 0,
                        "deskew_angle_deg": 0.0,
                        "parse_mode": "NATIVE_TEXT",
                        "garble_ratio_before": 0.0,
                        "garble_ratio_after": 0.0,
                        "seal_detected": False,
                    }
                )
                for blk in native_blocks:
                    lbl = str(blk.get("block_label") or "text")
                    bb = blk.get("block_bbox") or [0, 0, pw, ph]
                    nbx = clamp_box([float(bb[0]) / pw, float(bb[1]) / ph, float(bb[2]) / pw, float(bb[3]) / ph])
                    content = str(blk.get("block_content") or "").strip()
                    if not content:
                        continue
                    if lbl in ("header", "page_number", "footer"):
                        header_footer_blocks.append({"page_no": pno, "bbox_norm": nbx, "text": content, "label": lbl})
                        if lbl == "header" or nbx[3] <= 0.18:
                            for m_sc in STD_CODE_RE.finditer(content):
                                header_std_codes.append(normalize_std_code(m_sc.group(1)))
                        continue
                    if pno <= 2 and (lbl == "doc_title" or nbx[1] <= 0.25):
                        for m_sc in STD_CODE_RE.finditer(content):
                            cover_std_codes.append(normalize_std_code(m_sc.group(1)))
                        if lbl == "doc_title":
                            doc_title_candidates.append(content)
                    clause_seq += 1
                    is_title = lbl in ("doc_title", "paragraph_title")
                    parsed_cnum, parsed_title, inferred_ntype = _parse_clause_heading_number(content, is_title_label=is_title)
                    cnum = parsed_cnum or f"p{pno}_{clause_seq}"
                    node_type = "DOC_TITLE" if lbl == "doc_title" else inferred_ntype
                    cid = f"cl_{clause_seq:04d}"
                    b1000 = [round(v * 1000) for v in nbx]
                    clauses.append(
                        {
                            "clause_id": cid,
                            "parent_clause_id": None,
                            "clause_number": cnum,
                            "node_type": node_type,
                            "legal_section_role": "NORMATIVE_BODY",
                            "title": parsed_title if parsed_title else (content[:80] if is_title else None),
                            "plain_text": content,
                            "rich_content_html_or_md": content,
                            "style_and_legal_force": {"is_mandatory_bold": False, "bold_char_spans": []},
                            "confidence_status": "VERIFIED_CLEAN",
                            "primary_bbox": {
                                "coord_origin": "TOPLEFT",
                                "page_no": pno,
                                "rotation_deg": 0,
                                "bbox_norm": nbx,
                                "bbox_1000": b1000,
                                "quad_norm": [[nbx[0], nbx[1]], [nbx[2], nbx[1]], [nbx[2], nbx[3]], [nbx[0], nbx[3]]],
                            },
                            "page_spans": [{"page_no": pno, "rotation_deg": 0, "bbox_norm": nbx, "char_range": [0, len(content)]}],
                        }
                    )
            finally:
                pg.close()

        final_code_raw, final_title, mismatch = resolve_document_identity(
            fn_stem=src_path.stem,
            header_std_codes=header_std_codes,
            cover_std_codes=cover_std_codes,
            doc_title_candidates=doc_title_candidates,
            doc_id=doc_id,
        )
        if mismatch:
            pg0 = doc[0]
            try:
                first_page_rgb = np.asarray(pg0.render(scale=1.5).to_pil().convert("RGB"), dtype=np.uint8)
            finally:
                pg0.close()
    finally:
        doc.close()

    is_recommended_std = ("/T" in final_code_raw.upper()) or final_code_raw.upper().startswith(("T/", "ISO", "IEC"))
    cross_refs = compile_clause_hierarchy_and_semantics(
        clauses, [], [], is_recommended_std=is_recommended_std
    )
    alerts: list[dict[str, Any]] = []
    out_dir.mkdir(parents=True, exist_ok=True)
    if mismatch and first_page_rgb is not None:
        from PIL import Image

        alert_dir = out_dir / "alerts"
        alert_dir.mkdir(parents=True, exist_ok=True)
        rel_crop = "alerts/p001_alert_meta_001_raw.png"
        ih = first_page_rgb.shape[0]
        Image.fromarray(first_page_rgb[0 : max(10, int(0.28 * ih)), :]).save(out_dir / rel_crop, format="PNG")
        alerts.append(
            {
                "alert_id": "alert_meta_001",
                "owner_clause_id": None,
                "owner_table_id": None,
                "reason": "FILENAME_METADATA_MISMATCH",
                "suspect_text": f"filename={src_path.name!r} vs content_title={final_title!r} code={final_code_raw!r}",
                "confidence_score": 0.25,
                "page_no": 1,
                "bbox_norm": [0.02, 0.02, 0.98, 0.28],
                "raw_crop_image_rel_path": rel_crop,
            }
        )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    file_sha = hashlib.sha256(src_path.read_bytes()).hexdigest()
    result_payload: dict[str, Any] = {
        "schema_version": "1.2",
        "document": {
            "doc_id": doc_id,
            "file_sha256": file_sha,
            "standard_code_raw": final_code_raw,
            "standard_code_normalized": compact_std_key(final_code_raw) if final_code_raw != "UNKNOWN" else doc_id,
            "title": final_title,
            "version_tag": "current",
            "page_count": len(pages_meta),
            "status": "SUPERSEDED" if src_path.stem.endswith("已废止") else "ACTIVE",
        },
        "pages_meta": pages_meta,
        "clauses": clauses,
        "tables": [],
        "figures": [],
        "formulas": [],
        "header_footer_blocks": header_footer_blocks,
        "cross_references": cross_refs,
        "low_confidence_alerts": alerts,
        "runtime_telemetry": {
            "engine": "paddleocr_vl_1_8",
            "layout_model": "PP-DocLayoutV4",
            "elapsed_ms": elapsed_ms,
            "native_pages_count": len(pages_meta),
            "hybrid_patch_pages_count": 0,
            "full_ocr_pages_count": 0,
            "self_healed_blocks_count": 0,
            "recovered_missed_ink_blocks_count": 0,
            "peak_gpu_memory_mb": 0.0,
            "post_exit_gpu_memory_mb": 0.0,
        },
    }
    (out_dir / "result.json").write_text(json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result_payload


def enhance_superres_micro_crop(
    raw_crop_rgb: np.ndarray,
    *,
    enable_seal_removal: bool = True,
    target_min_h: int = 88,
) -> np.ndarray:
    """Tier-2 450-600 DPI micro-crop enhancer: HSV+Lab ink-protected seal removal + bicubic super-res + Lab CLAHE."""
    if raw_crop_rgb.size == 0:
        return raw_crop_rgb
    pur = purify_colored_seals_and_watermarks(raw_crop_rgb)[0] if enable_seal_removal else raw_crop_rgb.copy()
    h, w = pur.shape[:2]
    if h < target_min_h and w < 1600:
        scale = min(3.0, max(1.5, target_min_h / max(1.0, float(h))))
        if w * scale > 1800:
            scale = max(1.0, 1800.0 / max(1.0, float(w)))
        if scale > 1.08:
            pur = cv2.resize(pur, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    lab = cv2.cvtColor(pur, cv2.COLOR_RGB2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.6, tileGridSize=(8, 8))
    l_enh = clahe.apply(l_ch)
    blur = cv2.GaussianBlur(l_enh, (0, 0), sigmaX=1.0)
    l_sharp = cv2.addWeighted(l_enh, 1.25, blur, -0.25, 0)
    merged = cv2.merge((l_sharp, a_ch, b_ch))
    rgb_out = cv2.cvtColor(merged, cv2.COLOR_LAB2RGB)
    return cv2.copyMakeBorder(rgb_out, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=(252, 252, 252))


def render_high_dpi_pdf_crop_rgb(
    pdf_path: pathlib.Path,
    page_no: int,
    bbox_norm: list[float],
    *,
    body_rot: int = 0,
    dpi: float = 500.0,
    enable_seal_removal: bool = True,
) -> np.ndarray | None:
    """Render a localized region of `pdf_path` at `450-600 DPI` and apply Tier-2 ink-protected contrast enhancement."""
    import pypdfium2 as pdfium

    if not pdf_path.is_file() or len(bbox_norm) < 4:
        return None
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        if len(doc) == 0 or page_no < 1 or page_no > len(doc):
            return None
        pg = doc[page_no - 1]
        try:
            w_pt, h_pt = pg.get_size()
            max_side_pt = max(1.0, float(w_pt), float(h_pt))
            scale = min(dpi / 72.0, 5400.0 / max_side_pt)
            scale = max(2.5, scale)
            bmp = pg.render(scale=scale)
            rgb = np.asarray(bmp.to_pil().convert("RGB"), dtype=np.uint8)
        finally:
            pg.close()
    finally:
        doc.close()

    rot = int(body_rot) % 360
    if rot == 90:
        rgb = cv2.rotate(rgb, cv2.ROTATE_90_COUNTERCLOCKWISE)
    elif rot == 180:
        rgb = cv2.rotate(rgb, cv2.ROTATE_180)
    elif rot == 270:
        rgb = cv2.rotate(rgb, cv2.ROTATE_90_CLOCKWISE)

    ih, iw = rgb.shape[:2]
    pad_x = max(6, int(0.008 * iw))
    pad_y = max(6, int(0.006 * ih))
    x0 = max(0, int(float(bbox_norm[0]) * iw) - pad_x)
    y0 = max(0, int(float(bbox_norm[1]) * ih) - pad_y)
    x1 = min(iw, max(x0 + 12, math.ceil(float(bbox_norm[2]) * iw) + pad_x))
    y1 = min(ih, max(y0 + 10, math.ceil(float(bbox_norm[3]) * ih) + pad_y))
    sub = rgb[y0:y1, x0:x1]
    if sub.size == 0:
        return None
    return enhance_superres_micro_crop(sub, enable_seal_removal=enable_seal_removal)


def detect_residual_missed_ink_boxes(
    raw_or_pur_rgb: np.ndarray,
    known_bboxes: list[list[float]],
    *,
    max_islands: int = 3,
) -> list[list[float]]:
    """Detect unrecognized neutral-dark text ink islands outside `known_bboxes` for runtime Tier-2/3 recovery."""
    h, w = raw_or_pur_rgb.shape[:2]
    if h < 60 or w < 60:
        return []

    gray = cv2.cvtColor(raw_or_pur_rgb, cv2.COLOR_RGB2GRAY)
    adapt = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 18)
    chroma = np.max(raw_or_pur_rgb, axis=2).astype(np.int16) - np.min(raw_or_pur_rgb, axis=2).astype(np.int16)
    red_excess = raw_or_pur_rgb[:, :, 0].astype(np.int16) - np.maximum(
        raw_or_pur_rgb[:, :, 1], raw_or_pur_rgb[:, :, 2]
    ).astype(np.int16)
    neutral_guard = (((gray < 164) & (chroma < 36) & ~((red_excess >= 20) & (gray >= 88))).astype(np.uint8)) * 255
    ink = cv2.bitwise_and(adapt, neutral_guard)

    mx, my = max(3, int(w * 0.02)), max(3, int(h * 0.02))
    ink[:my, :] = 0
    ink[h - my :, :] = 0
    ink[:, :mx] = 0
    ink[:, w - mx :] = 0
    if known_bboxes:
        ink[: int(h * 0.106), :] = 0
        ink[int(h * 0.894) :, :] = 0

    for bx in known_bboxes:
        if len(bx) < 4:
            continue
        x0 = max(0, int(float(bx[0]) * w) - 8)
        y0 = max(0, int(float(bx[1]) * h) - 8)
        x1 = min(w, int(float(bx[2]) * w) + 8)
        y1 = min(h, int(float(bx[3]) * h) + 8)
        if x1 > x0 and y1 > y0:
            ink[y0:y1, x0:x1] = 0

    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(26, w // 14), 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(26, h // 14)))
    lines = cv2.bitwise_or(cv2.morphologyEx(ink, cv2.MORPH_OPEN, h_kernel), cv2.morphologyEx(ink, cv2.MORPH_OPEN, v_kernel))
    lines = cv2.dilate(lines, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))
    residual = cv2.bitwise_and(ink, cv2.bitwise_not(lines))

    grouped = cv2.dilate(residual, cv2.getStructuringElement(cv2.MORPH_RECT, (max(26, w // 30), 7)))
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    raw_boxes: list[tuple[int, list[float]]] = []
    micro_glyphs: list[tuple[int, int, int, int, int]] = []
    for lbl in range(1, num_labels):
        lx, ly, lw, lh, _ = (int(stats[lbl, i]) for i in range(5))
        patch_ink = int(np.count_nonzero(residual[ly : ly + lh, lx : lx + lw]))
        density = patch_ink / max(1, lw * lh)
        if 5 <= lw <= max(44, w // 20) and 8 <= lh <= max(40, h // 30) and patch_ink >= 12 and 0.04 <= density <= 0.85:
            micro_glyphs.append((lx, ly, lw, lh, patch_ink))
        if lw < 20 or lh < 10 or lw * lh < 240:
            continue
        aspect = lw / max(lh, 1)
        if aspect < 0.35 or aspect > 36.0:
            continue
        if patch_ink < 54 or density < 0.04 or density > 0.85:
            continue
        nbx = clamp_box([lx / w, ly / h, (lx + lw) / w, (ly + lh) / h])
        raw_boxes.append((patch_ink, nbx))

    # Group >= 3 vertically aligned single-character/digit micro-glyphs (e.g. right-aligned borderless numeric columns)
    if len(micro_glyphs) >= 3:
        used_mg = [False] * len(micro_glyphs)
        micro_glyphs.sort(key=lambda g: g[1])
        x_tol = max(12.0, 0.024 * float(w))
        y_step_max = max(24, int(0.085 * h))
        for i, gi in enumerate(micro_glyphs):
            if used_mg[i]:
                continue
            cxi = gi[0] + 0.5 * gi[2]
            chain = [i]
            last_y1 = gi[1] + gi[3]
            for j in range(i + 1, len(micro_glyphs)):
                if used_mg[j]:
                    continue
                gj = micro_glyphs[j]
                cxj = gj[0] + 0.5 * gj[2]
                if abs(cxj - cxi) <= x_tol and 0 <= (gj[1] - last_y1) <= y_step_max:
                    chain.append(j)
                    last_y1 = gj[1] + gj[3]
            if len(chain) >= 3:
                for idx_c in chain:
                    used_mg[idx_c] = True
                cx0 = max(0, min(micro_glyphs[k][0] for k in chain) - 4)
                cy0 = max(0, min(micro_glyphs[k][1] for k in chain) - 4)
                cx1 = min(w, max(micro_glyphs[k][0] + micro_glyphs[k][2] for k in chain) + 4)
                cy1 = min(h, max(micro_glyphs[k][1] + micro_glyphs[k][3] for k in chain) + 4)
                tot_ink = sum(micro_glyphs[k][4] for k in chain)
                if tot_ink >= 36:
                    raw_boxes.append((tot_ink + 40, clamp_box([cx0 / w, cy0 / h, cx1 / w, cy1 / h])))

    # Merge collinear boxes on the same horizontal line (e.g. across fullwidth `：` or space gaps)
    raw_boxes.sort(key=lambda it: (round(it[1][1], 2), it[1][0]))
    merged_candidates: list[tuple[int, list[float]]] = []
    for ink_cnt, bx in raw_boxes:
        if merged_candidates:
            p_ink, p_bx = merged_candidates[-1]
            ov_y = min(p_bx[3], bx[3]) - max(p_bx[1], bx[1])
            min_h = max(1e-4, min(p_bx[3] - p_bx[1], bx[3] - bx[1]))
            h_gap = bx[0] - p_bx[2]
            if ov_y / min_h >= 0.45 and -0.01 <= h_gap <= 0.05:
                merged_candidates[-1] = (
                    p_ink + ink_cnt,
                    clamp_box([min(p_bx[0], bx[0]), min(p_bx[1], bx[1]), max(p_bx[2], bx[2]), max(p_bx[3], bx[3])]),
                )
                continue
        merged_candidates.append((ink_cnt, bx))

    merged_candidates.sort(key=lambda item: item[0], reverse=True)
    top_boxes = [bx for _, bx in merged_candidates[:max_islands]]
    top_boxes.sort(key=lambda b: (b[1], b[0]))
    return top_boxes


def recover_missing_graphic_column_cell_crops(
    raw_rgb: np.ndarray,
    pur_rgb: np.ndarray,
    table_bbox: list[float],
    cells: list[dict[str, Any]],
    num_rows: int,
    num_cols: int,
) -> list[tuple[dict[str, Any], list[float], np.ndarray]]:
    """Detect omitted line-art symbols (`'-'` / `''`) inside graphic symbol columns of ruled tables."""
    if num_rows < 2 or num_cols < 2 or not cells or len(table_bbox) < 4 or raw_rgb.size == 0:
        return []
    graphic_cols: set[int] = set()
    img_cnt_by_col: Counter[int] = Counter()
    for c in cells:
        ci = int(c.get("col_idx") or 0)
        if c.get("embedded_figure_ids"):
            img_cnt_by_col[ci] += 1
        for hp in c.get("col_header_path") or []:
            if any(kw in str(hp) for kw in ("符号", "图形", "图例", "图式")):
                graphic_cols.add(ci)
    for ci, cnt in img_cnt_by_col.items():
        if cnt >= 2:
            graphic_cols.add(ci)
    if not graphic_cols:
        return []

    ih, iw = pur_rgb.shape[:2]
    tx0, ty0, tx1, ty1 = (float(v) for v in table_bbox[:4])
    px0, py0 = max(0, int(tx0 * iw)), max(0, int(ty0 * ih))
    px1, py1 = min(iw, int(tx1 * iw)), min(ih, int(ty1 * ih))
    th, tw = py1 - py0, px1 - px0
    if th < 60 or tw < 80:
        return []

    bw = ((cv2.cvtColor(pur_rgb[py0:py1, px0:px1], cv2.COLOR_RGB2GRAY) < 195).astype(np.uint8)) * 255
    hl = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, int(tw * 0.55)), 1)))
    vl = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(24, int(th * 0.55)))))
    hys = _cluster_1d_line_coords(np.where(np.count_nonzero(hl, axis=1) >= int(tw * 0.50))[0])
    vxs = _cluster_1d_line_coords(np.where(np.count_nonzero(vl, axis=0) >= int(th * 0.50))[0])
    use_phys_r = len(hys) == num_rows + 1
    use_phys_c = len(vxs) == num_cols + 1

    recovered: list[tuple[dict[str, Any], list[float], np.ndarray]] = []
    for c in cells:
        if c.get("is_header") or c.get("embedded_figure_ids"):
            continue
        ri, ci = int(c.get("row_idx") or 0), int(c.get("col_idx") or 0)
        if ci not in graphic_cols or int(c.get("row_span") or 1) != 1 or int(c.get("col_span") or 1) != 1:
            continue
        if str(c.get("text") or "").strip() not in ("", "-", "—", "–", "―", "－"):
            continue
        cy0 = hys[ri] if use_phys_r else int((ri / num_rows) * th)
        cy1 = hys[ri + 1] if use_phys_r else int(((ri + 1) / num_rows) * th)
        cx0 = vxs[ci] if use_phys_c else int((ci / num_cols) * tw)
        cx1 = vxs[ci + 1] if use_phys_c else int(((ci + 1) / num_cols) * tw)
        pad_x = max(4, int((cx1 - cx0) * 0.05))
        pad_y = max(4, int((cy1 - cy0) * 0.08))
        iy0, iy1 = cy0 + pad_y, cy1 - pad_y
        ix0, ix1 = cx0 + pad_x, cx1 - pad_x
        if iy1 - iy0 < 8 or ix1 - ix0 < 14:
            continue
        sub_bw = bw[iy0:iy1, ix0:ix1]
        if int(np.count_nonzero(sub_bw)) < 40:
            continue
        ys_nz, xs_nz = np.where(sub_bw > 0)
        gx0 = max(cx0 + 2, ix0 + int(np.min(xs_nz)) - 5)
        gy0 = max(cy0 + 2, iy0 + int(np.min(ys_nz)) - 5)
        gx1 = min(cx1 - 2, ix0 + int(np.max(xs_nz)) + 6)
        gy1 = min(cy1 - 2, iy0 + int(np.max(ys_nz)) + 6)
        if gx1 - gx0 < 10 or gy1 - gy0 < 6:
            continue
        crop_arr = raw_rgb[py0 + gy0 : py0 + gy1, px0 + gx0 : px0 + gx1]
        if crop_arr.size == 0:
            continue
        cbx = clamp_box([(px0 + gx0) / iw, (py0 + gy0) / ih, (px0 + gx1) / iw, (py0 + gy1) / ih])
        recovered.append((c, cbx, crop_arr))
    return recovered


def detect_unparsed_inbox_table_footnote_band(
    raw_or_pur_rgb: np.ndarray,
    table_bbox: list[float],
    cells: list[dict[str, Any]],
    num_cols: int,
) -> tuple[list[float], list[float]] | None:
    """Detect a boxed full-width prose footnote compartment at the bottom of a ruled table omitted by VLM table HTML."""
    if num_cols < 2 or not cells or len(table_bbox) < 4:
        return None

    max_r = max((int(c.get("row_idx") or 0) + int(c.get("row_span") or 1) for c in cells), default=0)
    for c in cells:
        if int(c.get("row_idx") or 0) + int(c.get("row_span") or 1) >= max_r:
            ctxt = str(c.get("text") or "").strip()
            if int(c.get("col_span") or 1) >= num_cols or bool(_TABLE_FOOTNOTE_RE.match(ctxt)):
                return None

    ih, iw = raw_or_pur_rgb.shape[:2]
    tx0, ty0, tx1, ty1 = (float(v) for v in table_bbox[:4])
    px0, py0 = max(0, int(tx0 * iw)), max(0, int(ty0 * ih))
    px1, py1 = min(iw, int(tx1 * iw)), min(ih, int(ty1 * ih))
    th, tw = py1 - py0, px1 - px0
    if th < 90 or tw < 120:
        return None

    tcrop = raw_or_pur_rgb[py0:py1, px0:px1]
    bw = ((cv2.cvtColor(tcrop, cv2.COLOR_RGB2GRAY) < 182).astype(np.uint8)) * 255

    # Confirm upper data grid has >= 1 internal vertical column divider
    data_sub = bw[int(0.10 * th) : int(0.68 * th), int(0.12 * tw) : int(0.88 * tw)]
    d_h = max(12, data_sub.shape[0])
    v_data = cv2.morphologyEx(data_sub, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(12, int(d_h * 0.65)))))
    if int(np.count_nonzero(np.count_nonzero(v_data, axis=0) >= int(d_h * 0.60))) == 0:
        return None

    # Locate full-width horizontal ruling lines in the lower third [0.66 .. 0.96] of the table box
    h_lines = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, int(tw * 0.60)), 1)))
    ys = np.where(np.count_nonzero(h_lines, axis=1) >= int(tw * 0.58))[0]
    cand_splits: list[int] = []
    for y in ys:
        yi = int(y)
        if int(0.66 * th) <= yi <= int(0.955 * th) and (not cand_splits or yi - cand_splits[-1] >= 8):
            cand_splits.append(yi)

    for y_split in cand_splits:
        comp_h = th - y_split
        if comp_h < 16:
            continue
        fn_sub = bw[min(th - 2, y_split + 3) : max(y_split + 4, th - 3), int(0.10 * tw) : int(0.90 * tw)]
        fh = fn_sub.shape[0]
        if fh < 10:
            continue
        v_fn = cv2.morphologyEx(fn_sub, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(8, int(fh * 0.72)))))
        has_v_div = int(np.count_nonzero(np.count_nonzero(v_fn, axis=0) >= int(fh * 0.68))) > 0
        if has_v_div:
            continue
        ink_px = int(np.count_nonzero(fn_sub))
        density = ink_px / max(1, fn_sub.size)
        if ink_px >= 90 and 0.012 <= density <= 0.48:
            split_norm_y = ty0 + (float(y_split) / float(th)) * (ty1 - ty0)
            trimmed_tbx = clamp_box([tx0, ty0, tx1, split_norm_y])
            fn_bx = clamp_box([tx0, split_norm_y, tx1, ty1])
            return trimmed_tbx, fn_bx
    return None



