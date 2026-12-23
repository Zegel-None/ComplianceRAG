# SPDX-License-Identifier: MIT
"""CLI entrypoint for ComplianceRAG Stage 4 + Stage 5 Black-Box Evaluation Harness (`python -m bench.run_bench`)."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import time
from typing import Any

from .suite_a_pdf_ocr import run_module_a
from .suite_b_hybrid_recall import run_module_b
from .suite_c_audit_isolation import run_module_c
from .suite_d_live_process import run_module_d_live_process


def run_benchmark_suite(modules: list[str] | None = None) -> dict[str, Any]:
    """Run selected benchmark modules (default: A, B, C, D) under `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES=1`."""
    os.environ["COMPLIANCE_RAG_REQUIRE_REAL_ENGINES"] = "1"
    selected = [m.strip().lower() for m in (modules or ["a", "b", "c", "d"]) if m.strip()]
    t0 = time.perf_counter()

    runners = {
        "a": run_module_a,
        "b": run_module_b,
        "c": run_module_c,
        "d": run_module_d_live_process,
    }
    results: dict[str, Any] = {}
    for key in selected:
        if key not in runners:
            raise ValueError(f"Unknown benchmark module {key!r}; expected subset of a,b,c,d")
        results[key] = runners[key]()

    overall_passed = all(bool(r.get("passed")) for r in results.values())
    summary = {
        "schema_version": "1.0",
        "require_real_engines": os.environ.get("COMPLIANCE_RAG_REQUIRE_REAL_ENGINES"),
        "total_elapsed_s": round(time.perf_counter() - t0, 2),
        "overall_passed": overall_passed,
        "modules": results,
    }
    return summary


def _print_summary(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"ComplianceRAG Black-Box Benchmark Summary | passed={report['overall_passed']} | elapsed={report['total_elapsed_s']}s")
    print("=" * 72)
    for key, mod in report["modules"].items():
        status = "PASS" if mod.get("passed") else "FAIL"
        print(f"[{status}] Module {key.upper()} ({mod.get('module')}) - {mod.get('elapsed_s')}s")
        for g_name, g_ok in (mod.get("gates") or {}).items():
            mark = "OK" if g_ok else "FAIL"
            print(f"    - {mark:4s} | {g_name}")
        if key == "b":
            print(
                f"    Metrics: Recall@5={mod.get('recall_at_5'):.4f} | "
                f"SDS_Contamination={mod.get('sds_cross_contamination_rate'):.4f} | "
                f"Negative_FPR={mod.get('negative_fpr'):.4f} | "
                f"Questions={mod.get('total_questions')}"
            )
            failed_qs = [q for q in (mod.get("questions") or []) if not q.get("passed")]
            for fq in failed_qs:
                print(f"    ! FAILED {fq['qid']} ({fq['category']}): {fq['query']} -> {fq.get('note') or fq.get('top1')}")
        elif key == "a":
            print(
                f"    Metrics: Peak_GPU={mod.get('peak_gpu_memory_mb')}MB | "
                f"Post_VRAM={mod.get('final_gpu_vram_mb')}MB | "
                f"Vector_False_Alerts={mod.get('vector_pdf_false_alerts')}"
            )
        elif key == "c":
            print(
                f"    Metrics: Traps={mod.get('traps_planted')} | "
                f"Comments={mod.get('comments_exported')} (Table={mod.get('table_cell_comments')}, Para0={mod.get('body_comments_on_para0')}) | "
                f"Excel_Drifts={mod.get('excel_formula_drifts_caught')} | Redline_Revs={mod.get('redline_revisions_count')}"
            )
        elif key == "d":
            print(
                f"    Metrics: Port={mod.get('port')} | OpenAPI={mod.get('openapi_routes_count')} | "
                f"Residual_PIDs={len(mod.get('residual_pids') or [])} | Post_VRAM={mod.get('post_exit_gpu_vram_mb')}MB"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run ComplianceRAG black-box real-corpus evaluation harness")
    parser.add_argument("--modules", default="a,b,c,d", help="Comma-separated modules to run (a,b,c,d)")
    parser.add_argument("--json-out", type=pathlib.Path, default=None, help="Optional path to write JSON report")
    args = parser.parse_args(argv)

    mods = [m.strip() for m in args.modules.split(",") if m.strip()]
    report = run_benchmark_suite(mods)
    _print_summary(report)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"JSON report written to: {args.json_out}")
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
