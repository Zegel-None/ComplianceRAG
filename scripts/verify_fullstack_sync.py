# SPDX-License-Identifier: MIT
"""Fast deterministic full-stack sync, zero-CDN, anti-fake-button & hygiene gate for ComplianceRAG."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BANNED_CDN_PATTERNS = (
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "cdn.tailwindcss.com",
    "cdn.jsdelivr.net",
    "unpkg.com",
    "cdnjs.cloudflare.com",
)

BANNED_FAKE_UI_PATTERNS = (
    (re.compile(r"待契约"), "stale '待契约' placeholder control text"),
    (re.compile(r"尚未实现"), "unimplemented placeholder UI copy ('尚未实现')"),
    (re.compile(r"onClick=\{\s*\(\)\s*=>\s*\{\s*\}\s*\}"), "no-op empty onClick handler"),
)

REQUIRED_LIVING_DOCS = (
    ROOT / "AGENTS.md",
    ROOT / "README.md",
    ROOT / "packages" / "track_c_web_workbench" / "DESIGN.md",
    ROOT / "packages" / "track_c_web_workbench" / "HANDOFF.md",
    ROOT / "skills" / "compliancerag-advisor" / "SKILL.md",
    ROOT / "skills" / "compliancerag-dev" / "SKILL.md",
    ROOT / "skills" / "compliancerag-dev" / "references" / "01-onboarding-and-codegraph.md",
    ROOT / "skills" / "compliancerag-dev" / "references" / "02-coding-standards-and-sync.md",
    ROOT / "skills" / "compliancerag-dev" / "references" / "03-delivery-gates-and-handoff.md",
)


def check_openapi_and_client_parity(fix_openapi: bool = False) -> list[str]:
    errors: list[str] = []
    from contracts.api.routes_stub import export_openapi_schema

    openapi_path = ROOT / "contracts" / "ts" / "openapi.json"
    if fix_openapi:
        export_openapi_schema(openapi_path)

    with tempfile.TemporaryDirectory() as tmp:
        gen_path = Path(tmp) / "openapi.json"
        export_openapi_schema(gen_path)
        expected_raw = gen_path.read_text(encoding="utf-8")

    if not openapi_path.exists():
        errors.append("Missing contracts/ts/openapi.json")
        return errors

    actual_raw = openapi_path.read_text(encoding="utf-8")
    if json.loads(expected_raw) != json.loads(actual_raw):
        errors.append(
            "OpenAPI drift: contracts/api/routes_stub.py != contracts/ts/openapi.json. "
            "Run: .venv\\Scripts\\python.exe -m contracts.api.routes_stub --export-openapi contracts/ts/openapi.json"
        )

    spec = json.loads(actual_raw)
    openapi_ops = {
        f"{method.upper()} {path}"
        for path, methods in spec.get("paths", {}).items()
        for method in methods
    }

    client_ts = ROOT / "packages" / "track_c_web_workbench" / "src" / "api" / "client.ts"
    if not client_ts.exists():
        errors.append("Missing packages/track_c_web_workbench/src/api/client.ts")
        return errors

    client_txt = client_ts.read_text(encoding="utf-8")
    m = re.search(r"export\s+const\s+ENDPOINTS\s*=\s*\{(.*?)\}\s*as\s+const", client_txt, re.DOTALL)
    if not m:
        errors.append("Could not locate `export const ENDPOINTS = { ... } as const` in src/api/client.ts")
        return errors

    client_ops = set(re.findall(r'"((?:GET|POST|PUT|PATCH|DELETE)\s+/api/v1/[^"]+)"', m.group(1)))
    missing_in_client = sorted(openapi_ops - client_ops)
    extra_in_client = sorted(client_ops - openapi_ops)
    if missing_in_client:
        errors.append(f"Backend routes missing in frontend ENDPOINTS: {missing_in_client}")
    if extra_in_client:
        errors.append(f"Unwired/phantom routes in frontend ENDPOINTS not in OpenAPI: {extra_in_client}")

    return errors


def check_frontend_cdn_and_fake_controls() -> list[str]:
    errors: list[str] = []
    wb = ROOT / "packages" / "track_c_web_workbench"
    scan_targets: list[Path] = []
    idx_html = wb / "index.html"
    if idx_html.exists():
        scan_targets.append(idx_html)
    for sub in ("src", "dist"):
        d = wb / sub
        if d.exists():
            for p in d.rglob("*"):
                if p.is_file() and p.suffix.lower() in {".html", ".ts", ".tsx", ".js", ".mjs", ".css"}:
                    scan_targets.append(p)

    for p in scan_targets:
        rel = p.relative_to(ROOT).as_posix()
        txt = p.read_text(encoding="utf-8", errors="replace")
        low = txt.lower()
        for cdn in BANNED_CDN_PATTERNS:
            if cdn in low:
                errors.append(f"External CDN reference '{cdn}' forbidden in offline workbench: {rel}")

        is_src_prod = rel.startswith("packages/track_c_web_workbench/src/") and not (
            "/test/" in rel or rel.endswith((".test.ts", ".test.tsx"))
        )
        if is_src_prod:
            for regex, desc in BANNED_FAKE_UI_PATTERNS:
                if regex.search(txt):
                    errors.append(f"Fake/placeholder UI pattern ({desc}) detected in {rel}")

    return errors


def check_docs_and_encoding() -> list[str]:
    errors: list[str] = []
    for doc in REQUIRED_LIVING_DOCS:
        if not doc.exists():
            errors.append(f"Missing required living document: {doc.relative_to(ROOT).as_posix()}")

    check_roots = [
        ROOT / "AGENTS.md",
        ROOT / "README.md",
        ROOT / "contracts",
        ROOT / "scripts",
        ROOT / "skills",
        ROOT / "packages" / "track_c_web_workbench" / "DESIGN.md",
        ROOT / "packages" / "track_c_web_workbench" / "HANDOFF.md",
        ROOT / "packages" / "track_c_web_workbench" / "src",
    ]
    text_exts = {".py", ".ts", ".tsx", ".css", ".html", ".json", ".sql", ".md"}
    files_to_check: list[Path] = []
    for item in check_roots:
        if item.is_file():
            files_to_check.append(item)
        elif item.is_dir():
            for p in item.rglob("*"):
                if p.is_file() and p.suffix.lower() in text_exts and "__pycache__" not in p.parts:
                    files_to_check.append(p)

    for p in files_to_check:
        raw = p.read_bytes()
        rel = p.relative_to(ROOT).as_posix()
        if raw.startswith(b"\xef\xbb\xbf"):
            errors.append(f"UTF-8 BOM forbidden: {rel}")
        if b"\r\n" in raw:
            errors.append(f"CRLF line endings forbidden (must be LF): {rel}")

    return errors


def check_or_sync_skill_mirrors(sync_skills: bool = False) -> list[str]:
    """Keep host skill mirrors (`~/.gemini/config/skills` & `~/.agents/skills`) aligned when present on this machine."""
    errors: list[str] = []
    src_skill_dir = ROOT / "skills" / "compliancerag-dev"
    if not src_skill_dir.is_dir():
        return ["Missing canonical repo skill directory: skills/compliancerag-dev"]

    home = Path.home()
    mirror_roots = (
        home / ".gemini" / "config" / "skills" / "compliancerag-dev",
        home / ".agents" / "skills" / "compliancerag-dev",
    )
    src_files = {
        p.relative_to(src_skill_dir).as_posix(): p.read_bytes()
        for p in sorted(src_skill_dir.rglob("*"))
        if p.is_file()
    }

    for mirror_dir in mirror_roots:
        if not mirror_dir.is_dir():
            continue
        if sync_skills:
            for rel_posix, data in src_files.items():
                dst = mirror_dir / rel_posix
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
            for existing in list(mirror_dir.rglob("*")):
                if existing.is_file() and existing.relative_to(mirror_dir).as_posix() not in src_files:
                    existing.unlink()
                elif existing.is_dir() and not any(existing.iterdir()):
                    shutil.rmtree(existing, ignore_errors=True)

        for rel_posix, expected_bytes in src_files.items():
            dst = mirror_dir / rel_posix
            if not dst.is_file():
                errors.append(
                    f"Host skill mirror missing file {dst} (run: python scripts/verify_fullstack_sync.py --sync-skills)"
                )
            elif dst.read_bytes() != expected_bytes:
                errors.append(
                    f"Host skill mirror drift in {dst} (run: python scripts/verify_fullstack_sync.py --sync-skills)"
                )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify ComplianceRAG full-stack contract & UI hygiene.")
    parser.add_argument("--fix-openapi", action="store_true", help="Regenerate contracts/ts/openapi.json first.")
    parser.add_argument(
        "--sync-skills",
        action="store_true",
        help="Mirror skills/compliancerag-dev to existing local host skill directories.",
    )
    args = parser.parse_args()

    all_errors: list[str] = []
    all_errors.extend(check_openapi_and_client_parity(fix_openapi=args.fix_openapi))
    all_errors.extend(check_frontend_cdn_and_fake_controls())
    all_errors.extend(check_docs_and_encoding())
    all_errors.extend(check_or_sync_skill_mirrors(sync_skills=args.sync_skills))

    if all_errors:
        print(f"[FAIL] verify_fullstack_sync found {len(all_errors)} issue(s):")
        for e in all_errors:
            print(f"  - {e}")
        return 1

    print("[PASS] ComplianceRAG full-stack sync, zero-CDN, anti-fake-UI, and UTF-8/LF gates all green.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
