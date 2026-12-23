# SPDX-License-Identifier: MIT
"""Core enums & open taxonomy constants compatible with omega-ir v1.2 primitives."""

from __future__ import annotations

from enum import StrEnum


class DocRole(StrEnum):
    EXTERNAL_NORM = "EXTERNAL_NORM"
    CORP_ACTIVE_RULE = "CORP_ACTIVE_RULE"
    HISTORICAL_ARCHIVE = "HISTORICAL_ARCHIVE"


class AuthorityTier(StrEnum):
    STATUTE_MANDATORY = "STATUTE_MANDATORY"      # Maps to omega-ir corpus_layer L1 / L2
    CORP_BINDING = "CORP_BINDING"                # Maps to omega-ir corpus_layer L4
    TECH_RECOMMENDED = "TECH_RECOMMENDED"        # Maps to omega-ir corpus_layer L3
    PRACTICE_REFERENCE = "PRACTICE_REFERENCE"    # Maps to omega-ir corpus_layer L5


class GenreAdapterId(StrEnum):
    """Phase 1 locked 3+1 mechanical adapters; open for future plug-in registration."""
    AUTO = "AUTO"
    NAT_STANDARD = "NAT_STANDARD"
    STATUTE_LAW = "STATUTE_LAW"
    SDS_16SEC = "SDS_16SEC"
    GENERIC_FALLBACK = "GENERIC_FALLBACK"


class ValidityStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"


class TrackScope(StrEnum):
    CN_ONLY = "CN_ONLY"
    INTL_ONLY = "INTL_ONLY"
    DUAL_COMPARE = "DUAL_COMPARE"


class OcrQualityFlag(StrEnum):
    AUTO_PASSED = "AUTO_PASSED"
    LOW_CONFIDENCE_WARN = "LOW_CONFIDENCE_WARN"


class AuditReviewMode(StrEnum):
    SUBORDINATE_PLAN = "SUBORDINATE_PLAN"
    SELF_RULE_REVISION = "SELF_RULE_REVISION"


class SubmissionKind(StrEnum):
    NEW_OR_FULL_REVISION = "NEW_OR_FULL_REVISION"
    SUPPLEMENT_ATTACHMENT = "SUPPLEMENT_ATTACHMENT"


class BackupExportScope(StrEnum):
    PERSONAL_GENERAL_ONLY = "PERSONAL_GENERAL_ONLY"
    WITH_ENTERPRISE_PRIVATE = "WITH_ENTERPRISE_PRIVATE"


# Default mapping from ComplianceRAG (doc_role, authority_tier) -> omega-ir corpus_layer
AUTHORITY_TO_CORPUS_LAYER: dict[AuthorityTier, str] = {
    AuthorityTier.STATUTE_MANDATORY: "L2",
    AuthorityTier.TECH_RECOMMENDED: "L3",
    AuthorityTier.CORP_BINDING: "L4",
    AuthorityTier.PRACTICE_REFERENCE: "L5",
}
