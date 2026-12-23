# SPDX-License-Identifier: MIT
"""Administrative region upward cascade & privacy-safe online query sanitization."""

from __future__ import annotations

import re
from typing import Any

_SIX_DIGIT_ADMIN_RE = re.compile(r"^\d{6}$")
_WORKSHOP_AND_CODE_RE = re.compile(
    r"(?:Q/[A-Za-z0-9._-]+|FAB-?\d+(?:[一二三四五六七八九十0-9]+号?(?:厂房|车间|产线))?|[A-Za-z0-9_-]*[一二三四五六七八九十0-9]+号?(?:厂房|车间|产线|罐区|仓库)|[A-Za-z0-9_-]+车间|\b\d+(?:\.\d+)?\s*(?:m3/h|m³/h|mg/m3|mg/m³|ppm|kPa|MPa|m|h|℃|°C)\b)",
    re.IGNORECASE,
)
_CORP_SUFFIX_RE = re.compile(r"(?:股份有限公司|有限责任公司|集团有限公司|有限公司|集团|公司|厂|企业)$")


def expand_region_ancestors(region_code: str | None) -> list[str]:
    """Expand a region code upward along the GB/T 2260 administrative hierarchy.

    Example:
        '320571' (Suzhou Industrial Park) -> ['CN', '320000', '320500', '320571']
        '310115' (Shanghai Pudong)        -> ['CN', '310000', '310100', '310115']
        'CN'                              -> ['CN']
    """
    raw = (region_code or "CN").strip().upper()
    if not raw or raw == "CN":
        return ["CN"]
    if not _SIX_DIGIT_ADMIN_RE.match(raw):
        return ["CN", raw] if raw.startswith("CN-") else [raw]

    chain: list[str] = ["CN"]
    prov = f"{raw[:2]}0000"
    city = f"{raw[:4]}00"
    for code in (prov, city, raw):
        if code not in chain:
            chain.append(code)
    return chain


def is_international_doc(region_code: str | None, language: str | None, norm_std_code: str = "") -> bool:
    """Determine whether a document belongs to the international/foreign track."""
    reg = (region_code or "CN").strip().upper()
    if reg == "INTL" or (reg != "CN" and not _SIX_DIGIT_ADMIN_RE.match(reg) and not reg.startswith("CN-")):
        return True
    code_up = norm_std_code.upper()
    intl_prefixes = ("SEMI", "NFPA", "OSHA", "ASTM", "ASME", "ANSI", "IEC", "ISO", "EN", "FM", "UL")
    return (language == "en") and code_up.startswith(intl_prefixes)


def region_matches_enterprise(doc_region_code: str | None, enterprise_region_code: str | None) -> bool:
    """Check if a domestic document's region applies to the active enterprise's ancestor chain."""
    doc_reg = (doc_region_code or "CN").strip().upper()
    if doc_reg in ("", "CN", "ALL"):
        return True
    allowed = set(expand_region_ancestors(enterprise_region_code))
    return doc_reg in allowed


def sanitize_online_search_suggestion(
    raw_query: str,
    enterprise: dict[str, Any] | None = None,
    extra_sensitive_terms: list[str] | None = None,
) -> str:
    """Strip enterprise names, brand stems, workshop codes, and secret numerical values (BM-04)."""
    cleaned = raw_query
    forbidden: list[str] = list(extra_sensitive_terms or [])
    if enterprise:
        ent_name = str(enterprise.get("enterprise_name") or "").strip()
        if ent_name:
            forbidden.append(ent_name)
            # Extract core stem & parenthetical parts e.g. '阿斯麦半导体（苏州）有限公司' -> '阿斯麦半导体'
            no_paren = re.sub(r"[（(][^）)]*[）)]", "", ent_name).strip()
            stem = _CORP_SUFFIX_RE.sub("", no_paren).strip()
            for candidate in (no_paren, stem):
                if len(candidate) >= 2:
                    forbidden.append(candidate)
        bg = str(enterprise.get("background_note") or "")
        forbidden.extend(re.findall(r"[A-Za-z]{2,}[-_]?\d+", bg))

    for term in sorted(set(forbidden), key=len, reverse=True):
        if term:
            cleaned = re.sub(re.escape(term), " ", cleaned, flags=re.IGNORECASE)

    cleaned = _WORKSHOP_AND_CODE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\b\d+(?:\.\d+)?\b", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "相关地方合规标准规范"
