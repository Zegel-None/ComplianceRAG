# SPDX-License-Identifier: MIT
"""RAG-8 Track A: Core Compliance Knowledge Base, 3+1 Mechanical Adapters, & Unified Hybrid Search."""

from __future__ import annotations

from .adapters import (
    CN_SDS_STATUTORY_BASIS,
    AdapterRegistry,
    GenericFallbackAdapter,
    NatStandardAdapter,
    Sds16SecAdapter,
    StatuteLawAdapter,
    build_default_adapter_registry,
)
from .backup import export_kb_backup_zip, restore_kb_backup_zip
from .hashing import (
    build_clause_anchor_uri,
    compute_card_meta_hash,
    compute_card_normative_digest,
)
from .hotfix import InPlaceHotfixEngine
from .ingest import BatchIngestEngine
from .lance_index import LanceProbeIndex, UnifiedMultilingualEmbedder
from .ocr_probe import evaluate_ocr_quality
from .region import (
    expand_region_ancestors,
    region_matches_enterprise,
    sanitize_online_search_suggestion,
)
from .search import HybridKbSearchEngine
from .service import CoreKbService
from .sqlite_kb import SqliteKbStore
from .units import (
    DimensionalityConversionForbiddenError,
    append_metric_reference_brackets,
    convert_pure_physical_unit,
)

__all__ = [
    "CN_SDS_STATUTORY_BASIS",
    "AdapterRegistry",
    "BatchIngestEngine",
    "CoreKbService",
    "DimensionalityConversionForbiddenError",
    "GenericFallbackAdapter",
    "HybridKbSearchEngine",
    "InPlaceHotfixEngine",
    "LanceProbeIndex",
    "NatStandardAdapter",
    "Sds16SecAdapter",
    "SqliteKbStore",
    "StatuteLawAdapter",
    "UnifiedMultilingualEmbedder",
    "append_metric_reference_brackets",
    "build_clause_anchor_uri",
    "build_default_adapter_registry",
    "compute_card_meta_hash",
    "compute_card_normative_digest",
    "convert_pure_physical_unit",
    "evaluate_ocr_quality",
    "expand_region_ancestors",
    "export_kb_backup_zip",
    "region_matches_enterprise",
    "restore_kb_backup_zip",
    "sanitize_online_search_suggestion",
]
