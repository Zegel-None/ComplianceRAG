# ComplianceRAG Workbench Design System (Google Workspace Companion Style)

> **ADR-001 容器定位说明（2026-12-24 定稿）**：本工作台以**系统默认浏览器的单实例本地 Web HTML 页面**为主运行容器（统一承载知识库批量导入/导出等重后台管理，以及点击各 Agent 聊天流内 Markdown 蓝字引用标签后的单窗口无刷新 PDF 原件定位阅读，彻底不耦合各宿主私有右侧栏插件 API）；同时保留 `360px+` 响应式弹性布局，天然兼容桌面左右分屏并排或按需薄 `<iframe>` 浏览。

## 1. Color & Typography Tokens
- **Surface Hierarchy (Material 3 Light Surface Tones)**:
  - `--cr-bg-shell`: `#F8FAFD` (outer companion shell & sidebar frame)
  - `--cr-bg-surface`: `#FFFFFF` (active raised folder tab, cards, list containers, floating overlay)
  - `--cr-bg-tonal`: `#F0F4F9` (pill search inputs, subtle toolbars, secondary containers)
  - `--cr-bg-stage`: `#EDF2FA` (PDF / Office document reading backdrop)
  - `--cr-border-subtle`: `#E1E3E1` (`1px` crisp dividers & card borders)
  - `--cr-border-strong`: `#C4C7C5` (interactive control borders)
- **Text & Brand Accents**:
  - `--cr-text-primary`: `#1F1F1F`
  - `--cr-text-secondary`: `#444746`
  - `--cr-text-muted`: `#747775`
  - `--cr-primary`: `#0B57D0` (Google Blue primary buttons, citation deep-links, focus rings)
  - `--cr-primary-tonal`: `#D3E3FD` with text `#041E49` (active row/pill selection)
  - `--cr-red-arrow`: `#D93025` (Google Red 600 solid `2:1` locating arrow in PDF left margin; `0.35` opacity for sibling cited clauses)
- **Semantic Compliance Status**:
  - Active / Auto-Passed: text `#137333`, bg `#E6F4EA`
  - Yellow-Lamp Alert (`has_doc_change_alert`, `LOW_CONFIDENCE_WARN`): text `#B06000`, bg `#FEF7E0`, border `#F9AB00`
  - Danger / Delete / Failed: text `#B3261E`, bg `#FCE8E6`
  - Superseded / Muted / Disabled: text `#5F6368`, bg `#F1F3F4` (with `line-through` on superseded standard codes)
- **Typography & 4px Scale**:
  - UI Sans: system-native offline stack (`"Inter", "Google Sans", "PingFang SC", "Microsoft YaHei UI", system-ui, sans-serif`), **zero external Google Fonts CDN**.
  - Monospace (`tabular-nums`): `"JetBrains Mono", "Cascadia Mono", Consolas, monospace` (never bare `monospace` alone on Windows CJK) for all `norm_std_code`, `omega://` AnchorURIs, `[x0, y0, x1, y1]` BBox coordinates, and GPU MB telemetry.
  - Restricted Type Scale: `11px` (badges/meta), `12px` (toolbars/tabs/table heads), `13px/20px` (dense list & body), `15px/22px` (panel section titles).
  - Spacing Grid: strict `4px` multiples (`4 / 8 / 12 / 16 / 20 / 24px`).

## 2. Layout Skeleton (Right-Sidebar Companion Architecture)
- **Host-Companion Framing**: Designed as a high-density Google Workspace right-sidebar companion plugin (`min-width: 420px`, comfortable desktop width `600px–960px`, full-height `h-screen` flex column; when opened standalone at `/workbench/` on wide screens, keep a clean workspace frame with optional quick deep-link/citation launcher or full-height responsive companion container without awkward giant marketing whitespace).
- **Top Global Context Strip (`32px`)**:
  - Left: Active Enterprise indicator pill (`🏢 <enterprise_name> · <region_code>` or `未激活企业`, clicking switches to `企业与笔记`).
- **Raised Folder-Tab Strip (`36px`)**:
  - 4 Google Workspace folder tabs: **`知识库`** (`/workbench/`) | **`预览器`** (`/workbench/reader`) | **`企业与笔记`** (`/workbench/enterprise`, shows amber dot when any note has `has_doc_change_alert`) | **`备份`** (`/workbench/backup`).
- **Floating Left-Edge Navigation Overlay in Reader (`196px`)**:
  - Anchored to the left edge (floating overlay or clean slide-over that does NOT crush PDF canvas readability), housing current clause path/crumb, cited clause indicator with `#D93025` mini red arrow, `figure_assets` engineering figure thumbnails (opening fullscreen zoom lightbox), and active enterprise bookmarked URIs.

## 3. Component & Engineering Constraints
- **Zero External CDN**: Every asset, stylesheet, SVG icon, `pdfjs-dist` worker/CMap/font, and `KaTeX` math stylesheet/woff2 font must bundle offline into `dist/`. Zero `https://fonts.googleapis.com` or external script/icon URLs.
- **Strict Contract Fidelity**: Bind strictly to `contracts/ts/api_types.d.ts` and `contracts/ts/openapi.json` (all 22 endpoints). Never modify `contracts/`. Never render unwired fake buttons (no legacy web-crawler channel ledger, no fake 4-level CCS tree, no whole-book star button).
- **Clean 52px Document Rows**: Folder/filter items may carry compact category icons, while document rows use clean two-line typography (`title` + monospace `norm_std_code · corpus_layer · genre_adapter`) without redundant leading file-type icons.
- **Signature PDF Red Arrow (`#D93025`)**: When jumping to a cited clause/bbox in `预览器`, render a crisp `2:1` solid `#D93025` right-pointing SVG arrow in the left margin pointing at the target vertical Y span (alongside optional subtle bbox highlight and `IMAGE_TO_TEXT` drag-selection handles when Hotfix mode is active), plus a persistent bottom PDF bar (`单页 / 连续` waterfall toggle, `10%–500%` zoom slider, upward `自适应窗口` preset).
- **1:1 Vector OCR Twin Semantic Palette & Orthogonal QA Layer (`OcrTwinPageCompare`)**:
  - **Bottom Semantic Tints (`7%–12%` opacity over 1:1 vector `reconstructed_ocr.pdf`)**: `H1_CHAPTER` Indigo (`#4F46E5`), `H2_SECTION` Sky (`#0284C7`), `BODY_CLAUSE` Emerald (`#059669`), `PROVISO_NOTE` Amber (`#D97706`), `TABLE_GRID` Teal (`#0D9488`), `FORMULA_EXPR` Violet (`#7C3AED`), `FIGURE_ASSET` Rose (`#E11D48`), `HEADER_NOISE` Slate (`#64748B` dashed), plus `3px` solid `#B3261E` left bar (`[强条]`) on mandatory bold clauses.
  - **Orthogonal QA Overlay**: `DOUBT_PENDING` (`2px` solid `#D93025` + reason capsule, navigable via `J`/`K`), `AUTO_FIXED` (`1.5px` dashed `#0284C7` `机器已修`), `HUMAN_VERIFIED` (`#137333` `✓`), paired with `diff-match-patch` multi-engine candidate comparison and offline `KaTeX` live formula preview.
