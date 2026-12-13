import { GATE_SECTION_LABEL, gateToneLabel } from "@/lib/liquidityGate";
import type { ChatResult } from "./types";

type Props = {
  result: ChatResult;
  onOpenSide: () => void;
  onVerify: () => void;
};

export function ReportCard({ result, onOpenSide, onVerify }: Props) {
  const report = result.report || {};
  const hasReport = !!(report.filename || report.markdown || report.title);
  // 闲聊/无报告：不展示空「研究报告」卡
  if (!hasReport || result.intent === "chat") {
    if (result.signal_update_note) {
      return (
        <div className="report-card">
          <div className="signal-banner">{result.signal_update_note}</div>
        </div>
      );
    }
    return null;
  }
  return (
    <div className="report-card">
      {result.signal_update_note ? (
        <div className="signal-banner">{result.signal_update_note}</div>
      ) : null}
      <h3 className="title">{report.title || "研究报告"}</h3>
      <p className="sub">
        已推到右侧栏 · {report.filename || ""} · 意图 {result.intent || ""} ·{" "}
        {GATE_SECTION_LABEL} {gateToneLabel(result.summary?.gate)}
      </p>
      <div className="report-actions">
        <button type="button" className="btn" onClick={onOpenSide}>
          右侧查看
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => {
            const blob = new Blob([report.markdown || ""], {
              type: "text/markdown;charset=utf-8",
            });
            const a = document.createElement("a");
            a.href = URL.createObjectURL(blob);
            a.download = report.filename || "report.md";
            a.click();
            URL.revokeObjectURL(a.href);
          }}
        >
          下载
        </button>
        <button type="button" className="btn primary" onClick={onVerify}>
          继续求证 →
        </button>
      </div>
    </div>
  );
}
