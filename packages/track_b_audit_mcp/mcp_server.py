# SPDX-License-Identifier: MIT
"""Host-agnostic 6-Tool Universal Compliance MCP Server (read-only against kb_store, isolated ephemeral sandbox)."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, BinaryIO

from pydantic import BaseModel

from contracts.api.mcp_tools_stub import UniversalComplianceMcpTools
from contracts.py.models import (
    CitationVerifyRequest,
    EphemeralStageRequest,
    SearchKbRequest,
)
from contracts.py.protocols import CoreKbProtocol, EphemeralAuditProtocol


def build_mcp_tool_definitions() -> list[dict[str, Any]]:
    """Return MCP JSON Schema definitions for the 6 locked universal compliance tools."""
    return [
        {
            "name": "get_active_enterprise_context",
            "description": "Fetch active enterprise region cascade, industry tag, notes, and open todo summary.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "search_compliance_kb",
            "description": "Hybrid search permanent kb_store (read-only) returning AnchorURI v1 & offline reader deep-links.",
            "inputSchema": SearchKbRequest.model_json_schema(),
        },
        {
            "name": "stage_ephemeral_audit_doc",
            "description": "Parse and slice draft document into TTL-isolated ephemeral_sandbox.db (never writes kb_store).",
            "inputSchema": EphemeralStageRequest.model_json_schema(),
        },
        {
            "name": "get_ephemeral_audit_slices",
            "description": "Paginate staged draft slices and AuditHandoffLedger progress state across long review turns.",
            "inputSchema": {
                "type": "object",
                "required": ["ledger_id"],
                "properties": {
                    "ledger_id": {"type": "string"},
                    "offset": {"type": "integer", "default": 0, "minimum": 0},
                    "limit": {"type": "integer", "default": 10, "minimum": 1},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "update_ephemeral_audit_ledger",
            "description": "Update audit findings, positive coverage, cross-doc checks, or export native commented .docx.",
            "inputSchema": {
                "type": "object",
                "required": ["ledger_id", "patch"],
                "properties": {
                    "ledger_id": {"type": "string"},
                    "patch": {"type": "object"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "verify_output_citations",
            "description": "Verify citation AnchorURIs/clause_ids, allow explicit missing-doc notices, block sensitive query leaks.",
            "inputSchema": CitationVerifyRequest.model_json_schema(),
        },
    ]


class ComplianceMcpServer:
    """6-Tool MCP JSON-RPC 2.0 server backed by CoreKbProtocol & EphemeralAuditProtocol DI."""

    SERVER_NAME = "rag8-compliance-mcp"
    SERVER_VERSION = "2.1.0"
    PROTOCOL_VERSION = "2024-11-05"

    def __init__(self, kb: CoreKbProtocol, audit: EphemeralAuditProtocol) -> None:
        self.tools_facade = UniversalComplianceMcpTools(kb=kb, audit=audit)
        self._tool_defs = build_mcp_tool_definitions()

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        args = dict(arguments or {})
        if name == "get_active_enterprise_context":
            return await self.tools_facade.get_active_enterprise_context()
        if name == "search_compliance_kb":
            return await self.tools_facade.search_compliance_kb(SearchKbRequest.model_validate(args))
        if name == "stage_ephemeral_audit_doc":
            return await self.tools_facade.stage_ephemeral_audit_doc(EphemeralStageRequest.model_validate(args))
        if name == "get_ephemeral_audit_slices":
            return await self.tools_facade.get_ephemeral_audit_slices(
                ledger_id=str(args["ledger_id"]),
                offset=int(args.get("offset", 0)),
                limit=int(args.get("limit", 10)),
            )
        if name == "update_ephemeral_audit_ledger":
            return await self.tools_facade.update_ephemeral_audit_ledger(
                ledger_id=str(args["ledger_id"]),
                patch=dict(args["patch"]),
            )
        if name == "verify_output_citations":
            return await self.tools_facade.verify_output_citations(CitationVerifyRequest.model_validate(args))
        raise KeyError(f"Unknown MCP tool: {name!r}")

    async def handle_rpc(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") or {}
        if req_id is None:
            return None

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": self.PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": self.SERVER_NAME, "version": self.SERVER_VERSION},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self._tool_defs}
            elif method == "tools/call":
                tname = str(params["name"])
                targs = dict(params.get("arguments") or {})
                raw_out = await self.call_tool(tname, targs)
                serializable = raw_out.model_dump() if isinstance(raw_out, BaseModel) else raw_out
                result = {
                    "content": [{"type": "text", "text": json.dumps(serializable, ensure_ascii=False)}],
                    "structuredContent": serializable,
                    "isError": False,
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except (KeyError, ValueError, TypeError, LookupError, OSError, RuntimeError) as exc:
            if method == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True},
                }
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}


def _read_framed_message(instream: BinaryIO) -> tuple[dict[str, Any] | None, str]:
    while True:
        line = instream.readline()
        if not line:
            return None, "jsonl"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                hdr = instream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = instream.read(length)
            return json.loads(body.decode("utf-8")), "lsp"
        return json.loads(stripped.decode("utf-8")), "jsonl"


def _write_framed_message(outstream: BinaryIO, msg: dict[str, Any], framing: str) -> None:
    payload = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    if framing == "lsp":
        outstream.write(f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload)
    else:
        outstream.write(payload + b"\n")
    outstream.flush()


async def serve_mcp_streams(server: ComplianceMcpServer, instream: BinaryIO, outstream: BinaryIO) -> int:
    """Serve MCP JSON-RPC requests from binary streams until EOF (supports JSONL and LSP Content-Length framing)."""
    while True:
        req, framing = _read_framed_message(instream)
        if req is None:
            return 0
        resp = await server.handle_rpc(req)
        if resp is not None:
            _write_framed_message(outstream, resp, framing)


def serve_mcp_stdio(kb: CoreKbProtocol, audit: EphemeralAuditProtocol) -> int:
    """Blocking stdio entrypoint for mounting Track B MCP server into any Agent harness."""
    server = ComplianceMcpServer(kb=kb, audit=audit)
    return asyncio.run(serve_mcp_streams(server, sys.stdin.buffer, sys.stdout.buffer))
