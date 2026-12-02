import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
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
import { actionClass, pct } from "@/lib/format";

type BoardRow = {
  code?: string;
  name?: string;
  action?: string;
  confidence?: string;
  pnl_pct?: number | null;
  reason?: string;
  trigger?: string;
  liquidity_gate?: string;
  followed?: boolean;
};

type BoardData = {
  as_of?: string;
  liquidity_gate?: string;
  disclaimer?: string;
  sell?: BoardRow[];
  add?: BoardRow[];
  hold?: BoardRow[];
  counts?: { sell?: number; add?: number; hold?: number; signals?: number };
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
  wechat_configured?: boolean;
  today?: { runs?: number };
  recent_alerts?: WatchAlert[];
};

type Props = {
  onAsk?: (query: string) => void;
};

function SignalTable({
  rows,
  empty,
  onAsk,
}: {
  rows: BoardRow[];
  empty: string;
  onAsk?: (q: string) => void;
}) {
  return (
    <div className="hold-panel dash-panel">
      <Table className="min-w-[640px]">
        <TableHeader>
          <TableRow>
            <TableHead>标的</TableHead>
            <TableHead>动作</TableHead>
            <TableHead>盈亏</TableHead>
            <TableHead>依据</TableHead>
            <TableHead />
          </TableRow>
        </TableHeader>
        <TableBody>
          {!rows.length ? (
            <TableRow>
              <TableCell colSpan={5}>{empty}</TableCell>
            </TableRow>
          ) : (
            rows.map((r) => (
              <TableRow key={r.code || r.name}>
                <TableCell>
                  <div className="name">
                    {r.name || r.code}
                    {r.followed ? <span className="follow-tag">关注</span> : null}
                  </div>
                  <div className="code">{r.code}</div>
                </TableCell>
                <TableCell>
                  <span className={`pill ${actionClass(r.action)}`}>{r.action || "—"}</span>
                  {r.confidence ? (
                    <div className="code">置信 {r.confidence}</div>
                  ) : null}
                </TableCell>
                <TableCell>
                  {r.pnl_pct != null ? (
                    <span className={Number(r.pnl_pct) >= 0 ? "up" : "down"}>
                      {pct(r.pnl_pct)}
                    </span>
                  ) : (
                    "—"
                  )}
                </TableCell>
                <TableCell>
                  <div className="one-liner">{r.reason || "—"}</div>
                  {r.trigger ? <div className="code">触发：{r.trigger}</div> : null}
                </TableCell>
                <TableCell>
                  {onAsk && r.code ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        onAsk(
                          `为什么对 ${r.name || r.code}（${r.code}）给出「${r.action}」？`
                        )
                      }
                    >
                      问顾问
                    </Button>
                  ) : null}
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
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

  const load = useCallback(async () => {
    setStatusKind("busy");
    setStatusText("加载盯盘…");
    setError("");
    try {
      const [b, w, f] = await Promise.all([
        api<BoardData>("/api/board"),
        api<WatchStatus>("/api/watch/status"),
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
      const c = b.counts || {};
      setStatusText(
        `卖/减 ${c.sell || 0} · 加仓 ${c.add || 0} · 持有 ${c.hold || 0} · 盯盘${
          w.loop_alive ? "在线" : "离线"
        }`
      );
      if ((c.sell || 0) > 0) setTab("sell");
      else if ((c.add || 0) > 0) setTab("add");
      else setTab("hold");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatusKind("err");
      setStatusText(msg === "Failed to fetch" ? "网络失败，请重试" : msg);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const sell = board?.sell || [];
  const add = board?.add || [];
  const hold = board?.hold || [];
  const alerts = watch?.recent_alerts || [];

  return (
    <>
      <header className="stage-head">
        <div>
          <h1>盯盘 · 买卖信号</h1>
          <p className="hint">
            该卖 / 可加仓 / 持有一览。盘中循环只推卖出侧；买入保守，默认不催单。
          </p>
        </div>
        <div className="head-meta">
          <span className={`dot ${statusKind}`} />
          {statusKind === "busy" ? <Spinner size={14} label={statusText} /> : <span>{statusText}</span>}
          <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
            {error ? "重试" : "刷新"}
          </Button>
        </div>
      </header>

      <div className="disclaimer-bar">
        {board?.disclaimer || "研究信号，非投资建议；可能错误；盈亏自负；请优先纸面验证。"}
      </div>

      {!board && (statusKind === "busy" || error) ? (
        <LoadingState
          loading={statusKind === "busy"}
          error={error}
          loadingLabel="加载盯盘信号…"
          onRetry={() => void load()}
        />
      ) : (
      <>
      <div className="stats dash-stats watch-status-stats">
        <div className="stat">
          <div className="label">盯盘循环</div>
          <div className="value">
            {watch?.loop_alive ? "在线" : "离线"}
            {watch?.in_session ? " · 盘中" : watch?.is_trading_day ? " · 休市段" : " · 非交易日"}
          </div>
        </div>
        <div className="stat">
          <div className="label">门控</div>
          <div className="value">
            <span className={`pill gate-${board?.liquidity_gate || watch?.liquidity_gate || ""}`}>
              {board?.liquidity_gate || watch?.liquidity_gate || "—"}
            </span>
          </div>
        </div>
        <div className="stat">
          <div className="label">今日触发 / 模型</div>
          <div className="value">
            {watch?.triggers_today ?? 0} / {watch?.llm_calls_today ?? 0}
            <span className="sub">上限 {watch?.llm_daily_max ?? "—"}</span>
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
        } · 微信 ${watch?.wechat_configured ? "已配置" : "未配置"} · LLM ${
          watch?.llm_ready ? "就绪" : "未就绪"
        }`}
      </div>

      <Tabs value={tab} onValueChange={setTab} className="watch-tabs">
        <TabsList>
          <TabsTrigger value="sell">该卖 / 减仓 · {sell.length}</TabsTrigger>
          <TabsTrigger value="add">可加仓 / 买入 · {add.length}</TabsTrigger>
          <TabsTrigger value="hold">持有 / 观望 · {hold.length}</TabsTrigger>
        </TabsList>
        <TabsContent value="sell">
          <SignalTable
            rows={sell}
            empty="暂无卖出侧信号。盘中破位会进这里并尝试推送。"
            onAsk={onAsk}
          />
        </TabsContent>
        <TabsContent value="add">
          <SignalTable
            rows={add}
            empty="暂无加仓/买入信号。买入更保守，默认不盘中催单。"
            onAsk={onAsk}
          />
        </TabsContent>
        <TabsContent value="hold">
          <SignalTable rows={hold} empty="暂无持有类信号卡。" onAsk={onAsk} />
        </TabsContent>
      </Tabs>

      <section className="daily-card-wide watch-alerts" style={{ marginTop: 14 }}>
        <div className="daily-card-head">
          <h2 className="font-display m-0 text-[1.05rem] font-semibold leading-tight">
            最近盘中提醒
          </h2>
          <span className="cap muted">{alerts.length} 条</span>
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
                  <TableCell colSpan={4}>今日尚无盘中提醒。</TableCell>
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
                          <span className={`pill ${actionClass(a.action)}`}>{a.action}</span>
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
