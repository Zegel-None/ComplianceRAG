# SPDX-License-Identifier: MIT
"""Milestone B3 unit tests: CitationPostChecker guardrails & 6-Tool MCP JSON-RPC 2.0 stdio/stream protocol."""

from __future__ import annotations

import io
import json
import pathlib
from typing import Any

import pytest

from contracts.py.enums import DocRole
from contracts.py.models import (
    CitationVerifyRequest,
    DocumentMetaRecord,
    EvidenceClauseHit,
)
from packages.track_b_audit_mcp.citation_check import CitationPostChecker
from packages.track_b_audit_mcp.docx_comments import extract_docx_comments
from packages.track_b_audit_mcp.engine import TrackBAuditEngine
from packages.track_b_audit_mcp.mcp_server import ComplianceMcpServer, serve_mcp_streams
from packages.track_b_audit_mcp.mock_kb import InMemoryCoreKb

_ALLOWED_URI = 'omega://L2/GB500162014@2018#3.4.1?loc=pdf_bbox:{"bbox":[0.1,0.2,0.88,0.35],"page":41,"rot":0}'
_ALLOWED_CID = "doc_gb50016_2014::cl_3_4_1"


async def _rpc(server: ComplianceMcpServer, msg: dict[str, Any]) -> dict[str, Any]:
    out = await server.handle_rpc(msg)
    assert out is not None
    return out


def test_b3_citation_checker_valid_deeplinks_and_missing_doc_passthrough() -> None:
    checker = CitationPostChecker()
    md = (
        "### 审查结论\n"
        f"1. 甲类厂房防火间距不足 50m，违反 GB 50016-2014 第 3.4.1 条 [[1]]({_ALLOWED_URI}) "
        "（本地阅读器：[查看原件](http://127.0.0.1:18765/workbench/reader?clause_id=doc_gb50016_2014%3A%3Acl_3_4_1)）。\n"
        "### 待补传缺件清单（MISSING_REFERENCED_DOC）\n"
        "- 《动火作业票》\n"
        "- GB/T 99999\n"
    )
    res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=md,
            allowed_anchor_uris=[_ALLOWED_URI],
            allowed_clause_ids=[_ALLOWED_CID],
            input_mentioned_doc_names=["《动火作业票》", "GB/T 99999"],
            proposed_online_search_query="江苏省苏州市 苏州工业园区 动火作业 安全管理细则",
            forbidden_sensitive_terms=["某半导体制造（苏州）有限公司", "3号车间"],
        )
    )
    assert res.passed is True
    assert res.unknown_basis_citations == []
    assert set(res.allowed_missing_doc_mentions) == {"《动火作业票》", "GB/T 99999"}
    assert res.online_query_sanitized is True
    assert res.leaked_terms_in_query == []


def test_b3_citation_checker_blocks_hallucinated_uris_clauses_and_unmarked_missing_stds() -> None:
    checker = CitationPostChecker()
    fake_uri = 'omega://L2/GB500162014@2018#9.9.9?loc=pdf_bbox:{"page":99}'
    md = (
        f"1. 违反条款 [[1]]({fake_uri}) 及 GB 50016-2014 第 8.8.8 条。\n"
        "2. 依据 GB/T 99999 判定合格，且符合《虚构未入库规范》要求。\n"
    )
    res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=md,
            allowed_anchor_uris=[_ALLOWED_URI],
            allowed_clause_ids=[_ALLOWED_CID],
            input_mentioned_doc_names=["GB/T 99999"],
        )
    )
    assert res.passed is False
    assert fake_uri in res.unknown_basis_citations
    assert "GB 50016-2014#8.8.8" in res.unknown_basis_citations
    assert "GB/T 99999" in res.unknown_basis_citations
    assert "《虚构未入库规范》" in res.unknown_basis_citations

    # Same-line mixed valid anchor + unanchored second fabricated title must still catch the second title
    mixed_md = f"违反《建筑设计防火规范》[[1]]({_ALLOWED_URI}) 且违反《同句混入虚构家规》。"
    mixed_res = checker.verify(
        CitationVerifyRequest(draft_output_markdown=mixed_md, allowed_anchor_uris=[_ALLOWED_URI])
    )
    assert mixed_res.passed is False
    assert "《同句混入虚构家规》" in mixed_res.unknown_basis_citations

    # Same-line mixed valid anchor + unanchored second fabricated title must still catch the second title
    mixed_md = f"违反《建筑设计防火规范》[[1]]({_ALLOWED_URI}) 且违反《同句混入虚构家规》。"
    mixed_res = checker.verify(
        CitationVerifyRequest(draft_output_markdown=mixed_md, allowed_anchor_uris=[_ALLOWED_URI])
    )
    assert mixed_res.passed is False
    assert "《同句混入虚构家规》" in mixed_res.unknown_basis_citations


def test_b3_citation_checker_blocks_sensitive_leaks_in_online_query() -> None:
    checker = CitationPostChecker()
    res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=f"合规引用 [[1]]({_ALLOWED_URI})",
            allowed_anchor_uris=[_ALLOWED_URI],
            proposed_online_search_query="某半导体制造（苏州）有限公司 Fab2洁净室 氢氟酸 15.5% Q/ENT-A-01 细则",
            forbidden_sensitive_terms=["某半导体制造（苏州）有限公司"],
        )
    )
    assert res.passed is False
    assert res.online_query_sanitized is False
    assert "某半导体制造（苏州）有限公司" in res.leaked_terms_in_query
    assert any("Fab2" in t for t in res.leaked_terms_in_query)
    assert any("15.5%" in t for t in res.leaked_terms_in_query)
    assert "Q/ENT-A-01" in res.leaked_terms_in_query


@pytest.mark.asyncio
async def test_b3_mcp_server_6_tools_jsonl_and_lsp_framing(tmp_path: pathlib.Path) -> None:
    kb = InMemoryCoreKb()
    kb.add_enterprise("ent-a", "某半导体制造（苏州）有限公司", "320571", "半导体制造", is_active=True)
    kb.register_doc_and_clauses(
        DocumentMetaRecord(
            doc_id="doc_gb50016_2014",
            norm_std_code="GB500162014",
            std_code_raw="GB 50016-2014",
            title="建筑设计防火规范 GB 50016-2014",
            file_sha256="1" * 64,
            doc_role=DocRole.EXTERNAL_NORM,
        ),
        [
            EvidenceClauseHit(
                citation_index=1,
                clause_id=_ALLOWED_CID,
                anchor_uri=_ALLOWED_URI,
                doc_id="doc_gb50016_2014",
                doc_title="建筑设计防火规范 GB 50016-2014",
                norm_std_code="GB500162014",
                std_code_raw="GB 50016-2014",
                clause_path="3.4.1",
                body_text="3.4.1 甲类厂房防火间距不应小于 50m。",
                reader_deeplink_url="http://127.0.0.1:18765/workbench/reader?clause_id=doc_gb50016_2014%3A%3Acl_3_4_1",
            )
        ],
    )
    engine = TrackBAuditEngine(tmp_path / "ephemeral_sandbox.db", kb=kb)
    server = ComplianceMcpServer(kb=kb, audit=engine)

    draft_txt = tmp_path / "contractor_draft.txt"
    draft_txt.write_text("# 第一章 防火布置\n甲类厂房间距设为 35m，详见《施工平面附图》。\n", encoding="utf-8")
    exported_docx = tmp_path / "synthesized_commented.docx"

    # Test Content-Length LSP framing + JSONL framing in stream session
    init_payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode("utf-8")
    notif_payload = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8")
    list_payload = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode("utf-8")
    in_buf = io.BytesIO(
        f"Content-Length: {len(init_payload)}\r\n\r\n".encode("ascii")
        + init_payload
        + b"\n"
        + notif_payload
        + b"\n"
        + list_payload
        + b"\n"
    )
    out_buf = io.BytesIO()
    assert await serve_mcp_streams(server, in_buf, out_buf) == 0
    raw_out = out_buf.getvalue().decode("utf-8")
    assert "Content-Length:" in raw_out
    assert "verify_output_citations" in raw_out

    # Verify exact 6-tool surface & read-only KB invariant
    list_resp = await server.handle_rpc({"jsonrpc": "2.0", "id": 10, "method": "tools/list"})
    assert list_resp is not None
    tool_names = [t["name"] for t in list_resp["result"]["tools"]]
    assert tool_names == [
        "get_active_enterprise_context",
        "search_compliance_kb",
        "stage_ephemeral_audit_doc",
        "get_ephemeral_audit_slices",
        "update_ephemeral_audit_ledger",
        "verify_output_citations",
    ]

    # Exercise all 6 tools via tools/call
    ctx_rpc = await _rpc(
        server,
        {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "get_active_enterprise_context"}},
    )
    assert ctx_rpc["result"]["structuredContent"]["region_code"] == "320571"

    kb_rpc = await _rpc(
        server,
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {"name": "search_compliance_kb", "arguments": {"query": "甲类厂房 防火间距"}},
        },
    )
    assert len(kb_rpc["result"]["structuredContent"]["domestic_hits"]) == 1

    st_rpc = await _rpc(
        server,
        {
            "jsonrpc": "2.0",
            "id": 13,
            "method": "tools/call",
            "params": {
                "name": "stage_ephemeral_audit_doc",
                "arguments": {"session_id": "s-mcp", "file_path": str(draft_txt)},
            },
        },
    )
    ldg_id = st_rpc["result"]["structuredContent"]["ledger_id"]
    assert len(kb.docs) == 1  # Zero write into permanent KB!

    sl_rpc = await _rpc(
        server,
        {
            "jsonrpc": "2.0",
            "id": 14,
            "method": "tools/call",
            "params": {"name": "get_ephemeral_audit_slices", "arguments": {"ledger_id": ldg_id, "offset": 0, "limit": 5}},
        },
    )
    first_slice_id = sl_rpc["result"]["structuredContent"]["slices"][1]["slice_id"]

    up_rpc = await _rpc(
        server,
        {
            "jsonrpc": "2.0",
            "id": 15,
            "method": "tools/call",
            "params": {
                "name": "update_ephemeral_audit_ledger",
                "arguments": {
                    "ledger_id": ldg_id,
                    "patch": {
                        "add_findings": [
                            {
                                "slice_id": first_slice_id,
                                "verdict": "VIOLATION",
                                "issue": "35m 小于强标 50m",
                                "basis_anchor_uri": _ALLOWED_URI,
                            }
                        ],
                        "export_docx_path": str(exported_docx),
                    },
                },
            },
        },
    )
    assert up_rpc["result"]["structuredContent"]["exported_docx"]["comment_count"] == 1
    assert len(extract_docx_comments(exported_docx)) == 1

    vf_rpc = await _rpc(
        server,
        {
            "jsonrpc": "2.0",
            "id": 16,
            "method": "tools/call",
            "params": {
                "name": "verify_output_citations",
                "arguments": {
                    "draft_output_markdown": f"违反 [[1]]({_ALLOWED_URI})，且《施工平面附图》本地库未上传。",
                    "allowed_anchor_uris": [_ALLOWED_URI],
                    "input_mentioned_doc_names": ["《施工平面附图》"],
                },
            },
        },
    )
    assert vf_rpc["result"]["structuredContent"]["passed"] is True

    err_method = await _rpc(server, {"jsonrpc": "2.0", "id": 17, "method": "unknown/method"})
    assert err_method["error"]["code"] == -32601
    err_tool = await _rpc(
        server,
        {"jsonrpc": "2.0", "id": 18, "method": "tools/call", "params": {"name": "non_existent_tool"}},
    )
    assert err_tool["result"]["isError"] is True
    engine.close()
