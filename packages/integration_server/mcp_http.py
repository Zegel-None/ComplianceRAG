# SPDX-License-Identifier: MIT
"""MCP transports for the Track B 3-tool read-only server: Streamable-HTTP style `POST /mcp` + stdio helper."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from packages.track_b_audit_mcp import ComplianceMcpServer
from packages.track_b_audit_mcp.mcp_server import SUPPORTED_MCP_PROTOCOL_VERSIONS

SUPPORTED_PROTOCOL_VERSIONS = SUPPORTED_MCP_PROTOCOL_VERSIONS


class NegotiatingMcpServer(ComplianceMcpServer):
    """Track B server + MCP protocol-version negotiation (echo the client's version when supported)."""

    async def handle_rpc(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        try:
            resp = await super().handle_rpc(msg)
        except Exception as exc:  # noqa: BLE001 - never let a tool crash the transport
            if msg.get("id") is None:
                return None
            if msg.get("method") == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": msg.get("id"),
                    "result": {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True},
                }
            return _rpc_error(-32603, f"Internal error: {type(exc).__name__}: {exc}", msg.get("id"))
        if resp is not None and msg.get("method") == "initialize" and "result" in resp:
            requested = str((msg.get("params") or {}).get("protocolVersion") or "")
            if requested in SUPPORTED_PROTOCOL_VERSIONS:
                resp["result"]["protocolVersion"] = requested
        return resp


def _rpc_error(code: int, message: str, req_id: Any = None) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def build_mcp_router(get_server: Any) -> APIRouter:
    """`get_server()` returns the live NegotiatingMcpServer (resolved per request from app state)."""
    router = APIRouter(tags=["MCP"])

    @router.post("/mcp")
    async def mcp_post(request: Request) -> Response:
        ctype = request.headers.get("content-type", "")
        if "application/json" not in ctype:
            return JSONResponse(_rpc_error(-32700, "Content-Type must be application/json"), status_code=415)
        try:
            payload = json.loads(await request.body())
        except (ValueError, UnicodeDecodeError):
            return JSONResponse(_rpc_error(-32700, "Parse error"), status_code=400)
        server: NegotiatingMcpServer = get_server()
        msgs = payload if isinstance(payload, list) else [payload]
        if not msgs or not all(isinstance(m, dict) for m in msgs):
            return JSONResponse(_rpc_error(-32600, "Invalid Request"), status_code=400)
        replies = [r for r in [await server.handle_rpc(m) for m in msgs] if r is not None]
        if not replies:
            return Response(status_code=202)  # notifications / responses only
        body = replies if isinstance(payload, list) else replies[0]
        return JSONResponse(body, headers={"MCP-Protocol-Version": SUPPORTED_PROTOCOL_VERSIONS[0]})

    @router.get("/mcp")
    async def mcp_get() -> Response:
        # This server does not open server-initiated SSE streams (allowed by the Streamable HTTP spec).
        return Response(status_code=405, headers={"Allow": "POST"})

    @router.delete("/mcp")
    async def mcp_delete() -> Response:
        return Response(status_code=405, headers={"Allow": "POST"})

    return router
