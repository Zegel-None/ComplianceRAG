# SPDX-License-Identifier: MIT
"""Synthetic fixtures + helpers (shared module) for ComplianceRAG end-to-end integration tests (no real external corpora)."""

from __future__ import annotations

import json
import pathlib
import sqlite3
from typing import Any

import docx
from fastapi.testclient import TestClient

from packages.track_a_core_kb.tests._pdf_helpers import write_multipage_vector_pdf


def make_gb50016_pdf(path: pathlib.Path) -> None:
    """NAT_STANDARD PDF (permissive betteroffice_docx): 3.4.1 + schematic figure + page 12 garble anomaly + 条文说明."""
    pages: list[str] = [
        (
            "GB 50016-2014 建筑设计防火规范\n"
            "1 范围\n"
            "本规范适用于新建、扩建和改建的工业与民用建筑。\n"
            "3 厂房和仓库\n"
            "3.4.1 除满足下列条件外，严禁在甲类厂房内设置办公室：\n"
            "a) 采用耐火极限不低于 3.00h 的防爆墙隔开；\n"
            "b) 独立设置安全出口。\n"
            "图 3.4.1 甲类厂房防爆墙隔断构造示意图"
        )
    ]
    for i in range(2, 12):
        pages.append(f"3 厂房和仓库\n3.4.{i} 一般防火构造条文第 {i} 项规定。")
    pages.append("3.4.12 防爆泄压面积计算要求：\n乱码□□□ C=0.110 m2/m3 □□□")
    pages.append(
        "附：条文说明\n"
        "3.4.1 本条为强制性条文，明确了甲类厂房严禁设办公室的否定前提与防爆墙例外条件。"
    )
    write_multipage_vector_pdf(path, pages, figure_pages={1})


def make_generic_docx(path: pathlib.Path) -> None:
    d = docx.Document()
    d.add_heading("设备日常巡检作业指导书", level=1)
    d.add_paragraph("文号：Q/GEN-SOP-2026")
    d.add_heading("一、巡检频次与记录要求", level=2)
    d.add_paragraph("每班次对排风风机压差表进行不少于 2 次点检并如实登记。")
    d.save(str(path))


def build_bm01_corpus(root: pathlib.Path) -> pathlib.Path:
    """Multi-level folder: NAT_STANDARD pdf, STATUTE_LAW txt, SDS md, GENERIC docx, 1 corrupt pdf."""
    for sub in ("stds", "laws", "sds", "misc"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    make_gb50016_pdf(root / "stds" / "GB50016_2014.pdf")
    (root / "laws" / "中华人民共和国安全生产法.txt").write_text(
        "中华人民共和国安全生产法\n中华人民共和国主席令 第八十八号\n自2021年9月1日起施行\n"
        "第二章 生产经营单位的安全生产保障\n"
        "第二十四条 矿山、金属冶炼、建筑施工、运输单位和危险物品的生产、经营、储存、装卸单位，应当设置安全生产管理机构或者配备专职安全生产管理人员。\n"
        "前款规定以外的其他生产经营单位，从业人员超过一百人的，应当设置安全生产管理机构或者配备专职安全生产管理人员。\n"
        "第六章 法律责任\n"
        "第九十七条 生产经营单位违反本法第二十四条规定，未按照规定设置安全生产管理机构的，责令限期改正，处十万元以下的罚款。\n",
        encoding="utf-8",
    )
    (root / "sds" / "氢氟酸_SDS.md").write_text(
        "化学品安全技术说明书\n第1部分 化学品及企业标识\n化学品中文名：氢氟酸\n化学品英文名：Hydrofluoric acid\n"
        "第3部分 成分/组成信息\n纯品/混合物：混合物 | CAS号：7664-39-3\n"
        "第8部分 接触控制和个体防护\n中国职业接触限值（GBZ 2.1）：最高容许浓度 MAC 2 mg/m³；必须佩戴氟橡胶手套与全面罩。\n",
        encoding="utf-8",
    )
    make_generic_docx(root / "misc" / "巡检作业指导书.docx")
    (root / "misc" / "corrupt_empty.pdf").write_bytes(b"NOT_A_VALID_PDF_BINARY")
    return root


def make_fake_workbench_dist(dist: pathlib.Path) -> pathlib.Path:
    (dist / "assets").mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<!doctype html><title>ComplianceRAG workbench</title><div id=root></div>", encoding="utf-8")
    (dist / "assets" / "pdf.worker.min-test.mjs").write_text("export const ok = 1;\n", encoding="utf-8")
    (dist.parent / "secret.txt").write_text("TOP-SECRET-OUTSIDE-DIST", encoding="utf-8")
    return dist


class ComplianceRagClient:
    """Thin helper around TestClient for /api/v1 and /mcp calls."""

    def __init__(self, client: TestClient) -> None:
        self.http = client
        self._rpc_id = 0

    @property
    def runtime(self) -> Any:
        return self.http.app.state.compliancerag  # type: ignore[attr-defined]

    def api(self, method: str, path: str, *, expect: int = 200, **kw: Any) -> Any:
        r = self.http.request(method, f"/api/v1{path}", **kw)
        assert r.status_code == expect, f"{method} {path} -> {r.status_code}: {r.text[:500]}"
        ctype = r.headers.get("content-type", "")
        return r.json() if "json" in ctype else r

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._rpc_id += 1
        r = self.http.post("/mcp", json={"jsonrpc": "2.0", "id": self._rpc_id, "method": method, "params": params or {}})
        assert r.status_code == 200, r.text
        return r.json()

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *, expect_error: bool = False) -> Any:
        res = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in res, res
        assert res["result"]["isError"] is expect_error, res["result"]["content"][0]["text"][:800]
        if expect_error:
            return res["result"]["content"][0]["text"]
        payload = res["result"].get("structuredContent")
        return payload if payload is not None else json.loads(res["result"]["content"][0]["text"])


def kb_fingerprint(db_path: pathlib.Path) -> dict[str, int]:
    """Row counts of every kb_store table (read via an independent read-only connection)."""
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {t: int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]) for t in tables}
    finally:
        conn.close()
