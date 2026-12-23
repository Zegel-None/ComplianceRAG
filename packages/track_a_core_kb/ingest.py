# SPDX-License-Identifier: MIT
"""Non-blocking 10k-file batch ingest state machine with OCR quality triage & amendment superseding."""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import sqlite3
import time
import uuid
from typing import Any, Literal

from contracts.py.enums import (
    AUTHORITY_TO_CORPUS_LAYER,
    DocRole,
    OcrQualityFlag,
    ValidityStatus,
)
from contracts.py.models import (
    BatchIngestRequest,
    CanonicalClauseCard,
    DocumentMetaRecord,
    IngestJobStatus,
)

from .adapters import (
    AdapterRegistry,
    NormalizedAdapterSource,
    build_default_adapter_registry,
)
from .extractors import DocumentParseFailure, RawExtractedDoc, extract_raw_document
from .hashing import normalize_std_code_safe, split_std_family_safe
from .lance_index import LanceProbeIndex
from .ocr_probe import evaluate_ocr_quality
from .region import is_international_doc
from .sqlite_kb import SqliteKbStore

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".html", ".htm", ".json"}


def discover_ingest_files(paths: list[str]) -> list[pathlib.Path]:
    """Expand file and directory paths deterministically into candidate files."""
    discovered: list[pathlib.Path] = []
    seen: set[str] = set()
    for raw in paths:
        p = pathlib.Path(raw)
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.suffix.lower() in SUPPORTED_EXTENSIONS:
                    key = str(child.resolve())
                    if key not in seen:
                        seen.add(key)
                        discovered.append(child)
        else:
            key = str(p)
            if key not in seen:
                seen.add(key)
                discovered.append(p)
    return discovered


class BatchIngestEngine:
    """Batch non-blocking ingest pipeline writing dual-layer cards/probes & async quality_alerts."""

    def __init__(
        self,
        sqlite_kb: SqliteKbStore,
        lance_index: LanceProbeIndex,
        registry: AdapterRegistry | None = None,
        *,
        vault_dir: pathlib.Path | None = None,
    ) -> None:
        self.kb = sqlite_kb
        self.lance = lance_index
        self.registry = registry or build_default_adapter_registry()
        if vault_dir is not None:
            self.vault_dir: pathlib.Path | None = pathlib.Path(vault_dir)
        elif str(sqlite_kb.db_path) != ":memory:":
            self.vault_dir = sqlite_kb.db_path.parent / "vault"
        else:
            self.vault_dir = None

    def create_job(self, req: BatchIngestRequest) -> tuple[str, list[pathlib.Path]]:
        if req.doc_role == DocRole.CORP_ACTIVE_RULE and not req.enterprise_id:
            raise ValueError("CORP_ACTIVE_RULE batch ingest MUST specify a non-null enterprise_id")

        files = discover_ingest_files(req.folder_or_file_paths)
        if req.replace_doc_id is not None:
            rep_id = req.replace_doc_id.strip()
            if not rep_id:
                raise ValueError("replace_doc_id must not be blank when provided")
            if len(files) != 1:
                raise ValueError("replace_doc_id non-null only allows single-file ingest (exactly 1 file)")
            with self.kb.lock:
                old_doc = self.kb.conn.execute(
                    "SELECT doc_id FROM documents WHERE doc_id = ?", (rep_id,)
                ).fetchone()
            if not old_doc:
                raise KeyError(f"replace_doc_id not found: {rep_id}")

        now_ts = int(time.time())
        job_id = f"job_{uuid.uuid4().hex[:10]}"

        with self.kb.lock, self.kb.conn:
            self.kb.conn.execute(
                "INSERT INTO ingest_jobs (job_id, source_path_hint, default_doc_role, adapter_hint, "
                "enterprise_id, total_files, job_status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'RUNNING', ?)",
                (
                    job_id,
                    ";".join(req.folder_or_file_paths)[:500],
                    req.doc_role.value,
                    req.adapter_hint.value,
                    req.enterprise_id,
                    len(files),
                    now_ts,
                ),
            )
        return job_id, files

    def execute_job(
        self,
        job_id: str,
        files: list[pathlib.Path],
        req: BatchIngestRequest,
    ) -> IngestJobStatus:
        t0 = time.perf_counter()
        auto_passed = 0
        low_conf_warn = 0
        failed = 0

        try:
            for fpath in files:
                try:
                    extracted = extract_raw_document(fpath)
                    q_flag = self._ingest_single_extracted(extracted, req=req, job_id=job_id)
                    if q_flag == OcrQualityFlag.AUTO_PASSED:
                        auto_passed += 1
                    else:
                        low_conf_warn += 1
                except (DocumentParseFailure, OSError, ValueError, sqlite3.IntegrityError):
                    failed += 1

                elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
                with self.kb.lock, self.kb.conn:
                    self.kb.conn.execute(
                        "UPDATE ingest_jobs SET auto_passed_files = ?, low_conf_warn_files = ?, "
                        "failed_files = ?, total_elapsed_ms = ? WHERE job_id = ?",
                        (auto_passed, low_conf_warn, failed, elapsed_ms, job_id),
                    )
        except Exception:
            elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
            with self.kb.lock, self.kb.conn:
                self.kb.conn.execute(
                    "UPDATE ingest_jobs SET auto_passed_files = ?, low_conf_warn_files = ?, "
                    "failed_files = ?, total_elapsed_ms = ?, job_status = 'FAILED', finished_at = ? "
                    "WHERE job_id = ?",
                    (auto_passed, low_conf_warn, failed, elapsed_ms, int(time.time()), job_id),
                )
            raise

        elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
        job_status = "FAILED" if (len(files) > 0 and failed == len(files)) else "COMPLETED"
        with self.kb.lock, self.kb.conn:
            self.kb.conn.execute(
                "UPDATE ingest_jobs SET auto_passed_files = ?, low_conf_warn_files = ?, failed_files = ?, "
                "total_elapsed_ms = ?, job_status = ?, finished_at = ? WHERE job_id = ?",
                (auto_passed, low_conf_warn, failed, elapsed_ms, job_status, int(time.time()), job_id),
            )
        return self.get_job_status(job_id)

    def run_batch(self, req: BatchIngestRequest) -> IngestJobStatus:
        job_id, files = self.create_job(req)
        return self.execute_job(job_id, files, req)

    def get_job_status(self, job_id: str) -> IngestJobStatus:
        with self.kb.lock:
            row = self.kb.conn.execute("SELECT * FROM ingest_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"job_id not found: {job_id}")
        return IngestJobStatus(
            job_id=str(row["job_id"]),
            total_files=int(row["total_files"]),
            auto_passed_files=int(row["auto_passed_files"]),
            low_conf_warn_files=int(row["low_conf_warn_files"]),
            failed_files=int(row["failed_files"]),
            peak_gpu_memory_mb=float(row["peak_gpu_memory_mb"]),
            total_elapsed_ms=int(row["total_elapsed_ms"]),
            job_status=row["job_status"],
        )

    def _snapshot_to_vault(self, src_path_str: str, doc_id: str) -> str:
        if self.vault_dir is None or not src_path_str:
            return src_path_str
        src_file = pathlib.Path(src_path_str)
        if not src_file.is_file():
            return src_path_str
        doc_dir = self.vault_dir / doc_id
        doc_dir.mkdir(parents=True, exist_ok=True)
        safe_name = src_file.name or f"source{src_file.suffix.lower()}"
        dest = doc_dir / safe_name
        try:
            if dest.exists():
                try:
                    if os.path.samefile(dest, src_file):
                        return str(dest)
                except OSError:
                    pass
                dest.unlink()
            try:
                os.link(src_file, dest)
            except OSError:
                shutil.copy2(src_file, dest)
            return str(dest)
        except OSError:
            return src_path_str

    def _ingest_single_extracted(
        self,
        extracted: RawExtractedDoc,
        *,
        req: BatchIngestRequest,
        job_id: str,
    ) -> OcrQualityFlag:
        handoff_doc = (extracted.handoff_payload or {}).get("document", {}) if isinstance(extracted.handoff_payload, dict) else {}
        doc_id = str(handoff_doc.get("doc_id") or f"doc_{extracted.file_sha256[:12]}")
        corpus_layer = str(handoff_doc.get("corpus_layer") or AUTHORITY_TO_CORPUS_LAYER[req.authority_tier])
        lang = req.language_hint if req.language_hint != "auto" else self._infer_lang(extracted.full_text)
        version_tag = str(handoff_doc.get("version_tag") or "v1")
        if req.replace_doc_id and req.replace_doc_id.strip() != doc_id:
            with self.kb.lock:
                old_v = self.kb.conn.execute(
                    "SELECT version_tag FROM documents WHERE doc_id = ?", (req.replace_doc_id.strip(),)
                ).fetchone()
            if old_v and str(old_v["version_tag"] or "v1") == version_tag:
                m_ver = re.fullmatch(r"v(\d+)", version_tag)
                version_tag = f"v{int(m_ver.group(1)) + 1}" if m_ver else f"{version_tag}_rev"

        src = NormalizedAdapterSource(
            doc_id=doc_id,
            title=str(handoff_doc.get("title") or extracted.title_hint),
            corpus_layer=corpus_layer,
            norm_std_code=str(handoff_doc.get("norm_std_code") or "UNKNOWN_STD"),
            std_code_raw=str(handoff_doc.get("std_code_raw") or ""),
            version_tag=version_tag,
            authority_tier=req.authority_tier.value,
            language=lang,
            blocks=extracted.blocks,
            tables=extracted.tables,
            figures=extracted.figures,
            raw_handoff=extracted.handoff_payload,
        )

        adapter = self.registry.resolve(src, hint=req.adapter_hint)
        doc_subject = adapter.extract_doc_subject(src)
        std_raw = str(doc_subject.get("std_code_raw") or doc_subject.get("doc_code") or src.std_code_raw)
        norm_code = normalize_std_code_safe(str(doc_subject.get("norm_std_code") or std_raw or src.title))
        if norm_code == "UNKNOWN_STD":
            norm_code = f"DOC_{doc_id.upper()}"
        if doc_subject.get("is_amendment"):
            src.version_tag = f"amd_{doc_subject.get('amendment_no') or '1'}"
        doc_subject["norm_std_code"] = norm_code
        src.norm_std_code = norm_code
        src.std_code_raw = std_raw

        cards, probes = adapter.compile_cards_and_probes(src, doc_subject)
        q_flag, q_score, alerts = evaluate_ocr_quality(extracted, doc_id=doc_id, doc_title=src.title)

        # Bind alerts on a page to the first clause on that page when owner_clause_id is unset
        clause_by_page: dict[int, str] = {}
        for c in cards:
            pg = int(c.locator.get("page", 1))
            clause_by_page.setdefault(pg, c.clause_id)
        for al in alerts:
            if not al.owner_clause_id:
                al.owner_clause_id = clause_by_page.get(al.page_no)

        # Collect citations & figure artifacts from cards
        citations, artifacts = self._collect_citations_and_artifacts(doc_id, cards)

        region = req.region_code
        if region == "CN" and is_international_doc("CN", lang, norm_code):
            region = "INTL"

        managed_source_path = self._snapshot_to_vault(extracted.file_path, doc_id)

        doc_record = DocumentMetaRecord(
            doc_id=doc_id,
            corpus_layer=corpus_layer,
            norm_std_code=norm_code,
            std_code_raw=std_raw,
            title=src.title,
            version_tag=src.version_tag,
            file_sha256=extracted.file_sha256,
            doc_role=req.doc_role,
            enterprise_id=req.enterprise_id,
            genre_adapter=adapter.adapter_id,
            doc_subject_meta=doc_subject,
            authority_tier=req.authority_tier,
            language=lang,
            region_code=region,
            source_file_path=managed_source_path,
            ocr_quality_score=q_score,
            ingest_quality_flag=q_flag,
        )

        self.lance.delete_doc_probes(doc_id)
        self.kb.upsert_document_bundle(
            doc_record, cards, probes, alerts=alerts, citations=citations, artifacts=artifacts, job_id=job_id
        )
        self.lance.upsert_probes(probes)

        # If this document is an amendment sheet ('修改单'), supersede matching older clauses in the same std_family
        if doc_subject.get("is_amendment"):
            self._apply_amendment_superseding(doc_record, cards)

        # Explicit user replacement (RFC-C06): mark old replace_doc_id ACTIVE clauses SUPERSEDED & flag bookmark notes
        if req.replace_doc_id:
            self._apply_explicit_doc_replacement(req.replace_doc_id.strip(), doc_record, cards)

        return q_flag

    def _apply_explicit_doc_replacement(
        self,
        old_doc_id: str,
        new_doc: DocumentMetaRecord,
        new_cards: list[CanonicalClauseCard],
    ) -> None:
        with self.kb.lock:
            old_meta = self.kb.conn.execute(
                "SELECT doc_id, title, norm_std_code FROM documents WHERE doc_id = ?", (old_doc_id,)
            ).fetchone()
            if not old_meta:
                return
            old_norm_code = str(old_meta["norm_std_code"] or "")
            if old_doc_id == new_doc.doc_id:
                with self.kb.conn:
                    self.kb._flag_bookmark_notes_for_doc_change(
                        [old_doc_id],
                        norm_std_code=old_norm_code,
                        hint=f"关联法源《{new_doc.title}》已上传新版替换",
                    )
                return
            old_active_rows = self.kb.conn.execute(
                "SELECT clause_id, clause_path FROM clauses WHERE doc_id = ? AND validity_status = 'ACTIVE'",
                (old_doc_id,),
            ).fetchall()

        new_by_path = {c.clause_path: c.anchor_uri for c in new_cards}
        fallback_uri = new_cards[0].anchor_uri if new_cards else None
        for r in old_active_rows:
            old_cid = str(r["clause_id"])
            rep_uri = new_by_path.get(str(r["clause_path"])) or fallback_uri
            self.kb.update_clause_validity_metadata_only(
                old_cid,
                validity_status=ValidityStatus.SUPERSEDED,
                replaced_by_anchor_uri=rep_uri,
                status_note=f"已被新版《{new_doc.title}》({new_doc.version_tag})替换",
            )
            self.lance.update_clause_status_scalar_only(old_cid, ValidityStatus.SUPERSEDED.value)

        with self.kb.lock, self.kb.conn:
            self.kb._flag_bookmark_notes_for_doc_change(
                [old_doc_id],
                norm_std_code=old_norm_code,
                hint=f"关联法源《{old_meta['title']}》已被新版《{new_doc.title}》替换",
            )

    def _apply_amendment_superseding(self, amd_doc: DocumentMetaRecord, amd_cards: list[CanonicalClauseCard]) -> None:
        std_fam, _ = split_std_family_safe(amd_doc.std_code_raw or amd_doc.norm_std_code)
        if std_fam == "UNKNOWN_STD":
            return
        for new_c in amd_cards:
            with self.kb.lock:
                old_rows = self.kb.conn.execute(
                    "SELECT c.clause_id FROM clauses c "
                    "JOIN document_families f ON c.doc_id = f.doc_id "
                    "WHERE f.std_family = ? AND c.doc_id != ? AND c.clause_path = ? AND c.validity_status = 'ACTIVE'",
                    (std_fam, amd_doc.doc_id, new_c.clause_path),
                ).fetchall()
            for r in old_rows:
                old_cid = str(r["clause_id"])
                self.kb.update_clause_validity_metadata_only(
                    old_cid,
                    validity_status=ValidityStatus.SUPERSEDED,
                    replaced_by_anchor_uri=new_c.anchor_uri,
                    status_note=f"已被《{amd_doc.title}》修改单替代",
                )
                self.lance.update_clause_status_scalar_only(old_cid, ValidityStatus.SUPERSEDED.value)

    @staticmethod
    def _collect_citations_and_artifacts(
        doc_id: str,
        cards: list[CanonicalClauseCard],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        path_to_cid = {c.clause_path: c.clause_id for c in cards}
        citations: list[dict[str, Any]] = []
        artifacts: list[dict[str, Any]] = []
        for c in cards:
            for cit in c.extensions.get("citations", []):
                dst_code = str(cit.get("dst_norm_code") or c.norm_std_code)
                dst_path = str(cit.get("dst_clause_path") or "")
                edge_t = str(cit.get("edge_type") or "CROSS_REF")
                citations.append({
                    "src_clause_id": c.clause_id,
                    "dst_norm_code": dst_code,
                    "dst_clause_path": dst_path,
                    "edge_type": edge_t,
                })
                # Record reciprocal reverse link within the same statute so obligation <-> penalty is 1-hop both ways
                rev_cid = path_to_cid.get(dst_path)
                if rev_cid and dst_code == c.norm_std_code:
                    citations.append({
                        "src_clause_id": rev_cid,
                        "dst_norm_code": c.norm_std_code,
                        "dst_clause_path": c.clause_path,
                        "edge_type": f"{edge_t}_REV",
                    })
            for idx, fg in enumerate(c.extensions.get("figure_assets", [])):
                artifacts.append({
                    "artifact_id": str(fg.get("figure_id") or f"{c.clause_id}::fig_{idx}"),
                    "doc_id": doc_id,
                    "owner_clause_id": c.clause_id,
                    "artifact_kind": "figure",
                    "rel_path": str(fg.get("rel_path") or ""),
                    "page_no": int(fg.get("page_no") or c.locator.get("page", 1)),
                    "locator": {"page": int(fg.get("page_no", 1)), "bbox": fg.get("bbox", [0.1, 0.2, 0.9, 0.7])},
                    "metadata": {"caption": str(fg.get("caption") or "附图")},
                })
        return citations, artifacts

    @staticmethod
    def _infer_lang(text: str) -> Literal["zh", "en", "mixed"]:
        sample = text[:3000]
        cjk = sum(1 for c in sample if "\u4e00" <= c <= "\u9fff")
        latin = sum(1 for c in sample if "a" <= c.lower() <= "z")
        if cjk == 0 and latin > 0:
            return "en"
        if cjk > 0 and latin > cjk * 4:
            return "mixed"
        return "zh"
