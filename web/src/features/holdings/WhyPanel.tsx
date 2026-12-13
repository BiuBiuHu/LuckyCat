import { X } from "lucide-react";
import { LiquidityGatePill } from "@/components/LiquidityGatePill";
import { actionClass, priceBandText } from "@/lib/format";
import type { Evidence, HoldingRow } from "./types";

function readableEvidence(items: Evidence[]): Evidence[] {
  const merged: Evidence[] = [];
  let buf: Evidence[] = [];
  const flush = () => {
    if (!buf.length) return;
    const text = buf.map((item) => item.text || "").join("").trim();
    if (text) merged.push({ ...buf[0], text });
    buf = [];
  };
  for (const item of items) {
    if (!item) continue;
    const text = item.text || "";
    const shard = text.length <= 1;
    if (shard && buf.length && (buf[0].type !== item.type || buf[0].source !== item.source)) {
      flush();
    }
    if (shard) buf.push(item);
    else {
      flush();
      if (text.trim()) merged.push({ ...item, text: text.trim() });
    }
  }
  flush();
  return merged;
}

type Props = {
  row: HoldingRow;
  onClose?: () => void;
  onAsk: (query: string) => void;
  onVerify: (query: string) => void;
};

export function WhyPanel({ row, onClose, onAsk, onVerify }: Props) {
  const sig = row.signal || {};
  const evidence = readableEvidence(sig.evidence || []);
  const facts = evidence.filter((e) => e.type === "FACT");
  const inferences = evidence.filter((e) => e.type === "INFERENCE");
  const other = evidence.filter((e) => e.type !== "FACT" && e.type !== "INFERENCE");
  const reasoning = [...inferences, ...other];

  return (
    <div className="why-drawer" role="dialog" aria-label="为什么这么判断">
      <div className="why-drawer-head">
        <h2>为什么这么判断</h2>
        {onClose ? (
          <button type="button" className="ghost why-drawer-close" onClick={onClose} title="关闭">
            <X size={16} strokeWidth={2} />
          </button>
        ) : null}
      </div>
      <div className="why-panel">
        <div className="why-card">
          <h3>
            {row.name || row.code} · {sig.action || "观望"}
          </h3>
          <div className="signal-badges" style={{ marginBottom: 8 }}>
            <span className={`pill whitespace-nowrap ${actionClass(sig.action)}`}>
              {sig.action || "观望"}
            </span>
            <span className="pill whitespace-nowrap">置信 {sig.confidence || "—"}</span>
            <LiquidityGatePill gate={sig.liquidity_gate} mode="full" />
          </div>
          <p style={{ margin: 0, fontSize: "0.9rem" }}>{sig.one_liner || ""}</p>
          <div className="sec">
            <h4>价位 / 止损 / 仓位</h4>
            <div className="mono">
              {`价位 ${priceBandText(sig.price_band)}
止盈 ${sig.take_profit != null ? String(sig.take_profit) : "—"}
止损 ${sig.stop_loss != null ? String(sig.stop_loss) : "—"}
建议仓位 ${
                sig.sizing ||
                (row.max_weight_pct != null ? `上限 ${row.max_weight_pct}%` : "—")
              }`}
            </div>
          </div>
          <div className="sec">
            <h4>FACT</h4>
            {facts.length ? (
              <ul>
                {facts.map((e, i) => (
                  <li key={i}>
                    {e.text || ""}
                    {e.source ? <span className="src"> ⟨{e.source}⟩</span> : null}
                  </li>
                ))}
              </ul>
            ) : (
              <div className="empty">暂无 FACT</div>
            )}
          </div>
          <div className="sec">
            <h4>推理</h4>
            {reasoning.length ? (
              <ul>
                {reasoning.map((e, i) => (
                  <li key={i}>
                    {e.text || ""}
                    {e.source ? <span className="src"> ⟨{e.source}⟩</span> : null}
                  </li>
                ))}
              </ul>
            ) : (
              <div className="empty">暂无推理</div>
            )}
          </div>
          <div className="sec">
            <h4>失效条件</h4>
            {(sig.invalid_if || []).length ? (
              <ul>
                {(sig.invalid_if || []).map((x, i) => (
                  <li key={i}>{x}</li>
                ))}
              </ul>
            ) : (
              <div className="empty">—</div>
            )}
          </div>
          <div className="sec">
            <h4>规则</h4>
            <div className="mono">
              {`出场：${(sig.exit_rules || []).join("；") || "—"}
加仓：${(sig.add_rules || []).join("；") || "—"}
入场：${(sig.entry_rules || []).join("；") || "—"}`}
            </div>
          </div>
          <p className="disclaimer">
            {sig.disclaimer || "研究信号，非投资建议；可能错误；盈亏自负。"}
          </p>
          <div className="report-actions" style={{ marginTop: 10 }}>
            <button
              type="button"
              className="btn"
              onClick={() =>
                onAsk(
                  `为什么建议对 ${row.name || row.code}（${row.code}）采取「${
                    sig.action || "观望"
                  }」？请引用信号卡证据说明。`
                )
              }
            >
              问对话：为何这样判断
            </button>
            <button
              type="button"
              className="btn primary"
              onClick={() =>
                onVerify(
                  `请对 ${row.name || row.code}（${row.code}）的「${
                    sig.action || "观望"
                  }」信号做求证复核。`
                )
              }
            >
              求证
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
