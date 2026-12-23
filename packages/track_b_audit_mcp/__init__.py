# SPDX-License-Identifier: MIT
"""Track B: Host-agnostic 6-Tool + Prompts MCP Server, RAG-Office/RAG-OCR ephemeral sandbox, and citation post-check."""

from .citation_check import CitationPostChecker
from .docx_comments import (
    export_commented_audit_docx,
    export_redline_comparison_docx,
    extract_docx_comments,
    synthesize_baseline_docx_from_slices,
)
from .engine import TrackBAuditEngine
from .ledger import AuditHandoffService
from .mcp_server import (
    COMPLIANCE_ADVISOR_INSTRUCTIONS,
    SUPPORTED_MCP_PROTOCOL_VERSIONS,
    ComplianceMcpServer,
    build_mcp_prompt_definitions,
    build_mcp_tool_definitions,
    render_mcp_prompt,
    serve_mcp_stdio,
    serve_mcp_streams,
)
from .mock_kb import InMemoryCoreKb, expand_region_cascade
from .sandbox_db import EphemeralSandboxStore
from .slicer import (
    ParsedDraftSlice,
    extract_mentioned_docs,
    extract_negative_commitments,
    fix_docx_zip_casing,
    parse_draft_file,
)

__all__ = [
    "COMPLIANCE_ADVISOR_INSTRUCTIONS",
    "SUPPORTED_MCP_PROTOCOL_VERSIONS",
    "AuditHandoffService",
    "CitationPostChecker",
    "ComplianceMcpServer",
    "EphemeralSandboxStore",
    "InMemoryCoreKb",
    "ParsedDraftSlice",
    "TrackBAuditEngine",
    "build_mcp_prompt_definitions",
    "build_mcp_tool_definitions",
    "expand_region_cascade",
    "export_commented_audit_docx",
    "export_redline_comparison_docx",
    "extract_docx_comments",
    "extract_mentioned_docs",
    "extract_negative_commitments",
    "fix_docx_zip_casing",
    "parse_draft_file",
    "render_mcp_prompt",
    "serve_mcp_stdio",
    "serve_mcp_streams",
    "synthesize_baseline_docx_from_slices",
]
