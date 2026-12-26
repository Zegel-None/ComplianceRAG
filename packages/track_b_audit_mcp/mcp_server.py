# SPDX-License-Identifier: MIT
"""Host-agnostic 3-Tool + Native Prompt Universal Compliance MCP Server (strictly read-only against kb_store)."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, BinaryIO

from pydantic import BaseModel

from contracts.api.mcp_tools_stub import UniversalComplianceMcpTools
from contracts.py.models import (
    CitationVerifyRequest,
    SearchKbRequest,
)
from contracts.py.protocols import CitationGuardProtocol, CoreKbProtocol

SUPPORTED_MCP_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-06-18", "2025-03-26", "2024-11-05")

COMPLIANCE_ADVISOR_INSTRUCTIONS = (
    "ComplianceRAG 全行业本地合规知识引擎与引证校验 MCP 服务工作规程：\n"
    "1. 首步必调 `get_active_enterprise_context` 获取当前激活企业的属地行政级联（region_cascade）、行业标签、批注笔记与未完成待办（open_todos）。\n"
    "2. 若 `search_compliance_kb` 返回 `has_intl_stds_in_kb=True` 且用户未指明标准口径，先询问“仅国内（CN_ONLY）/ 仅国外（INTL_ONLY）/ 国内外并列对比（DUAL_COMPARE）”；"
    "并列对比保留 LFL/RTO/BOE/cfm 等专业英文缩写不硬翻，译出英文全称，客观呈现差异不替工程师硬拍板。\n"
    "3. 涉及存量老厂房/老设备新老划断时，核实建设/投产阶段并开启 `include_superseded=True`；一词多物或浓度未明先追问（现场未定则多分支并行推演）；"
    "首次转换危化品俗称（如 片碱 -> 氢氧化钠）必须在首段显式注明映射关系。\n"
    "4. 工程设计公式查到原文与附图深链即停（不暗箱代算）；法定分级门槛在已有企业台账时透明摊开算式试算；"
    "跨专业正面冲突或大支线先完整回答主问题再提醒询问。\n"
    "5. 输出最终结论或脱敏外联检索词前，必调 `verify_output_citations` 确认 `passed=True`。"
)


def build_mcp_tool_definitions() -> list[dict[str, Any]]:
    """Return MCP JSON Schema definitions for the 3 locked read-only universal compliance tools."""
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
            "name": "verify_output_citations",
            "description": "Verify citation AnchorURIs/clause_ids/statute articles, allow explicit missing-doc notices, block sensitive query leaks.",
            "inputSchema": CitationVerifyRequest.model_json_schema(),
        },
    ]


def build_mcp_prompt_definitions() -> list[dict[str, Any]]:
    """Return MCP native prompt definition for `compliance_qa`."""
    return [
        {
            "name": "compliance_qa",
            "title": "顾问式树状合规问答 (Compliance Tree QA)",
            "description": "按企业属地级联、中外双轨口径、新老划断、化学品俗称显式过桥与引证真实性护栏执行顾问式分步合规问答。",
            "arguments": [
                {
                    "name": "question",
                    "description": "用户的合规咨询问题、物料名称或现场工况描述",
                    "required": True,
                },
                {
                    "name": "track_scope",
                    "description": "可选标准口径偏好：auto / CN_ONLY / INTL_ONLY / DUAL_COMPARE",
                    "required": False,
                },
                {
                    "name": "facility_stage",
                    "description": "可选项目阶段：未明 / 新建 / 改扩建 / 既有存量老厂房",
                    "required": False,
                },
            ],
        },
    ]


def render_mcp_prompt(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Render an MCP `GetPromptResult` payload for `compliance_qa`."""
    args = dict(arguments or {})
    if name == "compliance_qa":
        question = str(args.get("question") or "").strip()
        if not question:
            raise ValueError("Missing required prompt argument: 'question'")
        track_scope = str(args.get("track_scope") or "auto").strip()
        facility_stage = str(args.get("facility_stage") or "未明").strip()
        prompt_text = (
            f"请作为工业与 EHS 合规顾问，按以下树状逻辑推演纪律回答问题：\n"
            f"【用户问题】{question}\n"
            f"【当前预设口径】track_scope={track_scope} | 项目阶段={facility_stage}\n\n"
            "执行步骤与强制红线：\n"
            "1. 首步调用 `get_active_enterprise_context` 获取当前受审企业的行政属地级联（region_cascade）、行业标签与 open_todos 活上下文。\n"
            "2. 调用 `search_compliance_kb` 检索适用法规标准《总则/适用范围》及具体技术条款（附《条文说明》与工程附图深链）：\n"
            "   - 若 `has_intl_stds_in_kb=True` 且口径为 `auto`，先向用户确认“仅看国内法规、仅看国外标准，还是国内外并列对比？”；"
            "并列对比时保留 LFL/RTO/BOE/cfm 等专业缩写不硬翻，译出英文全称，客观对比差异与效力层级，绝不替工程师硬拍板。\n"
            "   - 若涉及既有存量老厂房/老设备新老划断，核实建设/投产时间并开启 `include_superseded=True` 同台调阅历史旧条文与修改单替代链。\n"
            "   - 遇到一词多物或浓度门槛未明先追问澄清；若用户答“现场还没定”，多分支并行推演各候选路径。首次转换危化品俗称（如 片碱 -> 氢氧化钠）必须在首段显式注明映射关系。\n"
            "   - 工程设计公式查到原文即停（不暗箱代算）；法定分级门槛在已有企业台账时透明摊开算式与取值来源试算。触发跨专业正面冲突或庞大新支线时，先答完主问题再提示严重性并询问是否展开。\n"
            "   - 若本地库存在基层政策留白需联网检索，外发词仅限“行政区划 + 通用政策主题词”，严禁夹带企业名、车间代号与机密参数。\n"
            "3. 正式输出前必须调用 `verify_output_citations` 校验全部原件深链 `[[n]](reader_deeplink_url)`、AnchorURI 与法规条号真实有效（`passed=True`）。"
        )
        return {
            "description": "ComplianceRAG 顾问式树状合规问答执行工作流",
            "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
        }

    raise KeyError(f"Unknown MCP prompt: {name!r}")


class ComplianceMcpServer:
    """3-Tool + Native Prompt MCP JSON-RPC 2.0 server backed by CoreKbProtocol & CitationGuardProtocol DI."""

    SERVER_NAME = "compliancerag-mcp"
    SERVER_VERSION = "0.1.1"
    PROTOCOL_VERSION = SUPPORTED_MCP_PROTOCOL_VERSIONS[0]
    SUPPORTED_PROTOCOL_VERSIONS = SUPPORTED_MCP_PROTOCOL_VERSIONS
    SERVER_INSTRUCTIONS = COMPLIANCE_ADVISOR_INSTRUCTIONS

    def __init__(self, kb: CoreKbProtocol, citation_guard: CitationGuardProtocol) -> None:
        self.tools_facade = UniversalComplianceMcpTools(kb=kb, citation_guard=citation_guard)
        self._tool_defs = build_mcp_tool_definitions()
        self._prompt_defs = build_mcp_prompt_definitions()

    def negotiate_protocol_version(self, client_version: str | None) -> str:
        req_ver = (client_version or "").strip()
        if req_ver in self.SUPPORTED_PROTOCOL_VERSIONS:
            return req_ver
        return self.PROTOCOL_VERSION

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        args = dict(arguments or {})
        if name == "get_active_enterprise_context":
            return await self.tools_facade.get_active_enterprise_context()
        if name == "search_compliance_kb":
            return await self.tools_facade.search_compliance_kb(SearchKbRequest.model_validate(args))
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
                negotiated = self.negotiate_protocol_version(
                    str(params.get("protocolVersion") or "") if isinstance(params, dict) else None
                )
                result: Any = {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": self.SERVER_NAME, "version": self.SERVER_VERSION},
                    "instructions": self.SERVER_INSTRUCTIONS,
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
            elif method == "prompts/list":
                result = {"prompts": self._prompt_defs}
            elif method == "prompts/get":
                pname = str(params.get("name") or "")
                pargs = dict(params.get("arguments") or {}) if isinstance(params.get("arguments"), dict) else {}
                result = render_mcp_prompt(pname, pargs)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except (KeyError, ValueError) as exc:
            if method == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True},
                }
            if method == "prompts/get":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Invalid prompt params: {exc}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
        except (TypeError, LookupError, OSError, RuntimeError) as exc:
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
    """Serve MCP JSON-RPC requests from binary streams asynchronously via `asyncio.to_thread` (JSONL & LSP framing)."""
    while True:
        req, framing = await asyncio.to_thread(_read_framed_message, instream)
        if req is None:
            return 0
        resp = await server.handle_rpc(req)
        if resp is not None:
            await asyncio.to_thread(_write_framed_message, outstream, resp, framing)


def serve_mcp_stdio(kb: CoreKbProtocol, citation_guard: CitationGuardProtocol) -> int:
    """Blocking stdio entrypoint for mounting Track B MCP server into any Agent harness."""
    server = ComplianceMcpServer(kb=kb, citation_guard=citation_guard)
    return asyncio.run(serve_mcp_streams(server, sys.stdin.buffer, sys.stdout.buffer))
