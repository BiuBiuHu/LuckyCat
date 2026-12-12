import { useCallback, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import { api } from "@/api/client";
import { dailyActionClass, tone } from "@/lib/format";
import { GATE_SECTION_LABEL, gateToneLabel } from "@/lib/liquidityGate";

type MetaItem = { label: string; value: string };

type AlertPayload = {
  as_of?: string;
  n_changes?: number;
  changes?: unknown[];
  should_notify?: boolean;
  liquidity_gate?: string;
  saved_at?: string;
  lines?: string[];
  gate_note?: string;
  disclaimer?: string;
};

type LedgerRow = {
  code?: string;
  name?: string;
  action?: string;
  cost?: number | null;
  last?: number | null;
  pnl_pct?: number | null;
  shares?: number | null;
  confidence?: string;
};

type LedgerPayload = {
  as_of?: string;
  liquidity_gate?: string;
  mode?: string;
  rows?: LedgerRow[];
};

type WindowDay = {
  as_of?: string;
  gate?: string;
  n_alert_changes?: number;
  checks?: { board_ok?: boolean; ledger_ok?: boolean; alerts_ok?: boolean };
};

type WindowState = {
  trading_day_count?: number;
  target_trading_days?: number;
  complete?: boolean;
  updated_at?: string;
  days?: WindowDay[];
};

type Props = {
  runMode: string;
};

function MetaRow({ items }: { items: MetaItem[] }) {
  if (!items.length) return null;
  return (
    <div className="daily-meta">
      {items.map((x) => (
        <span className="kv" key={x.label}>
          {x.label} <strong>{x.value}</strong>
        </span>
      ))}
    </div>
  );
}

export function DailyView({ runMode }: Props) {
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [alert, setAlert] = useState<AlertPayload | null | undefined>(undefined);
  const [alertAsOf, setAlertAsOf] = useState("");
  const [latestMd, setLatestMd] = useState("");
  const [ledger, setLedger] = useState<LedgerPayload | null | undefined>(undefined);
  const [ledgerAsOf, setLedgerAsOf] = useState("");
  const [windowState, setWindowState] = useState<WindowState>({});
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setError("");
    try {
      const [alerts, ledgerRes, windowRes] = await Promise.all([
        api<{ alert?: AlertPayload | null; as_of?: string; latest_md?: string }>("/api/alerts"),
        api<{ ledger?: LedgerPayload | null; as_of?: string }>("/api/ledger"),
        api<{ state?: WindowState }>("/api/release-window"),
      ]);
      setAlert(alerts.alert ?? null);
      setAlertAsOf(alerts.as_of || "");
      setLatestMd(alerts.latest_md || "");
      setLedger(ledgerRes.ledger ?? null);
      setLedgerAsOf(ledgerRes.as_of || "");
      setWindowState(windowRes.state || {});
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const runDaily = async () => {
    if (busy) return;
    setBusy(true);
    setStatus("日更运行中…");
    try {
      const out = await api<{
        skipped?: boolean;
        reason?: string;
        alerts?: { n_changes?: number };
      }>("/api/run-daily", {
        method: "POST",
        body: JSON.stringify({ mode: runMode, force: true, notify: false }),
      });
      await load();
      const n = out.alerts?.n_changes || 0;
      setStatus(out.skipped ? `已跳过：${out.reason || "非交易日"}` : `日更完成 · 变化 ${n}`);
    } catch (e) {
      setStatus(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const nChanges =
    alert?.n_changes != null ? alert.n_changes : (alert?.changes || []).length;
  const notify = !!alert?.should_notify;
  const winCount = windowState.trading_day_count || 0;
  const winTarget = windowState.target_trading_days || 3;

  return (
    <>
      <header className="stage-head">
        <div>
          <h1>日更 · 告警</h1>
          <p className="hint">交易日复盘落纸面台账；相对昨日的卖出/加仓变化会出现在这里。</p>
        </div>
        <div className="head-meta">
          {status ? <span>{status}</span> : null}
          <button type="button" className="ghost" onClick={() => void load()}>
            刷新
          </button>
          <button
            type="button"
            className="send"
            disabled={busy}
            onClick={() => void runDaily()}
          >
            跑日更
          </button>
        </div>
      </header>
      <div className="disclaimer-bar">研究信号变化提示，非投资建议；请优先纸面验证。</div>
      {error ? <div className="empty">{error}</div> : null}

      <div className="daily-grid">
        <div className="daily-card">
          <div className="daily-card-head">
            <h2>动作变化</h2>
            <span className={`pill ${!alert ? "" : notify ? "warn" : "ok"}`}>
              {!alert ? "暂无" : notify ? `${nChanges} 条需关注` : "无卖/加仓变化"}
            </span>
          </div>
          {alert ? (
            <MetaRow
              items={[
                { label: "日期", value: alert.as_of || alertAsOf || "—" },
                {
                  label: GATE_SECTION_LABEL,
                  value: gateToneLabel(alert.liquidity_gate),
                },
                { label: "推送", value: notify ? "是" : "否" },
                {
                  label: "落盘",
                  value: String(alert.saved_at || "").replace("T", " ").slice(0, 19) || "—",
                },
              ]}
            />
          ) : null}
          <div className="daily-list">
            {!alert ? (
              <div className="empty">还没有 alerts。点「跑日更」生成。</div>
            ) : !(alert.lines || []).length ? (
              <div className="daily-item ok">
                <div className="t">今日无卖出/加仓类变化</div>
                <div className="m">{alert.gate_note || alert.disclaimer || ""}</div>
              </div>
            ) : (
              <>
                {(alert.lines || []).map((line, i) => (
                  <div
                    key={i}
                    className={`daily-item ${/卖|减仓|加仓|买入/.test(line) ? "warn" : "ok"}`}
                  >
                    <div className="t">{line}</div>
                  </div>
                ))}
                {alert.gate_note ? (
                  <div className="daily-item">
                    <div className="m">{alert.gate_note}</div>
                  </div>
                ) : null}
              </>
            )}
          </div>
        </div>

        <div className="daily-card">
          <div className="daily-card-head">
            <h2>试运行观察窗口</h2>
            <span className={`pill ${windowState.complete ? "ok" : "warn"}`}>
              {windowState.complete
                ? `完成 ${winCount}/${winTarget}`
                : `${winCount}/${winTarget} 交易日`}
            </span>
          </div>
          <MetaRow
            items={[
              { label: "目标", value: `${winTarget} 交易日` },
              { label: "已记录", value: String(winCount) },
              {
                label: "更新",
                value:
                  String(windowState.updated_at || "").replace("T", " ").slice(0, 19) || "—",
              },
            ]}
          />
          <div className="daily-list">
            {!(windowState.days || []).length ? (
              <div className="empty">尚无观察记录</div>
            ) : (
              (windowState.days || []).map((d, i) => {
                const c = d.checks || {};
                const flags = [
                  c.board_ok ? "board✓" : "board✗",
                  c.ledger_ok ? "ledger✓" : "ledger✗",
                  c.alerts_ok ? "alerts✓" : "alerts✗",
                ].join(" · ");
                return (
                  <div
                    key={i}
                    className={`daily-item ${d.n_alert_changes ? "warn" : "ok"}`}
                  >
                    <div className="t">
                      {d.as_of || "—"} · {GATE_SECTION_LABEL} {gateToneLabel(d.gate)}
                    </div>
                    <div className="m">
                      变化 {String(d.n_alert_changes ?? 0)} · {flags}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>

      <div className="daily-card daily-card-wide">
        <div className="daily-card-head">
          <h2>纸面台账</h2>
          <span className={`pill ${ledger ? "ok" : ""}`}>
            {ledger ? `${(ledger.rows || []).length} 行` : "暂无"}
          </span>
        </div>
        {ledger ? (
          <MetaRow
            items={[
              { label: "日期", value: ledger.as_of || ledgerAsOf || "—" },
              {
                label: GATE_SECTION_LABEL,
                value: gateToneLabel(ledger.liquidity_gate),
              },
              { label: "模式", value: ledger.mode || "—" },
            ]}
          />
        ) : null}
        <div className="daily-table-wrap">
          <table className="hold-table daily-table">
            <thead>
              <tr>
                <th>名称</th>
                <th>动作</th>
                <th>成本</th>
                <th>现价</th>
                <th>浮盈亏</th>
                <th>仓位</th>
                <th>置信</th>
              </tr>
            </thead>
            <tbody>
              {!ledger ? (
                <tr>
                  <td colSpan={7} className="empty">
                    还没有纸面台账。点「跑日更」生成。
                  </td>
                </tr>
              ) : !(ledger.rows || []).length ? (
                <tr>
                  <td colSpan={7} className="empty">
                    （空台账）
                  </td>
                </tr>
              ) : (
                (ledger.rows || []).map((r, i) => {
                  const pnl =
                    r.pnl_pct != null && !Number.isNaN(Number(r.pnl_pct))
                      ? Number(r.pnl_pct)
                      : null;
                  const act = r.action || "—";
                  return (
                    <tr key={r.code || i}>
                      <td>
                        <div>{r.name || r.code || "—"}</div>
                        <div className="m" style={{ color: "var(--muted)", fontSize: "0.75rem" }}>
                          {r.code || ""}
                        </div>
                      </td>
                      <td>
                        <span className={`pill whitespace-nowrap ${dailyActionClass(act)}`}>
                          {act}
                        </span>
                      </td>
                      <td>{r.cost != null ? Number(r.cost).toFixed(3) : "—"}</td>
                      <td>{r.last != null ? Number(r.last).toFixed(3) : "—"}</td>
                      <td className={tone(pnl)}>
                        {pnl == null ? "—" : `${pnl.toFixed(2)}%`}
                      </td>
                      <td>{r.shares != null ? String(r.shares) : "—"}</td>
                      <td className="whitespace-nowrap">{r.confidence || "—"}</td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="daily-card daily-card-wide">
        <div className="daily-card-head">
          <h2>告警原文</h2>
          <span className="pill">Markdown</span>
        </div>
        <div className="daily-md md-body">
          <ReactMarkdown>{latestMd || "_暂无告警原文_"}</ReactMarkdown>
        </div>
      </div>
    </>
  );
}
