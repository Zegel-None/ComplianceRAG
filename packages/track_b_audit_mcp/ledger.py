# SPDX-License-Identifier: MIT
"""AuditHandoffLedger state machine: NEW_OR_FULL_REVISION reset vs SUPPLEMENT_ATTACHMENT continuation."""

from __future__ import annotations

import pathlib
import re
import tempfile
import uuid
from typing import Any

from contracts.py.enums import AuditReviewMode, DocRole, SubmissionKind
from contracts.py.models import EphemeralStageRequest, SearchKbRequest
from contracts.py.protocols import CoreKbProtocol

from .docx_comments import (
    export_commented_audit_docx,
    export_redline_comparison_docx,
    synthesize_baseline_docx_from_slices,
)
from .sandbox_db import EphemeralSandboxStore
from .slicer import extract_negative_commitments, parse_draft_file

_REVIEW_MODE_POLICIES: dict[AuditReviewMode, dict[str, Any]] = {
    AuditReviewMode.SUBORDINATE_PLAN: {
        "include_historical_archive": False,
        "route_target_corp_to_diff_baseline": False,
        "mode_semantics": "CORP_ACTIVE_RULE_BINDING_HISTORICAL_SILENCED",
    },
    AuditReviewMode.SELF_RULE_REVISION: {
        "include_historical_archive": False,
        "route_target_corp_to_diff_baseline": True,
        "mode_semantics": "TARGET_CORP_RULE_AS_DIFF_BASELINE",
    },
}


def normalize_doc_token(raw: str) -> str:
    unwrapped = raw.strip().strip("《》()（）[]【】 \t")
    stem = re.sub(r"\.(docx|pdf|xlsx|xls|xlsb|ods|txt|md)$", "", unwrapped, flags=re.IGNORECASE)
    return re.sub(r"[\s《》()（）\[\]【】\-_/.,:：;；]+", "", stem).casefold()


def _tokens_match(a: str, b: str) -> bool:
    na, nb = normalize_doc_token(a), normalize_doc_token(b)
    return bool(na and nb and len(na) >= 2 and len(nb) >= 2 and (na in nb or nb in na))


class AuditHandoffService:
    """Deterministic session audit progress ledger with zero hardcoded industry conditionals."""

    def __init__(self, store: EphemeralSandboxStore, kb: CoreKbProtocol | None = None) -> None:
        self._store = store
        self._kb = kb
        self._session_ref_cache: dict[tuple[str, str, str, str, str], tuple[str, dict[str, Any]]] = {}

    async def _resolve_active_enterprise_key(self) -> str:
        if self._kb is None:
            return ""
        direct = getattr(self._kb, "active_enterprise_id", None)
        if isinstance(direct, str):
            return direct
        ping = await self._kb.search_kb(SearchKbRequest(query="__CONTEXT_PING__", top_k=1))
        summary = ping.active_enterprise_summary or {}
        return str(summary.get("enterprise_id") or "")

    def _resolve_target_corp_docx_path(self, target_corp_doc_id: str | None) -> str | None:
        if not target_corp_doc_id or self._kb is None:
            return None
        docs_map = getattr(self._kb, "docs", None)
        if isinstance(docs_map, dict) and target_corp_doc_id in docs_map:
            doc_rec = docs_map[target_corp_doc_id]
            sfp = str(getattr(doc_rec, "source_file_path", "") or "").strip()
            if sfp and pathlib.Path(sfp).is_file() and pathlib.Path(sfp).suffix.lower() == ".docx":
                return str(pathlib.Path(sfp).resolve())
        getter = getattr(self._kb, "get_document_meta", None) or getattr(self._kb, "get_doc", None)
        if callable(getter):
            doc_obj = getter(target_corp_doc_id)
            sfp = (
                str(doc_obj.get("source_file_path") or "")
                if isinstance(doc_obj, dict)
                else str(getattr(doc_obj, "source_file_path", "") or "")
            ).strip()
            if sfp and pathlib.Path(sfp).is_file() and pathlib.Path(sfp).suffix.lower() == ".docx":
                return str(pathlib.Path(sfp).resolve())
        return None

    async def _classify_references(
        self,
        mentioned_docs: list[str],
        ephemeral_doc_id: str,
        review_mode: AuditReviewMode,
        target_corp_doc_id: str | None,
        *,
        session_id: str = "",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        policy = _REVIEW_MODE_POLICIES[review_mode]
        diff_doc_id = target_corp_doc_id if policy["route_target_corp_to_diff_baseline"] else None
        verified_corp: list[dict[str, Any]] = []
        missing_branches: list[dict[str, Any]] = []
        baseline_docs: list[dict[str, Any]] = []

        if self._kb is not None and diff_doc_id:
            base_resp = await self._kb.search_kb(
                SearchKbRequest(
                    query=diff_doc_id,
                    include_historical_archive=False,
                    exclude_corp_doc_id_to_diff=diff_doc_id,
                    top_k=5,
                )
            )
            base_docx = self._resolve_target_corp_docx_path(diff_doc_id)
            for bh in base_resp.baseline_diff_hits:
                entry: dict[str, Any] = {
                    "doc_id": bh.doc_id,
                    "doc_title": bh.doc_title,
                    "anchor_uri": bh.anchor_uri,
                    "role": "DIFF_BASELINE",
                }
                if base_docx:
                    entry["source_docx_path"] = base_docx
                baseline_docs.append(entry)

        if self._kb is None:
            return verified_corp, missing_branches, baseline_docs

        ent_key = await self._resolve_active_enterprise_key()

        # Deduplicate `mentioned_docs` by normalized document token to eliminate redundant serial KB searches
        deduped_refs: list[tuple[str, str]] = []
        seen_norm_tokens: set[str] = set()
        for ref_name in mentioned_docs:
            norm_tok = normalize_doc_token(ref_name)
            if not norm_tok or norm_tok in seen_norm_tokens:
                continue
            seen_norm_tokens.add(norm_tok)
            deduped_refs.append((ref_name, norm_tok))

        for ref_name, norm_tok in deduped_refs:
            cache_key = (session_id, ent_key, review_mode.value, diff_doc_id or "", norm_tok)
            cached = self._session_ref_cache.get(cache_key) if session_id else None
            if cached is None:
                resp = await self._kb.search_kb(
                    SearchKbRequest(
                        query=ref_name,
                        include_historical_archive=False,
                        exclude_corp_doc_id_to_diff=diff_doc_id,
                        top_k=8,
                    )
                )
                active_hits = [
                    h
                    for h in (*resp.domestic_hits, *resp.intl_hits)
                    if h.doc_role != DocRole.HISTORICAL_ARCHIVE
                    and any(_tokens_match(ref_name, cand) for cand in (h.doc_title, h.std_code_raw, h.norm_std_code, h.doc_id))
                ]
                diff_hits = [
                    h
                    for h in resp.baseline_diff_hits
                    if any(_tokens_match(ref_name, cand) for cand in (h.doc_title, h.std_code_raw, h.norm_std_code, h.doc_id))
                ]
                if active_hits:
                    top = active_hits[0]
                    if top.doc_role == DocRole.CORP_ACTIVE_RULE:
                        cached = (
                            "verified_corp",
                            {
                                "doc_id": top.doc_id,
                                "doc_title": top.doc_title,
                                "clause_id": top.clause_id,
                                "anchor_uri": top.anchor_uri,
                                "status": "VERIFIED_CORP_ACTIVE_RULE",
                            },
                        )
                    else:
                        cached = ("verified_external", {})
                elif diff_hits:
                    top = diff_hits[0]
                    cached = (
                        "baseline_diff",
                        {
                            "doc_id": top.doc_id,
                            "doc_title": top.doc_title,
                            "anchor_uri": top.anchor_uri,
                            "role": "DIFF_BASELINE",
                        },
                    )
                else:
                    cached = ("missing", {})
                if session_id:
                    self._session_ref_cache[cache_key] = cached

            bucket, payload = cached
            if bucket == "verified_corp":
                verified_corp.append({"doc_name": ref_name, **payload})
            elif bucket == "baseline_diff":
                baseline_docs.append({"doc_name": ref_name, **payload})
            elif bucket == "missing":
                missing_branches.append(
                    {
                        "doc_name": ref_name,
                        "status": "MISSING_REFERENCED_DOC",
                        "source_ephemeral_doc_id": ephemeral_doc_id,
                    }
                )
        return verified_corp, missing_branches, baseline_docs

    async def stage_ephemeral_doc(self, req: EphemeralStageRequest) -> dict[str, Any]:
        src_path = pathlib.Path(req.file_path).resolve()
        sha256, parsed_slices = parse_draft_file(src_path)
        doc_meta = self._store.insert_doc_and_slices(
            session_id=req.session_id,
            filename=src_path.name,
            file_sha256=sha256,
            review_mode=req.review_mode,
            submission_kind=req.submission_kind,
            target_corp_doc_id=req.target_corp_doc_id,
            slices=parsed_slices,
        )
        doc_id = doc_meta["ephemeral_doc_id"]
        all_mentions = list(dict.fromkeys(m for s in parsed_slices for m in s.mentioned_docs))
        neg_items = [
            {"seq_no": s.seq_no, "chapter_label": s.chapter_label, "spans": s.locator["negative_commitments"]}
            for s in parsed_slices
            if s.locator.get("negative_commitments")
        ]
        excel_drifts = [
            {**drift, "seq_no": s.seq_no, "ephemeral_doc_id": doc_id}
            for s in parsed_slices
            for drift in (s.locator.get("excel_formula_drifts") or [])
        ]

        verified_corp, missing_branches, baseline_docs = await self._classify_references(
            all_mentions,
            doc_id,
            req.review_mode,
            req.target_corp_doc_id,
            session_id=req.session_id,
        )
        base_policy = dict(_REVIEW_MODE_POLICIES[req.review_mode])
        base_policy["exclude_corp_doc_id_to_diff"] = (
            req.target_corp_doc_id if base_policy["route_target_corp_to_diff_baseline"] else None
        )

        existing_ledgers = self._store.list_session_ledgers(req.session_id)
        active_prev = next(
            (lg for lg in existing_ledgers if not lg["confirmed_premises"].get("superseded_by_ledger_id")),
            None,
        )

        if req.submission_kind == SubmissionKind.SUPPLEMENT_ATTACHMENT:
            if active_prev is None:
                raise ValueError(f"No active audit ledger for session_id={req.session_id!r}; stage primary draft first")
            premises = dict(active_prev["confirmed_premises"])
            prev_supps = list(premises.get("supplement_doc_ids") or [])
            for existing_doc_id in (active_prev["root_ephemeral_doc_id"], *prev_supps):
                self._store.extend_doc_expiry(existing_doc_id, doc_meta["expires_at"])
            supps = [*prev_supps, doc_id]
            premises["supplement_doc_ids"] = supps
            if neg_items:
                premises["negative_commitments"] = [*premises.get("negative_commitments", []), *neg_items]
            if excel_drifts:
                premises["excel_formula_drifts"] = [*premises.get("excel_formula_drifts", []), *excel_drifts]

            candidate_titles = [src_path.stem, *(s.slice_text for s in parsed_slices[:2])]
            updated_branches: list[dict[str, Any]] = []
            resolved_names: list[str] = []
            for br in active_prev["missing_doc_branches"]:
                if br.get("status") == "MISSING_REFERENCED_DOC" and any(
                    _tokens_match(br["doc_name"], cand) for cand in candidate_titles
                ):
                    updated_branches.append({**br, "status": "SUPPLEMENTED", "supplement_doc_id": doc_id})
                    resolved_names.append(br["doc_name"])
                else:
                    updated_branches.append(br)
            existing_branch_names = {normalize_doc_token(b["doc_name"]) for b in updated_branches}
            for nb in missing_branches:
                if normalize_doc_token(nb["doc_name"]) not in existing_branch_names:
                    updated_branches.append(nb)
            merged_corp = list(active_prev["verified_corp_docs"])
            seen_corp = {c.get("doc_id") or c.get("doc_name") for c in merged_corp}
            for vc in verified_corp:
                key = vc.get("doc_id") or vc.get("doc_name")
                if key not in seen_corp:
                    merged_corp.append(vc)
            saved = self._store.save_ledger(
                active_prev["ledger_id"],
                confirmed_premises=premises,
                findings=active_prev["findings"],
                verified_corp_docs=merged_corp,
                missing_doc_branches=updated_branches,
            )
            return {
                "ledger_id": saved["ledger_id"],
                "ephemeral_doc_id": doc_id,
                "root_ephemeral_doc_id": saved["root_ephemeral_doc_id"],
                "submission_kind": req.submission_kind.value,
                "review_mode": req.review_mode.value,
                "coverage_reset": False,
                "resolved_missing_branches": resolved_names,
                "slice_count": doc_meta["slice_count"],
                "excel_formula_drifts": excel_drifts,
                "expires_at": doc_meta["expires_at"],
                "ledger": saved,
            }

        new_ledger_id = f"ldg_{uuid.uuid4().hex[:12]}"
        prev_gen = 0
        if active_prev is not None:
            old_prem = dict(active_prev["confirmed_premises"])
            prev_gen = int(old_prem.get("revision_generation", 1))
            old_prem["superseded_by_ledger_id"] = new_ledger_id
            self._store.save_ledger(
                active_prev["ledger_id"],
                confirmed_premises=old_prem,
                findings=active_prev["findings"],
                verified_corp_docs=active_prev["verified_corp_docs"],
                missing_doc_branches=active_prev["missing_doc_branches"],
            )
        target_corp_docx = (
            self._resolve_target_corp_docx_path(req.target_corp_doc_id)
            if req.review_mode == AuditReviewMode.SELF_RULE_REVISION
            else None
        )
        fresh_premises: dict[str, Any] = {
            "review_mode": req.review_mode.value,
            "target_corp_doc_id": req.target_corp_doc_id,
            "source_file_path": str(src_path),
            "supplement_doc_ids": [],
            "covered_elements": [],
            "rejected_negative_coverages": [],
            "negative_commitments": neg_items,
            "excel_formula_drifts": excel_drifts,
            "baseline_diff_docs": baseline_docs,
            "search_policy": base_policy,
            "revision_generation": prev_gen + 1,
        }
        if target_corp_docx:
            fresh_premises["compare_baseline_docx_path"] = target_corp_docx

        created = self._store.insert_ledger(
            ledger_id=new_ledger_id,
            session_id=req.session_id,
            root_ephemeral_doc_id=doc_id,
            confirmed_premises=fresh_premises,
            findings=[],
            verified_corp_docs=verified_corp,
            missing_doc_branches=missing_branches,
        )
        return {
            "ledger_id": new_ledger_id,
            "ephemeral_doc_id": doc_id,
            "root_ephemeral_doc_id": doc_id,
            "submission_kind": req.submission_kind.value,
            "review_mode": req.review_mode.value,
            "coverage_reset": True,
            "slice_count": doc_meta["slice_count"],
            "excel_formula_drifts": excel_drifts,
            "expires_at": doc_meta["expires_at"],
            "ledger": created,
        }

    async def get_audit_slices(self, ledger_id: str, offset: int = 0, limit: int = 10) -> dict[str, Any]:
        ledger = self._store.get_ledger(ledger_id)
        if ledger is None:
            raise KeyError(f"Audit ledger not found or expired: {ledger_id!r}")
        doc_ids = [ledger["root_ephemeral_doc_id"], *(ledger["confirmed_premises"].get("supplement_doc_ids") or [])]
        all_slices = self._store.list_slices_for_docs(doc_ids)
        safe_off = max(0, int(offset))
        safe_lim = max(1, int(limit))
        return {
            "ledger_id": ledger_id,
            "session_id": ledger["session_id"],
            "root_ephemeral_doc_id": ledger["root_ephemeral_doc_id"],
            "total_slices": len(all_slices),
            "offset": safe_off,
            "limit": safe_lim,
            "slices": all_slices[safe_off : safe_off + safe_lim],
            "ledger": ledger,
        }

    async def update_audit_ledger(self, ledger_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        ledger = self._store.get_ledger(ledger_id)
        if ledger is None:
            raise KeyError(f"Audit ledger not found or expired: {ledger_id!r}")
        premises = dict(ledger["confirmed_premises"])
        findings = list(ledger["findings"])
        verified_corp = list(ledger["verified_corp_docs"])
        missing_branches = list(ledger["missing_doc_branches"])

        if isinstance(patch.get("confirmed_premises"), dict):
            for k, v in patch["confirmed_premises"].items():
                if k != "covered_elements":
                    premises[k] = v

        raw_cov = patch.get("covered_elements")
        add_cov = patch.get("add_covered_elements")
        if raw_cov is not None or add_cov is not None:
            base_cov = [] if raw_cov is not None else list(premises.get("covered_elements") or [])
            incoming = list(raw_cov or []) + list(add_cov or [])
            rejected = list(premises.get("rejected_negative_coverages") or [])
            for item in incoming:
                ev_text = item if isinstance(item, str) else str(item.get("evidence_text") or item.get("element") or "")
                is_neg = (isinstance(item, dict) and item.get("polarity") == "NEGATIVE") or bool(
                    extract_negative_commitments(ev_text)
                )
                if is_neg:
                    rejected.append(item)
                    findings.append(
                        {
                            "verdict": "VIOLATION",
                            "reason": "NEGATIVE_COMMITMENT_CANNOT_CLEAR_REQUIREMENT",
                            "issue": f"负面拒绝配备表述不得核销合规必填项: {ev_text}",
                            "target_text": ev_text,
                        }
                    )
                elif item not in base_cov:
                    base_cov.append(item)
            premises["covered_elements"] = base_cov
            premises["rejected_negative_coverages"] = rejected

        if "findings" in patch:
            findings = list(patch["findings"])
        if "add_findings" in patch:
            findings.extend(patch["add_findings"])
        if "verified_corp_docs" in patch:
            verified_corp = list(patch["verified_corp_docs"])
        if "add_verified_corp_docs" in patch:
            verified_corp.extend(patch["add_verified_corp_docs"])
        if "missing_doc_branches" in patch:
            missing_branches = list(patch["missing_doc_branches"])
        if "resolve_missing_docs" in patch:
            targets = list(patch["resolve_missing_docs"])
            missing_branches = [
                {**b, "status": "RESOLVED"} if any(_tokens_match(b["doc_name"], t) for t in targets) else b
                for b in missing_branches
            ]

        tracked_edits = list(patch.get("tracked_edits") or [])
        if tracked_edits:
            premises["tracked_edits"] = [*list(premises.get("tracked_edits") or []), *tracked_edits]

        if patch.get("compare_baseline_docx_path"):
            premises["compare_baseline_docx_path"] = str(patch["compare_baseline_docx_path"])

        saved = self._store.save_ledger(
            ledger_id,
            confirmed_premises=premises,
            findings=findings,
            verified_corp_docs=verified_corp,
            missing_doc_branches=missing_branches,
        )
        result: dict[str, Any] = {"ledger_id": ledger_id, "ledger": saved}

        author = str(patch.get("author") or "ComplianceRAG Audit")
        doc_ids = [saved["root_ephemeral_doc_id"], *(premises.get("supplement_doc_ids") or [])]
        all_slices: list[dict[str, Any]] | None = None

        export_target = patch.get("export_docx_path")
        if export_target:
            all_slices = self._store.list_slices_for_docs(doc_ids)
            result["exported_docx"] = export_commented_audit_docx(
                output_path=str(export_target),
                findings=findings,
                slices=all_slices,
                source_docx_path=premises.get("source_file_path"),
                tracked_edits=tracked_edits or None,
                author=author,
            )

        redline_target = patch.get("export_redline_diff_path")
        if redline_target:
            baseline_docx = (
                patch.get("compare_baseline_docx_path")
                or premises.get("compare_baseline_docx_path")
                or self._resolve_target_corp_docx_path(premises.get("target_corp_doc_id"))
            )
            if not baseline_docx or not pathlib.Path(str(baseline_docx)).is_file():
                raise ValueError(
                    "export_redline_diff_path requires compare_baseline_docx_path or a .docx target_corp_doc_id original"
                )
            src_fp = str(premises.get("source_file_path") or "")
            if export_target and pathlib.Path(str(export_target)).is_file():
                right_docx = str(export_target)
                result["exported_redline_diff"] = export_redline_comparison_docx(
                    baseline_docx_path=str(baseline_docx),
                    revised_docx_path=right_docx,
                    output_path=str(redline_target),
                    author=str(patch.get("redline_author") or f"{author} Compare"),
                )
            elif src_fp and pathlib.Path(src_fp).is_file() and pathlib.Path(src_fp).suffix.lower() == ".docx":
                result["exported_redline_diff"] = export_redline_comparison_docx(
                    baseline_docx_path=str(baseline_docx),
                    revised_docx_path=src_fp,
                    output_path=str(redline_target),
                    author=str(patch.get("redline_author") or f"{author} Compare"),
                )
            else:
                if all_slices is None:
                    all_slices = self._store.list_slices_for_docs(doc_ids)
                with tempfile.TemporaryDirectory(prefix="compliancerag_redline_rhs_") as td:
                    rhs_path = pathlib.Path(td) / "synthesized_revised.docx"
                    synthesize_baseline_docx_from_slices(all_slices, rhs_path)
                    result["exported_redline_diff"] = export_redline_comparison_docx(
                        baseline_docx_path=str(baseline_docx),
                        revised_docx_path=rhs_path,
                        output_path=str(redline_target),
                        author=str(patch.get("redline_author") or f"{author} Compare"),
                    )
        return result
