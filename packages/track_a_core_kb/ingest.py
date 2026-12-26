# SPDX-License-Identifier: MIT
"""Non-blocking batch ingest state machine bridging `RAG-OCR` hot worker, `RAG-Office`, & `omega-ir v1.2`."""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import sqlite3
import tempfile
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
from .bridges.ocr_worker_bridge import OcrWorkerBridge, register_bridge_for_atexit
from .extractors import DocumentParseFailure, RawExtractedDoc, extract_raw_document
from .hashing import normalize_std_code_safe, split_std_family_safe
from .lance_index import LanceProbeIndex
from .ocr_probe import evaluate_ocr_quality
from .region import is_international_doc
from .sqlite_kb import SqliteKbStore

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".tif",
    ".tiff",
    ".webp",
    ".docx",
    ".xlsx",
    ".xls",
    ".xlsb",
    ".ods",
    ".txt",
    ".md",
    ".html",
    ".htm",
    ".json",
}


def render_pdf_bbox_png_pdfium(
    pdf_path: pathlib.Path,
    page_no: int,
    bbox: list[float],
    cache_dest: pathlib.Path,
) -> pathlib.Path | None:
    """Permissive (`pypdfium2` BSD/Apache-2.0 + `Pillow` MIT) PDF page/bbox PNG cropper (zero `pymupdf`)."""
    if cache_dest.is_file():
        return cache_dest
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        n_pages = len(doc)
        if n_pages == 0:
            return None
        idx = min(max(0, int(page_no) - 1), n_pages - 1)
        page = doc[idx]
        bitmap = page.render(scale=150.0 / 72.0)
        pil_img = bitmap.to_pil()
        w, h = pil_img.size
        if len(bbox) >= 4:
            x0 = int(max(0.0, min(1.0, float(bbox[0]))) * w)
            y0 = int(max(0.0, min(1.0, float(bbox[1]))) * h)
            x1 = int(max(0.0, min(1.0, float(bbox[2]))) * w)
            y1 = int(max(0.0, min(1.0, float(bbox[3]))) * h)
            if x1 - x0 >= 8 and y1 - y0 >= 8:
                pil_img = pil_img.crop((x0, y0, x1, y1))
        cache_dest.parent.mkdir(parents=True, exist_ok=True)
        pil_img.save(cache_dest, format="PNG")
        return cache_dest
    finally:
        doc.close()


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
    """Batch non-blocking ingest pipeline writing dual-layer cards/probes, 9 omega-ir tables, & vault assets."""

    def __init__(
        self,
        sqlite_kb: SqliteKbStore,
        lance_index: LanceProbeIndex,
        registry: AdapterRegistry | None = None,
        *,
        vault_dir: pathlib.Path | None = None,
        ocr_bridge: OcrWorkerBridge | None = None,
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
        self.ocr_bridge = ocr_bridge or OcrWorkerBridge()
        register_bridge_for_atexit(self.ocr_bridge)

    def close(self) -> float:
        """Close the persistent `RAG-OCR` hot worker bridge and return post-exit GPU VRAM (MB)."""
        return self.ocr_bridge.close()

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
        peak_gpu_mb = 0.0
        default_layer = AUTHORITY_TO_CORPUS_LAYER[req.authority_tier]
        staging_root = pathlib.Path(tempfile.mkdtemp(prefix=f"compliancerag_stage_{job_id}_"))

        try:
            for fpath in files:
                try:
                    extracted = extract_raw_document(
                        fpath,
                        ocr_bridge=self.ocr_bridge,
                        staging_root=staging_root,
                        corpus_layer=default_layer,
                    )
                    peak_gpu_mb = max(peak_gpu_mb, extracted.peak_gpu_memory_mb, self.ocr_bridge.peak_gpu_memory_mb)
                    q_flag = self._ingest_single_extracted(extracted, req=req, job_id=job_id)
                    if q_flag == OcrQualityFlag.AUTO_PASSED:
                        auto_passed += 1
                    else:
                        low_conf_warn += 1
                except (DocumentParseFailure, OSError, ValueError, sqlite3.IntegrityError):
                    failed += 1

                elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
                peak_gpu_mb = max(peak_gpu_mb, self.ocr_bridge.peak_gpu_memory_mb)
                with self.kb.lock, self.kb.conn:
                    self.kb.conn.execute(
                        "UPDATE ingest_jobs SET auto_passed_files = ?, low_conf_warn_files = ?, "
                        "failed_files = ?, peak_gpu_memory_mb = ?, total_elapsed_ms = ? WHERE job_id = ?",
                        (auto_passed, low_conf_warn, failed, round(peak_gpu_mb, 2), elapsed_ms, job_id),
                    )
        except Exception:
            elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
            peak_gpu_mb = max(peak_gpu_mb, self.ocr_bridge.peak_gpu_memory_mb)
            with self.kb.lock, self.kb.conn:
                self.kb.conn.execute(
                    "UPDATE ingest_jobs SET auto_passed_files = ?, low_conf_warn_files = ?, "
                    "failed_files = ?, peak_gpu_memory_mb = ?, total_elapsed_ms = ?, "
                    "job_status = 'FAILED', finished_at = ? WHERE job_id = ?",
                    (auto_passed, low_conf_warn, failed, round(peak_gpu_mb, 2), elapsed_ms, int(time.time()), job_id),
                )
            raise
        finally:
            # Always shut down hot RAG-OCR GPU worker at batch end so WDDM VRAM residual drops to 0.0 MB
            self.ocr_bridge.close()
            shutil.rmtree(staging_root, ignore_errors=True)

        elapsed_ms = max(1, int((time.perf_counter() - t0) * 1000))
        job_status = "FAILED" if (len(files) > 0 and failed == len(files)) else "COMPLETED"
        with self.kb.lock, self.kb.conn:
            self.kb.conn.execute(
                "UPDATE ingest_jobs SET auto_passed_files = ?, low_conf_warn_files = ?, failed_files = ?, "
                "peak_gpu_memory_mb = ?, total_elapsed_ms = ?, job_status = ?, finished_at = ? WHERE job_id = ?",
                (
                    auto_passed,
                    low_conf_warn,
                    failed,
                    round(peak_gpu_mb, 2),
                    elapsed_ms,
                    job_status,
                    int(time.time()),
                    job_id,
                ),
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
            shutil.copy2(src_file, dest)
            return str(dest)
        except OSError:
            return src_path_str

    def _copy_staged_assets_to_vault(
        self,
        asset_dir: pathlib.Path | None,
        doc_id: str,
        *,
        referenced_rel_paths: list[str] | None = None,
    ) -> None:
        if self.vault_dir is None or asset_dir is None or not asset_dir.is_dir():
            return
        src_root = asset_dir.resolve()
        vault_doc_dir = (self.vault_dir / doc_id).resolve()
        vault_doc_dir.mkdir(parents=True, exist_ok=True)
        if src_root == vault_doc_dir:
            return

        _ASSET_SUBDIRS = frozenset({"figures", "alerts", "crops", "artifacts", "images"})
        _ASSET_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg", ".html", ".htm"})

        def _safe_copy_one(src_item: pathlib.Path, rel_path: pathlib.Path) -> None:
            try:
                resolved_src = src_item.resolve()
                if not resolved_src.is_relative_to(src_root) or not resolved_src.is_file():
                    return
                dst = (vault_doc_dir / rel_path).resolve()
                if not dst.is_relative_to(vault_doc_dir):
                    return
                if dst.exists():
                    try:
                        if os.path.samefile(resolved_src, dst):
                            return
                    except OSError:
                        pass
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(resolved_src, dst)
            except OSError:
                return

        # 1) Copy every explicitly referenced relative asset (figures, alerts, artifacts)
        for raw_rel in referenced_rel_paths or []:
            cleaned = str(raw_rel or "").strip().replace("\\", "/")
            if not cleaned:
                continue
            rel_p = pathlib.Path(cleaned)
            if rel_p.is_absolute():
                continue
            cand = src_root / rel_p
            if cand.is_file():
                _safe_copy_one(cand, rel_p)

        # 2) Copy standard asset subdirectories & visual/reconstruct companions (`result.json`, images, HTML previews)
        for item in src_root.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(src_root)
            top_part = rel.parts[0].lower() if len(rel.parts) > 1 else ""
            fname_low = item.name.lower()
            if (
                top_part in _ASSET_SUBDIRS
                or fname_low in ("result.json", "reconstructed_ocr.pdf", "reconstructed_ocr.docx", "ocr_twin_manifest.json")
                or item.suffix.lower() in _ASSET_EXTS
            ):
                _safe_copy_one(item, rel)

    def _ensure_pdf_alert_crops_in_vault(
        self,
        *,
        doc_id: str,
        pdf_path_str: str,
        alerts: list[Any],
        artifacts: list[dict[str, Any]],
    ) -> None:
        """Ensure every PDF `OcrAnomalyItem` has a real PNG crop in `vault/{doc_id}/alerts/` & `artifacts`."""
        if self.vault_dir is None or not pdf_path_str:
            return
        pdf_file = pathlib.Path(pdf_path_str)
        if not pdf_file.is_file() or pdf_file.suffix.lower() != ".pdf":
            return
        vault_doc_dir = self.vault_dir / doc_id
        seen_art_rels = {str(a.get("rel_path") or "") for a in artifacts if a.get("rel_path")}

        for idx, al in enumerate(alerts):
            rel = str(al.raw_crop_image_rel_path or "").strip()
            if rel and (vault_doc_dir / rel).is_file():
                if rel not in seen_art_rels:
                    seen_art_rels.add(rel)
                    artifacts.append(
                        {
                            "artifact_id": f"{doc_id}::art_alert_{idx}",
                            "doc_id": doc_id,
                            "owner_clause_id": al.owner_clause_id,
                            "artifact_kind": "alert_raw_crop",
                            "rel_path": rel,
                            "media_type": "image/png",
                            "page_no": al.page_no,
                            "locator": {"page": al.page_no, "bbox": al.bbox},
                            "metadata": {"alert_id": al.alert_id, "reason": al.reason},
                        }
                    )
                continue

            safe_aid = re.sub(r"[^A-Za-z0-9._-]+", "_", al.alert_id).strip("_") or f"alert_{idx}"
            target_rel = f"alerts/{safe_aid}_raw.png"
            target_abs = vault_doc_dir / target_rel
            rendered = render_pdf_bbox_png_pdfium(pdf_file, al.page_no, al.bbox, target_abs)
            if rendered is not None and rendered.is_file():
                al.raw_crop_image_rel_path = target_rel
                if target_rel not in seen_art_rels:
                    seen_art_rels.add(target_rel)
                    artifacts.append(
                        {
                            "artifact_id": f"{doc_id}::art_alert_{idx}",
                            "doc_id": doc_id,
                            "owner_clause_id": al.owner_clause_id,
                            "artifact_kind": "alert_raw_crop",
                            "rel_path": target_rel,
                            "media_type": "image/png",
                            "page_no": al.page_no,
                            "locator": {"page": al.page_no, "bbox": al.bbox},
                            "metadata": {"alert_id": al.alert_id, "reason": al.reason},
                        }
                    )

    def _ingest_single_extracted(
        self,
        extracted: RawExtractedDoc,
        *,
        req: BatchIngestRequest,
        job_id: str,
    ) -> OcrQualityFlag:
        raw_hdoc = extracted.handoff_payload.get("document") if isinstance(extracted.handoff_payload, dict) else None
        handoff_doc: dict[str, Any] = raw_hdoc if isinstance(raw_hdoc, dict) else {}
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

        doc_ext_raw = handoff_doc.get("extensions")
        doc_ext: dict[str, Any] = doc_ext_raw if isinstance(doc_ext_raw, dict) else {}
        ocr_ext_raw = doc_ext.get("rag_ocr")
        ocr_ext: dict[str, Any] = ocr_ext_raw if isinstance(ocr_ext_raw, dict) else {}
        raw_std_from_handoff = str(
            handoff_doc.get("std_code_raw") or ocr_ext.get("standard_code_raw") or ""
        )
        if raw_std_from_handoff.upper() == "UNKNOWN":
            raw_std_from_handoff = ""

        raw_title = str(handoff_doc.get("title") or "").strip()
        eff_title = extracted.title_hint if (not raw_title or raw_title.isdigit() or raw_title.upper() == "UNKNOWN") else raw_title

        src = NormalizedAdapterSource(
            doc_id=doc_id,
            title=eff_title,
            corpus_layer=corpus_layer,
            norm_std_code=str(handoff_doc.get("norm_std_code") or "UNKNOWN_STD"),
            std_code_raw=raw_std_from_handoff,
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
        if adapter.adapter_id == "SDS_16SEC":
            chem_name = str(doc_subject.get("chemical_name_zh") or doc_subject.get("chemical_name_en") or "").strip()
            if chem_name and chem_name not in src.title:
                src.title = f"{chem_name} - {src.title}"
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

        # Bind alerts to compiled cards on the same page when owner_clause_id is unset or upstream-scoped
        card_id_set = {c.clause_id for c in cards}
        clause_by_page: dict[int, str] = {}
        clause_by_path: dict[str, str] = {}
        for c in cards:
            pg = int(c.locator.get("page", 1))
            clause_by_page.setdefault(pg, c.clause_id)
            clause_by_path.setdefault(c.clause_path, c.clause_id)

        upstream_cid_to_path: dict[str, str] = {}
        if extracted.handoff_envelope is not None:
            for u_cl in extracted.handoff_envelope.clauses:
                upstream_cid_to_path[u_cl.clause_id] = u_cl.clause_path

        for al in alerts:
            if al.owner_clause_id and al.owner_clause_id not in card_id_set:
                mapped_path = upstream_cid_to_path.get(al.owner_clause_id, "")
                al.owner_clause_id = clause_by_path.get(mapped_path) or clause_by_page.get(al.page_no)
            elif not al.owner_clause_id:
                al.owner_clause_id = clause_by_page.get(al.page_no)

        citations, artifacts = self._collect_citations_and_artifacts(doc_id, cards)

        region = req.region_code
        if region == "CN" and is_international_doc("CN", lang, norm_code):
            region = "INTL"

        referenced_rel_paths: list[str] = []
        for fg in extracted.figures:
            if fg.rel_path:
                referenced_rel_paths.append(fg.rel_path)
        for al in alerts:
            if al.raw_crop_image_rel_path:
                referenced_rel_paths.append(al.raw_crop_image_rel_path)
        for art in artifacts:
            rp = str(art.get("rel_path") or "")
            if rp:
                referenced_rel_paths.append(rp)
        if extracted.handoff_envelope is not None:
            for u_art in extracted.handoff_envelope.artifacts:
                if u_art.rel_path:
                    referenced_rel_paths.append(u_art.rel_path)
            for u_pg in extracted.handoff_envelope.pages:
                if u_pg.page_image_rel_path:
                    referenced_rel_paths.append(u_pg.page_image_rel_path)
                if u_pg.purified_image_rel_path:
                    referenced_rel_paths.append(u_pg.purified_image_rel_path)

        managed_source_path = self._snapshot_to_vault(extracted.file_path, doc_id)
        self._copy_staged_assets_to_vault(
            extracted.asset_dir,
            doc_id,
            referenced_rel_paths=referenced_rel_paths,
        )
        from .ocr_qa_gate import run_ocr_mechanical_qa_gate
        from .twin_manifest import build_doc_twin_manifest

        vault_doc_dir = (self.vault_dir / doc_id) if self.vault_dir is not None else None
        raw_pdf_candidate = pathlib.Path(managed_source_path or extracted.file_path) if (managed_source_path or extracted.file_path) else None
        mech_alerts, manifest_qa = run_ocr_mechanical_qa_gate(
            doc_id=doc_id,
            doc_title=src.title,
            cards=cards,
            probes=probes,
            existing_alerts=alerts,
            vault_doc_dir=vault_doc_dir,
            raw_pdf_path=raw_pdf_candidate,
        )
        if mech_alerts:
            alerts.extend(mech_alerts)
            q_flag = OcrQualityFlag.LOW_CONFIDENCE_WARN
            q_score = round(max(0.15, min(0.89, min(a.confidence_score for a in alerts))), 3)

        self._ensure_pdf_alert_crops_in_vault(
            doc_id=doc_id,
            pdf_path_str=managed_source_path or extracted.file_path,
            alerts=alerts,
            artifacts=artifacts,
        )

        if vault_doc_dir is not None:
            vault_doc_dir.mkdir(parents=True, exist_ok=True)
            res_json_p = vault_doc_dir / "result.json"
            res_dict: dict[str, Any] | None = None
            if res_json_p.is_file():
                try:
                    res_dict = json.loads(res_json_p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    res_dict = None
            recon_pdf_p = vault_doc_dir / "reconstructed_ocr.pdf"
            has_recon_pdf = recon_pdf_p.is_file()
            manifest_payload = build_doc_twin_manifest(
                doc_id=doc_id,
                doc_title=src.title,
                result_data=res_dict,
                qa_entries=manifest_qa,
                fallback_clauses=[
                    {
                        "clause_id": c.clause_id,
                        "clause_path": c.clause_path,
                        "title": c.title,
                        "body_text": c.body_text,
                        "is_mandatory_bold": c.is_mandatory_bold,
                        "verification_state": c.verification_state,
                        "locator": c.locator,
                    }
                    for c in cards
                ],
                total_pages=extracted.total_pages,
                has_reconstructed_pdf=has_recon_pdf,
                recon_pdf_path=recon_pdf_p if has_recon_pdf else None,
            )
            manifest_p = vault_doc_dir / "ocr_twin_manifest.json"
            manifest_p.write_text(json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            artifacts.append(
                {
                    "artifact_id": f"{doc_id}::ocr_twin_manifest",
                    "doc_id": doc_id,
                    "owner_clause_id": None,
                    "artifact_kind": "ocr_twin_manifest",
                    "rel_path": "ocr_twin_manifest.json",
                    "media_type": "application/json",
                    "page_no": 1,
                    "locator": {"page": 1},
                    "metadata": manifest_payload.get("summary", {}),
                }
            )
            if has_recon_pdf:
                artifacts.append(
                    {
                        "artifact_id": f"{doc_id}::reconstructed_pdf",
                        "doc_id": doc_id,
                        "owner_clause_id": None,
                        "artifact_kind": "reconstructed_pdf",
                        "rel_path": "reconstructed_ocr.pdf",
                        "media_type": "application/pdf",
                        "page_no": 1,
                        "locator": {"page": 1},
                        "metadata": {"total_pages": manifest_payload.get("total_pages", 1)},
                    }
                )
            recon_docx_p = vault_doc_dir / "reconstructed_ocr.docx"
            if recon_docx_p.is_file():
                artifacts.append(
                    {
                        "artifact_id": f"{doc_id}::reconstructed_docx",
                        "doc_id": doc_id,
                        "owner_clause_id": None,
                        "artifact_kind": "reconstructed_docx",
                        "rel_path": "reconstructed_ocr.docx",
                        "media_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        "page_no": 1,
                        "locator": {"page": 1},
                        "metadata": {"total_pages": manifest_payload.get("total_pages", 1)},
                    }
                )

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
            doc_record,
            cards,
            probes,
            alerts=alerts,
            citations=citations,
            artifacts=artifacts,
            canonical_batch=extracted.canonical_batch,
            handoff_envelope=extracted.handoff_envelope,
            raw_tables=extracted.tables,
            total_pages=extracted.total_pages,
            job_id=job_id,
        )
        try:
            self.lance.upsert_probes(probes)
            self.kb.record_outbox_and_watermark(
                op_type="UPSERT_CHUNKS",
                payload={"doc_id": doc_id, "probe_count": len(probes)},
                lance_version=self.lance.table_version,
                probes=probes,
                status="COMMITTED",
            )
        except Exception:
            self.kb.record_outbox_and_watermark(
                op_type="UPSERT_CHUNKS",
                payload={"doc_id": doc_id, "probe_count": len(probes)},
                lance_version=self.lance.table_version,
                status="FAILED",
            )
            raise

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
        seen_art_ids: set[str] = set()
        for c in cards:
            for cit in c.extensions.get("citations", []):
                dst_code = str(cit.get("dst_norm_code") or c.norm_std_code)
                dst_path = str(cit.get("dst_clause_path") or "")
                edge_t = str(cit.get("edge_type") or "CROSS_REF")
                citations.append(
                    {
                        "src_clause_id": c.clause_id,
                        "dst_norm_code": dst_code,
                        "dst_clause_path": dst_path,
                        "edge_type": edge_t,
                    }
                )
                rev_cid = path_to_cid.get(dst_path)
                if rev_cid and dst_code == c.norm_std_code:
                    citations.append(
                        {
                            "src_clause_id": rev_cid,
                            "dst_norm_code": c.norm_std_code,
                            "dst_clause_path": c.clause_path,
                            "edge_type": f"{edge_t}_REV",
                        }
                    )
            for idx, fg in enumerate(c.extensions.get("figure_assets", [])):
                raw_fid = str(fg.get("figure_id") or f"fig_{idx}")
                aid = raw_fid if raw_fid.startswith(f"{doc_id}::") else f"{c.clause_id}::{raw_fid}"
                if aid in seen_art_ids:
                    continue
                seen_art_ids.add(aid)
                artifacts.append(
                    {
                        "artifact_id": aid,
                        "doc_id": doc_id,
                        "owner_clause_id": c.clause_id,
                        "artifact_kind": "figure",
                        "rel_path": str(fg.get("rel_path") or ""),
                        "media_type": "image/png",
                        "page_no": int(fg.get("page_no") or c.locator.get("page", 1)),
                        "locator": {"page": int(fg.get("page_no", 1)), "bbox": fg.get("bbox", [0.1, 0.2, 0.9, 0.7])},
                        "metadata": {"caption": str(fg.get("caption") or "附图")},
                    }
                )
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
