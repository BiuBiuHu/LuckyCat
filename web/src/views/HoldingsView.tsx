import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
import { WhyPanel } from "@/features/holdings/WhyPanel";
import type { DashboardData, HoldingRow } from "@/features/holdings/types";
import { actionClass, money, pct, priceBandText, tone } from "@/lib/format";

type Props = {
  runMode: string;
  onAsk: (query: string) => void;
  onVerify: (query: string) => void;
};

export function HoldingsView({ runMode, onAsk, onVerify }: Props) {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loadError, setLoadError] = useState("");
  const [statusKind, setStatusKind] = useState<"live" | "busy" | "err">("busy");
  const [statusText, setStatusText] = useState("加载中…");
  const [busy, setBusy] = useState(false);
  const [whyRow, setWhyRow] = useState<HoldingRow | null>(null);

  const load = useCallback(async () => {
    setStatusKind("busy");
    setStatusText("加载大盘…");
    setLoadError("");
    try {
      const d = await api<DashboardData>("/api/dashboard");
      setData(d);
      setStatusKind("live");
      const nHold = (d.rows || []).length;
      const nFollow = (d.followed_rows || []).length;
      setStatusText(
        nFollow ? `已更新 · 持仓 ${nHold} · 关注 ${nFollow}` : `已更新 · ${nHold} 只`
      );
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setLoadError(msg);
      setStatusKind("err");
      setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const refreshQuotes = async () => {
    setStatusKind("busy");
    setStatusText("刷新行情…");
    try {
      await api("/api/refresh", { method: "POST" });
      await load();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setStatusKind("err");
      setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
    }
  };

  const runPortfolio = async () => {
    if (busy) return;
    setBusy(true);
    setStatusKind("busy");
    setStatusText("持仓复盘中…");
    try {
      await api("/api/run-portfolio", {
        method: "POST",
        body: JSON.stringify({ mode: runMode, async: false }),
      });
      await load();
      setStatusKind("live");
      setStatusText("复盘完成");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setStatusKind("err");
      setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
    } finally {
      setBusy(false);
    }
  };

  const t = data?.totals || {};
  const rows = data?.rows || [];
  const followed = data?.followed_rows || [];
  const c = data?.board_counts || {};

  return (
    <>
      <header className="stage-head">
        <div>
          <h1>持仓大盘</h1>
          <p className="hint">成本 · 现价 · 盈亏 · 仓位 · 今日买卖信号。点「为何」看行内依据。</p>
        </div>
        <div className="head-meta">
          <span className={`dot ${statusKind}`} />
          <span>{statusText}</span>
          <button type="button" className="ghost" onClick={() => void load()}>
            重试
          </button>
          <button type="button" className="ghost" onClick={() => void refreshQuotes()}>
            刷新行情
          </button>
          <button
            type="button"
            className="send"
            disabled={busy}
            onClick={() => void runPortfolio()}
          >
            跑持仓复盘
          </button>
        </div>
      </header>
      <div className="disclaimer-bar">
        {data?.disclaimer || "研究信号，非投资建议；可能错误；盈亏自负；请优先纸面验证。"}
      </div>
      <div className="stats dash-stats">
        <div className="stat">
          <div className="label">总市值</div>
          <div className="value">{money(t.market_value)}</div>
        </div>
        <div className="stat">
          <div className="label">总成本</div>
          <div className="value">{money(t.cost_value)}</div>
        </div>
        <div className="stat stat-pnl">
          <div className="label">相对成本盈亏</div>
          <div className={`value ${tone(t.pnl_vs_cost)}`}>{money(t.pnl_vs_cost)}</div>
          <div className={`sub ${tone(t.pnl_vs_cost_pct)}`}>{pct(t.pnl_vs_cost_pct)}</div>
        </div>
        <div className="stat stat-pnl">
          <div className="label">当日盈亏</div>
          <div className={`value ${tone(t.day_pnl)}`}>{money(t.day_pnl)}</div>
          <div className={`sub ${tone(t.day_pnl_pct)}`}>{pct(t.day_pnl_pct)}</div>
        </div>
        <div className="stat">
          <div className="label">门控</div>
          <div className="value">
            <span className={`pill gate-${data?.liquidity_gate || ""}`}>
              {data?.liquidity_gate || "—"}
            </span>
          </div>
        </div>
      </div>
      <div className="dash-meta">
        {`持仓 as_of ${data?.as_of || "—"} · 信号 ${data?.signals_as_of || "—"} · 行情快照 ${
          data?.fetched_at || "—"
        } · 卖/减 ${c.sell || 0} · 加仓 ${c.add || 0} · 持有 ${c.hold || 0} · 当日盈亏口径=(最新−昨收)×股数`}
      </div>
      <div className="hold-panel dash-panel">
        <table className="hold-table dash-table">
          <thead>
            <tr>
              <th>名称</th>
              <th>成本</th>
              <th>现价</th>
              <th>相对成本盈亏</th>
              <th>当日盈亏</th>
              <th>仓位</th>
              <th>今日信号</th>
              <th>价位 · 止盈/止损</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {!rows.length ? (
              <tr>
                <td colSpan={9}>
                  {loadError
                    ? `大盘加载失败：${loadError}。可点「重试」。`
                    : statusKind === "busy"
                      ? "加载持仓中…"
                      : "暂无持仓行（接口已通但 rows 为空）。请确认 ECS configs/portfolio.yaml 为真实仓，勿用 example 覆盖。"}
                </td>
              </tr>
            ) : (
              rows.map((row, idx) => {
                const sig = row.signal || {};
                const action = sig.action || "观望";
                const dig = row.is_etf ? 3 : 2;
                const costAmt =
                  row.pnl_vs_cost != null
                    ? row.pnl_vs_cost
                    : row.last != null && row.cost != null && row.shares != null
                      ? Number(row.last) * Number(row.shares) -
                        Number(row.cost) * Number(row.shares)
                      : null;
                const active = whyRow?.code === row.code;
                return (
                  <tr
                    key={row.code || idx}
                    data-idx={idx}
                    className={active ? "row-active" : ""}
                  >
                    <td>
                      <div className="name">{row.name || ""}</div>
                      <div className="code">{row.code || ""}</div>
                    </td>
                    <td>{money(row.cost, dig as 2 | 3)}</td>
                    <td>{money(row.last, dig as 2 | 3)}</td>
                    <td>
                      <div className="pnl-stack">
                        <div className={`value ${tone(costAmt)}`}>{money(costAmt)}</div>
                        <div className={`sub ${tone(row.pnl_pct_vs_cost)}`}>
                          {pct(row.pnl_pct_vs_cost)}
                        </div>
                      </div>
                    </td>
                    <td>
                      <div className="pnl-stack">
                        <div className={`value ${tone(row.day_pnl)}`}>{money(row.day_pnl)}</div>
                        <div className={`sub ${tone(row.day_pnl_pct)}`}>
                          {pct(row.day_pnl_pct)}
                        </div>
                      </div>
                    </td>
                    <td>{row.weight_pct != null ? `${money(row.weight_pct)}%` : "—"}</td>
                    <td>
                      <span className={`pill ${actionClass(action)}`}>{action}</span>
                      <div className="one-liner">{sig.one_liner || ""}</div>
                    </td>
                    <td>
                      <div>{priceBandText(sig.price_band)}</div>
                      <div className="code">
                        止盈 {sig.take_profit != null ? String(sig.take_profit) : "—"}
                      </div>
                      <div className="code">
                        止损 {sig.stop_loss != null ? String(sig.stop_loss) : "—"}
                      </div>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="why-btn"
                        onClick={() => setWhyRow(active ? null : row)}
                      >
                        为何
                      </button>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {followed.length ? (
        <>
          <div className="dash-meta" style={{ marginTop: 16 }}>
            关注标的（未持仓 · 参与分析范围）· {followed.length} 只
          </div>
          <div className="hold-panel dash-panel">
            <table className="hold-table dash-table">
              <thead>
                <tr>
                  <th>名称</th>
                  <th>类型</th>
                  <th>现价</th>
                  <th>今日信号</th>
                  <th>价位 · 止盈/止损</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {followed.map((row, idx) => {
                  const sig = row.signal || {};
                  const action = sig.action || "观望";
                  const dig = row.is_etf ? 3 : 2;
                  const active = whyRow?.code === row.code;
                  return (
                    <tr
                      key={row.code || `f-${idx}`}
                      className={active ? "row-active" : ""}
                    >
                      <td>
                        <div className="name">{row.name || ""}</div>
                        <div className="code">{row.code || ""}</div>
                      </td>
                      <td>{row.kind || (row.is_etf ? "etf" : "stock")}</td>
                      <td>{money(row.last, dig as 2 | 3)}</td>
                      <td>
                        <span className={`pill ${actionClass(action)}`}>{action}</span>
                        <div className="one-liner">{sig.one_liner || ""}</div>
                      </td>
                      <td>
                        <div>{priceBandText(sig.price_band)}</div>
                        <div className="code">
                          止盈 {sig.take_profit != null ? String(sig.take_profit) : "—"}
                        </div>
                        <div className="code">
                          止损 {sig.stop_loss != null ? String(sig.stop_loss) : "—"}
                        </div>
                      </td>
                      <td>
                        <button
                          type="button"
                          className="why-btn"
                          onClick={() => setWhyRow(active ? null : row)}
                        >
                          为何
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      ) : null}

      {whyRow ? (
        <div className="why-drawer-backdrop" onClick={() => setWhyRow(null)}>
          <div className="why-drawer-panel" onClick={(e) => e.stopPropagation()}>
            <WhyPanel
              row={whyRow}
              onClose={() => setWhyRow(null)}
              onAsk={(q) => {
                setWhyRow(null);
                onAsk(q);
              }}
              onVerify={(q) => {
                setWhyRow(null);
                onVerify(q);
              }}
            />
          </div>
        </div>
      ) : null}
    </>
  );
}
