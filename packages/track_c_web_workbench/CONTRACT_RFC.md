# Track C → 契约 RFC（仅提议，未改动 `contracts/`）

> 来源：Track C（`packages/track_c_web_workbench/`）在按 `contracts/ts/api_types.d.ts` + `routes_stub.py` 严格绑定实现 4 面板时发现的缺口。
> 前端对以下缺口一律**不臆造端点/字段**：要么禁用对应控件并标注，要么仅用已有契约推导。由契约 owner 决定是否采纳。

## RFC-C00 端点计数口径
- 任务单写「15 个端点」，但 `routes_stub.py` / `openapi.json` 实为 **17 个 operation**（含 `GET /reader/raw-pdf/{doc_id}`、`GET+PUT /notes` 等）。
- 前端已全部绑定 17 个；`src/api/client.test.ts` 用 `openapi.json` 做双向全等校验 + 类型层对 `ComplianceRagApiEndpoints` 穷尽校验。

## RFC-C01 文档启停（面板 1「启停」）
- 现状：只有 `GET /api/v1/docs` 与 `DELETE /api/v1/docs/{doc_id}`（墓碑删除），**无启用/停用**。
- 前端处理：「启停（待契约）」按钮置灰并提示。
- 提议：`PATCH /api/v1/docs/{doc_id}`，body `{ "is_enabled": bool }`，响应返回文档记录；`GET /docs` 记录增加 `is_enabled: bool`。

## RFC-C02 无类型响应（`dict[str, Any]`）
以下路由响应在契约中为任意 dict，前端按 mock_server 实测字段声明了带索引签名的本地类型（`src/api/types.ts`，标注 *mock-observed*）：
| 路由 | 实测字段 | 提议 |
|---|---|---|
| `GET /docs` | doc_id,title,norm_std_code,std_code_raw,corpus_layer,doc_role,genre_adapter,enterprise_id | 复用 `DocumentMetaRecord` 子集作为 `response_model` |
| `GET /ocr-review/{id}/reconstruct` | item,raw_pdf_url,overlays[] | 定义 `ReconstructPreview`，并固定 `overlays[]` 元素为 `{bbox:number[4], text:string, confidence?:number}` |
| `POST /ocr-review/{id}/resolve` | alert_id,review_status | `ResolveResult` |
| `DELETE /docs/{id}` | deleted_doc_id | `DeleteDocResult` |
| `POST /reader/hotfix` | status("SYNCED"),clause_id,anchor_uri | `HotfixResult`，`status` 用 Literal 枚举 |
| `GET/PUT /enterprises`、`POST …/activate` | EnterpriseUpsertRequest 字段 + enterprise_id,is_active | `EnterpriseRecord` |
| `GET/PUT /notes` | BookmarkNoteUpsertRequest 字段 + note_id | `NoteRecord` |
| `POST /sandbox/purge` | purged | `PurgeResult` |

## RFC-C03 笔记变动轻提醒（面板 3「小黄灯」）
- 现状：笔记无变动标记字段。前端对每条 `bookmarked_uris` 调 `GET /reader/clause` 推导：`SOURCE_REMOVED_BY_USER` / `validity_status=SUPERSEDED` / `replaced_by_anchor_uri` / 404 → 亮灯（N 个书签 = N 次请求）。
- 提议：`NoteRecord` 增加 `change_alerts: [{uri, kind: "SOURCE_REMOVED"|"SUPERSEDED"|"NOT_FOUND", since_ts}]`，由后端在换版/删除时写入。

## RFC-C04 临时沙盒状态（面板 4）
- PRD 06 要求展示「暂存会话数 + TTL 倒计时」，契约仅有 `POST /sandbox/purge`。
- 提议：`GET /api/v1/sandbox/status` → `{ session_count:int, slice_count:int, nearest_expire_ts:int|null, ttl_seconds:int }`。

## RFC-C05 OCR 异常裁剪图
- `OcrAnomalyItem.raw_crop_image_rel_path` 无对应取图端点；前端改用 `raw-pdf` + `page_no` + `bbox` 高亮替代。
- 提议：`GET /api/v1/ocr-review/{alert_id}/crop.png`。

## RFC-C06 上传新版替换旧版（面板 1 资产管理）
- PRD 06 提到「上传新版替换旧版（旧条款置 SUPERSEDED）」，`BatchIngestRequest` 无 `replace_doc_id`。
- 提议：`BatchIngestRequest.replace_doc_id: str | None`。

## RFC-C07 批量入库路径来源
- `folder_or_file_paths` 为服务端本机绝对路径；浏览器出于安全无法读取本地绝对路径，前端以多行文本输入路径。若需「选择文件夹」对话框，需由宿主（integration_server）提供本地路径选择能力或改为上传流接口。
