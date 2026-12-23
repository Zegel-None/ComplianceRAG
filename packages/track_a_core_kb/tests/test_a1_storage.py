# SPDX-License-Identifier: MIT
"""Milestone A1 tests: dual-layer kb_store, split hashes, LanceDB, region cascade, and privacy backup."""

from __future__ import annotations

import pathlib

import pytest

from contracts.py.enums import (
    AuthorityTier,
    BackupExportScope,
    DocRole,
    GenreAdapterId,
    ValidityStatus,
)
from contracts.py.models import (
    CanonicalClauseCard,
    DocumentMetaRecord,
    SearchProbeChunk,
)
from packages.track_a_core_kb.backup import export_kb_backup_zip, restore_kb_backup_zip
from packages.track_a_core_kb.hashing import (
    build_clause_anchor_uri,
    compute_card_meta_hash,
    compute_card_normative_digest,
)
from packages.track_a_core_kb.lance_index import LanceProbeIndex
from packages.track_a_core_kb.region import (
    expand_region_ancestors,
    region_matches_enterprise,
    sanitize_online_search_suggestion,
)
from packages.track_a_core_kb.sqlite_kb import SqliteKbStore


def test_a1_region_upward_cascade_and_query_sanitization() -> None:
    assert expand_region_ancestors("320571") == ["CN", "320000", "320500", "320571"]
    assert expand_region_ancestors("310000") == ["CN", "310000"]
    assert expand_region_ancestors("CN") == ["CN"]

    assert region_matches_enterprise("CN", "320571") is True
    assert region_matches_enterprise("320000", "320571") is True
    assert region_matches_enterprise("320500", "320571") is True
    assert region_matches_enterprise("440300", "320571") is False

    ent = {"enterprise_name": "华芯微半导体（苏州）有限公司", "background_note": "核心产线 FAB-2 302车间"}
    q = "华芯微半导体 FAB-2 302车间 Q/HX-EHS-09 排风量 12500 m3/h 园区基层排风细则"
    clean_q = sanitize_online_search_suggestion(q, ent)
    assert "华芯微" not in clean_q
    assert "FAB-2" not in clean_q
    assert "302" not in clean_q
    assert "12500" not in clean_q
    assert "Q/HX" not in clean_q
    assert "园区基层排风细则" in clean_q


def test_a1_dual_layer_sqlite_lancedb_and_split_hashes(tmp_path: pathlib.Path) -> None:
    kb = SqliteKbStore(tmp_path / "kb_store.db")
    lance = LanceProbeIndex(tmp_path / "lance_store")

    # CORP_ACTIVE_RULE without enterprise_id must fail
    bad_doc = DocumentMetaRecord(
        doc_id="doc_bad",
        title="无主家规",
        file_sha256="sha_bad",
        doc_role=DocRole.CORP_ACTIVE_RULE,
        enterprise_id=None,
    )
    with pytest.raises(ValueError, match="enterprise_id"):
        kb.upsert_document_bundle(bad_doc, [], [])

    uri = build_clause_anchor_uri(
        corpus_layer="L2",
        norm_std_code="GB 50016-2014",
        version_tag="2018",
        clause_path="3.4.1",
        locator={"page": 41, "bbox": [0.1, 0.2, 0.88, 0.35], "rot": 0},
    )
    body = "3.4.1 甲类厂房与重要公共建筑的防火间距不应小于 50m。"
    digest = compute_card_normative_digest(body, deontic_level=3, is_mandatory_bold=True)
    mhash = compute_card_meta_hash(validity_status="ACTIVE", authority_tier="STATUTE_MANDATORY")

    doc = DocumentMetaRecord(
        doc_id="doc_gb50016",
        corpus_layer="L2",
        norm_std_code="GB500162014",
        std_code_raw="GB 50016-2014",
        title="建筑设计防火规范",
        version_tag="2018",
        file_sha256="sha_gb50016",
        doc_role=DocRole.EXTERNAL_NORM,
        genre_adapter=GenreAdapterId.NAT_STANDARD,
        authority_tier=AuthorityTier.STATUTE_MANDATORY,
    )
    card = CanonicalClauseCard(
        clause_id="doc_gb50016::3.4.1",
        doc_id=doc.doc_id,
        corpus_layer="L2",
        norm_std_code=doc.norm_std_code,
        version_tag="2018",
        clause_path="3.4.1",
        body_text=body,
        deontic_level=3,
        is_mandatory_bold=True,
        anchor_uri=uri,
        normative_digest=digest,
        meta_hash=mhash,
    )
    probe = SearchProbeChunk(
        chunk_id="doc_gb50016::3.4.1::p0",
        clause_id=card.clause_id,
        doc_id=doc.doc_id,
        corpus_layer="L2",
        norm_std_code=doc.norm_std_code,
        std_family="GB50016",
        version_tag="2018",
        clause_path="3.4.1",
        anchor_uri=uri,
        text_clean=f"[GB 50016-2014 建筑设计防火规范 | 3.4.1] {body}",
        normative_digest=digest,
    )

    kb.upsert_document_bundle(doc, [card], [probe])
    lance.upsert_probes([probe])
    calls_after_ingest = lance.embedder.call_count
    assert calls_after_ingest == 1

    hits_active = lance.vector_search("甲类厂房防火间距", include_superseded=False)
    assert len(hits_active) == 1 and hits_active[0]["clause_id"] == card.clause_id

    # Flip validity_status -> SUPERSEDED: meta_hash MUST change, normative_digest unchanged, ZERO re-embed
    calls_before_flip = lance.embedder.call_count
    rep_uri = "omega://L2/GB550372022@2022#4.2.1?loc=pdf_bbox:{\"bbox\":[0.0,0.0,1.0,1.0],\"page\":10,\"rot\":0}"
    same_digest, new_meta = kb.update_clause_validity_metadata_only(
        card.clause_id,
        validity_status=ValidityStatus.SUPERSEDED,
        replaced_by_anchor_uri=rep_uri,
        status_note="已被通用规范替代",
    )
    lance.update_clause_status_scalar_only(card.clause_id, ValidityStatus.SUPERSEDED.value)

    assert same_digest == digest
    assert new_meta != mhash
    assert lance.embedder.call_count == calls_before_flip  # Zero GPU/embedding recomputation!
    assert lance.vector_search("甲类厂房防火间距", include_superseded=False) == []
    assert len(lance.vector_search("甲类厂房防火间距", include_superseded=True)) == 1
    kb.close()


def test_a1_partitioned_privacy_backup_and_tombstone_notes(tmp_path: pathlib.Path) -> None:
    kb = SqliteKbStore(tmp_path / "kb_src.db")
    kb.upsert_enterprise(
        enterprise_id="ent_a",
        enterprise_name="机密化工A集团",
        region_code="320571",
        background_note="核心反应釜压力 8.5MPa",
        activate=True,
    )
    pub_doc = DocumentMetaRecord(
        doc_id="doc_pub", norm_std_code="GB308712022", title="特殊作业安全规范", file_sha256="sha_pub"
    )
    corp_doc = DocumentMetaRecord(
        doc_id="doc_corp_a",
        norm_std_code="CORPA01",
        title="机密化工A集团动火家规",
        file_sha256="sha_corp_a",
        doc_role=DocRole.CORP_ACTIVE_RULE,
        enterprise_id="ent_a",
    )
    kb.upsert_document_bundle(pub_doc, [], [])
    kb.upsert_document_bundle(corp_doc, [], [])

    # Record one public OCR hotfix and one enterprise-doc hotfix
    with kb.conn:
        kb.conn.execute(
            "INSERT INTO override_ops (op_id, file_sha256, doc_id, clause_id, op_type, patched_text, created_at) "
            "VALUES ('op_pub', 'sha_pub', 'doc_pub', 'doc_pub::5.2.1', 'TEXT_FIX', '特级动火不超过8h', 1700000001)"
        )
        kb.conn.execute(
            "INSERT INTO override_ops (op_id, file_sha256, doc_id, clause_id, op_type, patched_text, created_at) "
            "VALUES ('op_secret', 'sha_corp_a', 'doc_corp_a', 'doc_corp_a::1', 'TEXT_FIX', '机密化工A集团内部参数99', 1700000002)"
        )

    kb.upsert_bookmark_note(
        note_id="note_gen",
        scope_type="PERSONAL_GENERAL",
        note_content="通用个人动火审查经验",
        bookmarked_uris=["doc_pub"],
    )
    kb.upsert_bookmark_note(
        note_id="note_priv_a",
        scope_type="ENTERPRISE_PRIVATE",
        enterprise_id="ent_a",
        note_content="机密化工A集团专属车间隐患记录",
        bookmarked_uris=["doc_corp_a"],
    )

    # Tombstone deletion preserves note & turns on change alert (BM-07)
    kb.delete_document_with_tombstone("doc_corp_a")
    priv_notes = [n for n in kb.list_bookmark_notes("ent_a") if n["note_id"] == "note_priv_a"]
    assert len(priv_notes) == 1
    assert priv_notes[0]["has_doc_change_alert"] == 1

    # Export PERSONAL_GENERAL_ONLY: zero bytes of Enterprise A secrets!
    fname, zip_bytes = export_kb_backup_zip(kb.conn, BackupExportScope.PERSONAL_GENERAL_ONLY, None)
    assert fname == "compliancerag_personal_general.zip"

    kb_clean = SqliteKbStore(tmp_path / "kb_clean.db")
    counts = restore_kb_backup_zip(kb_clean.conn, zip_bytes)
    assert counts == {"enterprises": 0, "notes": 1, "override_ops": 1}

    # Raw decompressed check for zero enterprise bytes
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        all_raw = b"".join(zf.read(n) for n in zf.namelist()).decode("utf-8")
    assert "机密化工A集团" not in all_raw
    assert "ent_a" not in all_raw
    assert "op_secret" not in all_raw
    assert "通用个人动火审查经验" in all_raw
    assert "op_pub" in all_raw

    kb.close()
    kb_clean.close()
