# SPDX-License-Identifier: MIT
"""Stage 2B tests: Citation statute/soft-cue guardrails, MCP protocol version negotiation, `compliance_qa` prompt & async stream framing."""

from __future__ import annotations

import asyncio
import io
import json

import pytest

from contracts.py.models import CitationVerifyRequest
from packages.track_b_audit_mcp.citation_check import CitationPostChecker
from packages.track_b_audit_mcp.engine import TrackBAuditEngine
from packages.track_b_audit_mcp.mcp_server import ComplianceMcpServer, serve_mcp_streams
from packages.track_b_audit_mcp.mock_kb import InMemoryCoreKb


def test_stage2b_citation_guardrail_statute_articles_and_soft_cue_titles() -> None:
    checker = CitationPostChecker()
    law_uri = 'omega://L2/中华人民共和国安全生产法@2021#第41条?loc=pdf_bbox:{"page":12}'

    # 1. Valid Chinese/Arabic article match + structural 《条文说明》 + missing-doc article pass-through
    valid_md = (
        f"1. 隐患排查治理制度应符合《中华人民共和国安全生产法》第四十一条 [[1]]({law_uri})，"
        "即《安全生产法》第41条规定的双重预防机制（详见该条《条文说明》）。\n"
        "2. 待补传缺件：草案提及的《某省化工园区暂行条例》第88条及《动火作业票》本地库未收录（MISSING_REFERENCED_DOC）。\n"
    )
    ok_res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=valid_md,
            allowed_anchor_uris=[law_uri],
            input_mentioned_doc_names=["《某省化工园区暂行条例》", "《动火作业票》"],
        )
    )
    assert ok_res.passed is True
    assert ok_res.unknown_basis_citations == []
    assert set(ok_res.allowed_missing_doc_mentions) == {"《某省化工园区暂行条例》", "《动火作业票》"}

    # 2. Fabricated article on recalled law (unlinked & sneakily linked to #第41条) + fabricated regulation article
    bad_art_md = (
        "1. 违反《安全生产法》第九百九十九条关于停产整顿的规定。\n"
        f"2. 依据《中华人民共和国安全生产法》第一百零八条 [[1]]({law_uri}) 处以罚款。\n"
        "3.《危险化学品虚构管理条例》第88条明确要求双锁管理。\n"
    )
    bad_art_res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=bad_art_md,
            allowed_anchor_uris=[law_uri],
        )
    )
    assert bad_art_res.passed is False
    assert "《安全生产法》第九百九十九条" in bad_art_res.unknown_basis_citations
    assert "《中华人民共和国安全生产法》第一百零八条" in bad_art_res.unknown_basis_citations
    assert "《危险化学品虚构管理条例》第88条" in bad_art_res.unknown_basis_citations

    # 3. Soft reference cues (`参见` / `详见` / `对照`) without `依据/违反` prefix must also be caught
    soft_cue_md = (
        "1. 防爆电气选型参见《虚构防爆电气选型导则》。\n"
        "2. 排风联锁参数详见《虚构特气排风工程手册》。\n"
        "3. 请对照《虚构洁净厂房验收规程》逐项整改。\n"
    )
    soft_res = checker.verify(
        CitationVerifyRequest(
            draft_output_markdown=soft_cue_md,
            allowed_anchor_uris=[law_uri],
        )
    )
    assert soft_res.passed is False
    assert set(soft_res.unknown_basis_citations) == {
        "《虚构防爆电气选型导则》",
        "《虚构特气排风工程手册》",
        "《虚构洁净厂房验收规程》",
    }


@pytest.mark.asyncio
async def test_stage2b_mcp_protocol_negotiation_instructions_prompts_and_async_streams() -> None:
    kb = InMemoryCoreKb()
    engine = TrackBAuditEngine()
    server = ComplianceMcpServer(kb=kb, citation_guard=engine)

    # 1. Multi-version initialize negotiation (`2025-06-18`, `2025-03-26`, `2024-11-05`, fallback)
    for ver in ("2025-06-18", "2025-03-26", "2024-11-05"):
        resp = await server.handle_rpc(
            {"jsonrpc": "2.0", "id": f"init-{ver}", "method": "initialize", "params": {"protocolVersion": ver}}
        )
        assert resp is not None
        assert resp["result"]["protocolVersion"] == ver
        assert "tools" in resp["result"]["capabilities"]
        assert "prompts" in resp["result"]["capabilities"]
        assert "get_active_enterprise_context" in resp["result"]["instructions"]
        assert "verify_output_citations" in resp["result"]["instructions"]

    fb_resp = await server.handle_rpc(
        {"jsonrpc": "2.0", "id": "init-fb", "method": "initialize", "params": {"protocolVersion": "2020-01-01"}}
    )
    assert fb_resp is not None and fb_resp["result"]["protocolVersion"] == "2025-06-18"

    # 2. Native MCP prompts/list & prompts/get
    plist = await server.handle_rpc({"jsonrpc": "2.0", "id": 20, "method": "prompts/list"})
    assert plist is not None
    pnames = [p["name"] for p in plist["result"]["prompts"]]
    assert pnames == ["compliance_qa"]

    p_qa = await server.handle_rpc(
        {
            "jsonrpc": "2.0",
            "id": 21,
            "method": "prompts/get",
            "params": {
                "name": "compliance_qa",
                "arguments": {"question": "片碱储罐围堰容积与老厂房排风怎么定？", "facility_stage": "既有存量老厂房"},
            },
        }
    )
    assert p_qa is not None
    qa_text = p_qa["result"]["messages"][0]["content"]["text"]
    assert "片碱储罐围堰容积" in qa_text and "include_superseded=True" in qa_text

    p_err = await server.handle_rpc(
        {"jsonrpc": "2.0", "id": 23, "method": "prompts/get", "params": {"name": "unknown_prompt"}}
    )
    assert p_err is not None and p_err["error"]["code"] == -32602

    p_missing_arg = await server.handle_rpc(
        {"jsonrpc": "2.0", "id": 24, "method": "prompts/get", "params": {"name": "compliance_qa", "arguments": {}}}
    )
    assert p_missing_arg is not None and p_missing_arg["error"]["code"] == -32602

    # 3. Non-blocking async stream serving (`asyncio.to_thread`) running concurrently with event-loop coroutines
    ticks = 0

    async def _ticker() -> None:
        nonlocal ticks
        for _ in range(3):
            await asyncio.sleep(0.005)
            ticks += 1

    stream_in = io.BytesIO(
        (
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "prompts/list"})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"})
            + "\n"
        ).encode("utf-8")
    )
    stream_out = io.BytesIO()
    rc, _ = await asyncio.gather(serve_mcp_streams(server, stream_in, stream_out), _ticker())
    assert rc == 0 and ticks == 3
    out_lines = [json.loads(ln) for ln in stream_out.getvalue().decode("utf-8").splitlines() if ln.strip()]
    assert [m["id"] for m in out_lines] == [1, 2]
    engine.close()
