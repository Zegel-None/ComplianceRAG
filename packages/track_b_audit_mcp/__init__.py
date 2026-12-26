# SPDX-License-Identifier: MIT
"""Track B: Host-agnostic 3-Tool + Prompt Read-Only Compliance MCP Server and deterministic citation post-check."""

from .citation_check import CitationPostChecker, normalize_doc_token
from .engine import TrackBAuditEngine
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

__all__ = [
    "COMPLIANCE_ADVISOR_INSTRUCTIONS",
    "SUPPORTED_MCP_PROTOCOL_VERSIONS",
    "CitationPostChecker",
    "ComplianceMcpServer",
    "InMemoryCoreKb",
    "TrackBAuditEngine",
    "build_mcp_prompt_definitions",
    "build_mcp_tool_definitions",
    "expand_region_cascade",
    "normalize_doc_token",
    "render_mcp_prompt",
    "serve_mcp_stdio",
    "serve_mcp_streams",
]
