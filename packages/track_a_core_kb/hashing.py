# SPDX-License-Identifier: MIT
"""Split content/status hashing & AnchorURI v1 utilities directly delegated to `omega-ir v1.2`."""

from __future__ import annotations

import hashlib
from typing import Any

from omega_ir import (
    build_anchor_uri,
    compute_deontic_level,
    compute_normative_digest,
    compute_text_affix_hashes,
    normalize_pdf_locator,
    normalize_std_code,
    parse_anchor_uri,
    safe_normalize_std_code,
    split_std_family_and_year,
)


def normalize_std_code_safe(raw: str, fallback: str = "UNKNOWN_STD") -> str:
    """Normalize standard/document code via `omega_ir.safe_normalize_std_code`."""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return safe_normalize_std_code(fallback, fallback="UNKNOWN_STD")
    try:
        return normalize_std_code(cleaned)
    except ValueError:
        return safe_normalize_std_code(cleaned, fallback=fallback)


def split_std_family_safe(raw: str) -> tuple[str, str | None]:
    """Split standard family & year via `omega_ir.split_std_family_and_year`."""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return "UNKNOWN_STD", None
    try:
        fam, yr = split_std_family_and_year(cleaned)
        return str(fam), (str(yr) if yr else None)
    except ValueError:
        return normalize_std_code_safe(cleaned), None


def infer_deontic_level(text: str) -> int:
    """Delegate normative modality level (0..4) directly to `omega_ir.compute_deontic_level`."""
    return int(compute_deontic_level(text))


def compute_card_normative_digest(
    body_text: str,
    deontic_level: int = 0,
    is_mandatory_bold: bool = False,
) -> str:
    """Content hash (100% delegated to `omega_ir.compute_normative_digest`)."""
    return str(
        compute_normative_digest(
            body_text,
            deontic_level=int(deontic_level),
            is_mandatory_bold=bool(is_mandatory_bold),
        )
    )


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
    """Delegate 16-char prefix/suffix anti-drift hashes to `omega_ir.compute_text_affix_hashes`."""
    p_hash, s_hash = compute_text_affix_hashes(text)
    return str(p_hash), str(s_hash)


def build_clause_anchor_uri(
    *,
    corpus_layer: str,
    norm_std_code: str,
    version_tag: str,
    clause_path: str,
    locator_type: str = "pdf_bbox",
    locator: dict[str, Any] | None = None,
) -> str:
    """Build canonical `omega://` AnchorURI via `omega_ir.build_anchor_uri`."""
    layer = str(corpus_layer or "L2").strip() or "L2"
    norm_code = normalize_std_code_safe(norm_std_code)
    loc_type = str(locator_type or "pdf_bbox").strip() or "pdf_bbox"
    if loc_type == "pdf_bbox":
        base_loc: dict[str, Any] = dict(locator) if locator else {"page": 1, "bbox": [0.0, 0.0, 1.0, 1.0], "rot": 0}
        norm_loc = normalize_pdf_locator(base_loc)
        if "bbox" not in norm_loc or not norm_loc["bbox"]:
            norm_loc["bbox"] = [0.0, 0.0, 1.0, 1.0]
        norm_loc.setdefault("page", 1)
        norm_loc.setdefault("rot", 0)
        uri_loc = {k: norm_loc[k] for k in ("page", "bbox", "rot") if k in norm_loc}
    else:
        uri_loc = dict(locator) if locator else {"anchor_id": "root"}
    return str(
        build_anchor_uri(
            corpus_layer=layer,
            norm_std_code=norm_code,
            version_tag=str(version_tag or "v1"),
            clause_path=str(clause_path or "root"),
            locator_type=loc_type,
            locator=uri_loc,
        )
    )


def parse_clause_anchor_uri(anchor_uri: str) -> dict[str, Any]:
    """Parse canonical `omega://` AnchorURI via `omega_ir.parse_anchor_uri`."""
    return dict(parse_anchor_uri(anchor_uri))


__all__ = [
    "build_anchor_uri",
    "build_clause_anchor_uri",
    "compute_affix_hashes",
    "compute_card_meta_hash",
    "compute_card_normative_digest",
    "compute_deontic_level",
    "compute_normative_digest",
    "compute_text_affix_hashes",
    "infer_deontic_level",
    "normalize_std_code",
    "normalize_std_code_safe",
    "parse_anchor_uri",
    "parse_clause_anchor_uri",
    "split_std_family_and_year",
    "split_std_family_safe",
]
