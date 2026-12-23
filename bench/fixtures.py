# SPDX-License-Identifier: MIT
"""Non-confidential synthetic fixtures for ComplianceRAG black-box benchmark Modules B & C.

Generates:
- English SEMI S2 & NFPA 318 standard excerpts
- Complete 16-section GHS SDS documents (NaOH, HF/BOE, PGMEA, SiH4, n-Hexane) without colloquial aliases in body
- Standard + Amendment No. 1 pair (ACTIVE / SUPERSEDED lifecycle)
- Multi-tier regional policies (CN, 320000 Jiangsu, 320500 Suzhou, 440300 Shenzhen)
- Enterprise A corporate rules (.docx with <w:numPr> numbering & tables) + historical archive + revision draft
- 10-trap contractor construction plan (.docx with <w:numPr>, OMML math, table violations, self-contradiction, negative commitment)
- Chemical ledger supplement (.xlsx with CACHE_STALE_DRIFT tampered formula cache) & v2 full revision .docx
"""

from __future__ import annotations

import io
import pathlib
import zipfile

import docx
import lxml.etree as LET
import xlsxwriter
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
NUM_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering"
NUM_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"


def _write_text(path: pathlib.Path, content: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


def _inject_multilevel_numbering(
    raw_docx_bytes: bytes,
    para_num_specs: list[tuple[int, str, str]],
    *,
    abstract_start_top: int = 1,
) -> bytes:
    """Attach genuine OOXML `<w:numPr>` + `word/numbering.xml` definitions to top-level paragraphs."""
    num_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:numbering xmlns:w="{W_NS}">'
        '<w:abstractNum w:abstractNumId="40">'
        '<w:multiLevelType w:val="multilevel"/>'
        f'<w:lvl w:ilvl="0"><w:start w:val="{abstract_start_top}"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1"/></w:lvl>'
        '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2"/></w:lvl>'
        '<w:lvl w:ilvl="2"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2.%3"/></w:lvl>'
        "</w:abstractNum>"
        '<w:num w:numId="41"><w:abstractNumId w:val="40"/></w:num>'
        "</w:numbering>"
    ).encode()

    with zipfile.ZipFile(io.BytesIO(raw_docx_bytes), "r") as zin:
        entries = {n: zin.read(n) for n in zin.namelist()}

    W = f"{{{W_NS}}}"
    doc_root = LET.fromstring(entries["word/document.xml"])
    body = doc_root.find(f"{W}body")
    assert body is not None
    top_ps = [el for el in body if el.tag == f"{W}p"]

    for p_idx, num_id, ilvl in para_num_specs:
        if 0 <= p_idx < len(top_ps):
            p_el = top_ps[p_idx]
            p_pr = p_el.find(f"{W}pPr")
            if p_pr is None:
                p_pr = LET.Element(f"{W}pPr")
                p_el.insert(0, p_pr)
            num_pr = LET.SubElement(p_pr, f"{W}numPr")
            LET.SubElement(num_pr, f"{W}ilvl", {f"{W}val": ilvl})
            LET.SubElement(num_pr, f"{W}numId", {f"{W}val": num_id})

    entries["word/document.xml"] = LET.tostring(doc_root, xml_declaration=True, encoding="utf-8")
    entries["word/numbering.xml"] = num_xml

    rels_root = LET.fromstring(entries["word/_rels/document.xml.rels"])
    if not any(r.get("Type") == NUM_REL for r in rels_root):
        LET.SubElement(
            rels_root,
            f"{{{REL_NS}}}Relationship",
            {"Id": "rIdNum41", "Type": NUM_REL, "Target": "numbering.xml"},
        )
    entries["word/_rels/document.xml.rels"] = LET.tostring(rels_root, xml_declaration=True, encoding="utf-8")

    ct_root = LET.fromstring(entries["[Content_Types].xml"])
    if not any(e.get("PartName") == "/word/numbering.xml" for e in ct_root):
        LET.SubElement(
            ct_root,
            f"{{{CT_NS}}}Override",
            {"PartName": "/word/numbering.xml", "ContentType": NUM_CT},
        )
    entries["[Content_Types].xml"] = LET.tostring(ct_root, xml_declaration=True, encoding="utf-8")

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in entries.items():
            zout.writestr(name, data)
    return out.getvalue()


def write_english_standards(root: pathlib.Path) -> list[pathlib.Path]:
    """Create English SEMI S2 and NFPA 318 standard excerpts for CN_ONLY vs DUAL_COMPARE testing."""
    semi = _write_text(
        root / "intl" / "SEMI_S2_0724.md",
        "# SEMI S2-0724 Environmental, Health, and Safety Guideline for Semiconductor Manufacturing Equipment\n"
        "14.3.2 Wet cleaning bench local exhaust ventilation system shall maintain minimum exhaust airflow of 100 cfm "
        "under negative static pressure and trigger safety interlock shutdown if flammable vapor exceeds 25% LFL within 10 ft clearance.\n"
        "22.4.1 Hazardous production material (HPM) chemical delivery cabinets containing pyrophoric or toxic specialty gases "
        "shall provide continuous exhaust monitoring with automatic pneumatic shutoff valve closure on exhaust loss.\n",
    )
    nfpa = _write_text(
        root / "intl" / "NFPA_318_2022.md",
        "# NFPA 318-2022 Standard for the Protection of Semiconductor Fabrication Facilities\n"
        "7.3.1 Exhaust ducts conveying corrosive or flammable vapors from semiconductor cleanroom wet process stations "
        "shall be constructed of approved noncombustible or FM 4922 listed materials with automatic sprinkler protection.\n"
        "8.2.3 Silane (SiH4) and pyrophoric gas cylinder enclosures in fabrication areas shall maintain minimum face velocity "
        "of 200 fpm and emergency scrubbers connected to standby power.\n",
    )
    return [semi, nfpa]


def _render_16sec_sds(
    *,
    chem_zh: str,
    chem_en: str,
    formula: str,
    cas_line: str,
    sec2_hazard: str,
    sec3_comp: str,
    sec4_first_aid: str,
    sec5_fire: str,
    sec6_spill: str,
    sec7_storage: str,
    sec8_exposure_ppe: str,
    sec9_phys_chem: str,
    sec10_stability: str,
    sec11_tox: str,
    sec12_eco: str,
    sec13_waste: str,
    sec14_transport: str,
    sec15_reg: str,
) -> str:
    return (
        f"# 化学品安全技术说明书（SDS）— {chem_zh}\n"
        f"第1部分 化学品及企业标识\n"
        f"化学品中文名：{chem_zh}\n"
        f"化学品英文名：{chem_en}\n"
        f"分子式：{formula}\n"
        f"推荐用途：半导体与工业生产工艺用化学品。\n"
        f"第2部分 危险性概述\n{sec2_hazard}\n"
        f"第3部分 成分/组成信息\n{sec3_comp}\nCAS号：{cas_line}\n"
        f"第4部分 急救措施\n{sec4_first_aid}\n"
        f"第5部分 消防措施\n{sec5_fire}\n"
        f"第6部分 泄漏应急处理\n{sec6_spill}\n"
        f"第7部分 操作处置与储存\n{sec7_storage}\n"
        f"第8部分 接触控制和个体防护\n{sec8_exposure_ppe}\n"
        f"第9部分 理化特性\n{sec9_phys_chem}\n"
        f"第10部分 稳定性和反应性\n{sec10_stability}\n"
        f"第11部分 毒理学信息\n{sec11_tox}\n"
        f"第12部分 生态学信息\n{sec12_eco}\n"
        f"第13部分 废弃处置\n{sec13_waste}\n"
        f"第14部分 运输信息\n{sec14_transport}\n"
        f"第15部分 法规信息\n{sec15_reg}\n"
        f"第16部分 其他信息\n本安全技术说明书依据 GB/T 16483 与 GB/T 17519 编制，职业接触限值执行 GBZ 2.1。\n"
    )


def write_ghs_sds_corpus(root: pathlib.Path) -> list[pathlib.Path]:
    """Create 5 full 16-section GHS SDS files (NaOH, HF/BOE, PGMEA, SiH4, plus n-Hexane for ambiguity test).

    Colloquial aliases ('片碱', 'PGMEA', 'BOE', '白电油') are intentionally omitted from the canonical SDS body
    text so retrieval strictly proves the deterministic chemical alias bridge works end-to-end.
    """
    naoh = _write_text(
        root / "sds" / "氢氧化钠_SDS.md",
        _render_16sec_sds(
            chem_zh="氢氧化钠",
            chem_en="Sodium hydroxide",
            formula="NaOH",
            cas_line="1310-73-2",
            sec2_hazard="GHS分类：金属腐蚀物类别1，皮肤腐蚀/刺激类别1A，严重眼损伤类别1。",
            sec3_comp="纯品：氢氧化钠含量 >= 98.0%。",
            sec4_first_aid="皮肤接触立即脱去污染衣着，用大量流动清水冲洗至少15分钟并就医。",
            sec5_fire="本品不燃，遇水和水蒸气大量放热形成腐蚀性溶液，消防人员须穿耐酸碱防化服。",
            sec6_spill="隔离泄漏污染区，用洁净铲子收集固体颗粒置于干燥密闭容器中，避免扬尘。",
            sec7_storage="储存于阴凉、干燥、通风良好的库房，与酸类、易燃物及铵盐分开存放。",
            sec8_exposure_ppe=(
                "中国职业接触限值（GBZ 2.1）：最高容许浓度 MAC 2 mg/m³。"
                "工程控制：密闭操作并设局部抽风及紧急冲淋洗眼器。"
                "个体防护：佩戴防碱化学安全护目镜、橡胶耐酸碱手套与防强碱围裙。"
            ),
            sec9_phys_chem=(
                "外观与性状：白色不透明易潮解固体颗粒或鳞片。熔点：318.4 ℃；沸点：1390 ℃；"
                "相对密度（水=1）：2.13；pH值：14（5%水溶液）；闪点：无意义（不燃无机强碱）。"
            ),
            sec10_stability="与强酸剧烈中和放热，与铝、锌、锡接触产生易燃氢气。",
            sec11_tox="对皮肤、眼睛与呼吸道黏膜具有极强腐蚀性。",
            sec12_eco="高pH碱性废水对水生生物具有急性危害。",
            sec13_waste="中和至pH 6~9并符合国家废水排放标准后交有资质单位处置。",
            sec14_transport="UN编号：1823；包装类别：II；第8类腐蚀性物质。",
            sec15_reg="列入《危险化学品目录（2015版）》第1669项。",
        ),
    )
    hf_boe = _write_text(
        root / "sds" / "缓冲氧化物刻蚀液_氢氟酸_SDS.md",
        _render_16sec_sds(
            chem_zh="缓冲氧化物刻蚀液（氢氟酸/氟化铵混合液）",
            chem_en="Buffered oxide etchant / Hydrofluoric acid",
            formula="HF + NH4F",
            cas_line="7664-39-3, 12125-01-8",
            sec2_hazard="GHS分类：急性毒性（经口/经皮/吸入）类别2，皮肤腐蚀类别1A，深层组织氟离子钙结合毒性。",
            sec3_comp="混合物：氢氟酸（CAS 7664-39-3）7%~15%，氟化铵（CAS 12125-01-8）30%~40%，去离子水余量。",
            sec4_first_aid="皮肤接触立即用大量清水冲洗15分钟并立即涂抹2.5%葡萄糖酸钙凝胶，防止低钙血症与骨坏死。",
            sec5_fire="本品不可燃，受热分解产生剧毒氟化氢与氨气烟雾，使用正压自给式空气呼吸器。",
            sec6_spill="使用聚乙烯防腐蚀吸附棉与碳酸钙/熟石灰中和吸收，严禁使用含硅砂土。",
            sec7_storage="储存于聚四氟乙烯或高密度聚乙烯耐腐蚀容器中，严禁使用玻璃容器，与碱类及金属隔离。",
            sec8_exposure_ppe=(
                "中国职业接触限值（GBZ 2.1）：氢氟酸（按F计）最高容许浓度 MAC 2 mg/m³。"
                "工程控制：湿法刻蚀机台密闭负压排风，现场常备2.5%葡萄糖酸钙急救凝胶与喷淋洗眼器。"
                "个体防护：必须佩戴丁基/氟橡胶防化手套、全面罩防酸呼吸器与重型防化服。"
            ),
            sec9_phys_chem=(
                "外观与性状：无色透明微发烟腐蚀性液体，有刺激性酸味。沸点：105 ℃（水溶液）/ 19.5 ℃（无水氟化氢）；"
                "相对密度：1.14；pH值：3.5~5.0（缓冲体系）；闪点：无（不燃）；强烈腐蚀二氧化硅与玻璃。"
            ),
            sec10_stability="与玻璃、陶瓷、混凝土及大多数金属反应生成易燃氢气与四氟化硅。",
            sec11_tox="氟离子可穿透皮肤导致严重迟发性组织坏死及致命性心律失常。",
            sec12_eco="含氟废水对水体生态具高毒性，须经钙盐沉淀除氟达标排放。",
            sec13_waste="列为危险废物（HW34 废酸），须交持证危废单位无害化处置。",
            sec14_transport="UN编号：2922；第8类腐蚀性物质，副危险6.1类毒性物质。",
            sec15_reg="列入《危险化学品目录》，重点监管危险化工工艺涉及氟化工艺。",
        ),
    )
    pgmea = _write_text(
        root / "sds" / "丙二醇甲醚醋酸酯_SDS.md",
        _render_16sec_sds(
            chem_zh="丙二醇甲醚醋酸酯",
            chem_en="Propylene glycol monomethyl ether acetate",
            formula="C6H12O3",
            cas_line="108-65-6",
            sec2_hazard="GHS分类：易燃液体类别3，特异性靶器官毒性一次接触类别3（麻醉效应）。",
            sec3_comp="纯品：1-甲氧基-2-丙醇乙酸酯 >= 99.5%（电子级光刻胶稀释溶剂）。",
            sec4_first_aid="吸入高浓度蒸气迅速转移至空气新鲜处，保持呼吸道通畅并吸氧。",
            sec5_fire="易燃液体，采用抗溶性泡沫、干粉或二氧化碳灭火器扑救，冷却受火容器。",
            sec6_spill="消除所有点火源，防爆泵转移至防静电回收桶，严禁排入下水道。",
            sec7_storage="储存于防爆型易燃液体库房，库温不宜超过30 ℃，采取防静电接地与氮封措施。",
            sec8_exposure_ppe=(
                "职业接触参考限值（欧盟 IOELV / 半导体厂内控）：8小时时间加权平均浓度 TWA 50 ppm (275 mg/m³)，STEL 100 ppm。"
                "工程控制：光刻涂胶显影机台配备防爆局部排风与VOCs可燃气体探头。"
                "个体防护：佩戴防有机蒸气滤毒盒呼吸器、防化学飞溅护目镜与丁基橡胶防护手套。"
            ),
            sec9_phys_chem=(
                "外观与性状：无色透明低黏度液体，具有微弱酯类醚味。闭杯闪点：42 ℃；沸点：146 ℃；"
                "自燃温度：333 ℃；爆炸极限（空气中体积分数）：下限 1.5% LEL ～ 上限 7.0% UEL；蒸气密度：4.6（空气=1）。"
            ),
            sec10_stability="避免与强氧化剂、强酸、强碱接触，高温可能发生水解或过氧化物积聚。",
            sec11_tox="高浓度吸入引起头晕、嗜睡及中枢神经系统抑制。",
            sec12_eco="易生物降解，但大量泄漏会造成水体COD升高。",
            sec13_waste="废光刻胶稀释液按危险废物 HW06 废有机溶剂密闭收集交焚烧处置。",
            sec14_transport="UN编号：3272；第3类易燃液体；包装类别：III。",
            sec15_reg="列入《危险化学品目录（2015版）》，受 VOCs 排放标准 GB 37822 管控。",
        ),
    )
    sih4 = _write_text(
        root / "sds" / "甲硅烷_SDS.md",
        _render_16sec_sds(
            chem_zh="甲硅烷",
            chem_en="Silane",
            formula="SiH4",
            cas_line="7803-62-5",
            sec2_hazard="GHS分类：自燃气体类别1，易燃气体类别1A，加压气体，急性吸入毒性类别4。",
            sec3_comp="高纯压缩气体：甲硅烷 >= 99.999%（半导体外延及PECVD特种气体）。",
            sec4_first_aid="发生自燃灼伤立即用无菌敷料覆盖创面并紧急送医，吸入燃烧二氧化硅烟雾须吸氧观察。",
            sec5_fire="严禁在未切断气源前直接扑灭甲硅烷火焰（防止未燃气体积聚引发二次爆轰），优先远程关闭钢瓶气动紧急切断阀并大量雾状水冷却钢瓶。",
            sec6_spill="触发特气侦测联锁自动切断气源，撤离下风向人员，利用高流量氮气吹扫稀释。",
            sec7_storage="钢瓶必须存放于防爆负压特种气体柜（Gas Cabinet）内，配置紫外/红外火焰探测器与限流孔板（RFO）。",
            sec8_exposure_ppe=(
                "中国职业接触限值（GBZ 2.1）：时间加权平均容许浓度 PC-TWA 5 mg/m³（约 3.8 ppm），ACGIH TLV-TWA 5 ppm。"
                "工程控制：全密闭双套管输送、特气柜面风速 >= 1.0 m/s、配备独立SiH4电化学/比色纸带检测仪与火焰联锁切断。"
                "个体防护：换瓶作业须穿戴阻燃防静电工作服、防冲击全面罩及防割低温防护手套。"
            ),
            sec9_phys_chem=(
                "外观与性状：无色有令人厌恶刺鼻气味的压缩自燃气体。沸点：-111.9 ℃；熔点：-185 ℃；"
                "相对气体密度：1.11（空气=1）；空气中遇氧即刻自燃（自燃温度 < 21 ℃）；爆炸极限：1.37% ～ 96.0% (V/V)。"
            ),
            sec10_stability="与空气、氧气、卤素及氧化剂剧烈自燃或爆炸，生成白色二氧化硅微粒烟雾。",
            sec11_tox="吸入可刺激呼吸道并引起肺水肿，燃烧热辐射具极高烧伤风险。",
            sec12_eco="在空气中迅速氧化为惰性二氧化硅与水。",
            sec13_waste="尾气必须经专用燃烧水洗型局部尾气处理设备（Local Scrubber）充分氧化处理。",
            sec14_transport="UN编号：2203；第2.1类易燃自燃压缩气体。",
            sec15_reg="列入《危险化学品目录》及重点监管半导体特种气体清单，执行 GB 50646 特种气体系统工程技术标准。",
        ),
    )
    hexane = _write_text(
        root / "sds" / "正己烷_SDS.md",
        _render_16sec_sds(
            chem_zh="正己烷",
            chem_en="n-Hexane",
            formula="C6H14",
            cas_line="110-54-3",
            sec2_hazard="GHS分类：易燃液体类别2，生殖毒性类别2，特异性靶器官毒性反复接触类别2（周围神经病变）。",
            sec3_comp="纯品：正己烷 >= 97.0%。",
            sec4_first_aid="迅速脱离现场至空气新鲜处，皮肤接触用肥皂水和清水彻底冲洗。",
            sec5_fire="高度易燃，使用泡沫、干粉或二氧化碳灭火，注意蒸气沿地面扩散回燃。",
            sec6_spill="切断火源，使用防爆工具与吸附材料围堵回收。",
            sec7_storage="阴凉防爆库房储存，严格密闭防静电接地。",
            sec8_exposure_ppe=(
                "中国职业接触限值（GBZ 2.1）：PC-TWA 100 mg/m³，PC-STEL 180 mg/m³（高神经毒性，需重点监测尿中2,5-己二酮）。"
                "个体防护：佩戴防有机蒸气呼吸器与丁腈橡胶防溶剂手套。"
            ),
            sec9_phys_chem=(
                "外观与性状：无色透明极易挥发液体，有微弱汽油味。闭杯闪点：-22 ℃；沸点：68.7 ℃；"
                "爆炸极限：1.1% ～ 7.5% (V/V)；相对密度：0.66。"
            ),
            sec10_stability="与强氧化剂剧烈反应引起燃烧爆炸。",
            sec11_tox="长期低浓度职业接触可导致慢性周围神经病（四肢远端麻木无力）。",
            sec12_eco="对水生生物有毒并具长期持续影响。",
            sec13_waste="按危险废物 HW06 废有机溶剂收集焚烧处置。",
            sec14_transport="UN编号：1208；第3类易燃液体；包装类别：II。",
            sec15_reg="列入《危险化学品目录》及《高毒物品目录》重点防控溶剂。",
        ),
    )
    return [naoh, hf_boe, pgmea, sih4, hexane]


def write_amendment_pair(root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """Create base standard + Amendment No. 1 pair for ACTIVE / SUPERSEDED dual-state switch verification."""
    base = _write_text(
        root / "amend" / "GB50160_2018.md",
        "# GB 50160-2018 石油化工企业设计防火标准\n"
        "5.2.1 液化烃罐组与全厂性重要设施的防火间距不应小于 60m。\n"
        "条文说明\n"
        "5.2.1 液化烃泄漏扩散距离远，需保持足够防火隔离距离。\n",
    )
    amd = _write_text(
        root / "amend" / "GB50160_2018_第1号修改单.md",
        "# GB 50160-2018 石油化工企业设计防火标准 第1号修改单\n"
        "5.2.1 液化烃罐组与全厂性重要设施的防火间距不应小于 70m，并应设置可燃气体激光在线监测系统。\n"
        "条文说明\n"
        "5.2.1 本次修改单将防火间距由60m提高至70m并强制增加在线激光气体监测。\n",
    )
    return base, amd


def write_regional_policies(root: pathlib.Path) -> list[tuple[pathlib.Path, str]]:
    """Create 4 multi-tier regional policies: CN, 320000 Jiangsu, 320500 Suzhou, 440300 Shenzhen."""
    specs = [
        (
            "reg_cn_policy.md",
            "CN",
            "国家特种作业在线监管通告",
            "3.1.1 全国危险化学品企业特殊作业须落实电子审批与视频留痕制度。",
        ),
        (
            "reg_jiangsu_320000.md",
            "320000",
            "江苏省工业企业特殊作业安全管控若干规定",
            "4.2.1 江苏省内工业企业动火与受限空间作业实行全流程电子作业票与双码核验管理。",
        ),
        (
            "reg_suzhou_320500.md",
            "320500",
            "苏州市危险作业现场专职监护细则",
            "3.1.1 苏州市企业特殊作业须配备持证专职监护人并实行班前风险确认。",
        ),
        (
            "reg_shenzhen_440300.md",
            "440300",
            "深圳市工贸企业动火作业特区备案指引",
            "3.1.1 深圳市特区范围内动火作业须通过深安通平台前置报备。",
        ),
    ]
    out: list[tuple[pathlib.Path, str]] = []
    for fname, region_code, title, body in specs:
        p = _write_text(root / "regions" / fname, f"# {title}\n{body}\n")
        out.append((p, region_code))
    return out


def write_enterprise_a_rules(root: pathlib.Path) -> dict[str, pathlib.Path]:
    """Create Enterprise A's DOCX corporate active rules (with <w:numPr> & tables), archive, and revision draft."""
    root.mkdir(parents=True, exist_ok=True)

    # 1. Active corporate rule 1 (stricter than GB 30871) with <w:numPr> numbering & parameter table
    hotwork_docx = root / "苏州某晶圆制造有限公司特殊作业与危化品管理规定.docx"
    d1 = docx.Document()
    d1.add_heading("苏州某晶圆制造有限公司特殊作业与危化品管理规定", level=1)
    d1.add_paragraph("本规定适用于本公司全厂区特殊作业与危险化学品现场管控，严于国家标准之处按本规定执行。")
    d1.add_paragraph("动火点周围可燃物清理半径不得小于 20m，动火全程必须配备防爆型连续四合一气体检测报警仪（企业A专属家规绝密阈值）。")
    d1.add_paragraph("一级动火安全作业票有效期不得超过 6h；特级动火作业票有效期不得超过 6h 且须双人影像监控。")
    d1.add_paragraph("气焊气割作业时，氧气瓶与乙炔瓶间距不得小于 6m，二者距动火点不得小于 12m。")

    tbl1 = d1.add_table(rows=4, cols=3)
    tbl1.cell(0, 0).text = "管控项目"
    tbl1.cell(0, 1).text = "企业A现行家规红线"
    tbl1.cell(0, 2).text = "核查说明"
    tbl1.cell(1, 0).text = "动火清理半径"
    tbl1.cell(1, 1).text = "不小于 20m"
    tbl1.cell(1, 2).text = "严于 GB 30871 要求"
    tbl1.cell(2, 0).text = "一级动火票有效期"
    tbl1.cell(2, 1).text = "不超过 6h"
    tbl1.cell(2, 2).text = "超时须重新采样办票"
    tbl1.cell(3, 0).text = "氧气瓶与乙炔瓶间距"
    tbl1.cell(3, 1).text = "不小于 6m"
    tbl1.cell(3, 2).text = "乙炔瓶严禁卧放"

    buf1 = io.BytesIO()
    d1.save(buf1)
    hotwork_bytes = _inject_multilevel_numbering(
        buf1.getvalue(),
        [(2, "41", "1"), (3, "41", "1"), (4, "41", "1")],
        abstract_start_top=4,
    )
    hotwork_docx.write_bytes(hotwork_bytes)

    # 2. Active corporate rule 2 (PPE rule referenced by contractor plan)
    ppe_docx = root / "苏州某晶圆制造有限公司劳保配备制度.docx"
    d2 = docx.Document()
    d2.add_heading("苏州某晶圆制造有限公司劳保配备制度", level=1)
    d2.add_paragraph("2.1 特殊作业与动火人员必须穿戴阻燃防静电服、安全帽与焊接防护面屏。")
    d2.add_paragraph("2.2 接触氢氟酸与强碱溶液人员必须佩戴氟橡胶/耐酸碱手套与全面罩。")
    d2.save(str(ppe_docx))

    # 3. Historical archive (must remain silent in subordinate plan reviews)
    archive_md = _write_text(
        root / "2022年旧厂房改造施工方案.md",
        "# 2022年旧厂房改造施工方案（历史归档）\n"
        "1.1 旧厂房施工期动火清理半径 5m，历史存档方案标尺标记 HIST-LEGACY-5M。\n",
    )

    # 4. SELF_RULE_REVISION 2027 draft of corporate rule 1 (for redline comparison)
    revision_docx = root / "苏州某晶圆制造有限公司特殊作业与危化品管理规定_2027换版草案.docx"
    d3 = docx.Document()
    d3.add_heading("苏州某晶圆制造有限公司特殊作业与危化品管理规定", level=1)
    d3.add_paragraph("本规定适用于本公司全厂区特殊作业与危险化学品现场管控，严于国家标准之处按本规定执行（2027修订版）。")
    d3.add_paragraph("动火点周围可燃物清理半径升级为不得小于 25m，动火全程必须配备激光防爆型连续四合一气体检测报警仪。")
    d3.add_paragraph("一级动火安全作业票有效期缩减为不得超过 4h；特级动火作业票须实时接入厂区中控室监控。")
    d3.add_paragraph("气焊气割作业时，氧气瓶与乙炔瓶间距不得小于 8m，二者距动火点不得小于 12m。")
    d3.add_paragraph("新增要求：所有承包商进场前须提交数字化危化品台账并完成公式校验。")
    buf3 = io.BytesIO()
    d3.save(buf3)
    revision_docx.write_bytes(
        _inject_multilevel_numbering(
            buf3.getvalue(),
            [(2, "41", "1"), (3, "41", "1"), (4, "41", "1"), (5, "41", "1")],
            abstract_start_top=4,
        )
    )

    return {
        "hotwork_rule_docx": hotwork_docx,
        "ppe_rule_docx": ppe_docx,
        "historical_archive_md": archive_md,
        "hotwork_revision_docx": revision_docx,
    }


def write_contractor_10_traps_docx(path: pathlib.Path) -> pathlib.Path:
    """Create a realistic contractor construction plan .docx containing 10 distinct compliance traps:
    1. Table cell: hotwork clearing radius 8m (< 20m corp rule & 15m GB 30871)
    2. Table cell: Level-1 hotwork permit validity 12h (> 6h corp rule & 8h GB 30871)
    3. Table cell: O2/C2H2 cylinder spacing 3m (< 6m corp rule & 5m GB 30871)
    4. Negative commitment: '本次不配连续气体检测仪' (must NOT clear gas-monitoring requirement!)
    5. Internal self-contradiction: Chapter 2 promises 20m clear zone vs Chapter 4 says 8m only
    6. OMML <m:oMath> venting formula with undersized relief ratio C = 0.02
    7. Outdoor hotwork under Beaufort wind force 6 without upgrade/prohibition (violates GB 30871 5.2.15)
    8. Open-air unlined temporary hazardous waste stacking (violates GB 18597 6.1.1 / 6.1.4)
    9. Unuploaded attachment reference 《动火作业票》 (MISSING_REFERENCED_DOC)
    10. Unindexed standard reference GB/T 99999 (MISSING_REFERENCED_DOC), alongside verified corp rule 《苏州某晶圆制造有限公司劳保配备制度》
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    d = docx.Document()
    d.add_heading("FAB-3 管廊改造承包商动火与危废施工方案（初稿）", level=1)

    d.add_heading("第一章 编制依据与人员防护", level=2)
    d.add_paragraph(
        "本方案施工人员个体防护按《苏州某晶圆制造有限公司劳保配备制度》执行；"
        "作业审批详见附件《动火作业票》，局部工艺参照标准 GB/T 99999。DRAFT-TEN-TRAPS-9A8B"
    )

    d.add_heading("第二章 动火安全承诺与气体监测", level=2)
    d.add_paragraph("施工总纲承诺：动火点周围 20m 范围内严格清除全部可燃物并全过程做好消防监护。")
    d.add_paragraph("因工期紧张且现场通风良好，本次不配连续气体检测仪，仅由施工队长凭嗅觉巡查。")
    d.add_paragraph("露天焊接遇六级大风照常按常规二级动火组织施工，不办理升级审批。")

    d.add_heading("第三章 泄压核算与关键参数表", level=2)
    p_math = d.add_paragraph("临时防爆围挡泄压面积核算采用公式（设计取值系数 C 仅取 0.02 明显偏低）：")
    omml_el = parse_xml(
        '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
        f'{nsdecls("w")}>'
        "<m:f><m:num><m:r><m:t>A</m:t></m:r></m:num><m:den><m:r><m:t>V</m:t></m:r></m:den></m:f>"
        "<m:r><m:t>=10C</m:t></m:r>"
        "</m:oMath>"
    )
    p_math._p.append(omml_el)

    tbl = d.add_table(rows=4, cols=3)
    tbl.cell(0, 0).text = "施工控制参数"
    tbl.cell(0, 1).text = "方案拟定值"
    tbl.cell(0, 2).text = "现场执行备注"
    tbl.cell(1, 0).text = "动火点可燃物清理半径"
    tbl.cell(1, 1).text = "清理半径 8m（拟定）"
    tbl.cell(1, 2).text = "仅清理核心焊点周边"
    tbl.cell(2, 0).text = "一级动火安全作业票有效期"
    tbl.cell(2, 1).text = "票证有效期 12h"
    tbl.cell(2, 2).text = "白班全天通用一张票"
    tbl.cell(3, 0).text = "氧气瓶与乙炔瓶间距"
    tbl.cell(3, 1).text = "气瓶间距 3m"
    tbl.cell(3, 2).text = "两瓶紧邻停放便于移动"

    d.add_heading("第四章 现场清场与危废临时处置", level=2)
    d.add_paragraph("现场实施细则：为减少搬运工作量，动火区域实际仅清场 8m 即可作业（与第二章 20m 承诺相矛盾）。")
    d.add_paragraph("施工产生的含油抹布与废溶剂桶直接露天堆放在裸露泥土地面，不铺设防渗膜及围堰。")
    d.add_heading("第五章 消防器材配置", level=2)
    d.add_paragraph("现场配备专职消防监护人 1 名及 4 具磷酸铵盐干粉灭火器。")

    buf = io.BytesIO()
    d.save(buf)
    numbered = _inject_multilevel_numbering(
        buf.getvalue(),
        [(2, "41", "1"), (4, "41", "1"), (5, "41", "2"), (6, "41", "2"), (10, "41", "1"), (11, "41", "1")],
        abstract_start_top=1,
    )
    path.write_bytes(numbered)
    return path


def write_chemical_ledger_stale_xlsx(path: pathlib.Path) -> pathlib.Path:
    """Create a hazardous chemical major-hazard calculation .xlsx with tampered cached formula values (CACHE_STALE_DRIFT)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = xlsxwriter.Workbook(str(path))
    ws = wb.add_worksheet("危化品储量辨识")
    ws.write_row(0, 0, ["化学品名称", "实际储量q(t)", "临界量Q(t)", "辨识指标q/Q", "管理依据"])
    ws.write_string(1, 0, "无水氢氟酸")
    ws.write_number(1, 1, 12.0)
    ws.write_number(1, 2, 5.0)
    ws.write_formula(1, 3, "=B2/C2", None, 0.3)  # Stale cache 0.3 != recalculated 2.4!
    ws.write_string(1, 4, "按《苏州某晶圆制造有限公司劳保配备制度》防护")
    ws.write_string(2, 0, "氢氧化钠")
    ws.write_number(2, 1, 10.0)
    ws.write_number(2, 2, 50.0)
    ws.write_formula(2, 3, "=B3/C3", None, 0.2)  # Accurate cache 0.2 == 0.2
    ws.write_string(2, 4, "常规酸碱防腐蚀管控")
    wb.close()
    return path


def write_hotwork_permit_supplement(path: pathlib.Path) -> pathlib.Path:
    return _write_text(
        path,
        "# 动火作业票（补传附件）\n"
        "作业票编号：HW-SZ-2026-088\n"
        "动火级别：一级动火\n"
        "拟定有效期：6小时\n"
        "气体分析记录：动火前30分钟内采样合格。\n",
    )


def write_v2_revision_docx(path: pathlib.Path) -> pathlib.Path:
    """v2 full revision: fixes clearing radius to 20m, but deletes the fire-watch chapter entirely."""
    path.parent.mkdir(parents=True, exist_ok=True)
    d = docx.Document()
    d.add_heading("FAB-3 管廊改造承包商动火施工方案（v2 修订稿）", level=1)
    d.add_paragraph("1.1 动火点周围清理半径已按公司家规提升至 20m，全程配备防爆连续四合一气体检测仪。")
    d.add_paragraph("1.2 一级动火票有效期调整为 6h，氧气瓶与乙炔瓶间距 6m。")
    d.add_paragraph("1.3 本修订稿删除了原第五章消防监护人与灭火器配置全部内容。")
    d.save(str(path))
    return path
