# SPDX-License-Identifier: MIT
"""Deterministic draft document slicer (.docx / .pdf / text) for ephemeral audit sandbox."""

from __future__ import annotations

import hashlib
import io
import pathlib
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from typing import Any

from pypdf import PdfReader

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W_TAG = f"{{{W_NS}}}"

_HEADING_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百千万0-9]+[章节篇部分条]|[一二三四五六七八九十]+、|\d+(?:\.\d+){0,3}\s+\S)"
)
_GUILLEMET_RE = re.compile(r"《([^《》\r\n]{2,80})》")
_STD_CODE_RE = re.compile(
    r"\b(?:(?:GB/T|GBZ/T|GBZ|GB|AQ/T|AQ|HG/T|HG|SH/T|SH|JGJ|HJ|DB\d{2}(?:/T)?"
    r"|NFPA|SEMI|ISO|IEC|ASTM|OSHA)\s*[A-Z0-9]+(?:[.\-/][A-Z0-9]+)*(?:-\d{4})?"
    r"|Q/[A-Za-z0-9._-]+)\b"
)
_NEG_COMMIT_RE = re.compile(
    r"(?:本次|现场|暂|本方案|施工期间|一律)?"
    r"(?:不配备|不配|未配备|未配置|不配置|不设置|不设|免配|取消配备|暂不配置|不安装|未设置)"
    r"[^\n。；;，,]{1,32}"
)
_CANON_ZIP_PARTS = {
    "[content_types].xml": "[Content_Types].xml",
    "_rels/.rels": "_rels/.rels",
    "word/document.xml": "word/document.xml",
    "word/styles.xml": "word/styles.xml",
    "word/comments.xml": "word/comments.xml",
    "word/_rels/document.xml.rels": "word/_rels/document.xml.rels",
}


@dataclass(slots=True)
class ParsedDraftSlice:
    seq_no: int
    chapter_label: str
    locator_type: str
    locator: dict[str, Any]
    slice_text: str
    mentioned_docs: list[str]


def fix_docx_zip_casing(raw_bytes: bytes) -> bytes:
    """Normalize OA/WPS non-canonical OOXML archive entry names in memory."""
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zin:
        names = zin.namelist()
        if not any(_CANON_ZIP_PARTS.get(n.lower(), n) != n for n in names):
            return raw_bytes
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                canon = _CANON_ZIP_PARTS.get(info.filename.lower(), info.filename)
                zout.writestr(canon, zin.read(info.filename))
        return buf.getvalue()


def extract_mentioned_docs(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for m in _GUILLEMET_RE.finditer(text):
        seen[f"《{m.group(1).strip()}》"] = None
    for m in _STD_CODE_RE.finditer(text):
        seen[re.sub(r"\s+", " ", m.group(0).strip())] = None
    return list(seen.keys())


def extract_negative_commitments(text: str) -> list[str]:
    return [m.group(0).strip() for m in _NEG_COMMIT_RE.finditer(text)]


def _para_accepted_text(p_elem: ET.Element) -> str:
    chunks: list[str] = []
    for node in p_elem:
        if node.tag in (f"{W_TAG}del", f"{W_TAG}moveFrom"):
            continue
        for t in node.iter(f"{W_TAG}t"):
            if t.text:
                chunks.append(t.text)
    return "".join(chunks).strip()


def _is_plain_heading(text: str) -> bool:
    if len(text) > 48 or text.endswith(("。", "；", "！", "？", "：", ";", ":")):
        return False
    return bool(_HEADING_RE.match(text))


def _is_docx_heading(p_elem: ET.Element, text: str) -> bool:
    p_pr = p_elem.find(f"{W_TAG}pPr")
    if p_pr is not None:
        st = p_pr.find(f"{W_TAG}pStyle")
        val = (st.get(f"{W_TAG}val") or "").lower() if st is not None else ""
        if "heading" in val or val.startswith("标题"):
            return True
    return _is_plain_heading(text)


def _slice_docx(raw_bytes: bytes) -> list[ParsedDraftSlice]:
    norm_bytes = fix_docx_zip_casing(raw_bytes)
    with zipfile.ZipFile(io.BytesIO(norm_bytes), "r") as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find(f"{W_TAG}body")
    if body is None:
        return []
    slices: list[ParsedDraftSlice] = []
    chapter = "总则/正文"
    p_idx, t_idx, seq = 0, 0, 0
    for block in body:
        if block.tag == f"{W_TAG}p":
            txt = _para_accepted_text(block)
            if txt:
                if _is_docx_heading(block, txt):
                    chapter = txt
                seq += 1
                loc: dict[str, Any] = {"para_index": p_idx}
                negs = extract_negative_commitments(txt)
                if negs:
                    loc["negative_commitments"] = negs
                slices.append(ParsedDraftSlice(seq, chapter, "docx_para", loc, txt, extract_mentioned_docs(txt)))
            p_idx += 1
        elif block.tag == f"{W_TAG}tbl":
            rows = [" | ".join(_para_accepted_text(p) for p in tr.iter(f"{W_TAG}p")).strip() for tr in block.iter(f"{W_TAG}tr")]
            txt = "\n".join(r for r in rows if r)
            if txt:
                seq += 1
                loc = {"table_index": t_idx}
                negs = extract_negative_commitments(txt)
                if negs:
                    loc["negative_commitments"] = negs
                slices.append(ParsedDraftSlice(seq, chapter, "docx_table", loc, txt, extract_mentioned_docs(txt)))
            t_idx += 1
    return slices


def parse_draft_file(file_path: str | pathlib.Path) -> tuple[str, list[ParsedDraftSlice]]:
    """Return (file_sha256, slices) for .docx, .pdf, or plain-text draft."""
    path = pathlib.Path(file_path)
    raw = path.read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return sha256, _slice_docx(raw)
    if suffix == ".pdf":
        reader = PdfReader(io.BytesIO(raw))
        out: list[ParsedDraftSlice] = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if not txt:
                continue
            first_line = txt.splitlines()[0].strip()
            chap = first_line if _is_plain_heading(first_line) else f"Page {idx}"
            loc: dict[str, Any] = {"page": idx}
            negs = extract_negative_commitments(txt)
            if negs:
                loc["negative_commitments"] = negs
            out.append(ParsedDraftSlice(len(out) + 1, chap, "pdf_page", loc, txt, extract_mentioned_docs(txt)))
        return sha256, out
    text = raw.decode("utf-8", errors="replace")
    chapter, out, seq = "总则/正文", [], 0
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#") or _is_plain_heading(line):
            chapter = line.lstrip("# ").strip() or chapter
        seq += 1
        loc = {"line_no": line_no}
        negs = extract_negative_commitments(line)
        if negs:
            loc["negative_commitments"] = negs
        out.append(ParsedDraftSlice(seq, chapter, "text_line", loc, line, extract_mentioned_docs(line)))
    return sha256, out
