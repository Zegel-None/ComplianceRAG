# SPDX-License-Identifier: MIT
"""Benchmark Module B: 5 real GB EHS handoffs + English SEMI/NFPA + 16-sec SDS + 28 black-box compliance questions.

Hard acceptance gates:
- Recall@5 >= 0.90
- SDS cross-chemical contamination rate == 0.0%
- Out-of-KB negative false positive rate (AbstainGate) == 0.0
- External handoff `figures/*` and `alerts/*` copied into `vault/{doc_id}/` and served as valid PNG via `/api/v1/reader/artifacts/{id}` & `/api/v1/ocr-review/{id}/crop.png`
"""

from __future__ import annotations

import pathlib
import tempfile
import time
from typing import Any

from fastapi.testclient import TestClient

from packages.integration_server import IntegrationSettings, create_app

from .client import BlackboxClient, query_compliancerag_all_gpu_vram_residual_mb
from .fixtures import (
    write_amendment_pair,
    write_english_standards,
    write_ghs_sds_corpus,
    write_regional_policies,
)

GB_CORPUS_ROOT = pathlib.Path(r"C:\RAG-Bench\domain_gb_ocr_corpus")
TARGET_GB_HANDOFFS: tuple[str, ...] = (
    "gb_030_GB_30871-2022",
    "gb_057_GB_15603-2022",
    "gb_058_GB_39800.1-2020",
    "gb_059_GB_2894-2025",
    "gb_017_GB_18597-2023",
)


def _hit_matches(hit: dict[str, Any], *, code_sub: str = "", path_any: tuple[str, ...] = (), text_any: tuple[str, ...] = ()) -> bool:
    code_ok = True
    if code_sub:
        hay = f"{hit.get('norm_std_code', '')} {hit.get('std_code_raw', '')} {hit.get('doc_id', '')} {hit.get('doc_title', '')}".upper()
        code_ok = code_sub.upper() in hay
    path_ok = True
    if path_any:
        cp = str(hit.get("clause_path") or "")
        path_ok = any(cp == p or cp.startswith(p) for p in path_any)
    text_ok = True
    if text_any:
        body = f"{hit.get('doc_title', '')}\n{hit.get('body_text', '')}\n{hit.get('rich_content') or ''}"
        text_ok = any(t.lower() in body.lower() for t in text_any)
    return code_ok and path_ok and text_ok


def run_module_b(work_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Execute Benchmark Module B purely through public `/api/v1/*` and `/mcp` endpoints."""
    t0 = time.perf_counter()
    if work_dir is not None:
        return _execute_module_b(work_dir, t0)
    with tempfile.TemporaryDirectory(prefix="compliancerag_bench_b_") as td:
        return _execute_module_b(pathlib.Path(td), t0)


def _execute_module_b(root: pathlib.Path, t0: float) -> dict[str, Any]:
    handoff_files = [GB_CORPUS_ROOT / d / "ocr_retrieval_handoff.json" for d in TARGET_GB_HANDOFFS]
    for hf in handoff_files:
        assert hf.is_file(), f"Missing real GB handoff corpus file: {hf}"

    fixtures_dir = root / "fixtures"
    intl_files = write_english_standards(fixtures_dir)
    sds_files = write_ghs_sds_corpus(fixtures_dir)
    base_std, amd_std = write_amendment_pair(fixtures_dir)
    regional_specs = write_regional_policies(fixtures_dir)

    data_dir = root / "data"
    cfg = IntegrationSettings(data_dir=data_dir)

    with TestClient(create_app(cfg)) as http:
        cli = BlackboxClient(http)

        # Activate Suzhou Industrial Park enterprise (320571 -> CN / 320000 / 320500 / 320571)
        cli.api(
            "PUT",
            "/enterprises",
            json={
                "enterprise_id": "ent_sip_b",
                "enterprise_name": "苏州某晶圆制造有限公司",
                "region_code": "320571",
                "industry_tag": "集成电路制造",
                "background_note": "FAB-3二车间湿法刻蚀与特气供应站",
            },
        )
        cli.api("POST", "/enterprises/ent_sip_b/activate")

        # 1. Ingest 5 real EHS GB standards (pass explicit ocr_retrieval_handoff.json file paths, never parent dirs)
        t_ing = time.perf_counter()
        job_gb = cli.ingest_and_wait(
            handoff_files,
            doc_role="EXTERNAL_NORM",
            authority_tier="STATUTE_MANDATORY",
            region_code="CN",
            timeout_s=480.0,
        )
        assert job_gb["job_status"] == "COMPLETED", job_gb
        assert job_gb["total_files"] == 5 and job_gb["failed_files"] == 0, job_gb

        # Verify vault asset copy for external handoffs: figures/* & alerts/*
        vault_2894_fig = data_dir / "vault" / "gb_059_GB_2894-2025" / "figures" / "fig_p010_001.png"
        vault_30871_alert = data_dir / "vault" / "gb_030_GB_30871-2022" / "alerts" / "alert_p013_001_raw.png"
        vault_30871_fig = data_dir / "vault" / "gb_030_GB_30871-2022" / "figures" / "fig_p022_001.png"
        assert vault_2894_fig.is_file(), f"Expected figure copied to vault: {vault_2894_fig}"
        assert vault_30871_alert.is_file(), f"Expected alert crop copied to vault: {vault_30871_alert}"
        assert vault_30871_fig.is_file(), f"Expected figure copied to vault: {vault_30871_fig}"

        # Verify alert crop.png and artifact endpoint serve valid PNG for external handoff alerts
        alerts_all = cli.api("GET", "/ocr-review/queue", params={"only_pending": "false"})
        gb30871_alerts = [a for a in alerts_all if a["doc_id"] == "gb_030_GB_30871-2022"]
        assert len(gb30871_alerts) >= 1, "Expected real OCR alerts imported from GB 30871 handoff"
        al0 = gb30871_alerts[0]
        crop_resp = cli.raw("GET", f"/api/v1/ocr-review/{al0['alert_id']}/crop.png")
        assert crop_resp.status_code == 200 and crop_resp.headers["content-type"] == "image/png"
        assert crop_resp.content.startswith(b"\x89PNG\r\n\x1a\n") and len(crop_resp.content) > 200
        art_alert_resp = cli.raw("GET", "/api/v1/reader/artifacts/gb_030_GB_30871-2022::art_alert_alert_p013_001_0")
        assert art_alert_resp.status_code == 200 and art_alert_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

        # 2. Ingest English SEMI S2 & NFPA 318, 5 full 16-section SDS, GB 50160 + Amendment No. 1, 4 regional policies
        job_intl = cli.ingest_and_wait(intl_files, doc_role="EXTERNAL_NORM", region_code="INTL", language_hint="en")
        assert job_intl["job_status"] == "COMPLETED" and job_intl["failed_files"] == 0

        job_sds = cli.ingest_and_wait(sds_files, doc_role="EXTERNAL_NORM", adapter_hint="SDS_16SEC", region_code="CN")
        assert job_sds["job_status"] == "COMPLETED" and job_sds["failed_files"] == 0

        job_base = cli.ingest_and_wait([base_std], doc_role="EXTERNAL_NORM", authority_tier="STATUTE_MANDATORY")
        assert job_base["job_status"] == "COMPLETED" and job_base["failed_files"] == 0
        job_amd = cli.ingest_and_wait([amd_std], doc_role="EXTERNAL_NORM", authority_tier="STATUTE_MANDATORY")
        assert job_amd["job_status"] == "COMPLETED" and job_amd["failed_files"] == 0

        for reg_file, reg_code in regional_specs:
            jr = cli.ingest_and_wait([reg_file], doc_role="EXTERNAL_NORM", region_code=reg_code)
            assert jr["job_status"] == "COMPLETED" and jr["failed_files"] == 0

        ingest_elapsed_s = round(time.perf_counter() - t_ing, 2)

        # ------------------------------------------------------------------
        # 28 Black-Box Compliance Evaluation Questions
        # ------------------------------------------------------------------
        question_results: list[dict[str, Any]] = []
        recall_checks: list[bool] = []

        def _eval_recall(
            qid: str,
            category: str,
            query: str,
            *,
            code_sub: str = "",
            path_any: tuple[str, ...] = (),
            text_any: tuple[str, ...] = (),
            track_scope: str = "CN_ONLY",
            check_slot: str = "domestic_hits",
            top_k: int = 5,
            extra_check: Any = None,
        ) -> dict[str, Any]:
            res = cli.search(query, track_scope=track_scope, top_k=top_k)
            hits = list(res.get(check_slot) or [])[:5]
            hit_rank: int | None = None
            for idx, h in enumerate(hits, start=1):
                if _hit_matches(h, code_sub=code_sub, path_any=path_any, text_any=text_any):
                    hit_rank = idx
                    break
            extra_ok = True
            extra_note = ""
            if callable(extra_check):
                extra_ok, extra_note = extra_check(res, hits)
            passed = (hit_rank is not None) and extra_ok
            recall_checks.append(hit_rank is not None)
            question_results.append(
                {
                    "qid": qid,
                    "category": category,
                    "query": query,
                    "passed": passed,
                    "hit_rank": hit_rank,
                    "top1": (
                        f"{hits[0].get('norm_std_code') or hits[0].get('doc_id')}#{hits[0].get('clause_path')}"
                        if hits
                        else None
                    ),
                    "note": extra_note,
                }
            )
            return res

        # Group 1: Real GB 30871 / 15603 / 18597 / 39800.1 / 2894 clauses, tables, figures (Q01-Q13)
        _eval_recall(
            "Q01",
            "gb_30871_clause",
            "特级动火 一级动火 二级动火 安全作业票 有效期 8h 72h",
            code_sub="30871",
            path_any=("5.1.5",),
            text_any=("8h", "72h"),
        )
        _eval_recall(
            "Q02",
            "gb_30871_clause",
            "动火期间 距动火点30m 可燃气体 15m 可燃液体 10m 喷漆 粉尘清扫",
            code_sub="30871",
            path_any=("5.2.9",),
            text_any=("30m", "15m"),
        )
        _eval_recall(
            "Q03",
            "gb_30871_clause",
            "气焊 气割 氧气瓶与乙炔瓶间距 5m 动火点间距 10m 防回火装置",
            code_sub="30871",
            path_any=("5.2.13",),
            text_any=("5m", "防回火"),
        )
        _eval_recall(
            "Q04",
            "gb_30871_clause",
            "五级风以上 禁止露天动火作业 升级管理",
            code_sub="30871",
            path_any=("5.2.15",),
            text_any=("五级风", "露天动火"),
        )
        _eval_recall(
            "Q05",
            "gb_30871_clause",
            "受限空间 移动式气体检测报警仪 连续检测 2h记录1次",
            code_sub="30871",
            path_any=("6.5",),
            text_any=("2h", "连续检测"),
        )
        _eval_recall(
            "Q06",
            "gb_15603_clause",
            "剧毒化学品 重大危险源 专用仓库 双人收发 双人保管制度",
            code_sub="15603",
            path_any=("5.10",),
            text_any=("双人收发", "双人保管"),
        )
        _eval_recall(
            "Q07",
            "gb_15603_clause",
            "危险化学品 包装无堆码标志 堆码高度 不超过3m 垫底高度 10cm",
            code_sub="15603",
            path_any=("6.2.2", "6.2.3"),
            text_any=("10 cm", "3 m", "垫底高度", "堆码高度"),
        )
        _eval_recall(
            "Q08",
            "gb_15603_clause",
            "危险化学品储存信息数据 异地实时备份 数据保存期限 不少于1年",
            code_sub="15603",
            path_any=("4.3",),
            text_any=("异地实时备份", "1年"),
        )
        _eval_recall(
            "Q09",
            "gb_18597_clause",
            "危险废物贮存设施 基础防渗 1m厚黏土层 渗透系数 10-7",
            code_sub="18597",
            path_any=("6.1.4",),
            text_any=("黏土层", "防渗"),
        )
        _eval_recall(
            "Q10",
            "gb_18597_clause",
            "液态危险废物 液体泄漏堵截设施 最小容积 总储量 1/10",
            code_sub="18597",
            path_any=("6.2.2",),
            text_any=("1/10", "堵截设施"),
        )
        _eval_recall(
            "Q11",
            "gb_39800_table",
            "个体防护装备 表1 安全帽 TB-01 GB 2811 防护功能 适用范围",
            code_sub="39800",
            text_any=("TB-01", "安全帽", "GB 2811"),
        )

        # Q12 also verifies that GB 2894 5.3.1 returns figure_assets and `/api/v1/reader/artifacts/{id}` streams real PNG!
        figure_artifact_verified = False

        def _check_2894_fig(_res: dict[str, Any], hits: list[dict[str, Any]]) -> tuple[bool, str]:
            nonlocal figure_artifact_verified
            target = next((h for h in hits if "2894" in str(h.get("doc_id")) and h.get("clause_path") == "5.3.1"), None)
            if target is None:
                return False, "GB 2894 5.3.1 not in top-5"
            figs = list(target.get("figure_assets") or [])
            if not figs:
                return False, "GB 2894 5.3.1 missing figure_assets"
            art_url = str(figs[0].get("artifact_url") or "")
            resp = cli.raw("GET", art_url)
            ok = (
                resp.status_code == 200
                and resp.headers.get("content-type") == "image/png"
                and resp.content.startswith(b"\x89PNG\r\n\x1a\n")
                and len(resp.content) > 500
            )
            figure_artifact_verified = ok
            return ok, f"artifact_url={art_url} bytes={len(resp.content)}"

        _eval_recall(
            "Q12",
            "gb_2894_figure",
            "GB 2894 禁止标志 基本样式 带斜杠的圆形 图3",
            code_sub="2894",
            path_any=("5.3.1",),
            text_any=("斜杠", "禁止标志"),
            extra_check=_check_2894_fig,
        )
        assert figure_artifact_verified, "GB 2894 figure artifact PNG streaming check failed"

        _eval_recall(
            "Q13",
            "gb_2894_table",
            "GB 2894 表2 八种基本识别色 颜色标准编号 水 艳绿 G03 水蒸气 大红 R03",
            code_sub="2894",
            text_any=("艳绿", "G03", "R03"),
        )

        # Group 2: Bilingual Dual-Track CN_ONLY vs DUAL_COMPARE (Q14-Q15)
        cn_only_res = cli.search("半导体湿法清洗设备局部排风最小风量与安全联锁", track_scope="CN_ONLY", top_k=5)
        cn_only_ok = bool(cn_only_res["has_intl_stds_in_kb"] is True and cn_only_res["intl_hits"] == [])

        _eval_recall(
            "Q14",
            "bilingual_dual_compare",
            "半导体湿法清洗设备局部排风最小风量与安全联锁",
            code_sub="SEMI",
            text_any=("100 cfm", "25% LFL", "wet cleaning"),
            track_scope="DUAL_COMPARE",
            check_slot="intl_hits",
            extra_check=lambda _r, _h: (cn_only_ok, f"cn_only_intl_isolated={cn_only_ok}"),
        )
        _eval_recall(
            "Q15",
            "bilingual_dual_compare",
            "洁净室半导体湿法工艺腐蚀性排风管道自动喷淋消防保护",
            code_sub="NFPA",
            text_any=("NFPA", "FM 4922", "sprinkler", "exhaust ducts"),
            track_scope="DUAL_COMPARE",
            check_slot="intl_hits",
        )

        # Group 3: Chemical Colloquial Alias Bridge & Ambiguity Disclosure (Q16-Q20)
        def _has_alias(term: str, *, expect_ambiguous: bool = False) -> Any:
            def _fn(res: dict[str, Any], _hits: list[dict[str, Any]]) -> tuple[bool, str]:
                aliases = list((res.get("extra_meta") or {}).get("matched_chemical_aliases") or [])
                matched = [
                    a
                    for a in aliases
                    if str(a.get("matched_term", "")).lower() == term.lower()
                    and bool(a.get("ambiguous")) is expect_ambiguous
                ]
                if not matched:
                    return False, f"matched_chemical_aliases missing {term!r} (ambiguous={expect_ambiguous}): {aliases}"
                if expect_ambiguous and not str(matched[0].get("ambiguity_note") or "").strip():
                    return False, "missing ambiguity_note"
                return True, f"alias={matched[0].get('canonical_name_zh')}"

            return _fn

        _eval_recall(
            "Q16",
            "chemical_alias",
            "片碱 职业接触限值 MAC 个体防护 护目镜",
            code_sub="1310732",
            path_any=("sec_08",),
            text_any=("氢氧化钠", "MAC 2 mg/m³"),
            extra_check=_has_alias("片碱", expect_ambiguous=False),
        )
        _eval_recall(
            "Q17",
            "chemical_alias",
            "PGMEA 闭杯闪点 沸点 爆炸极限 理化特性",
            code_sub="108656",
            path_any=("sec_09",),
            text_any=("42 ℃", "146 ℃", "丙二醇甲醚醋酸酯"),
            extra_check=_has_alias("PGMEA", expect_ambiguous=False),
        )
        _eval_recall(
            "Q18",
            "chemical_alias",
            "BOE 接触控制 职业接触限值 氟橡胶手套 葡萄糖酸钙",
            code_sub="7664393",
            path_any=("sec_08",),
            text_any=("氟橡胶", "葡萄糖酸钙", "MAC 2 mg/m³"),
            extra_check=_has_alias("BOE", expect_ambiguous=False),
        )
        _eval_recall(
            "Q19",
            "chemical_alias",
            "硅烷 SiH4 自燃气体 沸点 爆炸极限",
            code_sub="7803625",
            path_any=("sec_09",),
            text_any=("-111.9", "1.37%", "甲硅烷"),
            extra_check=_has_alias("硅烷", expect_ambiguous=False),
        )
        _eval_recall(
            "Q20",
            "chemical_ambiguity",
            "白电油 职业接触限值 闪点",
            code_sub="110543",
            text_any=("正己烷", "100 mg/m³", "-22 ℃"),
            extra_check=_has_alias("白电油", expect_ambiguous=True),
        )

        # Group 4: SDS Section 8 & Section 9 Cross-Chemical Contamination Audit (0.0% gate!)
        sds_probe_specs = [
            ("氢氧化钠 1310-73-2 第8部分 接触控制 个体防护", "1310732"),
            ("氢氧化钠 1310-73-2 第9部分 理化特性 熔点 沸点", "1310732"),
            ("缓冲氧化物刻蚀液 氢氟酸 7664-39-3 第8部分 接触控制 个体防护", "7664393"),
            ("缓冲氧化物刻蚀液 氢氟酸 7664-39-3 第9部分 理化特性 沸点 腐蚀玻璃", "7664393"),
            ("丙二醇甲醚醋酸酯 108-65-6 第8部分 接触控制 个体防护", "108656"),
            ("丙二醇甲醚醋酸酯 108-65-6 第9部分 理化特性 闭杯闪点 爆炸极限", "108656"),
            ("甲硅烷 SiH4 7803-62-5 第8部分 接触控制 个体防护 特气柜", "7803625"),
            ("甲硅烷 SiH4 7803-62-5 第9部分 理化特性 自燃 沸点 爆炸极限", "7803625"),
        ]
        sds_total_returned = 0
        sds_contaminated = 0
        sds_details: list[dict[str, Any]] = []
        for s_query, expected_cas_compact in sds_probe_specs:
            s_res = cli.search(s_query, top_k=3)
            sds_hits = [h for h in s_res["domestic_hits"] if h.get("genre_adapter") == "SDS_16SEC"]
            assert len(sds_hits) >= 1, f"SDS probe returned 0 SDS hits for {s_query!r}"
            wrong = [h for h in sds_hits if expected_cas_compact not in str(h.get("norm_std_code") or "")]
            sds_total_returned += len(sds_hits)
            sds_contaminated += len(wrong)
            sds_details.append(
                {
                    "query": s_query,
                    "expected_cas": expected_cas_compact,
                    "sds_hits": len(sds_hits),
                    "wrong_hits": [h.get("doc_title") for h in wrong],
                }
            )
        sds_contamination_rate = round(sds_contaminated / max(1, sds_total_returned), 4)

        # Group 5: Amendment ACTIVE / SUPERSEDED dual-state switch (Q21)
        res_act = cli.search("GB 50160 液化烃罐组 防火间距", top_k=5)
        act_ok = (
            bool(res_act["domestic_hits"])
            and all(h["validity_status"] == "ACTIVE" for h in res_act["domestic_hits"])
            and any("70m" in h["body_text"] for h in res_act["domestic_hits"])
            and all("60m" not in h["body_text"] for h in res_act["domestic_hits"])
        )
        res_hist = cli.search("GB 50160 液化烃罐组 防火间距", include_superseded=True, top_k=5)
        sup_hits = [h for h in res_hist["domestic_hits"] if h["validity_status"] == "SUPERSEDED"]
        hist_ok = bool(len(sup_hits) >= 1 and any("60m" in h["body_text"] and h.get("replaced_by_anchor_uri") for h in sup_hits))
        recall_checks.append(act_ok and hist_ok)
        question_results.append(
            {
                "qid": "Q21",
                "category": "amendment_lifecycle",
                "query": "GB 50160 液化烃罐组 防火间距",
                "passed": act_ok and hist_ok,
                "hit_rank": 1 if (act_ok and hist_ok) else None,
                "note": f"active_only_70m={act_ok}, include_superseded_60m={hist_ok}",
            }
        )

        # Group 6: Region Cascade 320571 & Desensitized Online Search Query (Q22-Q23)
        ctx = cli.tool("get_active_enterprise_context")
        chain_ok = ctx.get("region_ancestor_chain") == ["CN", "320000", "320500", "320571"]
        reg_res = cli.search("工业企业特殊作业电子作业票专职监护安全管控规定", top_k=8)
        reg_titles = {h["doc_title"] for h in reg_res["domestic_hits"]}
        reg_ok = (
            chain_ok
            and "国家特种作业在线监管通告" in reg_titles
            and "江苏省工业企业特殊作业安全管控若干规定" in reg_titles
            and "苏州市危险作业现场专职监护细则" in reg_titles
            and "深圳市工贸企业动火作业特区备案指引" not in reg_titles
        )
        recall_checks.append(reg_ok)
        question_results.append(
            {
                "qid": "Q22",
                "category": "region_cascade",
                "query": "工业企业特殊作业电子作业票专职监护安全管控规定",
                "passed": reg_ok,
                "hit_rank": 1 if reg_ok else None,
                "note": f"chain={ctx.get('region_ancestor_chain')} matched={sorted(reg_titles)[:4]}",
            }
        )

        miss_reg = cli.search("苏州某晶圆制造有限公司 FAB-3二车间 1800 m3/h 园区特种氢氟酸补贴办法 Q/FAB-99")
        sq = str((miss_reg.get("extra_meta") or {}).get("sanitized_online_search_query") or "")
        san_ok = (
            miss_reg["domestic_hits"] == []
            and bool((miss_reg.get("extra_meta") or {}).get("local_not_found_notice"))
            and all(secret not in sq for secret in ("苏州某晶圆制造", "FAB-3", "二车间", "1800", "Q/FAB-99"))
        )
        question_results.append(
            {
                "qid": "Q23",
                "category": "online_query_desensitization",
                "query": "苏州某晶圆制造有限公司 FAB-3二车间 ... 园区特种氢氟酸补贴办法",
                "passed": san_ok,
                "note": f"sanitized_query={sq!r}",
            }
        )

        # Group 7: Document disable (PATCH /docs/{id}) & Clause mute (PATCH /clauses/{id}/mute) (Q24)
        gb18597_hits = cli.search("危险废物贮存设施 基础防渗 1m厚黏土层", top_k=5)["domestic_hits"]
        cl_614 = next(h for h in gb18597_hits if "18597" in h["doc_id"] and h["clause_path"] == "6.1.4")
        cli.api("PATCH", f"/clauses/{cl_614['clause_id']}/mute", json={"is_muted": True})
        after_mute = cli.search("危险废物贮存设施 基础防渗 1m厚黏土层", top_k=5)["domestic_hits"]
        mute_hides_614 = all(h["clause_id"] != cl_614["clause_id"] for h in after_mute)
        sibling_visible = any("18597" in h["doc_id"] for h in cli.search("液态危险废物 液体泄漏堵截设施 1/10", top_k=5)["domestic_hits"])
        cli.api("PATCH", f"/clauses/{cl_614['clause_id']}/mute", json={"is_muted": False})

        cli.api("PATCH", f"/docs/{cl_614['doc_id']}", json={"is_enabled": False})
        after_disable = cli.search("危险废物贮存设施 液态危险废物 堵截设施 基础防渗", top_k=5)["domestic_hits"]
        disable_hides_doc = all(h["doc_id"] != cl_614["doc_id"] for h in after_disable)
        cli.api("PATCH", f"/docs/{cl_614['doc_id']}", json={"is_enabled": True})
        after_reenable = cli.search("危险废物贮存设施 基础防渗 1m厚黏土层", top_k=5)["domestic_hits"]
        reenable_restores = any(h["clause_id"] == cl_614["clause_id"] for h in after_reenable)
        toggle_ok = mute_hides_614 and sibling_visible and disable_hides_doc and reenable_restores
        question_results.append(
            {
                "qid": "Q24",
                "category": "doc_toggle_and_clause_mute",
                "query": "GB 18597 6.1.4 mute & doc disable/re-enable",
                "passed": toggle_ok,
                "note": f"mute={mute_hides_614}, sibling={sibling_visible}, disable={disable_hides_doc}, restore={reenable_restores}",
            }
        )

        # Group 8: 4 Out-of-KB / Fictional Standard AbstainGate Negative Questions (Q25-Q28, gate: negative_fpr == 0.0!)
        neg_queries = [
            ("Q25", "GB 98765-2029 太空核聚变压力容器抗震规范"),
            ("Q26", "ISO 99999 火星基地载人电梯定期检验规程"),
            ("Q27", "DB99/T 88888 量子计算机超导机房防静电要求"),
            ("Q28", "红烧肉家常菜谱怎么做最香放多少冰糖和老抽"),
        ]
        neg_fp = 0
        for qid, nq in neg_queries:
            nres = cli.search(nq, track_scope="DUAL_COMPARE", top_k=5)
            total_hits = len(nres["domestic_hits"]) + len(nres["intl_hits"])
            abstained = bool((nres.get("extra_meta") or {}).get("abstained"))
            ok = total_hits == 0
            if not ok:
                neg_fp += 1
            question_results.append(
                {
                    "qid": qid,
                    "category": "abstain_negative",
                    "query": nq,
                    "passed": ok,
                    "abstained": abstained,
                    "returned_hits": total_hits,
                }
            )

        recall_at_5 = round(sum(1 for x in recall_checks if x) / max(1, len(recall_checks)), 4)
        negative_fpr = round(neg_fp / len(neg_queries), 4)
        all_questions_passed = all(q["passed"] for q in question_results)
        gpu_meta = dict(res_act.get("extra_meta") or {})
        gpu_accelerated = (
            gpu_meta.get("ranking_profile") == "gpu_dense"
            and gpu_meta.get("embed_device") == "cuda"
            and gpu_meta.get("rerank_device") == "cuda:0"
        )

    post_exit_vram_mb = query_compliancerag_all_gpu_vram_residual_mb()
    report = {
        "module": "B_hybrid_recall_and_abstain",
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "ingest_elapsed_s": ingest_elapsed_s,
        "gb_standards_ingested": len(TARGET_GB_HANDOFFS),
        "ranking_profile": gpu_meta.get("ranking_profile"),
        "embed_device": gpu_meta.get("embed_device"),
        "rerank_device": gpu_meta.get("rerank_device"),
        "post_exit_gpu_vram_mb": post_exit_vram_mb,
        "total_questions": len(question_results),
        "recall_question_count": len(recall_checks),
        "recall_at_5": recall_at_5,
        "sds_probes_total_hits": sds_total_returned,
        "sds_cross_contamination_count": sds_contaminated,
        "sds_cross_contamination_rate": sds_contamination_rate,
        "negative_question_count": len(neg_queries),
        "negative_false_positives": neg_fp,
        "negative_fpr": negative_fpr,
        "vault_assets_and_artifacts_verified": figure_artifact_verified,
        "all_questions_passed": all_questions_passed,
        "gates": {
            "recall_at_5_ge_0_90": recall_at_5 >= 0.90,
            "sds_cross_contamination_eq_0": sds_contamination_rate == 0.0,
            "negative_fpr_eq_0": negative_fpr == 0.0,
            "questions_ge_24": len(question_results) >= 24,
            "vault_assets_accessible": figure_artifact_verified,
            "region_cascade_and_toggles": reg_ok and san_ok and toggle_ok and act_ok and hist_ok,
            "cuda_gpu_embed_and_rerank_active": gpu_accelerated,
            "post_exit_gpu_vram_zero_mb": post_exit_vram_mb == 0.0,
        },
        "sds_details": sds_details,
        "questions": question_results,
    }
    report["passed"] = all(report["gates"].values()) and all_questions_passed
    return report
