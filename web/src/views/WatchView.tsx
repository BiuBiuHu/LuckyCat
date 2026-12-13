import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { LiquidityGatePill } from "@/components/LiquidityGatePill";
import { LoadingState } from "@/components/LoadingState";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { actionClass, money, pct, signedMoney, tone } from "@/lib/format";
import { GATE_SECTION_LABEL } from "@/lib/liquidityGate";

type Sizing = {
  target_weight_pct?: number | null;
  delta_weight_pct?: number | null;
  max_weight_pct?: number | null;
  text?: string | null;
};

type BoardRow = {
  code?: string;
  name?: string;
  action?: string;
  badge?: string | null;
  confidence?: string;
  pnl_pct?: number | null;
  last?: number | null;
  chg?: number | null;
  chg_pct?: number | null;
  quote_time?: string | null;
  reason?: string;
  trigger?: string;
  trigger_price?: number | null;
  trigger_rule?: string | null;
  sizing?: Sizing | string | null;
  invalidation?: string[] | null;
  push?: { ok?: boolean; skipped?: boolean; reason?: string; error?: string } | null;
  push_eligible?: boolean | null;
  judged_by?: string | null;
  judge_note?: string | null;
  model_unchecked?: boolean | null;
  overlay?: boolean;
  liquidity_gate?: string;
  followed?: boolean;
  in_portfolio?: boolean;
};

type QuotesMeta = {
  fetched_at?: string | null;
  provider?: string | null;
  errors?: Record<string, string>;
};

type BoardData = {
  as_of?: string;
  liquidity_gate?: string;
  disclaimer?: string;
  sell?: BoardRow[];
  add?: BoardRow[];
  hold?: BoardRow[];
  counts?: { sell?: number; add?: number; hold?: number; signals?: number };
  quotes_meta?: QuotesMeta;
  overlay_meta?: { applied?: boolean; upgraded?: number; inserted?: number };
};

type WatchAlert = {
  id?: string;
  kind?: string;
  at?: string;
  code?: string | null;
  name?: string | null;
  action?: string | null;
  level?: string;
  text?: string;
  judged_by?: string | null;
};

type WatchStatus = {
  enabled?: boolean;
  interval_sec?: number;
  is_trading_day?: boolean;
  in_session?: boolean;
  loop_alive?: boolean;
  last_run_at?: string;
  next_run_at?: string;
  triggers_today?: number;
  llm_calls_today?: number;
  llm_daily_max?: number;
  liquidity_gate?: string;
  llm_ready?: boolean;
  llm_buy_enabled?: boolean;
  wechat_configured?: boolean;
  today?: { runs?: number };
  recent_alerts?: WatchAlert[];
  recent_alerts_unfiltered_count?: number;
  recent_alerts_filtered_out?: number;
  alerts_history?: boolean;
  operator?: { can_run?: boolean; can_force?: boolean };
};

type Props = {
  onAsk?: (query: string) => void;
};

const WATCH_POLL_MS = 5_000;

const ADD_EMPTY =
  "暂无加仓/可开仓信号。触价看日更卡价位带（带内闭区间）；关注无日更卡不可开仓；涨幅过大或已满仓不加；红灯暂缓且不催单。";

function isEtfLike(code?: string): boolean {
  const num = String(code || "").split(".")[0];
  return /^(51|56|58|15|16|18)/.test(num);
}

function sizingText(s?: Sizing | string | null): string {
  if (!s) return "—";
  if (typeof s === "string") return s;
  return s.text || (s.target_weight_pct != null ? `目标 ${s.target_weight_pct}%` : "—");
}

function badgeClass(badge: string): string {
  if (badge.startsWith("暂缓")) return "hold";
  if (badge === "可开仓") return "add";
  return "hold";
}

function SymbolCell({ row }: { row: BoardRow }) {
  return (
    <div className="symbol-cell">
      <div className="symbol-cell-top">
        <span className="name">{row.name || row.code}</span>
        {row.followed ? <span className="follow-tag">关注</span> : null}
      </div>
      <div className="code">{row.code}</div>
    </div>
  );
}

function ActionBadges({ row }: { row: BoardRow }) {
  const badge = row.badge;
  return (
    <div className="signal-badges">
      <span className={`pill whitespace-nowrap ${actionClass(row.action)}`}>
        {row.action || "—"}
      </span>
      {badge ? (
        <span className={`pill whitespace-nowrap ${badgeClass(badge)}`}>{badge}</span>
      ) : null}
      {row.confidence ? (
        <span className="pill whitespace-nowrap">置信 {row.confidence}</span>
      ) : null}
      {row.model_unchecked ? (
        <span className="pill hold whitespace-nowrap">未经模型复核</span>
      ) : null}
    </div>
  );
}

function RowActions({
  row,
  onAsk,
  onOpen,
}: {
  row: BoardRow;
  onAsk?: (q: string) => void;
  onOpen: (row: BoardRow) => void;
}) {
  return (
    <div className="signal-row-actions">
      <Button type="button" variant="outline" size="sm" onClick={() => onOpen(row)}>
        详情
      </Button>
      {onAsk && row.code ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            onAsk(`为什么对 ${row.name || row.code}（${row.code}）给出「${row.action}」？`)
          }
        >
          问顾问
        </Button>
      ) : null}
    </div>
  );
}

function SignalTable({
  rows,
  empty,
  quotesMeta,
  onAsk,
  onOpen,
}: {
  rows: BoardRow[];
  empty: string;
  quotesMeta?: QuotesMeta | null;
  onAsk?: (q: string) => void;
  onOpen: (row: BoardRow) => void;
}) {
  return (
    <div className="hold-panel dash-panel signal-board-panel">
      <div className="signal-desktop-only">
        <Table className="min-w-[1100px] watch-quote-table signal-board-table">
          <TableHeader>
            <TableRow>
              <TableHead className="col-symbol">标的</TableHead>
              <TableHead className="col-action">动作</TableHead>
              <TableHead className="num col-num">现价</TableHead>
              <TableHead className="num col-num">涨跌额</TableHead>
              <TableHead className="num col-num">涨跌幅</TableHead>
              <TableHead className="num col-num">盈亏</TableHead>
              <TableHead className="col-sizing">仓位</TableHead>
              <TableHead className="col-reason">依据</TableHead>
              <TableHead className="col-ops" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {!rows.length ? (
              <TableRow>
                <TableCell colSpan={9}>{empty}</TableCell>
              </TableRow>
            ) : (
              rows.map((r) => {
                const dig = isEtfLike(r.code) ? 3 : 2;
                const t = tone(r.chg_pct ?? r.chg);
                const qErr = r.code ? quotesMeta?.errors?.[r.code] : undefined;
                return (
                  <TableRow key={r.code || r.name}>
                    <TableCell className="col-symbol">
                      <SymbolCell row={r} />
                    </TableCell>
                    <TableCell className="col-action">
                      <ActionBadges row={r} />
                    </TableCell>
                    <TableCell className={`num col-num ${t}`} title={qErr || undefined}>
                      {money(r.last, dig as 2 | 3)}
                    </TableCell>
                    <TableCell className={`num col-num ${t}`}>
                      {signedMoney(r.chg, dig as 2 | 3)}
                    </TableCell>
                    <TableCell className={`num col-num ${t}`}>{pct(r.chg_pct)}</TableCell>
                    <TableCell className="num col-num">
                      {r.pnl_pct != null ? (
                        <span className={Number(r.pnl_pct) >= 0 ? "up" : "down"}>
                          {pct(r.pnl_pct)}
                        </span>
                      ) : (
                        "—"
                      )}
                    </TableCell>
                    <TableCell className="col-sizing">
                      <div className="one-liner sizing-line">{sizingText(r.sizing)}</div>
                    </TableCell>
                    <TableCell className="col-reason">
                      <div className="one-liner">{r.reason || "—"}</div>
                      {r.trigger ? <div className="code">触发：{r.trigger}</div> : null}
                    </TableCell>
                    <TableCell className="col-ops">
                      <RowActions row={r} onAsk={onAsk} onOpen={onOpen} />
                    </TableCell>
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>
      </div>

      <div className="signal-card-list signal-mobile-only" aria-label="信号列表（窄屏）">
        {!rows.length ? (
          <div className="signal-card empty">{empty}</div>
        ) : (
          rows.map((r) => {
            const dig = isEtfLike(r.code) ? 3 : 2;
            const t = tone(r.chg_pct ?? r.chg);
            const qErr = r.code ? quotesMeta?.errors?.[r.code] : undefined;
            return (
              <article key={r.code || r.name} className="signal-card">
                <div className="signal-card-head">
                  <SymbolCell row={r} />
                  <ActionBadges row={r} />
                </div>
                <dl className="signal-card-grid">
                  <div>
                    <dt>现价</dt>
                    <dd className={t} title={qErr || undefined}>
                      {money(r.last, dig as 2 | 3)}
                    </dd>
                  </div>
                  <div>
                    <dt>涨跌幅</dt>
                    <dd className={t}>{pct(r.chg_pct)}</dd>
                  </div>
                  <div>
                    <dt>盈亏</dt>
                    <dd>
                      {r.pnl_pct != null ? (
                        <span className={Number(r.pnl_pct) >= 0 ? "up" : "down"}>
                          {pct(r.pnl_pct)}
                        </span>
                      ) : (
                        "—"
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt>仓位</dt>
                    <dd>{sizingText(r.sizing)}</dd>
                  </div>
                </dl>
                <details className="signal-card-more">
                  <summary>依据与操作</summary>
                  <div className="one-liner">{r.reason || "—"}</div>
                  {r.trigger ? <div className="code">触发：{r.trigger}</div> : null}
                  <div className="signal-card-chg code">
                    涨跌额 {signedMoney(r.chg, dig as 2 | 3)}
                  </div>
                  <RowActions row={r} onAsk={onAsk} onOpen={onOpen} />
                </details>
              </article>
            );
          })
        )}
      </div>
    </div>
  );
}

function RowDrawer({
  row,
  onClose,
}: {
  row: BoardRow | null;
  onClose: () => void;
}) {
  if (!row) return null;
  const push = row.push;
  return (
    <div
      className="watch-row-drawer-backdrop"
      style={{
        position: "fixed",
        inset: 0,
        backgroundColor: "rgba(15, 18, 22, 0.45)",
        zIndex: 80,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 16,
      }}
      onClick={onClose}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
      }}
      role="presentation"
    >
      <aside
        className="watch-row-drawer"
        style={{
          width: "min(720px, 100%)",
          maxHeight: "70vh",
          overflow: "auto",
          padding: 16,
          margin: 0,
          borderRadius: 16,
          border: "1px solid var(--line, #ddd)",
          backgroundColor: "#fff",
          color: "#1a1a1a",
          boxShadow: "0 16px 48px rgba(0,0,0,0.28)",
        }}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="行详情"
      >
        <div className="daily-card-head">
          <h2 className="font-display m-0 text-[1.05rem] font-semibold">
            {row.name || row.code} · 行详情
          </h2>
          <Button type="button" variant="outline" size="sm" onClick={onClose}>
            关闭
          </Button>
        </div>
        <div className="code" style={{ marginTop: 8 }}>
          {row.code}
          {row.overlay ? " · 盘中 overlay" : ""}
          {row.judged_by ? ` · ${row.judged_by}` : ""}
          {row.model_unchecked ? " · 未经模型复核" : ""}
        </div>
        <div className="stats dash-stats" style={{ marginTop: 10 }}>
          <div className="stat">
            <div className="label">触发价</div>
            <div className="value">{money(row.trigger_price ?? row.last)}</div>
            <div className="sub">{row.trigger_rule || "—"}</div>
          </div>
          <div className="stat">
            <div className="label">仓位建议</div>
            <div className="value" style={{ fontSize: "0.95rem" }}>
              {sizingText(row.sizing)}
            </div>
          </div>
          <div className="stat">
            <div className="label">推送</div>
            <div className="value" style={{ fontSize: "0.95rem" }}>
              {push?.ok
                ? "已推送"
                : push?.skipped
                  ? `跳过：${push.reason || "—"}`
                  : push?.error
                    ? `失败：${push.error}`
                    : row.push_eligible === false
                      ? "不可推"
                      : "—"}
            </div>
          </div>
        </div>
        <div style={{ marginTop: 8 }}>
          <div className="label">失效条件</div>
          <ul style={{ margin: "6px 0 0", paddingLeft: "1.1rem" }}>
            {(row.invalidation || ["—"]).map((x) => (
              <li key={x} className="one-liner">
                {x}
              </li>
            ))}
          </ul>
        </div>
        {row.judge_note ? (
          <div className="code" style={{ marginTop: 8 }}>
            {row.judge_note}
          </div>
        ) : null}
      </aside>
    </div>
  );
}

export function WatchView({ onAsk }: Props) {
  const [board, setBoard] = useState<BoardData | null>(null);
  const [watch, setWatch] = useState<WatchStatus | null>(null);
  const [universe, setUniverse] = useState<string[]>([]);
  const [followCount, setFollowCount] = useState(0);
  const [statusText, setStatusText] = useState("加载中…");
  const [statusKind, setStatusKind] = useState<"live" | "busy" | "err">("busy");
  const [error, setError] = useState("");
  const [tab, setTab] = useState("sell");
  const [quoting, setQuoting] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [tabTouched, setTabTouched] = useState(false);
  const [detail, setDetail] = useState<BoardRow | null>(null);
  const [running, setRunning] = useState(false);
  const inFlight = useRef(false);

  const load = useCallback(
    async (opts?: { silent?: boolean; history?: boolean }) => {
      const silent = !!opts?.silent;
      const history = opts?.history ?? showHistory;
      if (inFlight.current) return;
      inFlight.current = true;
      if (!silent) {
        setStatusKind("busy");
        setStatusText("加载盯盘…");
      } else {
        setQuoting(true);
      }
      setError("");
      try {
        const [b, w, f] = await Promise.all([
          api<BoardData>("/api/board?quotes=1&overlay=1"),
          api<WatchStatus>(
            history ? "/api/watch/status?history=1" : "/api/watch/status"
          ),
          api<{ symbols?: { code?: string }[]; universe?: string[] }>("/api/follow"),
        ]);
        const follows = new Set(
          (f.symbols || []).map((s) => String(s.code || "")).filter(Boolean)
        );
        setFollowCount(follows.size);
        setUniverse(f.universe || []);
        const tag = (rows?: BoardRow[]) =>
          (rows || []).map((r) => ({
            ...r,
            followed: follows.has(String(r.code || "")),
          }));
        setBoard({
          ...b,
          sell: tag(b.sell),
          add: tag(b.add),
          hold: tag(b.hold),
        });
        setWatch(w);
        setStatusKind("live");
        const counts = b.counts || {};
        const qAt = String(b.quotes_meta?.fetched_at || "")
          .replace("T", " ")
          .slice(0, 19);
        setStatusText(
          qAt
            ? `卖/减 ${counts.sell || 0} · 加仓 ${counts.add || 0} · 持有 ${counts.hold || 0} · 行情 ${qAt}`
            : `卖/减 ${counts.sell || 0} · 加仓 ${counts.add || 0} · 持有 ${counts.hold || 0}`
        );
        if (!silent && !tabTouched) {
          if ((counts.sell || 0) > 0) setTab("sell");
          else if ((counts.add || 0) > 0) setTab("add");
          else setTab("hold");
        }
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        setError(msg);
        if (!silent) {
          setStatusKind("err");
          setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
        }
      } finally {
        inFlight.current = false;
        setQuoting(false);
      }
    },
    [showHistory, tabTouched]
  );

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const tick = () => {
      if (document.visibilityState !== "visible") return;
      void load({ silent: true });
    };
    const id = window.setInterval(tick, WATCH_POLL_MS);
    const onVis = () => {
      if (document.visibilityState === "visible") tick();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [load]);

  const runOnce = async () => {
    if (running) return;
    const outOfSession = !watch?.in_session;
    let force = false;
    if (outOfSession) {
      const ok = window.confirm("当前非交易时段。是否强制跑一轮（force）？");
      if (!ok) return;
      force = true;
    }
    setRunning(true);
    setStatusKind("busy");
    setStatusText("跑一轮中…");
    try {
      const res = await api<{
        ok?: boolean;
        skipped?: boolean;
        reason?: string | null;
        summary?: { triggers?: number; alerts?: number; llm_buy_calls?: number };
      }>("/api/watch/run", {
        method: "POST",
        body: JSON.stringify({ force, notify: true, use_llm: true }),
      });
      await load();
      setStatusKind("live");
      setStatusText(
        res.skipped
          ? `已跳过：${res.reason || "skipped"}`
          : `一轮完成 · 触发 ${res.summary?.triggers ?? "—"} · 提醒 ${res.summary?.alerts ?? "—"}`
      );
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setStatusKind("err");
      setStatusText(msg);
    } finally {
      setRunning(false);
    }
  };

  const sell = board?.sell || [];
  const add = board?.add || [];
  const hold = board?.hold || [];
  const alerts = watch?.recent_alerts || [];
  const quotesMeta = board?.quotes_meta;
  const canRun = watch?.operator?.can_run !== false;

  return (
    <>
      <header className="stage-head">
        <div>
          <h1>盯盘 · 买卖信号</h1>
          <p className="hint">
            日更骨架 + 盘中 overlay。现价与关注页同源；可见时约 5s 刷新。研究信号，非投资建议。
          </p>
        </div>
        <div className="head-meta">
          <span className={`dot ${statusKind}`} />
          {statusKind === "busy" || quoting || running ? (
            <Spinner size={14} className="head-meta-spinner" />
          ) : null}
          <span>{statusText}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
            {error ? "重试" : "刷新"}
          </Button>
          {canRun ? (
            <Button
              type="button"
              size="sm"
              disabled={running}
              onClick={() => void runOnce()}
            >
              立即跑一轮
            </Button>
          ) : null}
        </div>
      </header>

      <div className="disclaimer-bar">
        {board?.disclaimer || "研究信号，非投资建议；可能错误；盈亏自负；请优先纸面验证。"}
      </div>

      {!board && (statusKind === "busy" || error) ? (
        <LoadingState
          loading={statusKind === "busy"}
          error={error}
          loadingLabel="加载中…"
          onRetry={() => void load()}
        />
      ) : (
        <>
          <div className="stats dash-stats watch-status-stats">
            <div className="stat">
              <div className="label">盯盘循环</div>
              <div className="value">
                {watch?.loop_alive ? "在线" : "离线"}
                {watch?.in_session
                  ? " · 盘中"
                  : watch?.is_trading_day
                    ? " · 休市段"
                    : " · 非交易日"}
              </div>
            </div>
            <div className="stat">
              <div className="label">{GATE_SECTION_LABEL}</div>
              <div className="value">
                <LiquidityGatePill
                  gate={board?.liquidity_gate || watch?.liquidity_gate}
                  mode="compact"
                />
              </div>
            </div>
            <div className="stat">
              <div className="label">今日触发 / 模型</div>
              <div className="value">
                {watch?.triggers_today ?? 0} / {watch?.llm_calls_today ?? 0}
                <span className="sub">
                  上限 {watch?.llm_daily_max ?? "—"}
                  {watch?.llm_buy_enabled === false ? " · 买侧LLM关" : ""}
                </span>
              </div>
            </div>
            <div className="stat">
              <div className="label">上次 / 下次</div>
              <div className="value" style={{ fontSize: "0.92rem" }}>
                {String(watch?.last_run_at || "—").replace("T", " ").slice(0, 16)}
              </div>
              <div className="sub">
                下次 {String(watch?.next_run_at || "—").replace("T", " ").slice(0, 16)}
              </div>
            </div>
            <div className="stat">
              <div className="label">分析范围</div>
              <div className="value" style={{ fontSize: "0.92rem" }}>
                {universe.length || "—"} 码
              </div>
              <div className="sub">持仓∪关注 · 关注 {followCount}</div>
            </div>
          </div>

          <div className="dash-meta">
            {`信号 as_of ${board?.as_of || "—"} · 间隔 ${watch?.interval_sec || "—"}s · 今日轮次 ${
              watch?.today?.runs ?? "—"
            }`}
            {quotesMeta?.provider ? ` · 行情源 ${quotesMeta.provider}` : ""}
            {board?.overlay_meta?.applied
              ? ` · overlay↑${board.overlay_meta.upgraded || 0}/+${board.overlay_meta.inserted || 0}`
              : ""}
            {" · 可见时约 5s 刷新"}
          </div>

          <Tabs
            value={tab}
            onValueChange={(v) => {
              setTabTouched(true);
              setTab(v);
            }}
            className="watch-tabs"
          >
            <TabsList>
              <TabsTrigger value="sell">该卖 / 减仓 · {sell.length}</TabsTrigger>
              <TabsTrigger value="add">可加仓 / 可开仓 · {add.length}</TabsTrigger>
              <TabsTrigger value="hold">持有 / 观望 · {hold.length}</TabsTrigger>
            </TabsList>
            <TabsContent value="sell">
              <SignalTable
                rows={sell}
                empty="暂无卖出侧信号。盘中破位会进这里并尝试推送。"
                quotesMeta={quotesMeta}
                onAsk={onAsk}
                onOpen={setDetail}
              />
            </TabsContent>
            <TabsContent value="add">
              <SignalTable
                rows={add}
                empty={ADD_EMPTY}
                quotesMeta={quotesMeta}
                onAsk={onAsk}
                onOpen={setDetail}
              />
            </TabsContent>
            <TabsContent value="hold">
              <SignalTable
                rows={hold}
                empty="暂无持有类信号卡。"
                quotesMeta={quotesMeta}
                onAsk={onAsk}
                onOpen={setDetail}
              />
            </TabsContent>
          </Tabs>

          <RowDrawer row={detail} onClose={() => setDetail(null)} />

          <section className="daily-card-wide watch-alerts" style={{ marginTop: 14 }}>
            <div className="daily-card-head">
              <h2 className="font-display m-0 text-[1.05rem] font-semibold leading-tight">
                最近盘中提醒
              </h2>
              <div className="flex items-center gap-3">
                <label className="code flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={showHistory}
                    onChange={(e) => {
                      const next = e.target.checked;
                      setShowHistory(next);
                      void load({ history: next });
                    }}
                  />
                  含宇宙外
                </label>
                <span className="cap muted">
                  {alerts.length} 条
                  {!showHistory && (watch?.recent_alerts_filtered_out || 0) > 0
                    ? ` · 已滤 ${watch?.recent_alerts_filtered_out}`
                    : ""}
                </span>
              </div>
            </div>
            <div className="hold-panel dash-panel" style={{ marginTop: 8 }}>
              <Table className="min-w-[560px]">
                <TableHeader>
                  <TableRow>
                    <TableHead>时间</TableHead>
                    <TableHead>标的</TableHead>
                    <TableHead>动作</TableHead>
                    <TableHead>内容</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {!alerts.length ? (
                    <TableRow>
                      <TableCell colSpan={4}>
                        {showHistory
                          ? "今日尚无盘中提醒。"
                          : "今日尚无当前分析范围内的盘中提醒。"}
                      </TableCell>
                    </TableRow>
                  ) : (
                    alerts
                      .slice()
                      .sort((a, b) => String(b.at || "").localeCompare(String(a.at || "")))
                      .map((a) => (
                        <TableRow key={a.id || `${a.at}-${a.code}-${a.text}`}>
                          <TableCell className="code whitespace-nowrap">
                            {String(a.at || "").replace("T", " ").slice(0, 16)}
                          </TableCell>
                          <TableCell>
                            <div className="name">{a.name || a.code || "系统"}</div>
                            {a.code ? <div className="code">{a.code}</div> : null}
                          </TableCell>
                          <TableCell>
                            {a.action ? (
                              <span className={`pill ${actionClass(a.action)}`}>
                                {a.action}
                              </span>
                            ) : (
                              a.kind || "—"
                            )}
                          </TableCell>
                          <TableCell>
                            <div className="one-liner" style={{ maxWidth: "28rem" }}>
                              {a.text}
                            </div>
                            <div className="code">
                              {[a.judged_by, a.level].filter(Boolean).join(" · ")}
                            </div>
                          </TableCell>
                        </TableRow>
                      ))
                  )}
                </TableBody>
              </Table>
            </div>
          </section>
        </>
      )}
    </>
  );
}
