# SPDX-License-Identifier: MIT
"""True Editable Word (`.docx`) 1:1 High-Overlap Reconstructor & Headless LibreOffice PDF Renderer.

Reconstructs scanned/parsed PDFs into 100% genuine editable OpenXML `.docx` documents:
- Exact per-page physical dimensions (`<w:pgSz>`) with 1:1 page parity
- Positioned editable Word paragraphs (`<w:framePr>`) with calibrated fonts & sizes
- Positioned native editable Word tables (`<w:tbl>` + `<w:tblpPr>`) preserving `rowspan`/`colspan`
- Native editable Office Math equations (`<m:oMath>`) converted from LaTeX
- Anchored lossless crops (`<wp:anchor>`) ONLY for genuine figures/illustrations/stamps
- ZERO raw PDF passthrough and ZERO full-page screenshot backgrounds!
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from typing import Any

import docx
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Emu, Pt

from .runtime_flags import CREATE_NO_WINDOW_FLAG

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

_DEFAULT_SOFFICE_CANDIDATES = (
    pathlib.Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
    pathlib.Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
)

_LATEX_SYMBOL_MAP: dict[str, str] = {
    r"\times": "×",
    r"\div": "÷",
    r"\pm": "±",
    r"\mp": "∓",
    r"\cdot": "·",
    r"\ast": "∗",
    r"\star": "★",
    r"\le": "≤",
    r"\leq": "≤",
    r"\leqslant": "≤",
    r"\ge": "≥",
    r"\geq": "≥",
    r"\geqslant": "≥",
    r"\neq": "≠",
    r"\ne": "≠",
    r"\approx": "≈",
    r"\equiv": "≡",
    r"\sim": "∼",
    r"\simeq": "≃",
    r"\cong": "≅",
    r"\propto": "∝",
    r"\infty": "∞",
    r"\sum": "∑",
    r"\prod": "∏",
    r"\int": "∫",
    r"\oint": "∮",
    r"\partial": "∂",
    r"\nabla": "∇",
    r"\rightarrow": "→",
    r"\to": "→",
    r"\leftarrow": "←",
    r"\leftrightarrow": "↔",
    r"\Rightarrow": "⇒",
    r"\Leftarrow": "⇐",
    r"\Leftrightarrow": "⇔",
    r"\rightleftharpoons": "⇌",
    r"\uparrow": "↑",
    r"\downarrow": "↓",
    r"\degree": "°",
    r"\circ": "°",
    r"\dots": "…",
    r"\ldots": "…",
    r"\cdots": "⋯",
    r"\vdots": "⋮",
    r"\ddots": "⋱",
    r"\in": "∈",
    r"\notin": "∉",
    r"\subset": "⊂",
    r"\subseteq": "⊆",
    r"\cup": "∪",
    r"\cap": "∩",
    r"\forall": "∀",
    r"\exists": "∃",
    r"\angle": "∠",
    r"\perp": "⊥",
    r"\parallel": "∥",
    r"\triangle": "△",
    r"\alpha": "α",
    r"\beta": "β",
    r"\gamma": "γ",
    r"\delta": "δ",
    r"\epsilon": "ε",
    r"\varepsilon": "ε",
    r"\zeta": "ζ",
    r"\eta": "η",
    r"\theta": "θ",
    r"\vartheta": "ϑ",
    r"\iota": "ι",
    r"\kappa": "κ",
    r"\lambda": "λ",
    r"\mu": "μ",
    r"\nu": "ν",
    r"\xi": "ξ",
    r"\pi": "π",
    r"\rho": "ρ",
    r"\varrho": "ϱ",
    r"\sigma": "σ",
    r"\tau": "τ",
    r"\upsilon": "υ",
    r"\phi": "φ",
    r"\varphi": "φ",
    r"\chi": "χ",
    r"\psi": "ψ",
    r"\omega": "ω",
    r"\Gamma": "Γ",
    r"\Delta": "Δ",
    r"\Theta": "Θ",
    r"\Lambda": "Λ",
    r"\Xi": "Ξ",
    r"\Pi": "Π",
    r"\Sigma": "Σ",
    r"\Phi": "Φ",
    r"\Psi": "Ψ",
    r"\Omega": "Ω",
    r"\%": "%",
    r"\_": "_",
    r"\{": "{",
    r"\}": "}",
    r"\#": "#",
    r"\&": "&",
}

_INLINE_MATH_RE = re.compile(r"\$\$(.+?)\$\$|\$(.+?)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]", re.DOTALL)
_NEEDS_2D_OMML_RE = re.compile(
    r"\\(?:d?t?frac|sqrt|sum|prod|int|oint|lim|matrix|pmatrix|bmatrix|cases|binom|overset|underset)\b"
)
_EQ_TAG_RE = re.compile(r"\\tag\{([^}]+)\}")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_BARE_LT_TABLE_RE = re.compile(
    r"<(?!(?:/?\s*(?:table|thead|tbody|tfoot|tr|td|th|br|sup|sub|img|p|div|span|b|i|strong|em)\b))",
    re.IGNORECASE,
)


def resolve_soffice_executable() -> pathlib.Path | None:
    """Resolve LibreOffice `soffice.exe` path on Windows/POSIX."""
    env_p = os.environ.get("COMPLIANCE_RAG_SOFFICE_EXE", "").strip()
    if env_p:
        cand = pathlib.Path(env_p)
        if cand.is_file():
            return cand.resolve()
    which_p = shutil.which("soffice")
    if which_p:
        return pathlib.Path(which_p).resolve()
    for cand in _DEFAULT_SOFFICE_CANDIDATES:
        if cand.is_file():
            return cand.resolve()
    return None


def _m_el(tag: str) -> Any:
    return OxmlElement(f"m:{tag}")


def _make_omml_run(text: str, *, font_pt: float = 10.5, italic: bool = False) -> Any:
    r = _m_el("r")
    if not italic:
        m_rpr = _m_el("rPr")
        sty = _m_el("sty")
        sty.set(f"{{{M_NS}}}val", "p")
        m_rpr.append(sty)
        r.append(m_rpr)
    w_rpr = OxmlElement("w:rPr")
    rfonts = OxmlElement("w:rFonts")
    rfonts.set(qn("w:ascii"), "Cambria Math")
    rfonts.set(qn("w:hAnsi"), "Cambria Math")
    rfonts.set(qn("w:eastAsia"), "SimSun")
    w_rpr.append(rfonts)
    sz_val = str(max(12, min(44, round(font_pt * 2))))
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), sz_val)
    w_rpr.append(sz)
    szcs = OxmlElement("w:szCs")
    szcs.set(qn("w:val"), sz_val)
    w_rpr.append(szcs)
    r.append(w_rpr)
    t = _m_el("t")
    t.text = text
    r.append(t)
    return r


def _consume_group(src: str, pos: int) -> tuple[str, int]:
    """Read a `{...}` braced group or a single token starting at `pos`."""
    n = len(src)
    while pos < n and src[pos].isspace():
        pos += 1
    if pos >= n:
        return "", pos
    if src[pos] == "{":
        depth = 0
        start = pos + 1
        i = pos
        while i < n:
            ch = src[i]
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return src[start:i], i + 1
            i += 1
        return src[start:], n
    if src[pos] == "\\":
        j = pos + 1
        if j < n and src[j].isalpha():
            while j < n and src[j].isalpha():
                j += 1
        elif j < n:
            j += 1
        return src[pos:j], j
    return src[pos], pos + 1


def _preprocess_latex(raw: str) -> str:
    s = raw.strip()
    if (
        (s.startswith("$$") and s.endswith("$$") and len(s) >= 4)
        or (s.startswith(r"\[") and s.endswith(r"\]") and len(s) >= 4)
        or (s.startswith(r"\(") and s.endswith(r"\)") and len(s) >= 4)
    ):
        s = s[2:-2].strip()
    elif s.startswith("$") and s.endswith("$") and len(s) >= 2:
        s = s[1:-1].strip()
    s = _EQ_TAG_RE.sub(lambda m: f"   ({m.group(1)})", s)
    # Strip display formatting macros that have no OMML structural need
    for noise in (
        r"\displaystyle",
        r"\textstyle",
        r"\scriptstyle",
        r"\left",
        r"\right",
        r"\big",
        r"\Big",
        r"\bigg",
        r"\Bigg",
        r"\limits",
        r"\nolimits",
    ):
        s = s.replace(noise, " ")
    s = re.sub(r"\\(?:quad|qquad|,|;|:|!)\b", " ", s)
    s = s.replace(r"\,", " ").replace(r"\;", " ").replace(r"\!", "")
    # Expand \ce{H2O} -> H_{2}O simple chemical subscripts
    def _ce_repl(m: re.Match[str]) -> str:
        inner = m.group(1)
        return re.sub(r"([A-Za-z)\]])(\d+)", r"\1_{\2}", inner)

    s = re.sub(r"\\ce\{([^{}]+)\}", _ce_repl, s)
    # Unwrap \mathrm{...}, \text{...}, \mathbf{...}, \mathbb{...}, \mathcal{...}, \operatorname*{...}
    for _ in range(3):
        s_new = re.sub(
            r"\\(?:mathrm|text|textrm|textbf|mathbf|mathit|textit|mathsf|mathbb|mathcal|mathscr|mathfrak|operatorname|rm)\*?\{([^{}]*)\}",
            r"\1",
            s,
        )
        if s_new == s:
            break
        s = s_new
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _parse_latex_nodes(src: str, *, font_pt: float, inline: bool = False) -> list[Any]:
    """Parse preprocessed LaTeX string into a list of OMML XML child elements."""
    nodes: list[Any] = []
    pos = 0
    n = len(src)

    def _attach_scripts(base_el: Any, cur_pos: int) -> tuple[Any, int]:
        sub_txt: str | None = None
        sup_txt: str | None = None
        p = cur_pos
        for _ in range(2):
            while p < n and src[p].isspace():
                p += 1
            if p < n and src[p] == "_" and sub_txt is None:
                sub_txt, p = _consume_group(src, p + 1)
            elif p < n and src[p] == "^" and sup_txt is None:
                sup_txt, p = _consume_group(src, p + 1)
            else:
                break
        if sub_txt is None and sup_txt is None:
            return base_el, cur_pos
        sub_font = max(7.0, font_pt * 0.78)
        if sub_txt is None:
            wrap = _m_el("sSup")
            e = _m_el("e")
            e.append(base_el)
            sup_el = _m_el("sup")
            for ch_n in _parse_latex_nodes(sup_txt or "", font_pt=sub_font, inline=inline):
                sup_el.append(ch_n)
            wrap.extend([e, sup_el])
            return wrap, p
        if sup_txt is None:
            wrap = _m_el("sSub")
            e = _m_el("e")
            e.append(base_el)
            sub_el = _m_el("sub")
            for ch_n in _parse_latex_nodes(sub_txt, font_pt=sub_font, inline=inline):
                sub_el.append(ch_n)
            wrap.extend([e, sub_el])
            return wrap, p
        wrap = _m_el("sSubSup")
        e = _m_el("e")
        e.append(base_el)
        sub_el = _m_el("sub")
        for ch_n in _parse_latex_nodes(sub_txt, font_pt=sub_font, inline=inline):
            sub_el.append(ch_n)
        sup_el = _m_el("sup")
        for ch_n in _parse_latex_nodes(sup_txt, font_pt=sub_font, inline=inline):
            sup_el.append(ch_n)
        wrap.extend([e, sub_el, sup_el])
        return wrap, p

    while pos < n:
        ch = src[pos]
        if ch.isspace():
            pos += 1
            continue
        if ch == "\\":
            j = pos + 1
            if j < n and src[j].isalpha():
                while j < n and src[j].isalpha():
                    j += 1
            elif j < n:
                j += 1
            cmd = src[pos:j]
            pos = j
            if cmd in (r"\frac", r"\dfrac", r"\tfrac"):
                num_s, pos = _consume_group(src, pos)
                den_s, pos = _consume_group(src, pos)
                if inline and cmd != r"\dfrac":
                    wrap_num = len(num_s.strip()) > 2 and any(op in num_s for op in ("+", "-"))
                    wrap_den = len(den_s.strip()) > 2 and any(op in den_s for op in ("+", "-"))
                    if wrap_num:
                        nodes.append(_make_omml_run("(", font_pt=font_pt))
                    nodes.extend(_parse_latex_nodes(num_s, font_pt=font_pt, inline=True) or [_make_omml_run("1", font_pt=font_pt)])
                    if wrap_num:
                        nodes.append(_make_omml_run(")", font_pt=font_pt))
                    nodes.append(_make_omml_run("/", font_pt=font_pt))
                    if wrap_den:
                        nodes.append(_make_omml_run("(", font_pt=font_pt))
                    den_nodes = _parse_latex_nodes(den_s, font_pt=font_pt, inline=True) or [_make_omml_run("1", font_pt=font_pt)]
                    nodes.extend(den_nodes)
                    if wrap_den:
                        nodes.append(_make_omml_run(")", font_pt=font_pt))
                    if nodes:
                        last_n = nodes.pop()
                        el, pos = _attach_scripts(last_n, pos)
                        nodes.append(el)
                    continue
                f_el = _m_el("f")
                num_el = _m_el("num")
                for c in _parse_latex_nodes(num_s, font_pt=max(7.5, font_pt * 0.92)) or [_make_omml_run(" ", font_pt=font_pt)]:
                    num_el.append(c)
                den_el = _m_el("den")
                for c in _parse_latex_nodes(den_s, font_pt=max(7.5, font_pt * 0.92)) or [_make_omml_run(" ", font_pt=font_pt)]:
                    den_el.append(c)
                f_el.extend([num_el, den_el])
                el, pos = _attach_scripts(f_el, pos)
                nodes.append(el)
                continue
            if cmd == r"\sqrt":
                deg_s: str | None = None
                while pos < n and src[pos].isspace():
                    pos += 1
                if pos < n and src[pos] == "[":
                    end_b = src.find("]", pos + 1)
                    if end_b != -1:
                        deg_s = src[pos + 1 : end_b]
                        pos = end_b + 1
                arg_s, pos = _consume_group(src, pos)
                rad_el = _m_el("rad")
                rad_pr = _m_el("radPr")
                if deg_s is None:
                    dh = _m_el("degHide")
                    dh.set(f"{{{M_NS}}}val", "1")
                    rad_pr.append(dh)
                rad_el.append(rad_pr)
                deg_el = _m_el("deg")
                if deg_s:
                    for c in _parse_latex_nodes(deg_s, font_pt=max(7.0, font_pt * 0.75)):
                        deg_el.append(c)
                e_el = _m_el("e")
                for c in _parse_latex_nodes(arg_s, font_pt=font_pt) or [_make_omml_run(" ", font_pt=font_pt)]:
                    e_el.append(c)
                rad_el.extend([deg_el, e_el])
                el, pos = _attach_scripts(rad_el, pos)
                nodes.append(el)
                continue
            sym = _LATEX_SYMBOL_MAP.get(cmd)
            if sym is not None:
                run = _make_omml_run(sym, font_pt=font_pt, italic=False)
                el, pos = _attach_scripts(run, pos)
                nodes.append(el)
                continue
            # Unknown command: if followed by braced arg, render inner text cleanly
            if pos < n and src[pos] == "{":
                inner, pos = _consume_group(src, pos)
                nodes.extend(_parse_latex_nodes(inner, font_pt=font_pt))
            else:
                txt_cmd = cmd.lstrip("\\")
                if txt_cmd:
                    run = _make_omml_run(txt_cmd, font_pt=font_pt, italic=False)
                    el, pos = _attach_scripts(run, pos)
                    nodes.append(el)
            continue

        if ch == "{":
            grp, pos = _consume_group(src, pos)
            sub_nodes = _parse_latex_nodes(grp, font_pt=font_pt)
            if len(sub_nodes) == 1:
                el, pos = _attach_scripts(sub_nodes[0], pos)
                nodes.append(el)
            else:
                nodes.extend(sub_nodes)
            continue

        if ch in ("_", "^"):
            # Orphan script without explicit base: attach to previous node if available
            if nodes:
                prev = nodes.pop()
                el, pos = _attach_scripts(prev, pos)
                nodes.append(el)
            else:
                pos += 1
            continue

        # Ordinary character (letter, digit, operator, punctuation)
        is_var = ch.isascii() and ch.isalpha()
        run = _make_omml_run(ch, font_pt=font_pt, italic=is_var)
        pos += 1
        el, pos = _attach_scripts(run, pos)
        nodes.append(el)

    return nodes


def latex_to_omml_element(latex_str: str, *, font_pt: float = 10.5, inline: bool = False) -> Any:
    """Convert a LaTeX math expression into a native Word `<m:oMath>` XML element."""
    cleaned = _preprocess_latex(latex_str)
    omath = _m_el("oMath")
    children = _parse_latex_nodes(cleaned, font_pt=font_pt, inline=inline) if cleaned else []
    if not children:
        children = [_make_omml_run(cleaned or latex_str.strip(), font_pt=font_pt)]
    for ch in children:
        omath.append(ch)
    return omath


class _HtmlTableParser(HTMLParser):
    """Lightweight stdlib HTML `<table>` parser preserving `rowspan`, `colspan`, and `<th>` flags."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[dict[str, Any]]] = []
        self._in_tr = False
        self._in_cell = False
        self._cur_row: list[dict[str, Any]] = []
        self._cur_cell: dict[str, Any] | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "tr":
            self._in_tr = True
            self._cur_row = []
        elif t in ("td", "th") and self._in_tr:
            self._in_cell = True
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            try:
                rs = max(1, int(attr_map.get("rowspan") or "1"))
            except ValueError:
                rs = 1
            try:
                cs = max(1, int(attr_map.get("colspan") or "1"))
            except ValueError:
                cs = 1
            self._cur_cell = {"rowspan": rs, "colspan": cs, "is_header": t == "th", "text": "", "images": []}
            self._buf = []
        elif t == "img" and self._in_cell and self._cur_cell is not None:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            src = attr_map.get("src", "").strip()
            if src:
                self._cur_cell["images"].append(src)
        elif t == "br" and self._in_cell:
            self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th") and self._in_cell and self._cur_cell is not None:
            self._cur_cell["text"] = re.sub(r"[ \t]+", " ", "".join(self._buf)).strip()
            self._cur_row.append(self._cur_cell)
            self._cur_cell = None
            self._in_cell = False
            self._buf = []
        elif t == "tr" and self._in_tr:
            if self._cur_row:
                self.rows.append(self._cur_row)
            self._cur_row = []
            self._in_tr = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._buf.append(data)


def parse_html_table_to_grid(html_str: str) -> tuple[int, int, list[dict[str, Any]]]:
    """Parse HTML `<table>` into `(num_rows, num_cols, placed_cells)` with exact grid coordinates."""
    parser = _HtmlTableParser()
    parser.feed(_BARE_LT_TABLE_RE.sub("&lt;", html_str or ""))
    if not parser.rows:
        return 0, 0, []

    occupied: dict[tuple[int, int], bool] = {}
    placed: list[dict[str, Any]] = []
    max_cols = 0

    for r_idx, row in enumerate(parser.rows):
        c_idx = 0
        for cell in row:
            while occupied.get((r_idx, c_idx), False):
                c_idx += 1
            rs = max(1, int(cell["rowspan"]))
            cs = max(1, int(cell["colspan"]))
            for dr in range(rs):
                for dc in range(cs):
                    occupied[(r_idx + dr, c_idx + dc)] = True
            placed.append(
                {
                    "row_idx": r_idx,
                    "col_idx": c_idx,
                    "row_span": rs,
                    "col_span": cs,
                    "is_header": bool(cell["is_header"]) or (r_idx == 0),
                    "text": str(cell["text"]),
                    "images": list(cell.get("images") or []),
                }
            )
            c_idx += cs
            max_cols = max(max_cols, c_idx)

    num_rows = max((p["row_idx"] + p["row_span"] for p in placed), default=0)
    return num_rows, max_cols, placed


def _set_run_font(
    run: Any,
    *,
    font_pt: float,
    east_asia: str = "SimSun",
    ascii_font: str = "Times New Roman",
    bold: bool = False,
    italic: bool = False,
    vert_align: str | None = None,
    color_hex: str | None = None,
) -> None:
    run.font.size = Pt(round(max(5.5, min(26.0, font_pt)), 1))
    run.bold = bold
    if italic:
        run.italic = True
    rpr = run._r.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), ascii_font)
    rfonts.set(qn("w:hAnsi"), ascii_font)
    rfonts.set(qn("w:eastAsia"), east_asia)
    if vert_align in ("subscript", "superscript"):
        va = OxmlElement("w:vertAlign")
        va.set(qn("w:val"), vert_align)
        rpr.append(va)
    if color_hex:
        col = OxmlElement("w:color")
        col.set(qn("w:val"), color_hex.lstrip("#"))
        rpr.append(col)


def _flatten_latex_plain(src: str) -> str:
    """Convert simple LaTeX tokens inside a sub/superscript group into clean Unicode text."""
    s = _preprocess_latex(src)
    out: list[str] = []
    pos = 0
    n = len(s)
    while pos < n:
        ch = s[pos]
        if ch == "\\":
            j = pos + 1
            if j < n and s[j].isalpha():
                while j < n and s[j].isalpha():
                    j += 1
            elif j < n:
                j += 1
            cmd = s[pos:j]
            pos = j
            sym = _LATEX_SYMBOL_MAP.get(cmd)
            out.append(sym if sym is not None else cmd.lstrip("\\"))
        elif ch in ("{", "}"):
            pos += 1
        else:
            out.append(ch)
            pos += 1
    return "".join(out)


def _append_linear_latex_runs(
    paragraph: Any,
    latex_str: str,
    *,
    font_pt: float,
    east_asia: str = "SimSun",
    bold: bool = False,
    color_hex: str | None = None,
) -> None:
    """Render linear inline LaTeX (subscripts, superscripts, Greek/math symbols) as native Word runs."""
    s = _preprocess_latex(latex_str)
    pos = 0
    n = len(s)
    buf: list[str] = []

    def _flush() -> None:
        if not buf:
            return
        chunk = "".join(buf)
        buf.clear()
        r = paragraph.add_run(chunk)
        _set_run_font(r, font_pt=font_pt, east_asia=east_asia, bold=bold, color_hex=color_hex)

    while pos < n:
        ch = s[pos]
        if ch == "\\":
            j = pos + 1
            if j < n and s[j].isalpha():
                while j < n and s[j].isalpha():
                    j += 1
            elif j < n:
                j += 1
            cmd = s[pos:j]
            pos = j
            sym = _LATEX_SYMBOL_MAP.get(cmd)
            buf.append(sym if sym is not None else cmd.lstrip("\\"))
            continue
        if ch in ("_", "^"):
            _flush()
            va = "subscript" if ch == "_" else "superscript"
            grp, pos = _consume_group(s, pos + 1)
            sub_txt = _flatten_latex_plain(grp)
            if sub_txt:
                r = paragraph.add_run(sub_txt)
                _set_run_font(
                    r,
                    font_pt=max(5.5, font_pt * 0.80),
                    east_asia=east_asia,
                    bold=bold,
                    vert_align=va,
                    color_hex=color_hex,
                )
            continue
        if ch in ("{", "}"):
            pos += 1
            continue
        buf.append(ch)
        pos += 1
    _flush()


def _append_rich_text_with_inline_math(
    paragraph: Any,
    text: str,
    *,
    font_pt: float,
    east_asia: str = "SimSun",
    bold: bool = False,
    color_hex: str | None = None,
) -> bool:
    """Populate a Word paragraph with text runs, native sub/superscript runs, and 2D `<m:oMath>`.

    Returns `True` if any 2D `<m:oMath>` element was inserted (so caller can relax line spacing).
    """
    if not text:
        return False
    prose_stripped = _INLINE_MATH_RE.sub("", text).strip()
    is_prose_inline = len(prose_stripped) >= 14
    has_2d_math = False
    last = 0
    for m in _INLINE_MATH_RE.finditer(text):
        if m.start() > last:
            seg = text[last : m.start()]
            if seg:
                r = paragraph.add_run(seg)
                _set_run_font(r, font_pt=font_pt, east_asia=east_asia, bold=bold, color_hex=color_hex)
        expr = next((g for g in m.groups() if g is not None), "").strip()
        if expr:
            if _NEEDS_2D_OMML_RE.search(expr):
                paragraph._p.append(latex_to_omml_element(expr, font_pt=font_pt, inline=is_prose_inline))
                if not is_prose_inline or re.search(r"\\(?:dfrac|sum|prod|int|oint|matrix|pmatrix|bmatrix|cases)\b", expr):
                    has_2d_math = True
            else:
                _append_linear_latex_runs(
                    paragraph,
                    expr,
                    font_pt=font_pt,
                    east_asia=east_asia,
                    bold=bold,
                    color_hex=color_hex,
                )
        last = m.end()
    if last < len(text):
        tail = text[last:]
        if tail:
            r = paragraph.add_run(tail)
            _set_run_font(r, font_pt=font_pt, east_asia=east_asia, bold=bold, color_hex=color_hex)
    return has_2d_math


def _estimate_font_pt(
    text: str,
    box_w_pt: float,
    box_h_pt: float,
    *,
    is_title: bool = False,
    is_header_footer: bool = False,
) -> float:
    """Calibrate Word font size (pt) so text fills its original PDF bbox with high overlap & zero overflow."""
    if is_header_footer:
        return max(6.5, min(9.5, box_h_pt * 0.72))
    clean = text.strip()
    if not clean:
        return 10.0
    explicit_lines = [ln for ln in clean.splitlines() if ln.strip()]
    if is_title and len(explicit_lines) <= 2 and len(clean) <= 48:
        return max(9.5, min(20.0, (box_h_pt / max(1, len(explicit_lines))) * 0.68))

    # Solve for largest font_pt whose estimated wrapped line count fits within box_h_pt
    def _weighted_len(s: str) -> float:
        return sum(1.0 if ord(c) > 127 else 0.54 for c in s)

    best_pt = 7.0
    candidates = [15.5, 14.5, 13.5, 12.5, 11.5, 10.5, 10.0, 9.5, 9.0, 8.5, 8.0, 7.5, 7.0, 6.5]
    for pt in candidates:
        chars_per_line = max(4.0, (box_w_pt * 0.96) / pt)
        est_lines = 0
        for ln in explicit_lines:
            est_lines += max(1, int((_weighted_len(ln) + chars_per_line - 0.01) // chars_per_line))
        req_h = est_lines * pt * (1.36 if pt >= 12.5 else 1.18)
        if req_h <= box_h_pt * 1.08:
            best_pt = pt
            break
    if is_title:
        return max(best_pt, min(25.0, box_h_pt * 0.65))
    return max(6.5, min(15.5, best_pt))


def _set_paragraph_frame(
    paragraph: Any,
    *,
    x_pt: float,
    y_pt: float,
    w_pt: float,
    h_pt: float,
    line_pt: float,
    align: str = "left",
    line_rule: str = "exact",
) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    frame = OxmlElement("w:framePr")
    frame.set(qn("w:w"), str(max(240, round(w_pt * 20))))
    frame.set(qn("w:h"), str(max(140, round(h_pt * 20))))
    frame.set(qn("w:hRule"), "atLeast")
    frame.set(qn("w:hSpace"), "0")
    frame.set(qn("w:vSpace"), "0")
    frame.set(qn("w:wrap"), "none")
    frame.set(qn("w:hAnchor"), "page")
    frame.set(qn("w:vAnchor"), "page")
    frame.set(qn("w:x"), str(max(0, round(x_pt * 20))))
    frame.set(qn("w:y"), str(max(0, round(y_pt * 20))))
    ppr.append(frame)

    spacing = OxmlElement("w:spacing")
    spacing.set(qn("w:before"), "0")
    spacing.set(qn("w:after"), "0")
    if line_rule == "auto":
        spacing.set(qn("w:line"), "276")
        spacing.set(qn("w:lineRule"), "auto")
    else:
        spacing.set(qn("w:line"), str(max(140, round(line_pt * 20))))
        spacing.set(qn("w:lineRule"), "exact")
    ppr.append(spacing)

    if align in ("center", "right", "both"):
        jc = OxmlElement("w:jc")
        jc.set(qn("w:val"), align)
        ppr.append(jc)


def _set_section_geometry(sect_pr: Any, w_pt: float, h_pt: float, *, next_page: bool = False) -> None:
    for tag in ("w:pgSz", "w:pgMar", "w:type"):
        old = sect_pr.find(qn(tag))
        if old is not None:
            sect_pr.remove(old)
    if next_page:
        tp = OxmlElement("w:type")
        tp.set(qn("w:val"), "nextPage")
        sect_pr.append(tp)
    pg_sz = OxmlElement("w:pgSz")
    pg_sz.set(qn("w:w"), str(max(2000, round(w_pt * 20))))
    pg_sz.set(qn("w:h"), str(max(2000, round(h_pt * 20))))
    if w_pt > h_pt:
        pg_sz.set(qn("w:orient"), "landscape")
    sect_pr.append(pg_sz)

    pg_mar = OxmlElement("w:pgMar")
    for side in ("top", "right", "bottom", "left"):
        pg_mar.set(qn(f"w:{side}"), "120")
    pg_mar.set(qn("w:header"), "0")
    pg_mar.set(qn("w:footer"), "0")
    pg_mar.set(qn("w:gutter"), "0")
    sect_pr.append(pg_mar)


def _add_positioned_word_table(
    doc: Any,
    html_str: str,
    fallback_cells: list[dict[str, Any]],
    *,
    x_pt: float,
    y_pt: float,
    w_pt: float,
    h_pt: float,
    asset_dir: pathlib.Path | None = None,
) -> bool:
    """Insert a genuine positioned native Word `<w:tbl>` matching the original table bbox."""
    num_rows, num_cols, parsed_placed = parse_html_table_to_grid(html_str)
    placed: list[dict[str, Any]] = parsed_placed
    if (num_rows <= 0 or num_cols <= 0) and fallback_cells:
        num_rows = max(int(c.get("row_idx", 0)) + max(1, int(c.get("row_span", 1))) for c in fallback_cells)
        num_cols = max(int(c.get("col_idx", 0)) + max(1, int(c.get("col_span", 1))) for c in fallback_cells)
        placed = [
            {
                "row_idx": int(c.get("row_idx", 0)),
                "col_idx": int(c.get("col_idx", 0)),
                "row_span": max(1, int(c.get("row_span", 1))),
                "col_span": max(1, int(c.get("col_span", 1))),
                "is_header": bool(c.get("is_header", False)),
                "text": str(c.get("text") or ""),
            }
            for c in fallback_cells
        ]
    if num_rows <= 0 or num_cols <= 0:
        return False

    total_w_tw = max(1200, round(w_pt * 20))
    # Estimate proportional column widths from single-col text lengths
    has_any_table_images = any(bool(c.get("images")) for c in placed)
    col_weights = [4.0] * num_cols
    for c in placed:
        ci = int(c["col_idx"])
        if 0 <= ci < num_cols and int(c["col_span"]) == 1 and c.get("images"):
            col_weights[ci] = max(col_weights[ci], 14.0)
        if int(c["col_span"]) == 1:
            tlen = sum(1.0 if ord(ch) > 127 else 0.55 for ch in str(c["text"]))
            if 0 <= ci < num_cols:
                col_weights[ci] = max(col_weights[ci], min(28.0, tlen + 2.0))
    sum_w = sum(col_weights) or float(num_cols)
    col_tws = [max(360, round(total_w_tw * (cw / sum_w))) for cw in col_weights]
    # Normalize sum to exact total_w_tw
    diff = total_w_tw - sum(col_tws)
    if col_tws:
        col_tws[-1] = max(360, col_tws[-1] + diff)

    usable_h_pt = h_pt * 0.90
    max_row_cap = 62.0 if has_any_table_images else 22.0
    row_h_pt = max(8.5, min(max_row_cap, usable_h_pt / max(1, num_rows)))
    cell_font_pt = max(6.0, min(8.8, min(20.0, row_h_pt) * 0.58))

    tbl = doc.add_table(rows=num_rows, cols=num_cols)
    tbl_el = tbl._tbl
    tbl_pr = tbl_el.tblPr
    for old_tag in ("w:tblW", "w:tblBorders", "w:tblpPr", "w:tblLayout", "w:tblCellMar", "w:tblOverlap"):
        old = tbl_pr.find(qn(old_tag))
        if old is not None:
            tbl_pr.remove(old)

    tbl_ppr = OxmlElement("w:tblpPr")
    tbl_ppr.set(qn("w:horzAnchor"), "page")
    tbl_ppr.set(qn("w:vertAnchor"), "page")
    tbl_ppr.set(qn("w:tblpX"), str(max(0, round(x_pt * 20))))
    tbl_ppr.set(qn("w:tblpY"), str(max(0, round(y_pt * 20))))
    tbl_ppr.set(qn("w:leftFromText"), "0")
    tbl_ppr.set(qn("w:rightFromText"), "0")
    tbl_ppr.set(qn("w:topFromText"), "0")
    tbl_ppr.set(qn("w:bottomFromText"), "0")
    tbl_pr.append(tbl_ppr)

    tbl_ov = OxmlElement("w:tblOverlap")
    tbl_ov.set(qn("w:val"), "overlap")
    tbl_pr.append(tbl_ov)

    tbl_w = OxmlElement("w:tblW")
    tbl_w.set(qn("w:w"), str(total_w_tw))
    tbl_w.set(qn("w:type"), "dxa")
    tbl_pr.append(tbl_w)

    tbl_layout = OxmlElement("w:tblLayout")
    tbl_layout.set(qn("w:type"), "fixed")
    tbl_pr.append(tbl_layout)

    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        '<w:top w:val="single" w:sz="8" w:space="0" w:color="1F1F1F"/>'
        '<w:bottom w:val="single" w:sz="8" w:space="0" w:color="1F1F1F"/>'
        '<w:left w:val="single" w:sz="4" w:space="0" w:color="444746"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="444746"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="5F6368"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="5F6368"/>'
        "</w:tblBorders>"
    )
    tbl_pr.append(borders)

    cell_mar = parse_xml(
        f'<w:tblCellMar {nsdecls("w")}>'
        '<w:top w:w="8" w:type="dxa"/>'
        '<w:left w:w="36" w:type="dxa"/>'
        '<w:bottom w:w="8" w:type="dxa"/>'
        '<w:right w:w="36" w:type="dxa"/>'
        "</w:tblCellMar>"
    )
    tbl_pr.append(cell_mar)

    # Set exact tblGrid
    tbl_grid = tbl_el.tblGrid
    if tbl_grid is not None:
        for gc in list(tbl_grid):
            tbl_grid.remove(gc)
        for cw in col_tws:
            gc = OxmlElement("w:gridCol")
            gc.set(qn("w:w"), str(cw))
            tbl_grid.append(gc)

    if has_any_table_images and row_h_pt >= 20.0:
        for r_i, row_obj in enumerate(tbl.rows):
            tr_pr = row_obj._tr.get_or_add_trPr()
            tr_h = OxmlElement("w:trHeight")
            tr_h.set(qn("w:val"), str(round((18.0 if r_i == 0 else row_h_pt * 0.92) * 20)))
            tr_h.set(qn("w:hRule"), "atLeast")
            tr_pr.append(tr_h)

    # Set row heights strictly budgeted inside table bbox
    row_tw = max(140, round(row_h_pt * 0.92 * 20))
    for tr in tbl.rows:
        tr_pr = tr._tr.get_or_add_trPr()
        tr_h = OxmlElement("w:trHeight")
        tr_h.set(qn("w:val"), str(row_tw))
        tr_h.set(qn("w:hRule"), "atLeast")
        tr_pr.append(tr_h)

    # Populate cells & apply merges (gridSpan / vMerge)
    # Apply merges safely via python-docx Cell.merge()
    for c in placed:
        r0, c0 = int(c["row_idx"]), int(c["col_idx"])
        r1 = min(num_rows - 1, r0 + int(c["row_span"]) - 1)
        c1 = min(num_cols - 1, c0 + int(c["col_span"]) - 1)
        if r0 >= num_rows or c0 >= num_cols:
            continue
        cell_obj = tbl.cell(r0, c0)
        if r1 > r0 or c1 > c0:
            cell_obj = cell_obj.merge(tbl.cell(r1, c1))
        tc_pr = cell_obj._tc.get_or_add_tcPr()
        old_w = tc_pr.find(qn("w:tcW"))
        if old_w is not None:
            tc_pr.remove(old_w)
        tc_w = OxmlElement("w:tcW")
        tc_w.set(qn("w:w"), str(sum(col_tws[c0 : c1 + 1])))
        tc_w.set(qn("w:type"), "dxa")
        tc_pr.append(tc_w)

        p = cell_obj.paragraphs[0]
        p.text = ""
        has_2d = _append_rich_text_with_inline_math(
            p,
            str(c["text"]),
            font_pt=cell_font_pt,
            east_asia="SimHei" if c["is_header"] else "SimSun",
            bold=bool(c["is_header"]),
        )
        has_cell_img = False
        if asset_dir is not None and c.get("images"):
            from PIL import Image

            max_w_pt = max(14.0, (sum(col_tws[c0 : c1 + 1]) / 20.0) - 6.0)
            max_h_pt = max(14.0, row_h_pt * max(1, r1 - r0 + 1) * 0.86)
            for rel_img in c.get("images") or []:
                img_file = asset_dir / str(rel_img)
                if not img_file.is_file():
                    continue
                try:
                    with Image.open(img_file) as cim:
                        iw, ih = max(1, cim.width), max(1, cim.height)
                except OSError:
                    continue
                scale_fit = min(max_w_pt / iw, max_h_pt / ih)
                disp_w = max(8.0, iw * scale_fit)
                disp_h = max(8.0, ih * scale_fit)
                p.add_run().add_picture(
                    str(img_file),
                    width=Emu(round(disp_w * 12700)),
                    height=Emu(round(disp_h * 12700)),
                )
                has_cell_img = True
        ppr = p._p.get_or_add_pPr()
        sp = OxmlElement("w:spacing")
        sp.set(qn("w:before"), "0")
        sp.set(qn("w:after"), "0")
        if has_2d or has_cell_img:
            sp.set(qn("w:line"), "240")
            sp.set(qn("w:lineRule"), "auto")
        else:
            sp.set(qn("w:line"), str(max(120, round(cell_font_pt * 1.08 * 20))))
            sp.set(qn("w:lineRule"), "exact")
        ppr.append(sp)
    return True


def _prepare_transparent_seal_overlay_png(img_path: pathlib.Path) -> pathlib.Path | None:
    """Convert a chromatic red/blue stamp crop overlapping text/tables into a background-transparent RGBA PNG."""
    import numpy as np
    from PIL import Image

    try:
        with Image.open(img_path) as im:
            rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)
    except OSError:
        return None
    if rgb.size == 0:
        return None
    max_c = np.max(rgb, axis=2).astype(np.int16)
    min_c = np.min(rgb, axis=2).astype(np.int16)
    chroma = max_c - min_c
    non_white = int(np.count_nonzero(min_c < 235))
    chrom_mask = (chroma >= 32) & (max_c >= 75)
    chrom_cnt = int(np.count_nonzero(chrom_mask))
    if non_white < 80 or chrom_cnt < 120 or (chrom_cnt / max(1, non_white)) < 0.08:
        return None
    rgba = np.zeros((rgb.shape[0], rgb.shape[1], 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb
    alpha = np.clip((chroma - 26) * 4, 0, 175).astype(np.uint8)
    alpha[~chrom_mask] = 0
    rgba[:, :, 3] = alpha
    out_p = img_path.with_name(f"{img_path.stem}_seal_rgba.png")
    try:
        Image.fromarray(rgba, mode="RGBA").save(out_p, format="PNG")
    except OSError:
        return None
    return out_p


def _add_anchored_figure(
    doc: Any,
    img_path: pathlib.Path,
    *,
    x_pt: float,
    y_pt: float,
    w_pt: float,
    h_pt: float,
    doc_pr_id: int,
    behind_doc: bool = False,
) -> None:
    """Insert a genuine cropped figure image anchored at exact page coordinates."""
    if not img_path.is_file():
        return
    p = doc.add_paragraph()
    ppr = p._p.get_or_add_pPr()
    sp = OxmlElement("w:spacing")
    sp.set(qn("w:before"), "0")
    sp.set(qn("w:after"), "0")
    sp.set(qn("w:line"), "20")
    sp.set(qn("w:lineRule"), "exact")
    ppr.append(sp)

    r = p.add_run()
    cx = max(12700, round(w_pt * 12700))
    cy = max(12700, round(h_pt * 12700))
    x_emu = max(0, round(x_pt * 12700))
    y_emu = max(0, round(y_pt * 12700))

    inline = r.add_picture(str(img_path), width=Emu(cx), height=Emu(cy))
    drawing = inline._inline.getparent()
    blip_elem = inline._inline.xpath(".//*[local-name()='blip']")
    if not blip_elem:
        return
    r_id = blip_elem[0].get(f"{{{R_NS}}}embed")
    if not r_id:
        return

    behind_attr = "1" if behind_doc else "0"
    anchor_xml = (
        f'<wp:anchor xmlns:wp="{WP_NS}" xmlns:a="{A_NS}" xmlns:pic="{PIC_NS}" xmlns:r="{R_NS}" '
        f'distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="{251658240 + doc_pr_id}" '
        f'behindDoc="{behind_attr}" locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="page"><wp:posOffset>{x_emu}</wp:posOffset></wp:positionH>'
        f'<wp:positionV relativeFrom="page"><wp:posOffset>{y_emu}</wp:posOffset></wp:positionV>'
        f'<wp:extent cx="{cx}" cy="{cy}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        "<wp:wrapNone/>"
        f'<wp:docPr id="{doc_pr_id}" name="Figure {doc_pr_id}"/>'
        "<wp:cNvGraphicFramePr/>"
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        "<pic:pic>"
        f'<pic:nvPicPr><pic:cNvPr id="{doc_pr_id}" name="{img_path.name}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{r_id}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        "</pic:pic></a:graphicData></a:graphic></wp:anchor>"
    )
    drawing.remove(inline._inline)
    drawing.append(parse_xml(anchor_xml))


def _clamp_norm_bbox(bx: Any) -> list[float] | None:
    if not isinstance(bx, (list, tuple)) or len(bx) < 4:
        return None
    x0 = max(0.0, min(0.99, float(bx[0])))
    y0 = max(0.0, min(0.99, float(bx[1])))
    x1 = max(x0 + 0.005, min(1.0, float(bx[2])))
    y1 = max(y0 + 0.005, min(1.0, float(bx[3])))
    return [x0, y0, x1, y1]


def build_reconstructed_docx_from_result(
    raw_result: dict[str, Any],
    out_docx_path: pathlib.Path,
    *,
    asset_dir: pathlib.Path | None = None,
    font_scale: float = 1.0,
) -> pathlib.Path:
    """Build a 100% genuine, editable Word `.docx` aligned 1:1 with `raw_result` page geometry."""
    doc = docx.Document()
    # Set Normal style to compact Chinese+Latin base
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Times New Roman"
    normal_style.font.size = Pt(10.0)

    pages_meta = [pm for pm in (raw_result.get("pages_meta") or raw_result.get("page_diagnostics") or []) if isinstance(pm, dict)]
    pm_by_page = {int(pm.get("page_no") or 1): pm for pm in pages_meta}

    max_p = max([1, *pm_by_page.keys()])
    for cl in raw_result.get("clauses") or []:
        for sp in cl.get("page_spans") or []:
            max_p = max(max_p, int(sp.get("page_no") or 1))
    for tb in raw_result.get("tables") or []:
        for sp_p in tb.get("spanned_pages") or []:
            max_p = max(max_p, int(sp_p or 1))
    for fg in raw_result.get("figures") or []:
        max_p = max(max_p, int(fg.get("page_no") or 1))
    for fm in raw_result.get("formulas") or []:
        max_p = max(max_p, int(fm.get("page_no") or 1))

    fig_id_seq = 100

    for pno in range(1, max_p + 1):
        pm = pm_by_page.get(pno, {})
        w_pt = float(pm.get("width_pt") or 595.28)
        h_pt = float(pm.get("height_pt") or 841.89)

        # In-flow 1pt anchor ensures LibreOffice materializes every page section (even floating-only final pages)
        anchor_p = doc.add_paragraph()
        anchor_ppr = anchor_p._p.get_or_add_pPr()
        anchor_sp = OxmlElement("w:spacing")
        anchor_sp.set(qn("w:before"), "0")
        anchor_sp.set(qn("w:after"), "0")
        anchor_sp.set(qn("w:line"), "20")
        anchor_sp.set(qn("w:lineRule"), "exact")
        anchor_ppr.append(anchor_sp)
        anchor_r = anchor_p.add_run("\u200b")
        anchor_r.font.size = Pt(1.0)

        # Precompute page table normalized bboxes for overlap suppression & seal detection
        page_tbl_bxs: list[list[float]] = []
        for tb_pre in raw_result.get("tables") or []:
            spanned_pre = [int(p) for p in (tb_pre.get("spanned_pages") or []) if p is not None]
            if pno not in spanned_pre and int(tb_pre.get("page_no") or 0) != pno:
                continue
            tbx_pre: list[float] | None = None
            for sp_pre in tb_pre.get("page_spans") or []:
                if int(sp_pre.get("page_no") or 0) == pno:
                    tbx_pre = _clamp_norm_bbox(sp_pre.get("bbox_norm"))
                    break
            if tbx_pre is None:
                tbx_pre = _clamp_norm_bbox(tb_pre.get("bbox_norm")) or [0.08, 0.14, 0.92, 0.84]
            page_tbl_bxs.append(tbx_pre)

        page_cl_bxs: list[list[float]] = [
            cbx
            for cl_p in (raw_result.get("clauses") or [])
            for sp_p in (cl_p.get("page_spans") or [])
            if int(sp_p.get("page_no") or 0) == pno and (cbx := _clamp_norm_bbox(sp_p.get("bbox_norm"))) is not None
        ]

        # 1) Genuine cropped standalone figures/illustrations ONLY (transparent behindDoc overlay when figure is a stamp over text/tables)
        for fg in raw_result.get("figures") or []:
            if int(fg.get("page_no") or 0) != pno or fg.get("host_table_id"):
                continue
            bx = _clamp_norm_bbox(fg.get("bbox_norm") or fg.get("bbox"))
            rel_p = str(fg.get("image_rel_path") or "").strip()
            if bx and rel_p and asset_dir is not None:
                fig_file = asset_dir / rel_p
                if fig_file.is_file():
                    fg_area = max(1e-6, (bx[2] - bx[0]) * (bx[3] - bx[1]))
                    overlaps_content = any(
                        max(0.0, min(bx[2], ob[2]) - max(bx[0], ob[0])) * max(0.0, min(bx[3], ob[3]) - max(bx[1], ob[1]))
                        >= 0.10 * fg_area
                        for ob in (page_tbl_bxs + page_cl_bxs)
                    )
                    use_fig_file = fig_file
                    use_behind = False
                    if overlaps_content:
                        seal_png = _prepare_transparent_seal_overlay_png(fig_file)
                        if seal_png is not None:
                            use_fig_file = seal_png
                            use_behind = True
                    fig_id_seq += 1
                    _add_anchored_figure(
                        doc,
                        use_fig_file,
                        x_pt=bx[0] * w_pt,
                        y_pt=bx[1] * h_pt,
                        w_pt=(bx[2] - bx[0]) * w_pt,
                        h_pt=(bx[3] - bx[1]) * h_pt,
                        doc_pr_id=fig_id_seq,
                        behind_doc=use_behind,
                    )

        # 2) Genuine editable native Word tables
        for tb in raw_result.get("tables") or []:
            spanned = [int(p) for p in (tb.get("spanned_pages") or []) if p is not None]
            if pno not in spanned and int(tb.get("page_no") or 0) != pno:
                continue
            tb_bx: list[float] | None = None
            sp_page_html = ""
            for sp in tb.get("page_spans") or []:
                if int(sp.get("page_no") or 0) == pno:
                    tb_bx = _clamp_norm_bbox(sp.get("bbox_norm"))
                    sp_page_html = str(sp.get("page_html") or "")
                    break
            if tb_bx is None:
                tb_bx = _clamp_norm_bbox(tb.get("bbox_norm"))
            if tb_bx is None:
                tb_bx = [0.08, 0.14, 0.92, 0.84]
            cells_pg = [c for c in (tb.get("cells") or []) if int(c.get("page_no") or pno) == pno]
            html_str = str(tb.get("html") or "")
            use_html = sp_page_html or (html_str if (not spanned or len(spanned) == 1) else "")
            _add_positioned_word_table(
                doc,
                use_html,
                cells_pg,
                x_pt=tb_bx[0] * w_pt,
                y_pt=tb_bx[1] * h_pt,
                w_pt=(tb_bx[2] - tb_bx[0]) * w_pt,
                h_pt=(tb_bx[3] - tb_bx[1]) * h_pt,
                asset_dir=asset_dir,
            )

        # 3) Genuine editable native Word display equations (<m:oMathPara><m:oMath>)
        for fm in raw_result.get("formulas") or []:
            if int(fm.get("page_no") or 0) != pno:
                continue
            bx = _clamp_norm_bbox(fm.get("bbox_norm") or fm.get("bbox"))
            latex_src = str(fm.get("latex") or fm.get("text") or "").strip()
            if not bx or not latex_src:
                continue
            bw = (bx[2] - bx[0]) * w_pt
            bh = (bx[3] - bx[1]) * h_pt
            f_pt = max(9.0, min(12.5, bh * 0.44)) * font_scale
            cx_pt = (bx[0] + bx[2]) * 0.5 * w_pt
            fw_pt = min(w_pt - 36.0, max(bw * 1.45, bw + 80.0))
            fx_pt = max(18.0, min(w_pt - fw_pt - 18.0, cx_pt - fw_pt * 0.5))
            fy_pt = max(0.0, bx[1] * h_pt - 3.0)
            fh_pt = max(bh * 1.45, f_pt * 2.8)
            p = doc.add_paragraph()
            _set_paragraph_frame(
                p,
                x_pt=fx_pt,
                y_pt=fy_pt,
                w_pt=fw_pt,
                h_pt=fh_pt,
                line_pt=max(f_pt * 1.35, bh),
                align="center",
                line_rule="auto",
            )
            omath_para = _m_el("oMathPara")
            omath_para.append(latex_to_omml_element(latex_src, font_pt=f_pt))
            p._p.append(omath_para)

        # 4) Positioned editable text paragraphs (titles, headings, clauses, notes, captions)
        has_page_formulas = any(int(fm.get("page_no") or 0) == pno for fm in (raw_result.get("formulas") or []))
        text_items: list[dict[str, Any]] = []
        for cl in raw_result.get("clauses") or []:
            full_txt = str(cl.get("plain_text") or "").strip()
            if not full_txt:
                continue
            node_type = str(cl.get("node_type") or "CLAUSE").upper()
            if node_type == "FORMULA" and has_page_formulas:
                continue
            style_obj = cl.get("style_and_legal_force") or {}
            is_bold = bool(cl.get("is_mandatory_bold") or style_obj.get("is_mandatory_bold"))
            is_doc_title = node_type == "DOC_TITLE"
            is_title = node_type in ("DOC_TITLE", "SECTION_HEADER", "CHAPTER_HEADER", "TITLE")
            for sp in cl.get("page_spans") or []:
                if int(sp.get("page_no") or 0) != pno:
                    continue
                bx = _clamp_norm_bbox(sp.get("bbox_norm"))
                if not bx:
                    continue
                cr = sp.get("char_range") or [0, len(full_txt)]
                seg = full_txt[int(cr[0]) : int(cr[1])].strip() if len(cr) >= 2 else full_txt
                seg = re.sub(r"\bunderline\s*(?=[\u4e00-\u9fff])", "", seg, flags=re.IGNORECASE)
                seg = re.sub(r"</?u\b[^>]*>", "", seg, flags=re.IGNORECASE).strip()
                if not seg:
                    continue
                # Suppress ghost clauses whose bbox is predominantly inside an already-rendered table on this page
                it_area = max(1e-6, (bx[2] - bx[0]) * (bx[3] - bx[1]))
                if any(
                    max(0.0, min(bx[2], tb_b[2]) - max(bx[0], tb_b[0]))
                    * max(0.0, min(bx[3], tb_b[3]) - max(bx[1], tb_b[1]))
                    >= 0.50 * it_area
                    for tb_b in page_tbl_bxs
                ):
                    continue
                text_items.append(
                    {
                        "bbox": bx,
                        "text": seg,
                        "is_doc_title": is_doc_title,
                        "is_title": is_title,
                        "is_bold": is_bold or is_title,
                        "is_hf": False,
                    }
                )

        # 5) Running headers/footers/page numbers
        for hf in raw_result.get("header_footer_blocks") or []:
            if int(hf.get("page_no") or 0) != pno:
                continue
            bx = _clamp_norm_bbox(hf.get("bbox_norm") or hf.get("bbox"))
            htxt = str(hf.get("text") or "").strip()
            if bx and htxt:
                text_items.append(
                    {
                        "bbox": bx,
                        "text": htxt,
                        "is_doc_title": False,
                        "is_title": False,
                        "is_bold": False,
                        "is_hf": True,
                    }
                )

        # Deduplicate overlapping ghost/missed-ink duplicate text blocks at the same position
        text_items.sort(key=lambda it: (it["bbox"][1], it["bbox"][0], -len(it["text"])))
        deduped_items: list[dict[str, Any]] = []
        for cand_it in text_items:
            cbx = cand_it["bbox"]
            c_area = max(1e-6, (cbx[2] - cbx[0]) * (cbx[3] - cbx[1]))
            c_chars = set(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", cand_it["text"]))
            is_dup = False
            for kept_it in deduped_items:
                kbx = kept_it["bbox"]
                k_area = max(1e-6, (kbx[2] - kbx[0]) * (kbx[3] - kbx[1]))
                ix = max(0.0, min(cbx[2], kbx[2]) - max(cbx[0], kbx[0]))
                iy = max(0.0, min(cbx[3], kbx[3]) - max(cbx[1], kbx[1]))
                inter_ratio = (ix * iy) / min(c_area, k_area)
                if inter_ratio >= 0.62:
                    is_dup = True
                    break
                same_band = abs(cbx[1] - kbx[1]) * h_pt <= 11.0 and ix >= 0.45 * min(cbx[2] - cbx[0], kbx[2] - kbx[0])
                if inter_ratio >= 0.35 or same_band:
                    k_chars = set(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", kept_it["text"]))
                    if c_chars and k_chars and (len(c_chars & k_chars) / max(1, min(len(c_chars), len(k_chars)))) >= 0.40:
                        is_dup = True
                        break
            if not is_dup:
                deduped_items.append(cand_it)
        text_items = deduped_items

        # Page-calibrated uniform body font size across body paragraphs (supports both 9pt dense docs & 15pt government statutes!)
        body_pt_estimates = sorted(
            _estimate_font_pt(
                it["text"],
                max(36.0, (it["bbox"][2] - it["bbox"][0]) * w_pt),
                max(10.0, (it["bbox"][3] - it["bbox"][1]) * h_pt),
            )
            for it in text_items
            if not it["is_hf"] and not it["is_title"] and len(it["text"].strip()) >= 6
        )
        med_est_pt = body_pt_estimates[len(body_pt_estimates) // 2] if body_pt_estimates else 9.5
        page_body_pt = max(8.5, min(14.8, med_est_pt)) * font_scale

        text_items.sort(key=lambda it: (it["bbox"][1], it["bbox"][0]))
        placed_text_rects: list[tuple[float, float, float, float]] = []
        for idx_it, it in enumerate(text_items):
            bx = it["bbox"]
            bw = (bx[2] - bx[0]) * w_pt
            bh = (bx[3] - bx[1]) * h_pt
            is_centered_banner = (
                "\n" not in it["text"]
                and len(it["text"].strip()) <= 30
                and abs((bx[0] + bx[2]) * 0.5 - 0.5) <= 0.085
                and (it["is_title"] or bh >= 19.5)
            )
            align = "center" if (is_centered_banner or (it["is_title"] and bx[0] > 0.22 and bx[2] < 0.78)) else "left"

            if it["is_hf"]:
                f_pt = max(7.2, min(9.2, page_body_pt - 1.2))
            elif it["is_doc_title"] or (align == "center" and bh >= 17.5 and len(it["text"].strip()) <= 42):
                f_pt = max(12.0, min(25.0, bh * 0.64)) * font_scale
            elif it["is_title"] and len(it["text"].strip()) <= 42:
                f_pt = min(16.0, max(page_body_pt + 0.4, min(15.0, bh * 0.62)))
            else:
                f_pt = page_body_pt

            frame_x_pt = bx[0] * w_pt
            is_single_line = ("\n" not in it["text"]) and (bh <= f_pt * 2.35)
            if align == "center":
                cx = (bx[0] + bx[2]) * 0.5 * w_pt
                frame_w_pt = min(w_pt - 36.0, max(bw * 1.30, bw + 48.0))
                frame_x_pt = max(18.0, min(w_pt - frame_w_pt - 18.0, cx - frame_w_pt * 0.5))
            elif is_single_line:
                frame_w_pt = min(max(bw, w_pt - frame_x_pt - 22.0), max(bw * 1.32, bw + f_pt * 4.0))
            else:
                frame_w_pt = min(max(bw, w_pt - frame_x_pt - 22.0), bw + f_pt * 2.4)

            # Prevent left-column text frames on 2-column or text-beside-figure pages from bleeding into right neighbors
            if align != "center":
                y0_cur, y1_cur = bx[1] * h_pt, bx[3] * h_pt
                right_edge_limit = w_pt - 18.0
                for peer in text_items:
                    if peer is it:
                        continue
                    pbx = peer["bbox"]
                    px0 = pbx[0] * w_pt
                    if px0 >= bx[2] * w_pt - 4.0:
                        py0, py1 = pbx[1] * h_pt, pbx[3] * h_pt
                        if min(y1_cur, py1) - max(y0_cur, py0) > -2.0:
                            right_edge_limit = min(right_edge_limit, px0 - 4.0)
                for fg_p in raw_result.get("figures") or []:
                    if int(fg_p.get("page_no") or 0) != pno or fg_p.get("host_table_id"):
                        continue
                    fbx_p = _clamp_norm_bbox(fg_p.get("bbox_norm") or fg_p.get("bbox"))
                    if fbx_p and fbx_p[0] * w_pt >= bx[2] * w_pt - 4.0:
                        fy0, fy1 = fbx_p[1] * h_pt, fbx_p[3] * h_pt
                        if min(y1_cur, fy1) - max(y0_cur, fy0) > 2.0:
                            right_edge_limit = min(right_edge_limit, fbx_p[0] * w_pt - 4.0)
                if right_edge_limit > frame_x_pt + 24.0:
                    frame_w_pt = min(frame_w_pt, max(bw, right_edge_limit - frame_x_pt))

            # Check vertical clearance to next horizontally-overlapping text block OR table on the same page
            next_y_pt = h_pt - 8.0
            for nxt in text_items[idx_it + 1 :]:
                nx0 = nxt["bbox"][0] * w_pt
                nx1 = nxt["bbox"][2] * w_pt
                if min(frame_x_pt + frame_w_pt, nx1) - max(frame_x_pt, nx0) > 24.0:
                    ny0 = nxt["bbox"][1] * h_pt
                    if ny0 > bx[1] * h_pt + 2.0:
                        next_y_pt = ny0
                        break
            for tb_b in page_tbl_bxs:
                tx0_p, ty0_p, tx1_p = tb_b[0] * w_pt, tb_b[1] * h_pt, tb_b[2] * w_pt
                if min(frame_x_pt + frame_w_pt, tx1_p) - max(frame_x_pt, tx0_p) > 24.0 and ty0_p > bx[1] * h_pt + 2.0:
                    next_y_pt = min(next_y_pt, ty0_p - 2.0)
            avail_h_pt = max(9.0, next_y_pt - bx[1] * h_pt - 1.0)

            if not it["is_hf"] and not it["is_title"]:
                budget_h = min(bh * 1.18, avail_h_pt) if not is_single_line else avail_h_pt
                est_pt = _estimate_font_pt(it["text"], frame_w_pt, budget_h) * font_scale
                if est_pt < f_pt:
                    f_pt = max(6.8, est_pt)

            eff_chars = sum(1.0 if ord(c) > 127 else 0.55 for c in it["text"])
            chars_per_ln = max(4.0, frame_w_pt / max(6.0, f_pt))
            est_lines = max(1, it["text"].count("\n") + 1, round(eff_chars / chars_per_ln + 0.45))
            base_line_pt = min(max(8.0, f_pt * 1.18), max(8.2, avail_h_pt * 0.96)) if is_single_line else max(8.0, f_pt * 1.18)
            if not is_single_line and est_lines >= 2 and min(bh, avail_h_pt) >= est_lines * f_pt * 1.38:
                line_pt = min(f_pt * 1.85, max(base_line_pt, (min(bh, avail_h_pt) * 0.93) / est_lines))
            else:
                line_pt = base_line_pt
            est_ren_h = max(bh * 0.85, est_lines * line_pt)

            y_target = bx[1] * h_pt
            for tb_b in page_tbl_bxs:
                tx0_p, ty0_p, tx1_p = tb_b[0] * w_pt, tb_b[1] * h_pt, tb_b[2] * w_pt
                if min(frame_x_pt + frame_w_pt, tx1_p) - max(frame_x_pt, tx0_p) > 24.0 and y_target < ty0_p and y_target + est_ren_h > ty0_p - 2.5:
                    y_target = max(4.0, ty0_p - est_ren_h - 3.0)
            for px0, py0, px1, py1 in placed_text_rects:
                if (
                    min(frame_x_pt + frame_w_pt, px1) - max(frame_x_pt, px0) > 28.0
                    and py0 <= y_target + 4.0
                    and y_target < py1 + 0.8
                    and (py1 - y_target) < 96.0
                ):
                    y_target = min(h_pt - min(bh, 14.0) - 4.0, py1 + 0.8)
            placed_text_rects.append((frame_x_pt, y_target, frame_x_pt + frame_w_pt, y_target + min(est_ren_h, avail_h_pt)))

            p = doc.add_paragraph()
            has_2d = _append_rich_text_with_inline_math(
                p,
                it["text"],
                font_pt=f_pt,
                east_asia="SimHei" if it["is_bold"] else "SimSun",
                bold=bool(it["is_bold"]),
                color_hex="5F6368" if it["is_hf"] else "111111",
            )
            _set_paragraph_frame(
                p,
                x_pt=frame_x_pt,
                y_pt=y_target,
                w_pt=frame_w_pt,
                h_pt=min(bh, avail_h_pt),
                line_pt=line_pt,
                align=align,
                line_rule="auto" if has_2d else "exact",
            )

        # Page section terminator (1:1 page parity with source PDF!)
        if pno < max_p:
            sep_p = doc.add_paragraph()
            sep_ppr = sep_p._p.get_or_add_pPr()
            sp = OxmlElement("w:spacing")
            sp.set(qn("w:before"), "0")
            sp.set(qn("w:after"), "0")
            sp.set(qn("w:line"), "20")
            sp.set(qn("w:lineRule"), "exact")
            sep_ppr.append(sp)
            sect_pr = OxmlElement("w:sectPr")
            _set_section_geometry(sect_pr, w_pt, h_pt, next_page=True)
            sep_ppr.append(sect_pr)
        else:
            body_sect = doc._body._body.find(qn("w:sectPr"))
            if body_sect is None:
                body_sect = OxmlElement("w:sectPr")
                doc._body._body.append(body_sect)
            _set_section_geometry(body_sect, w_pt, h_pt, next_page=False)

    out_docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_docx_path))
    return out_docx_path


def render_docx_to_pdf_libreoffice(
    docx_path: pathlib.Path,
    out_pdf_path: pathlib.Path,
    *,
    expected_pages: int | None = None,
    raw_result: dict[str, Any] | None = None,
    asset_dir: pathlib.Path | None = None,
    timeout_sec: float = 120.0,
) -> pathlib.Path:
    """Render `.docx` to `.pdf` via headless LibreOffice with isolated profile & 1:1 page-count guard."""
    soffice = resolve_soffice_executable()
    if soffice is None:
        raise FileNotFoundError(
            "LibreOffice soffice.exe not found (checked COMPLIANCE_RAG_SOFFICE_EXE, PATH, and standard Program Files)."
        )

    def _convert_once(src_docx: pathlib.Path, dst_pdf: pathlib.Path) -> int:
        with tempfile.TemporaryDirectory(prefix="compliancerag_lo_") as tmp_dir:
            tmp_p = pathlib.Path(tmp_dir)
            profile_dir = tmp_p / "profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            out_dir = tmp_p / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            user_inst_uri = profile_dir.resolve().as_uri()
            cmd = [
                str(soffice),
                "--headless",
                "--norestore",
                "--nolockcheck",
                f"-env:UserInstallation={user_inst_uri}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(out_dir),
                str(src_docx.resolve()),
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                check=False,
                creationflags=CREATE_NO_WINDOW_FLAG,
            )
            gen_pdf = out_dir / f"{src_docx.stem}.pdf"
            if proc.returncode != 0 or not gen_pdf.is_file():
                raise RuntimeError(
                    f"LibreOffice DOCX->PDF failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
                )
            dst_pdf.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(gen_pdf, dst_pdf)

        import pypdfium2 as pdfium

        pdf_doc = pdfium.PdfDocument(str(dst_pdf))
        try:
            return len(pdf_doc)
        finally:
            pdf_doc.close()

    n_pages = _convert_once(docx_path, out_pdf_path)
    # If any page overflowed slightly in LibreOffice layout, gently tighten font_scale and re-render
    if expected_pages is not None and n_pages > expected_pages and raw_result is not None:
        for scale in (0.90, 0.80):
            build_reconstructed_docx_from_result(raw_result, docx_path, asset_dir=asset_dir, font_scale=scale)
            n_pages = _convert_once(docx_path, out_pdf_path)
            if n_pages == expected_pages:
                break
    return out_pdf_path
