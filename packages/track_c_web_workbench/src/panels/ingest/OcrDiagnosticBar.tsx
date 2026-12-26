import type { OcrAnomalyItem } from "../../api/types";
import { AlertTriangleIcon } from "../../components/icons";
import { Badge } from "../../components/ui";

export const OCR_REASON_LABEL: Record<string, string> = {
  SUSPECTED_TEXT_MISCUT_AS_IMAGE: "疑似文字框漏识误切为图片",
  LOW_CONFIDENCE_TABLE_CELL: "红章/表格线重叠导致单元格低置信",
  MISSED_INK: "漏墨残差孤岛（原图有墨迹未识别）",
  GLYPH_MISMATCH: "高危比较符/上下标字形像素异常",
  NUMERIC_DISAGREEMENT: "主副 OCR 数值/小数点/比较符分歧",
  TABLE_GRID_DRIFT: "表格网格拓扑/跨行跨列漂移",
  UNIT_DIMENSION_ANOMALY: "物理化学量纲畸变或编码乱码",
  CLAUSE_SEQUENCE_GAP: "同层级连续条号断号疑似漏条",
  BROKEN_INTERNAL_REF: "内部图表引用目标缺失",
  RED_SEAL_OCCLUSION: "红色印章压盖文字复核",
  BLUE_STAMP_OCCLUSION: "蓝/紫色印章压盖文字复核",
  BLURRY_NUMBER_OR_SYMBOL: "数值/比较符低置信度模糊",
  UNRECOVERABLE_GARBLE: "损坏字库或不可恢复乱码",
  LOW_CHAR_CONFIDENCE_GARBLE: "低置信度字符或乱码残差",
  BROKEN_TABLE_GRID: "表格行列网格未闭合",
  FILENAME_METADATA_MISMATCH: "文件名与正文标准号差异",
  CACHE_STALE_DRIFT: "Excel 公式脏缓存重算漂移",
};

export function ocrStatusTone(s: OcrAnomalyItem["review_status"]) {
  return s === "FIXED" ? "success" : s === "IGNORED" ? "neutral" : "warn";
}

export function OcrDiagnosticBar({ item }: { item: OcrAnomalyItem }) {
  return (
    <div
      data-testid="ocr-diagnostic-banner"
      className="rounded-md border border-[#F9AB00] bg-[#FEF7E0] px-3 py-2 text-[12px] text-[#1F1F1F]"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="inline-flex items-center gap-1 font-semibold text-[#B06000]">
          <AlertTriangleIcon className="h-3.5 w-3.5 text-[#B06000]" />
          <span>{item.doc_title || item.doc_id}</span>
        </span>
        <Badge tone="warn">{OCR_REASON_LABEL[item.reason] ?? item.reason}</Badge>
        <span className="font-mono text-[11.5px] text-[#444746] tabular-nums">第 {item.page_no ?? 1} 页</span>
        <span className="font-mono text-[11.5px] text-[#444746] tabular-nums">
          置信度 {(item.confidence_score ?? 0).toFixed(2)}
        </span>
        <span className="font-mono text-[11.5px] text-[#B06000] tabular-nums">
          风险分 {(item.severity_score ?? 0).toFixed(2)}
        </span>
        <Badge tone={ocrStatusTone(item.review_status)} className="ml-auto">
          {item.review_status ?? "PENDING"}
        </Badge>
      </div>
      {item.diagnostic_detail ? (
        <p className="mt-1 text-[#444746]">诊断详情：{item.diagnostic_detail}</p>
      ) : null}
      {item.suspect_text ? (
        <p className="mt-1 truncate font-mono text-[11px] text-[#B06000]">可疑残片：{item.suspect_text}</p>
      ) : null}
    </div>
  );
}
