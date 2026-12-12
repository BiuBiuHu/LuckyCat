import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { LiquidityGatePill } from "@/components/LiquidityGatePill";
import { LoadingState } from "@/components/LoadingState";
import { Spinner } from "@/components/ui/spinner";
import { PositionDialog } from "@/features/holdings/PositionDialog";
import { WhyPanel } from "@/features/holdings/WhyPanel";
import type { DashboardData, HoldingRow } from "@/features/holdings/types";
import { actionClass, money, pct, priceBandText, signedMoney, tone } from "@/lib/format";
import { GATE_SECTION_LABEL } from "@/lib/liquidityGate";

type Props = {
  runMode: string;
  onAsk: (query: string) => void;
  onVerify: (query: string) => void;
};

/** 大盘短轮询间隔（毫秒）；仅页面可见时刷新行情 */
const QUOTE_POLL_MS = 5_000;

export function HoldingsView({ runMode, onAsk, onVerify }: Props) {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loadError, setLoadError] = useState("");
  const [statusKind, setStatusKind] = useState<"live" | "busy" | "err">("busy");
  const [statusText, setStatusText] = useState("加载中…");
  const [busy, setBusy] = useState(false);
  const [quoting, setQuoting] = useState(false);
  const [whyRow, setWhyRow] = useState<HoldingRow | null>(null);
  const [cashDraft, setCashDraft] = useState("");
  const [cashEditing, setCashEditing] = useState(false);
  const [cashSaving, setCashSaving] = useState(false);
  const [importBusy, setImportBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [positionOpen, setPositionOpen] = useState(false);
  const [positionRow, setPositionRow] = useState<HoldingRow | null>(null);
  const inFlight = useRef(false);
  const cashEditingRef = useRef(cashEditing);
  cashEditingRef.current = cashEditing;

  const load = useCallback(async (opts?: { silent?: boolean }) => {
    const silent = !!opts?.silent;
    if (inFlight.current) return;
    inFlight.current = true;
    if (!silent) {
      setStatusKind("busy");
      setStatusText("加载大盘…");
      setLoadError("");
    } else {
      setQuoting(true);
    }
    try {
      const d = await api<DashboardData>("/api/dashboard?quotes=1");
      setData(d);
      if (!cashEditingRef.current) {
        setCashDraft(
          d.cash_filled && d.cash_cny != null ? String(d.cash_cny) : ""
        );
      }
      const qAt = String(d.quotes_meta?.fetched_at || d.fetched_at || "")
        .replace("T", " ")
        .slice(0, 19);
      const errN = Object.keys(d.quotes_meta?.errors || {}).length;
      setStatusKind("live");
      setStatusText(
        qAt
          ? `行情 ${qAt} · ${(d.rows || []).length} 只${errN ? ` · ${errN} 只失败` : ""}`
          : `已更新 · ${(d.rows || []).length} 只`
      );
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (!silent) {
        setLoadError(msg);
        setStatusKind("err");
        setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
      } else {
        setStatusKind("err");
        setStatusText(msg === "Failed to fetch" ? "行情刷新失败" : msg);
      }
    } finally {
      inFlight.current = false;
      setQuoting(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // 可见时短轮询；切走/隐藏停掉
  useEffect(() => {
    const tick = () => {
      if (document.visibilityState !== "visible") return;
      void load({ silent: true });
    };
    const id = window.setInterval(tick, QUOTE_POLL_MS);
    const onVis = () => {
      if (document.visibilityState === "visible") tick();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVis);
    };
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

  const saveCash = async () => {
    if (cashSaving) return;
    setCashSaving(true);
    setStatusKind("busy");
    setStatusText("保存现金…");
    try {
      const trimmed = cashDraft.trim();
      if (!trimmed) {
        await api("/api/portfolio/cash", {
          method: "PATCH",
          body: JSON.stringify({ clear: true }),
        });
      } else {
        const n = Number(trimmed);
        if (!Number.isFinite(n) || n < 0) {
          throw new Error("现金须为 ≥0 的数字");
        }
        await api("/api/portfolio/cash", {
          method: "PATCH",
          body: JSON.stringify({ cash_cny: n }),
        });
      }
      setCashEditing(false);
      await load();
      setStatusKind("live");
      setStatusText("现金已更新");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setStatusKind("err");
      setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
    } finally {
      setCashSaving(false);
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
      setStatusText("复盘完成");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setStatusKind("err");
      setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
    } finally {
      setBusy(false);
    }
  };

  const importScreenshot = async (file: File) => {
    if (importBusy) return;
    setImportBusy(true);
    setStatusKind("busy");
    setStatusText("识别持仓截图…");
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("读图失败"));
        reader.readAsDataURL(file);
      });
      if (!dataUrl.startsWith("data:image/")) {
        throw new Error("请选择图片文件");
      }
      const out = await api<{ assistant_text?: string; ok?: boolean }>("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          message:
            "这是我的持仓截图。请先识别内容；若要整仓更新，先把清单给我确认，我同意后再写入。",
          mode: runMode,
          async: false,
          images: [{ data_url: dataUrl, name: file.name || "holdings.png" }],
        }),
      });
      const text = String(out?.assistant_text || "").trim();
      setStatusKind("live");
      setStatusText(
        text
          ? `顾问：${text.slice(0, 100)}${text.length > 100 ? "…" : ""}`
          : "识图完成（可到对话页继续确认）"
      );
      await load();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setStatusKind("err");
      setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
    } finally {
      setImportBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const t = data?.totals || {};
  const rows = data?.rows || [];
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
          {statusKind === "busy" || quoting ? (
            <Spinner size={14} className="head-meta-spinner" />
          ) : null}
          <span>{statusText}</span>
          <button type="button" className="ghost" onClick={() => void load()}>
            重试
          </button>
          <button type="button" className="ghost" onClick={() => void refreshQuotes()}>
            刷新行情
          </button>
          <button
            type="button"
            className="ghost"
            disabled={importBusy}
            onClick={() => fileRef.current?.click()}
          >
            {importBusy ? "识别中…" : "截图导入"}
          </button>
          <input
            ref={fileRef}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void importScreenshot(f);
            }}
          />
          <button
            type="button"
            className="ghost"
            onClick={() => {
              setPositionRow(null);
              setPositionOpen(true);
            }}
          >
            添加持仓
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
          <div className="label">现金（纸面）</div>
          {cashEditing ? (
            <div
              className="value"
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: 6,
                alignItems: "center",
                maxWidth: "100%",
              }}
            >
              <input
                className="code"
                style={{ width: "7.5rem", flex: "0 0 auto" }}
                inputMode="decimal"
                value={cashDraft}
                onChange={(e) => setCashDraft(e.target.value)}
                placeholder="未填=0"
                aria-label="纸面现金"
              />
              <button
                type="button"
                className="ghost"
                disabled={cashSaving}
                onClick={() => void saveCash()}
              >
                保存
              </button>
              <button
                type="button"
                className="ghost"
                disabled={cashSaving}
                onClick={() => {
                  setCashEditing(false);
                  setCashDraft(
                    data?.cash_filled && data.cash_cny != null ? String(data.cash_cny) : ""
                  );
                }}
              >
                取消
              </button>
            </div>
          ) : (
            <>
              <div className="value">
                {data?.cash_filled ? money(data.cash_cny) : "未填"}
              </div>
              <div className="sub">
                <button
                  type="button"
                  className="ghost"
                  style={{ padding: 0, height: "auto" }}
                  onClick={() => setCashEditing(true)}
                >
                  填写
                </button>
                {!data?.cash_filled ? " · 仓位按市值计" : " · 计入总资产"}
              </div>
            </>
          )}
        </div>
        <div className="stat">
          <div className="label">总资产</div>
          <div className="value">{money(t.total_assets ?? t.market_value)}</div>
          <div className="sub">市值+现金 · 仓位分母</div>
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
          <div className="label">{GATE_SECTION_LABEL}</div>
          <div className="value">
            <LiquidityGatePill gate={data?.liquidity_gate} mode="compact" />
          </div>
        </div>
      </div>
      <div className="dash-meta">
        {`持仓 as_of ${data?.as_of || "—"} · 信号 ${data?.signals_as_of || "—"} · 行情 ${
          String(data?.quotes_meta?.fetched_at || data?.fetched_at || "—")
            .replace("T", " ")
            .slice(0, 19)
        }${
          data?.quotes_meta?.provider || data?.quote_provider
            ? ` · 源 ${data?.quotes_meta?.provider || data?.quote_provider}`
            : ""
        } · 卖/减 ${c.sell || 0} · 加仓 ${c.add || 0} · 持有 ${c.hold || 0} · 当日盈亏口径=(最新−昨收)×股数`}
      </div>
      <div className="hold-panel dash-panel">
        {!data && (statusKind === "busy" || loadError) ? (
          <LoadingState
            variant="overlay"
            loading={statusKind === "busy"}
            error={loadError ? `大盘加载失败：${loadError}` : ""}
            loadingLabel="加载中…"
            onRetry={() => void load()}
          />
        ) : (
        <table className="hold-table dash-table">
          <thead>
            <tr>
              <th>名称</th>
              <th>成本</th>
              <th>现价</th>
              <th>涨跌额</th>
              <th>涨跌幅</th>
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
                <td colSpan={11}>
                  还没有持仓。点右上角「添加持仓」录入你手里的股票或 ETF；只想先看看的标的，可以到「关注」里添加。
                </td>
              </tr>
            ) : (
              rows.map((row, idx) => {
                const sig = row.signal || {};
                const action = sig.action || "观望";
                const dig = row.is_etf ? 3 : 2;
                const quoteTone = tone(row.chg_pct ?? row.chg);
                const qErr =
                  row.quote_error ||
                  (row.code ? data?.quotes_meta?.errors?.[row.code] : undefined);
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
                    <td className={quoteTone} title={qErr || undefined}>
                      {money(row.last, dig as 2 | 3)}
                    </td>
                    <td className={quoteTone}>
                      {signedMoney(row.chg, dig as 2 | 3)}
                    </td>
                    <td className={quoteTone}>{pct(row.chg_pct)}</td>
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
                      <div className="signal-badges">
                        <span className={`pill whitespace-nowrap ${actionClass(action)}`}>
                          {action}
                        </span>
                        {sig.confidence ? (
                          <span className="pill whitespace-nowrap">置信 {sig.confidence}</span>
                        ) : null}
                      </div>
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
                      {row.in_portfolio !== false ? (
                        <button
                          type="button"
                          className="why-btn"
                          style={{ marginLeft: 6 }}
                          onClick={() => {
                            setPositionRow(row);
                            setPositionOpen(true);
                          }}
                        >
                          改
                        </button>
                      ) : null}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
        )}
      </div>

      <PositionDialog
        open={positionOpen}
        row={positionRow}
        onClose={() => setPositionOpen(false)}
        onSaved={(message) => {
          setPositionOpen(false);
          void load().then(() => setStatusText(message));
        }}
      />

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
