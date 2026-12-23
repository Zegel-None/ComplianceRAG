# SPDX-License-Identifier: MIT
"""Assembly tests: route binding, MCP transport, workbench hosting, origin guard, read-only KB invariants."""

from __future__ import annotations

import json
import pathlib
import sqlite3

import pytest
from _support import ComplianceRagClient

from packages.integration_server.readonly_kb import ReadOnlyCoreKb
from packages.track_b_audit_mcp.sandbox_db import EphemeralSandboxStore

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
EXPECTED_TOOLS = {
    "get_active_enterprise_context",
    "search_compliance_kb",
    "stage_ephemeral_audit_doc",
    "get_ephemeral_audit_slices",
    "update_ephemeral_audit_ledger",
    "verify_output_citations",
}


def test_all_contract_routes_are_mounted(compliancerag: ComplianceRagClient) -> None:
    spec = json.loads((REPO_ROOT / "contracts" / "ts" / "openapi.json").read_text(encoding="utf-8"))
    contract_ops = {(m.upper(), p) for p, ms in spec["paths"].items() for m in ms}
    live = compliancerag.http.get("/api/openapi.json").json()
    mounted = {(m.upper(), p) for p, ms in live["paths"].items() if p.startswith("/api/v1/") for m in ms}
    assert len(contract_ops) == 24
    assert contract_ops == mounted


def test_health_workbench_hosting_and_redirects(compliancerag: ComplianceRagClient) -> None:
    h = compliancerag.http.get("/healthz").json()
    assert h["status"] == "ok" and h["workbench_built"] is True
    assert h["kb_db"] != h["sandbox_db"]

    r = compliancerag.http.get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/workbench/"
    assert compliancerag.http.get("/workbench", follow_redirects=False).headers["location"] == "/workbench/"
    for spa in ("/workbench/", "/workbench/reader", "/workbench/enterprise", "/workbench/backup"):
        page = compliancerag.http.get(spa)
        assert page.status_code == 200 and "ComplianceRAG workbench" in page.text and page.headers["content-type"].startswith("text/html")
    worker = compliancerag.http.get("/workbench/assets/pdf.worker.min-test.mjs")
    assert worker.status_code == 200 and worker.headers["content-type"].startswith("text/javascript")
    assert compliancerag.http.get("/workbench/assets/missing.js").status_code == 404
    for evil in ("/workbench/../secret.txt", "/workbench/%2e%2e/secret.txt", "/workbench/..%5Csecret.txt"):
        assert "TOP-SECRET-OUTSIDE-DIST" not in compliancerag.http.get(evil).text

    legacy = compliancerag.http.get("/reader", params={"uri": "omega://L2/GB1@v1#3.4.1"}, follow_redirects=False)
    assert legacy.status_code == 307
    assert legacy.headers["location"] == "/workbench/reader?anchor_uri=omega%3A%2F%2FL2%2FGB1%40v1%233.4.1"


def test_workbench_not_built_returns_503(tmp_path: pathlib.Path) -> None:
    from fastapi.testclient import TestClient

    from packages.integration_server import IntegrationSettings, create_app

    cfg = IntegrationSettings(data_dir=tmp_path / "d", workbench_dist=tmp_path / "nope")
    with TestClient(create_app(cfg)) as c:
        r = c.get("/workbench/reader")
        assert r.status_code == 503 and "npm run build" in r.text


def test_mcp_streamable_http_transport(compliancerag: ComplianceRagClient) -> None:
    init = compliancerag.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert init["result"]["serverInfo"]["name"] == "compliancerag-mcp"
    assert "get_active_enterprise_context" in init["result"]["instructions"]
    assert "prompts" in init["result"]["capabilities"]
    legacy = compliancerag.rpc("initialize", {"protocolVersion": "2024-11-05"})
    assert legacy["result"]["protocolVersion"] == "2024-11-05"

    tools = compliancerag.rpc("tools/list")["result"]["tools"]
    assert {t["name"] for t in tools} == EXPECTED_TOOLS

    prompts = compliancerag.rpc("prompts/list")["result"]["prompts"]
    assert {p["name"] for p in prompts} == {"compliance_qa", "audit_long_document"}
    qa_prompt = compliancerag.rpc("prompts/get", {"name": "compliance_qa", "arguments": {"question": "氢氟酸接触限值"}})
    assert "get_active_enterprise_context" in qa_prompt["result"]["messages"][0]["content"]["text"]
    bad_prompt = compliancerag.rpc("prompts/get", {"name": "compliance_qa", "arguments": {}})
    assert bad_prompt["error"]["code"] == -32602

    note = compliancerag.http.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert note.status_code == 202
    batch = compliancerag.http.post("/mcp", json=[{"jsonrpc": "2.0", "id": 9, "method": "ping"}, {"jsonrpc": "2.0", "method": "x"}])
    assert batch.json() == [{"jsonrpc": "2.0", "id": 9, "result": {}}]
    assert compliancerag.http.get("/mcp").status_code == 405
    assert compliancerag.http.post("/mcp", content=b"{}", headers={"content-type": "text/plain"}).status_code == 415
    assert compliancerag.http.post("/mcp", content=b"{bad", headers={"content-type": "application/json"}).status_code == 400
    assert compliancerag.rpc("nope/method")["error"]["code"] == -32601
    assert "Unknown MCP tool" in compliancerag.tool("delete_everything", {}, expect_error=True)


def test_origin_guard_blocks_cross_site_browser_requests(compliancerag: ComplianceRagClient) -> None:
    evil = {"Origin": "https://evil.example"}
    assert compliancerag.http.post("/api/v1/sandbox/purge", headers=evil).status_code == 403
    assert compliancerag.http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=evil).status_code == 403
    ok = compliancerag.http.post("/api/v1/sandbox/purge", headers={"Origin": "http://127.0.0.1:18765"})
    assert ok.status_code == 200 and ok.json()["purged"] is True
    assert compliancerag.http.get("/api/v1/enterprises", headers=evil).status_code == 200  # safe reads stay open


def test_mcp_kb_view_is_physically_read_only(compliancerag: ComplianceRagClient) -> None:
    rt = compliancerag.runtime
    assert isinstance(rt.ro_kb, ReadOnlyCoreKb)
    with pytest.raises(sqlite3.OperationalError):
        rt.ro_kb.kb.conn.execute("INSERT INTO enterprises(enterprise_id, enterprise_name, region_code) VALUES ('x','x','CN')")
    with pytest.raises(PermissionError):
        rt.ro_kb.lance.upsert_probes([])
    # Track B engine and MCP facade are wired to the read-only view, never to the writable CoreKbService.
    assert rt.audit.ledger_service._kb is rt.ro_kb
    assert rt.mcp.tools_facade._kb is rt.ro_kb
    # Track B sandbox refuses to ever open kb_store.db as its database.
    with pytest.raises(PermissionError, match="PHYSICAL_ISOLATION_VIOLATION"):
        EphemeralSandboxStore(compliancerag.http.app.state.settings.kb_db_path)  # type: ignore[attr-defined]
