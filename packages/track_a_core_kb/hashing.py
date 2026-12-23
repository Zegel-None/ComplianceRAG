# SPDX-License-Identifier: MIT
"""Split content/status hashing & omega-ir v1.2 compatible AnchorURI utilities."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

try:
    from omega_ir import (
        build_anchor_uri as _omega_build_anchor_uri,
    )
    from omega_ir import (
        compute_deontic_level as _omega_deontic,
    )
    from omega_ir import (
        compute_normative_digest as _omega_digest,
    )
    from omega_ir import (
        compute_text_affix_hashes as _omega_affix,
    )
    from omega_ir import (
        safe_normalize_std_code as _omega_norm_std,
    )
    from omega_ir import (
        split_std_family_and_year as _omega_split_family,
    )
except ImportError:  # pragma: no cover
    _omega_build_anchor_uri = None
    _omega_deontic = None
    _omega_digest = None
    _omega_affix = None
    _omega_norm_std = None
    _omega_split_family = None

_PUNCT_STRIP = str.maketrans("", "", " \t\r\n，。；：、！？,.!?;:()（）【】[]《》<>\"'“”‘’-")
_STD_CLEAN_RE = re.compile(r"[^A-Za-z0-9\u4e00-\u9fff]+")
_FRAG_CLEAN_RE = re.compile(r"[^A-Za-z0-9._-]+")


def normalize_std_code_safe(raw: str, fallback: str = "UNKNOWN_STD") -> str:
    if _omega_norm_std is not None:
        return str(_omega_norm_std(raw, fallback=fallback))
    cleaned = _STD_CLEAN_RE.sub("", unicodedata.normalize("NFKC", str(raw or "").strip()))
    if not cleaned:
        return fallback
    return cleaned.upper() if cleaned.isascii() else cleaned


def split_std_family_safe(raw: str) -> tuple[str, str | None]:
    if _omega_split_family is not None:
        try:
            fam, yr = _omega_split_family(raw)
            return str(fam), (str(yr) if yr else None)
        except ValueError:
            pass
    code = normalize_std_code_safe(raw)
    m = re.match(r"^([A-Z]+\d+)(19\d{2}|20\d{2})$", code)
    if m:
        return m.group(1), m.group(2)
    return code, None


def infer_deontic_level(text: str) -> int:
    if _omega_deontic is not None:
        return int(_omega_deontic(text))
    t = unicodedata.normalize("NFKC", text)
    if any(k in t for k in ("必须", "严禁", "不得", "禁止", "shall not", "must")):
        return 4
    if any(k in t for k in ("不应", "应", "shall")):
        return 3
    if any(k in t for k in ("不宜", "宜", "推荐", "should")):
        return 2
    if any(k in t for k in ("不必", "允许", "可", "may")):
        return 1
    return 0


def compute_card_normative_digest(
    body_text: str,
    deontic_level: int = 0,
    is_mandatory_bold: bool = False,
) -> str:
    """Content hash (100% identical to omega-ir Salsa backdating normative_digest)."""
    if _omega_digest is not None:
        return str(_omega_digest(body_text, deontic_level=deontic_level, is_mandatory_bold=is_mandatory_bold))
    nfkc = unicodedata.normalize("NFKC", body_text).strip()
    core = nfkc.translate(_PUNCT_STRIP)
    material = f"v1|d={int(deontic_level)}|b={int(bool(is_mandatory_bold))}|{core}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def compute_card_meta_hash(
    *,
    validity_status: str = "ACTIVE",
    replaced_by_anchor_uri: str | None = None,
    authority_tier: str = "TECH_RECOMMENDED",
    effective_from: int = 0,
    effective_to: int = 9999999999,
    status_note: str = "",
) -> str:
    """Metadata/status hash: flipping validity_status changes meta_hash with zero re-embedding."""
    payload = (
        f"m1|vs={validity_status}|rep={replaced_by_anchor_uri or ''}"
        f"|at={authority_tier}|ef={int(effective_from)}|et={int(effective_to)}|sn={status_note.strip()}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def compute_affix_hashes(text: str) -> tuple[str, str]:
    if _omega_affix is not None:
        p, s = _omega_affix(text)
        return str(p), str(s)
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    p_h = hashlib.sha256(compact[:16].encode("utf-8")).hexdigest()[:16]
    s_h = hashlib.sha256((compact[-16:] if compact else "").encode("utf-8")).hexdigest()[:16]
    return p_h, s_h


def build_clause_anchor_uri(
    *,
    corpus_layer: str,
    norm_std_code: str,
    version_tag: str,
    clause_path: str,
    locator_type: str = "pdf_bbox",
    locator: dict[str, Any] | None = None,
) -> str:
    default_loc: dict[str, Any] = {"page": 1, "bbox": [0.0, 0.0, 1.0, 1.0], "rot": 0}
    loc_dict: dict[str, Any] = dict(locator) if locator else default_loc
    if loc_dict.get("bbox") is None and locator_type == "pdf_bbox":
        pg_raw = loc_dict.get("page", 1)
        rot_raw = loc_dict.get("rot", 0)
        loc_dict = {
            "page": int(pg_raw) if isinstance(pg_raw, (int, float, str)) else 1,
            "bbox": [0.0, 0.0, 1.0, 1.0],
            "rot": int(rot_raw) if isinstance(rot_raw, (int, float, str)) else 0,
        }
    if _omega_build_anchor_uri is not None:
        try:
            return str(_omega_build_anchor_uri(corpus_layer, norm_std_code, version_tag, clause_path, locator_type, loc_dict))
        except ValueError:
            pass
    norm_code = normalize_std_code_safe(norm_std_code)
    ver = _FRAG_CLEAN_RE.sub("_", str(version_tag or "v1")).strip("_") or "v1"
    cpath = _FRAG_CLEAN_RE.sub("_", str(clause_path or "root")).strip("_") or "root"
    payload = json.dumps(loc_dict, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return f"omega://{corpus_layer or 'L2'}/{norm_code}@{ver}#{cpath}?loc={locator_type}:{payload}"
