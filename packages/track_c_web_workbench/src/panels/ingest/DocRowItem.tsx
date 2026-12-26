import type { DocumentListItem } from "../../api/types";
import { Badge, Button, inputCls, Notice } from "../../components/ui";

export function DocRowItem({
  doc,
  enterpriseLabel,
  toggling,
  confirmingDelete,
  replacing,
  replacePath,
  replaceHint,
  replacingBusy,
  onOpenReader,
  onOpenTwinCompare,
  onToggleEnabled,
  onOpenReplace,
  onChangeReplacePath,
  onPickReplaceFile,
  onSubmitReplace,
  onCancelReplace,
  onAskDelete,
  onConfirmDelete,
  onCancelDelete,
}: {
  doc: DocumentListItem;
  enterpriseLabel: string;
  toggling: boolean;
  confirmingDelete: boolean;
  replacing: boolean;
  replacePath: string;
  replaceHint: string | null;
  replacingBusy: boolean;
  onOpenReader: () => void;
  onOpenTwinCompare?: () => void;
  onToggleEnabled: () => void;
  onOpenReplace: () => void;
  onChangeReplacePath: (v: string) => void;
  onPickReplaceFile: () => void;
  onSubmitReplace: () => void;
  onCancelReplace: () => void;
  onAskDelete: () => void;
  onConfirmDelete: () => void;
  onCancelDelete: () => void;
}) {
  const enabled = doc.is_enabled ?? true;
  const stdCode = doc.norm_std_code || doc.std_code_raw || doc.doc_id;
  const layer = doc.corpus_layer || doc.doc_role || "EXTERNAL_NORM";
  const genre = doc.genre_adapter || "AUTO";

  return (
    <li
      data-testid={`doc-row-${doc.doc_id}`}
      className="border-b border-[#E1E3E1] bg-white transition-colors last:border-b-0 hover:bg-[#F8FAFD]"
    >
      <div className="flex min-h-[52px] flex-wrap items-center justify-between gap-2 px-3 py-1.5">
        <div className="min-w-0 flex-1">
          {/* Line 1: Clean title + semantic status badges (NO leading file-type icon) */}
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={onOpenReader}
              className="truncate text-left text-[13px] font-semibold text-[#1F1F1F] hover:text-[#0B57D0] hover:underline"
            >
              {doc.title ?? doc.doc_id}
            </button>
            <Badge tone={enabled ? "success" : "warn"}>{enabled ? "启用中" : "已停用"}</Badge>
            <Badge tone={doc.doc_role === "CORP_ACTIVE_RULE" ? "info" : "neutral"}>{doc.doc_role ?? "EXTERNAL_NORM"}</Badge>
            <span className="text-[11px] text-[#747775]">{enterpriseLabel}</span>
          </div>
          {/* Line 2: Monospace norm_std_code · corpus_layer · genre_adapter */}
          <div className="mt-0.5 truncate font-mono text-[11px] text-[#444746]">
            {stdCode} · {layer} · {genre}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1">
          <Button
            variant="secondary"
            className="px-2 py-0.5 text-[11.5px]"
            disabled={toggling}
            onClick={onToggleEnabled}
            aria-label={`${enabled ? "停用" : "启用"} ${doc.doc_id}`}
          >
            {toggling ? "切换中…" : enabled ? "停用" : "启用"}
          </Button>
          <Button variant="ghost" className="px-2 py-0.5 text-[11.5px]" onClick={onOpenReader}>
            预览
          </Button>
          {onOpenTwinCompare ? (
            <Button
              variant="tonal"
              className="px-2 py-0.5 text-[11.5px]"
              onClick={onOpenTwinCompare}
              aria-label={`双栏核对 ${doc.doc_id}`}
            >
              双栏核对
            </Button>
          ) : null}
          <Button
            variant="ghost"
            className="px-2 py-0.5 text-[11.5px]"
            onClick={onOpenReplace}
            aria-label={`上传新版替换 ${doc.doc_id}`}
          >
            上传新版替换
          </Button>
          {confirmingDelete ? (
            <>
              <Button variant="danger" className="px-2 py-0.5 text-[11.5px]" onClick={onConfirmDelete}>
                确认删除
              </Button>
              <Button className="px-2 py-0.5 text-[11.5px]" onClick={onCancelDelete}>
                取消
              </Button>
            </>
          ) : (
            <Button
              variant="ghost"
              className="px-2 py-0.5 text-[11.5px] text-[#B3261E] hover:bg-[#FCE8E6]"
              onClick={onAskDelete}
              aria-label={`删除 ${doc.doc_id}`}
            >
              删除
            </Button>
          )}
        </div>
      </div>

      {replacing ? (
        <div className="border-t border-[#D3E3FD] bg-[#F0F4F9] px-3 py-2.5" data-testid="replace-doc-form">
          <div className="mb-1.5 flex flex-wrap items-center gap-2 text-[11.5px] text-[#444746]">
            <span className="font-semibold text-[#041E49]">换版替旧：{doc.title || doc.doc_id}</span>
            <span>继承角色：{doc.doc_role ?? "EXTERNAL_NORM"}</span>
            <span>归属：{enterpriseLabel}</span>
            <span>替换完成后旧版条款自动转为 SUPERSEDED</span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              className={`${inputCls} min-w-[240px] flex-1 font-mono`}
              aria-label="新版文件路径"
              placeholder="输入单个新版文件绝对路径，例如 D:\标准库\GB50016-2026.pdf"
              value={replacePath}
              onChange={(e) => onChangeReplacePath(e.target.value)}
            />
            <Button disabled={replacingBusy} onClick={onPickReplaceFile}>
              选择文件
            </Button>
            <Button variant="primary" disabled={replacingBusy} onClick={onSubmitReplace}>
              {replacingBusy ? "换版入库中…" : "确认替换入库"}
            </Button>
            <Button disabled={replacingBusy} onClick={onCancelReplace}>
              取消
            </Button>
          </div>
          {replaceHint ? (
            <div className="mt-1.5">
              <Notice tone="info">{replaceHint}</Notice>
            </div>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}
