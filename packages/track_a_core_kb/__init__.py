# SPDX-License-Identifier: MIT
"""ComplianceRAG Track A: Core Compliance Knowledge Base powered by `omega-ir v1.2`, `RAG-OCR`, `RAG-Office`, & `RAG-Retrieval`."""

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
from .bridges import (
    OcrWorkerBridge,
    parse_office_document_to_handoff,
    resolve_rag_ocr_paths,
)
from .chemical_aliases import BUILTIN_CHEMICAL_ALIASES, resolve_query_chemical_aliases
from .hashing import (
    build_clause_anchor_uri,
    compute_card_meta_hash,
    compute_card_normative_digest,
    parse_clause_anchor_uri,
)
from .hotfix import InPlaceHotfixEngine
from .ingest import BatchIngestEngine
from .lance_index import (
    DEFAULT_EMBED_DIM,
    LANCE_TABLE_NAME,
    LanceProbeIndex,
    UnifiedMultilingualEmbedder,
    build_rag_chunks_schema,
    shutdown_managed_embed_server,
)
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
    "BUILTIN_CHEMICAL_ALIASES",
    "CN_SDS_STATUTORY_BASIS",
    "DEFAULT_EMBED_DIM",
    "LANCE_TABLE_NAME",
    "AdapterRegistry",
    "BatchIngestEngine",
    "CoreKbService",
    "DimensionalityConversionForbiddenError",
    "GenericFallbackAdapter",
    "HybridKbSearchEngine",
    "InPlaceHotfixEngine",
    "LanceProbeIndex",
    "NatStandardAdapter",
    "OcrWorkerBridge",
    "Sds16SecAdapter",
    "SqliteKbStore",
    "StatuteLawAdapter",
    "UnifiedMultilingualEmbedder",
    "append_metric_reference_brackets",
    "build_clause_anchor_uri",
    "build_default_adapter_registry",
    "build_rag_chunks_schema",
    "compute_card_meta_hash",
    "compute_card_normative_digest",
    "convert_pure_physical_unit",
    "evaluate_ocr_quality",
    "expand_region_ancestors",
    "export_kb_backup_zip",
    "parse_clause_anchor_uri",
    "parse_office_document_to_handoff",
    "region_matches_enterprise",
    "resolve_query_chemical_aliases",
    "resolve_rag_ocr_paths",
    "restore_kb_backup_zip",
    "sanitize_online_search_suggestion",
    "shutdown_managed_embed_server",
]
