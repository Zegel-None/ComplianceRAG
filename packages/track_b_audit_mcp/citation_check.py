# SPDX-License-Identifier: MIT
"""CitationPostCheck: deterministic AnchorURI/deeplink/statute-article guardrail, missing-doc pass-through, and query desensitization."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlsplit

from contracts.py.models import CitationVerifyRequest, CitationVerifyResult


def normalize_doc_token(raw: str) -> str:
    unwrapped = raw.strip().strip("《》()（）[]【】 \t")
    stem = re.sub(r"\.(docx|pdf|xlsx|xls|xlsb|ods|txt|md)$", "", unwrapped, flags=re.IGNORECASE)
    return re.sub(r"[\s《》()（）\[\]【】\-_/.,:：;；]+", "", stem).casefold()

_MD_LINK_RE = re.compile(r"(?:\[\[([^\]]*)\]\]|\[([^\]]*)\])\(([^)\r\n]+)\)")
_OMEGA_URI_RE = re.compile(r"omega://[^\s)<>`，。；;]+")
_CLAUSE_ID_RE = re.compile(r"\b[A-Za-z0-9_.-]+::[A-Za-z0-9_.-]+\b")
_GUILLEMET_RE = re.compile(r"《([^《》\r\n]{2,80})》")
_STRUCTURAL_META_TITLES_RE = re.compile(
    r"^(?:条文说明|修订说明|编制说明|附则|总则|第\s*[0-9一二三四五六七八九十]+\s*号修改单|修改单)$"
)
_STD_CODE_RE = re.compile(
    r"\b(?:(?:GB/T|GBZ/T|GBZ|GB|AQ/T|AQ|HG/T|HG|SH/T|SH|JGJ|HJ|DB\d{2}(?:/T)?"
    r"|NFPA|SEMI|ISO|IEC|ASTM|OSHA)\s*[A-Z0-9]+(?:[.\-/][A-Z0-9]+)*(?:-\d{4})?"
    r"|Q/[A-Za-z0-9._-]+)\b"
)
_PROSE_DOTTED_CLAUSE_RE = re.compile(
    r"((?:GB/T|GBZ/T|GBZ|GB|AQ/T|AQ|HG/T|HG|SH/T|SH|JGJ|HJ|DB\d{2}(?:/T)?|NFPA|SEMI|ISO|IEC|ASTM|OSHA)\s*[A-Z0-9.\-/]+)"
    r"\s*第?\s*(\d+(?:\.\d+)+)\s*条?"
)
_AFTER_GUILLEMET_CLAUSE_RE = re.compile(
    r"^\s*(?:中\s*|的\s*)?(?P<raw_ref>"
    r"第\s*(?P<art_tok>[零〇一二三四五六七八九十百千万两0-9]+(?:\.[0-9]+)*)\s*条"
    r"(?:\s*第\s*[零〇一二三四五六七八九十百千万两0-9]+\s*款)?"
    r"|(?P<dot_tok>\d+(?:\.\d+)+)\s*条?"
    r")"
)
_PREFIX_BASIS_CUE_RE = re.compile(
    r"(?:依据|根据|按照|按|依照|依|参照|参考|参见|详见|见|对照|对比|比照|"
    r"违反|违背|抵触|不符合|不满足|符合|满足|遵循|遵守|执行|适用|引自|出自|援引|落实|规定于|载于)"
    r"[^\n。；;！!？?《》]{0,16}$"
)
_SUFFIX_BASIS_CUE_RE = re.compile(
    r"^\s*(?:规定|要求|有关规定|相关规定|有关要求|相关要求|标准|规范|条款|条文|罚则|指出|明确)"
)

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

_CN_DIGITS: dict[str, int] = {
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
_CN_UNITS: dict[str, int] = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _cn_numeral_to_int(token: str) -> int | None:
    s = token.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0
    section = 0
    current = 0
    for ch in s:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if unit == 10000:
                section = (section + current) * unit
                total += section
                section = 0
                current = 0
            else:
                if current == 0:
                    current = 1
                section += current * unit
                current = 0
        else:
            return None
    return total + section + current


def _canonical_clause_tokens(raw_clause: str) -> set[str]:
    decoded = unquote(raw_clause).strip()
    if not decoded:
        return set()
    tokens: set[str] = {decoded, decoded.casefold()}

    m_art = re.match(r"^第\s*([零〇一二三四五六七八九十百千万两0-9]+(?:\.[0-9]+)*)\s*条", decoded)
    if m_art:
        inner = m_art.group(1).strip()
        if "." in inner:
            tokens.add(inner)
            tokens.add(f"第{inner}条")
        else:
            n = _cn_numeral_to_int(inner)
            if n is not None:
                tokens.add(str(n))
                tokens.add(f"第{n}条")

    m_id_art = re.match(r"^(?:cl|art|article|sec)[_-]?(\d+)$", decoded, flags=re.IGNORECASE)
    if m_id_art:
        num_str = str(int(m_id_art.group(1)))
        tokens.add(num_str)
        tokens.add(f"第{num_str}条")

    m_id_dot = re.match(r"^(?:cl|sec)[_-](\d+(?:_\d+)+)$", decoded, flags=re.IGNORECASE)
    if m_id_dot:
        dotted = m_id_dot.group(1).replace("_", ".")
        tokens.add(dotted)

    if decoded.isdigit():
        num_str = str(int(decoded))
        tokens.add(num_str)
        tokens.add(f"第{num_str}条")
    elif re.match(r"^\d+(?:\.\d+)+$", decoded):
        tokens.add(decoded)
        tokens.add(f"第{decoded}条")

    return tokens


def _parse_omega_std_and_clause(uri: str) -> tuple[str, str]:
    body = unquote(uri).removeprefix("omega://").split("?", 1)[0]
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
        clause_tokens_by_cid: dict[str, set[str]] = {}

        for uri in allowed_uris:
            std_tok, c_path = _parse_omega_std_and_clause(uri)
            if std_tok:
                allowed_stds.add(std_tok)
                if c_path:
                    allowed_clauses_by_std.setdefault(std_tok, set()).update(_canonical_clause_tokens(c_path))

        for cid in allowed_cids:
            doc_part, _, cl_part = cid.partition("::")
            doc_prefix = normalize_doc_token(doc_part)
            ctoks = _canonical_clause_tokens(cl_part)
            clause_tokens_by_cid[cid] = ctoks
            if doc_prefix:
                allowed_stds.add(doc_prefix)
                if ctoks:
                    allowed_clauses_by_std.setdefault(doc_prefix, set()).update(ctoks)

        input_norms = [normalize_doc_token(x) for x in req.input_mentioned_doc_names if normalize_doc_token(x)]
        title_to_std_aliases: dict[str, set[str]] = {}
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
            line_gm_matches = list(_GUILLEMET_RE.finditer(line))
            for idx_g, gm in enumerate(line_gm_matches):
                inner_title = gm.group(1).strip()
                if _STRUCTURAL_META_TITLES_RE.match(inner_title):
                    continue
                title_raw = f"《{inner_title}》"
                t_norm = normalize_doc_token(title_raw)
                is_kb_known = any(t_norm and (t_norm in k or k in t_norm) for k in allowed_stds) or (
                    t_norm in title_to_std_aliases
                )
                is_in_input = any(t_norm and (t_norm in inp or inp in t_norm) for inp in input_norms)

                span_valid_uris: list[str] = []
                span_valid_cids: list[str] = []
                if idx_g < len(orig_gm_matches):
                    seg_start = orig_gm_matches[idx_g].start()
                    seg_end = orig_gm_matches[idx_g + 1].start() if idx_g + 1 < len(orig_gm_matches) else len(orig_line)
                    seg = orig_line[seg_start:seg_end]
                    for ml in _MD_LINK_RE.finditer(seg):
                        tgt = ml.group(3).strip()
                        if tgt in allowed_uris:
                            span_valid_uris.append(tgt)
                        elif "reader" in tgt and ("clause_id=" in tgt or "anchor_uri=" in tgt):
                            qs = parse_qs(urlsplit(tgt).query)
                            for av in (unquote(v) for v in qs.get("anchor_uri", [])):
                                if av in allowed_uris:
                                    span_valid_uris.append(av)
                            for cv in (unquote(v) for v in qs.get("clause_id", [])):
                                if cv in allowed_cids:
                                    span_valid_cids.append(cv)
                    for u in allowed_uris:
                        if u in seg and u not in span_valid_uris:
                            span_valid_uris.append(u)

                span_has_valid_anchor = bool(span_valid_uris or span_valid_cids)
                if t_norm and span_valid_uris:
                    for u in span_valid_uris:
                        u_std, _ = _parse_omega_std_and_clause(u)
                        if u_std:
                            title_to_std_aliases.setdefault(t_norm, set()).add(u_std)

                next_gm_pos = line_gm_matches[idx_g + 1].start() if idx_g + 1 < len(line_gm_matches) else len(line)
                prev_gm_end = line_gm_matches[idx_g - 1].end() if idx_g > 0 else 0
                after_title = line[gm.end() : next_gm_pos]
                before_title = line[prev_gm_end : gm.start()]

                m_art = _AFTER_GUILLEMET_CLAUSE_RE.match(after_title)
                if m_art is not None:
                    raw_ref = re.sub(r"\s+", "", m_art.group("raw_ref"))
                    dot_tok = m_art.group("dot_tok")
                    art_tok = m_art.group("art_tok")
                    if dot_tok or (art_tok and "." in art_tok):
                        cited_key = (dot_tok or art_tok or "").strip()
                    else:
                        n_val = _cn_numeral_to_int(art_tok or "")
                        cited_key = str(n_val) if n_val is not None else (art_tok or "").strip()

                    if is_in_input and is_missing_ctx and not is_kb_known and not span_has_valid_anchor:
                        _allow_missing(title_raw)
                        continue

                    span_tokens: set[str] = set()
                    for u in span_valid_uris:
                        _, c_path = _parse_omega_std_and_clause(u)
                        span_tokens.update(_canonical_clause_tokens(c_path))
                    for c in span_valid_cids:
                        span_tokens.update(clause_tokens_by_cid.get(c, set()))

                    matched_std_keys = {
                        k for k in allowed_clauses_by_std if t_norm and (t_norm in k or k in t_norm)
                    } | {
                        k for k in title_to_std_aliases.get(t_norm, set()) if k in allowed_clauses_by_std
                    }
                    doc_tokens = (
                        set().union(*(allowed_clauses_by_std[k] for k in matched_std_keys))
                        if matched_std_keys
                        else set()
                    )

                    if span_has_valid_anchor:
                        if (span_tokens or doc_tokens) and cited_key not in (span_tokens | doc_tokens):
                            _flag_unknown(f"{title_raw}{raw_ref}")
                    else:
                        if doc_tokens and cited_key in doc_tokens:
                            continue
                        _flag_unknown(f"{title_raw}{raw_ref}")
                    continue

                if is_in_input and is_missing_ctx and not is_kb_known:
                    _allow_missing(title_raw)
                elif not is_kb_known and not span_has_valid_anchor and (
                    _PREFIX_BASIS_CUE_RE.search(before_title) is not None
                    or _SUFFIX_BASIS_CUE_RE.search(after_title) is not None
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
