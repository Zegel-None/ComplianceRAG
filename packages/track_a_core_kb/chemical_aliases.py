# SPDX-License-Identifier: MIT
"""Deterministic bidirectional hazardous chemical & semiconductor special-gas colloquial alias bridge (拷问 51B)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .sqlite_kb import SqliteKbStore


@dataclass(frozen=True, slots=True)
class ChemicalAliasEntry:
    """Canonical chemical / special-gas entry with bidirectional colloquialisms, formula, CAS, and ambiguity metadata."""

    canonical_name_zh: str
    canonical_name_en: str = ""
    formula: str = ""
    cas_numbers: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    ambiguous: bool = False
    ambiguity_note: str = ""
    possible_substances: tuple[str, ...] = ()


BUILTIN_CHEMICAL_ALIASES: tuple[ChemicalAliasEntry, ...] = (
    ChemicalAliasEntry(
        canonical_name_zh="氢氧化钠",
        canonical_name_en="Sodium hydroxide",
        formula="NaOH",
        cas_numbers=("1310-73-2",),
        aliases=("片碱", "烧碱", "火碱", "苛性钠", "固碱", "液碱", "caustic soda"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="过氧化氢",
        canonical_name_en="Hydrogen peroxide",
        formula="H2O2",
        cas_numbers=("7722-84-1",),
        aliases=("双氧水",),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="缓冲氧化物刻蚀液",
        canonical_name_en="Buffered oxide etchant",
        formula="HF+NH4F",
        cas_numbers=("7664-39-3", "12125-01-8"),
        aliases=("BOE", "BHF", "BOE刻蚀液", "缓冲氢氟酸", "氟化铵氢氟酸混合液"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="氢氟酸",
        canonical_name_en="Hydrofluoric acid",
        formula="HF",
        cas_numbers=("7664-39-3",),
        aliases=("氟化氢水溶液", "无水氟化氢", "氟化氢"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="丙二醇甲醚醋酸酯",
        canonical_name_en="Propylene glycol monomethyl ether acetate",
        formula="C6H12O3",
        cas_numbers=("108-65-6",),
        aliases=("PGMEA", "PMA", "1-甲氧基-2-丙醇乙酸酯", "丙二醇单甲醚乙酸酯"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="四甲基氢氧化铵",
        canonical_name_en="Tetramethylammonium hydroxide",
        formula="(CH3)4NOH",
        cas_numbers=("75-59-2",),
        aliases=("TMAH", "显影液TMAH"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="异丙醇",
        canonical_name_en="Isopropanol",
        formula="C3H8O",
        cas_numbers=("67-63-0",),
        aliases=("IPA", "2-丙醇", "Isopropyl alcohol", "二甲基甲醇"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="N-甲基吡咯烷酮",
        canonical_name_en="N-Methyl-2-pyrrolidone",
        formula="C5H9NO",
        cas_numbers=("872-50-4",),
        aliases=("NMP", "1-甲基-2-吡咯烷酮", "甲基吡咯烷酮"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="甲硅烷",
        canonical_name_en="Silane",
        formula="SiH4",
        cas_numbers=("7803-62-5",),
        aliases=("硅烷", "四氢化硅"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="一氧化二氮",
        canonical_name_en="Nitrous oxide",
        formula="N2O",
        cas_numbers=("10024-97-2",),
        aliases=("笑气", "氧化亚氮"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="磷化氢",
        canonical_name_en="Phosphine",
        formula="PH3",
        cas_numbers=("7803-51-2",),
        aliases=("磷烷",),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="砷化氢",
        canonical_name_en="Arsine",
        formula="AsH3",
        cas_numbers=("7784-42-1",),
        aliases=("砷烷",),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="乙硼烷",
        canonical_name_en="Diborane",
        formula="B2H6",
        cas_numbers=("19287-45-7",),
        aliases=("硼烷",),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="三氟化氮",
        canonical_name_en="Nitrogen trifluoride",
        formula="NF3",
        cas_numbers=("7783-54-2",),
        aliases=("氟化氮",),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="六氟化钨",
        canonical_name_en="Tungsten hexafluoride",
        formula="WF6",
        cas_numbers=("7783-82-6",),
        aliases=(),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="丙酮",
        canonical_name_en="Acetone",
        formula="C3H6O",
        cas_numbers=("67-64-1",),
        aliases=("阿西通", "二甲基酮"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="乙醇",
        canonical_name_en="Ethanol",
        formula="C2H5OH",
        cas_numbers=("64-17-5",),
        aliases=("酒精", "火酒"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="甲醇",
        canonical_name_en="Methanol",
        formula="CH3OH",
        cas_numbers=("67-56-1",),
        aliases=("木精", "木醇"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="三氯甲烷",
        canonical_name_en="Chloroform",
        formula="CHCl3",
        cas_numbers=("67-66-3",),
        aliases=("氯仿",),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="氢氧化钾",
        canonical_name_en="Potassium hydroxide",
        formula="KOH",
        cas_numbers=("1310-58-3",),
        aliases=("苛性钾",),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="次氯酸钠",
        canonical_name_en="Sodium hypochlorite",
        formula="NaClO",
        cas_numbers=("7681-52-9",),
        aliases=("漂白水", "84消毒液"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="氨",
        canonical_name_en="Ammonia",
        formula="NH3",
        cas_numbers=("7664-41-7",),
        aliases=("液氨", "氨气"),
    ),
    # Ambiguous multi-substance colloquialisms (一词多物强制歧义提示)
    ChemicalAliasEntry(
        canonical_name_zh="正己烷 / 轻质溶剂石脑油",
        canonical_name_en="n-Hexane / Light aliphatic solvent naphtha",
        formula="",
        cas_numbers=("110-54-3", "64742-49-0"),
        aliases=("白电油", "去渍油"),
        ambiguous=True,
        ambiguity_note=(
            "俗称“白电油”存在一词多物歧义：工业现场常指高神经毒性正己烷 (CAS 110-54-3) 或轻质溶剂石脑油 "
            "(CAS 64742-49-0)，首轮引用必须提示核对现场 SDS 第3部分 CAS 号与组分。"
        ),
        possible_substances=("正己烷", "溶剂石脑油", "己烷"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="乙酸丁酯 / 乙酸乙酯 / 甲苯二甲苯混合稀释剂",
        canonical_name_en="Lacquer thinner mixture",
        formula="",
        cas_numbers=("123-86-4", "141-78-6", "108-88-3", "1330-20-7"),
        aliases=("天那水", "香蕉水", "信那水"),
        ambiguous=True,
        ambiguity_note=(
            "俗称“天那水/香蕉水”为多组分有机溶剂稀释剂俗称（通常含乙酸丁酯、乙酸乙酯、甲苯、二甲苯、丙酮等），"
            "不同配方职业接触限值与闪点差异显著，首轮答复必须提示核查具体 SDS 第3部分组分 CAS 号。"
        ),
        possible_substances=("乙酸丁酯", "乙酸乙酯", "甲苯", "二甲苯"),
    ),
    ChemicalAliasEntry(
        canonical_name_zh="三氯乙烯 / 碳氢醇类混合洗板剂",
        canonical_name_en="PCB flux cleaner mixture",
        formula="",
        cas_numbers=("79-01-6",),
        aliases=("洗板水",),
        ambiguous=True,
        ambiguity_note=(
            "俗称“洗板水”存在严重一词多物歧义（可能含高致敏性三氯乙烯 CAS 79-01-6 或异丙醇/烃类混合物），"
            "首轮答复必须提示核实 SDS 第3部分 CAS 号。"
        ),
        possible_substances=("三氯乙烯", "异丙醇", "正己烷"),
    ),
)


def _term_matches_query(term: str, query: str, query_lower: str) -> bool:
    t = term.strip()
    if len(t) < 2:
        return False
    if t.isascii():
        # Match ASCII abbreviations/formulas/CAS on alphanumeric word boundaries
        pat = rf"(?<![A-Za-z0-9]){re.escape(t.lower())}(?![A-Za-z0-9])"
        return bool(re.search(pat, query_lower))
    return t in query


def _load_dynamic_sds_entries(kb: SqliteKbStore | None, enterprise_id: str | None) -> list[ChemicalAliasEntry]:
    if kb is None:
        return []
    with kb.lock:
        if enterprise_id:
            rows = kb.conn.execute(
                "SELECT doc_subject_meta_json FROM documents "
                "WHERE genre_adapter = 'SDS_16SEC' AND is_enabled = 1 "
                "AND (enterprise_id IS NULL OR enterprise_id = ?)",
                (enterprise_id,),
            ).fetchall()
        else:
            rows = kb.conn.execute(
                "SELECT doc_subject_meta_json FROM documents "
                "WHERE genre_adapter = 'SDS_16SEC' AND is_enabled = 1 AND enterprise_id IS NULL"
            ).fetchall()

    dynamic_entries: list[ChemicalAliasEntry] = []
    for r in rows:
        raw = str(r["doc_subject_meta_json"] or "{}")
        try:
            meta = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(meta, dict):
            continue
        zh = str(meta.get("chemical_name_zh") or "").strip()
        en = str(meta.get("chemical_name_en") or "").strip()
        aliases = tuple(str(a).strip() for a in (meta.get("aliases") or []) if str(a).strip())
        cas_nums = tuple(str(c).strip() for c in (meta.get("cas_numbers") or []) if str(c).strip())
        if (zh or en) and (aliases or cas_nums):
            dynamic_entries.append(
                ChemicalAliasEntry(
                    canonical_name_zh=zh or en,
                    canonical_name_en=en,
                    cas_numbers=cas_nums,
                    aliases=aliases,
                )
            )
    return dynamic_entries


@dataclass(frozen=True, slots=True)
class ChemicalAliasResolution:
    """Bidirectional chemical alias resolution result for query expansion & `extra_meta` disclosure."""

    matched_records: list[dict[str, Any]]
    expansion_terms: tuple[str, ...]
    expansion_cas: tuple[str, ...]
    synonym_map: dict[str, tuple[str, ...]]


def resolve_query_chemical_aliases(
    query: str,
    *,
    kb: SqliteKbStore | None = None,
    enterprise_id: str | None = None,
) -> ChemicalAliasResolution:
    """Resolve colloquialisms, abbreviations, formulas, and CAS numbers bidirectionally."""
    q = str(query or "").strip()
    if not q:
        return ChemicalAliasResolution([], (), (), {})
    q_low = q.lower()

    entries = list(BUILTIN_CHEMICAL_ALIASES) + _load_dynamic_sds_entries(kb, enterprise_id)

    matched_records: list[dict[str, Any]] = []
    expansion_terms: list[str] = []
    expansion_cas: list[str] = []
    synonym_map: dict[str, tuple[str, ...]] = {}
    seen_canonical_keys: set[tuple[str, tuple[str, ...]]] = set()

    for entry in entries:
        all_triggers: list[tuple[str, bool]] = []
        for al in entry.aliases:
            if al:
                all_triggers.append((al, True))
        if entry.formula:
            all_triggers.append((entry.formula, False))
        if entry.canonical_name_zh and not entry.ambiguous:
            all_triggers.append((entry.canonical_name_zh, False))
        if entry.canonical_name_en and not entry.ambiguous:
            all_triggers.append((entry.canonical_name_en, False))
        for cas in entry.cas_numbers:
            if cas:
                all_triggers.append((cas, False))

        hit_trigger: str | None = None
        hit_is_alias = False
        for trig, is_al in all_triggers:
            if _term_matches_query(trig, q, q_low):
                hit_trigger = trig
                hit_is_alias = is_al
                break

        if hit_trigger is None:
            continue

        dedup_key = (entry.canonical_name_zh, entry.cas_numbers)
        if dedup_key in seen_canonical_keys:
            continue
        seen_canonical_keys.add(dedup_key)

        targets: list[str] = []
        if entry.ambiguous:
            targets.extend(entry.possible_substances)
        else:
            if entry.canonical_name_zh:
                targets.append(entry.canonical_name_zh)
            if entry.canonical_name_en:
                targets.append(entry.canonical_name_en)
            if entry.formula:
                targets.append(entry.formula)
        targets.extend(entry.cas_numbers)
        targets.extend(entry.aliases)

        clean_targets = [
            t for t in dict.fromkeys(targets) if t and t.lower() != hit_trigger.lower()
        ]
        for t in clean_targets:
            if t not in expansion_terms:
                expansion_terms.append(t)
        for cas in entry.cas_numbers:
            if cas not in expansion_cas:
                expansion_cas.append(cas)

        syn_tuple = tuple(t.lower() for t in clean_targets if t)
        if syn_tuple:
            synonym_map[hit_trigger.lower()] = syn_tuple

        # Report in `matched_chemical_aliases` whenever an alias/abbreviation/formula matched (or ambiguous term)
        if hit_is_alias or entry.ambiguous or hit_trigger == entry.formula:
            matched_records.append(
                {
                    "matched_term": hit_trigger,
                    "canonical_name_zh": entry.canonical_name_zh,
                    "canonical_name_en": entry.canonical_name_en,
                    "formula": entry.formula,
                    "cas_numbers": list(entry.cas_numbers),
                    "expanded_terms": clean_targets,
                    "ambiguous": entry.ambiguous,
                    "ambiguity_note": entry.ambiguity_note,
                }
            )

    return ChemicalAliasResolution(
        matched_records=matched_records,
        expansion_terms=tuple(expansion_terms),
        expansion_cas=tuple(expansion_cas),
        synonym_map=synonym_map,
    )


def all_chemical_jieba_terms() -> tuple[str, ...]:
    """Return multi-char CJK chemical colloquialisms & canonical names to register in Jieba."""
    words: list[str] = []
    for entry in BUILTIN_CHEMICAL_ALIASES:
        for candidate in (entry.canonical_name_zh, *entry.aliases, *entry.possible_substances):
            w = candidate.strip()
            if (
                len(w) >= 2
                and any("\u4e00" <= ch <= "\u9fff" for ch in w)
                and "/" not in w
                and " " not in w
                and w not in words
            ):
                words.append(w)
    return tuple(words)
