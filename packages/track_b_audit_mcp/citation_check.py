# SPDX-License-Identifier: MIT
"""CitationPostCheck: deterministic AnchorURI/deeplink verification, missing-doc pass-through, and query desensitization."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlsplit

from contracts.py.models import CitationVerifyRequest, CitationVerifyResult

from .ledger import normalize_doc_token

_MD_LINK_RE = re.compile(r"(?:\[\[([^\]]*)\]\]|\[([^\]]*)\])\(([^)\r\n]+)\)")
_OMEGA_URI_RE = re.compile(r"omega://[^\s)<>`，。；;]+")
_CLAUSE_ID_RE = re.compile(r"\b[A-Za-z0-9_.-]+::[A-Za-z0-9_.-]+\b")
_GUILLEMET_RE = re.compile(r"《([^《》\r\n]{2,80})》")
_STD_CODE_RE = re.compile(
    r"\b(?:(?:GB/T|GBZ/T|GBZ|GB|AQ/T|AQ|HG/T|HG|SH/T|SH|JGJ|HJ|DB\d{2}(?:/T)?"
    r"|NFPA|SEMI|ISO|IEC|ASTM|OSHA)\s*[A-Z0-9]+(?:[.\-/][A-Z0-9]+)*(?:-\d{4})?"
    r"|Q/[A-Za-z0-9._-]+)\b"
)
_PROSE_DOTTED_CLAUSE_RE = re.compile(
    r"((?:GB/T|GBZ|GB|AQ|HG/T|SH/T|NFPA|SEMI|ISO)\s*[A-Z0-9.\-/]+)\s*第?\s*(\d+(?:\.\d+)+)\s*条?"
)
_BASIS_CUE_RE = re.compile(r"(?:依据|根据|按照|参照|违反|符合|引自)\s*《([^《》\r\n]{2,80})》")

_MISSING_NOTICE_MARKERS: tuple[str, ...] = (
    "未上传",
    "未入库",
    "未收录",
    "未导入",
    "待补传",
    "待补件",
    "缺件",
    "缺失",
    "暂未收录",
    "暂未上传",
    "本地库未",
    "本地知识库暂未",
    "未提供",
    "支线断链",
    "MISSING_REFERENCED_DOC",
)

_SENSITIVE_QUERY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("CORP_ENTITY_CN", re.compile(r"[\u4e00-\u9fa5A-Za-z0-9（）()]{2,}(?:有限责任公司|股份有限公司|有限公司|集团公司|总公司|分公司)")),
    ("CORP_ENTITY_EN", re.compile(r"\b[A-Z][A-Za-z0-9&._ -]{1,30}\s+(?:Co\.,?\s*Ltd\.?|Ltd\.?|Inc\.?|Corp\.?|LLC)\b")),
    ("WORKSHOP_CODE", re.compile(r"(?:[A-Za-z0-9一二三四五六七八九十]+号|[A-Z]\d+|[Ff]ab\s*-?\s*\d+)(?:车间|厂房|仓库|库房|产线|工段|管廊|洁净室)")),
    ("CORP_STD_CODE", re.compile(r"\bQ/[A-Za-z0-9._-]+\b")),
    (
        "SECRET_PARAM",
        re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|‰|mg/m³|吨/年|(?:ppm|ppb|mg/m3|MPa|kPa|t/a)\b)", re.IGNORECASE),
    ),
)


def _parse_omega_std_and_clause(uri: str) -> tuple[str, str]:
    body = uri.removeprefix("omega://").split("?", 1)[0]
    parts = body.split("/", 1)
    rest = parts[1] if len(parts) == 2 else parts[0]
    std_ver, _, clause_path = rest.partition("#")
    std_code = std_ver.split("@", 1)[0]
    return normalize_doc_token(std_code), clause_path.strip()


def _has_missing_marker(text: str) -> bool:
    outside_titles = _GUILLEMET_RE.sub("《》", text)
    return any(mk in outside_titles for mk in _MISSING_NOTICE_MARKERS)


class CitationPostChecker:
    """Deterministic post-generation citation & privacy guardrail."""

    def verify(self, req: CitationVerifyRequest) -> CitationVerifyResult:
        allowed_uris = set(req.allowed_anchor_uris)
        allowed_cids = set(req.allowed_clause_ids)
        allowed_stds: set[str] = set()
        allowed_clauses_by_std: dict[str, set[str]] = {}

        for uri in allowed_uris:
            std_tok, c_path = _parse_omega_std_and_clause(uri)
            if std_tok:
                allowed_stds.add(std_tok)
                if c_path:
                    allowed_clauses_by_std.setdefault(std_tok, set()).add(c_path)
        for cid in allowed_cids:
            doc_prefix = normalize_doc_token(cid.split("::", 1)[0])
            if doc_prefix:
                allowed_stds.add(doc_prefix)

        input_norms = [normalize_doc_token(x) for x in req.input_mentioned_doc_names if normalize_doc_token(x)]
        unknown: list[str] = []
        allowed_missing: list[str] = []

        def _flag_unknown(item: str) -> None:
            if item and item not in unknown:
                unknown.append(item)

        def _allow_missing(item: str) -> None:
            if item and item not in allowed_missing:
                allowed_missing.append(item)

        md = req.draft_output_markdown
        for m_link in _MD_LINK_RE.finditer(md):
            target = m_link.group(3).strip()
            if target.startswith("omega://"):
                if target not in allowed_uris:
                    _flag_unknown(target)
            elif "reader" in target and ("clause_id=" in target or "anchor_uri=" in target):
                qs = parse_qs(urlsplit(target).query)
                a_vals = [unquote(v) for v in qs.get("anchor_uri", [])]
                c_vals = [unquote(v) for v in qs.get("clause_id", [])]
                if a_vals and any(a not in allowed_uris for a in a_vals):
                    _flag_unknown(target)
                if c_vals and any(c not in allowed_cids for c in c_vals):
                    _flag_unknown(target)

        def _strip_link_keep_label(m: re.Match[str]) -> str:
            return m.group(1) if m.group(1) is not None else (m.group(2) or "")

        raw_lines = md.splitlines()
        stripped_lines = [_MD_LINK_RE.sub(_strip_link_keep_label, ln) for ln in raw_lines]
        stripped_links = "\n".join(stripped_lines)
        for m_uri in _OMEGA_URI_RE.finditer(stripped_links):
            u = m_uri.group(0)
            if u not in allowed_uris:
                _flag_unknown(u)

        for m_cid in _CLAUSE_ID_RE.finditer(stripped_links):
            cid = m_cid.group(0)
            if cid not in allowed_cids:
                _flag_unknown(cid)

        in_missing_heading = False
        for orig_line, stripped_line in zip(raw_lines, stripped_lines, strict=True):
            line = stripped_line.strip()
            if not line:
                continue
            if line.startswith("#"):
                in_missing_heading = _has_missing_marker(line)
            is_missing_ctx = in_missing_heading or _has_missing_marker(line)

            for pm in _PROSE_DOTTED_CLAUSE_RE.finditer(line):
                p_std_raw, p_clause = pm.group(1).strip(), pm.group(2).strip()
                p_norm = normalize_doc_token(p_std_raw)
                matched_std_keys = [k for k in allowed_clauses_by_std if p_norm and (p_norm in k or k in p_norm)]
                if matched_std_keys:
                    known_paths = set().union(*(allowed_clauses_by_std[k] for k in matched_std_keys))
                    if any("." in kp for kp in known_paths) and p_clause not in known_paths:
                        _flag_unknown(f"{p_std_raw}#{p_clause}")

            for sm in _STD_CODE_RE.finditer(line):
                code_raw = re.sub(r"\s+", " ", sm.group(0).strip())
                c_norm = normalize_doc_token(code_raw)
                is_kb_known = any(c_norm and (c_norm in k or k in c_norm) for k in allowed_stds)
                if is_kb_known:
                    continue
                is_in_input = any(c_norm and (c_norm in inp or inp in c_norm) for inp in input_norms)
                if is_in_input and is_missing_ctx:
                    _allow_missing(code_raw)
                else:
                    _flag_unknown(code_raw)

            orig_gm_matches = list(_GUILLEMET_RE.finditer(orig_line))
            for idx_g, gm in enumerate(_GUILLEMET_RE.finditer(line)):
                title_raw = f"《{gm.group(1).strip()}》"
                t_norm = normalize_doc_token(title_raw)
                is_kb_known = any(t_norm and (t_norm in k or k in t_norm) for k in allowed_stds)
                is_in_input = any(t_norm and (t_norm in inp or inp in t_norm) for inp in input_norms)
                span_has_valid_anchor = False
                if idx_g < len(orig_gm_matches):
                    seg_start = orig_gm_matches[idx_g].start()
                    seg_end = orig_gm_matches[idx_g + 1].start() if idx_g + 1 < len(orig_gm_matches) else len(orig_line)
                    seg = orig_line[seg_start:seg_end]
                    span_has_valid_anchor = any(
                        m.group(3).strip() in allowed_uris for m in _MD_LINK_RE.finditer(seg)
                    ) or any(u in seg for u in allowed_uris)
                if is_in_input and is_missing_ctx and not is_kb_known:
                    _allow_missing(title_raw)
                elif (
                    not is_kb_known
                    and not span_has_valid_anchor
                    and any(gm.group(1).strip() == bm.group(1).strip() for bm in _BASIS_CUE_RE.finditer(line))
                ):
                    _flag_unknown(title_raw)

        leaked: list[str] = []
        query = (req.proposed_online_search_query or "").strip()
        if query:
            q_low = query.casefold()
            q_norm = normalize_doc_token(query)
            for term in req.forbidden_sensitive_terms:
                t = term.strip()
                if not t:
                    continue
                t_norm = normalize_doc_token(t)
                if (t.casefold() in q_low or (len(t_norm) >= 2 and t_norm in q_norm)) and t not in leaked:
                    leaked.append(t)
            for _, pat in _SENSITIVE_QUERY_PATTERNS:
                for hit in pat.finditer(query):
                    val = hit.group(0).strip()
                    if val and val not in leaked:
                        leaked.append(val)

        sanitized = len(leaked) == 0
        return CitationVerifyResult(
            passed=(len(unknown) == 0 and sanitized),
            unknown_basis_citations=unknown,
            allowed_missing_doc_mentions=allowed_missing,
            online_query_sanitized=sanitized,
            leaked_terms_in_query=leaked,
        )
