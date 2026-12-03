import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, Plus, Trash2 } from "lucide-react";
import { api } from "@/api/client";
import { LoadingState } from "@/components/LoadingState";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { money, pct, signedMoney, tone } from "@/lib/format";

type FollowItem = {
  code: string;
  name?: string;
  kind?: string;
  note?: string | null;
  source?: string | null;
  updated_at?: string | null;
  last?: number | null;
  chg?: number | null;
  chg_pct?: number | null;
  prev_close?: number | null;
  quote_time?: string | null;
};

type QuotesMeta = {
  fetched_at?: string;
  provider?: string;
  errors?: Record<string, string>;
};

const KIND_LABEL: Record<string, string> = {
  auto: "自动类型",
  stock: "股票",
  etf: "ETF",
  fund: "基金",
};

/** 关注页短轮询间隔（毫秒）；仅页面可见时刷新行情 */
const QUOTE_POLL_MS = 30_000;

export function FollowView() {
  const [items, setItems] = useState<FollowItem[]>([]);
  const [universe, setUniverse] = useState<string[]>([]);
  const [quotesMeta, setQuotesMeta] = useState<QuotesMeta | null>(null);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState("auto");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [quoting, setQuoting] = useState(false);
  const [status, setStatus] = useState("加载中…");
  const [error, setError] = useState("");
  const [pendingRemove, setPendingRemove] = useState<string | null>(null);
  const inFlight = useRef(false);

  const refresh = useCallback(async (opts?: { silent?: boolean }) => {
    const silent = !!opts?.silent;
    if (inFlight.current) return;
    inFlight.current = true;
    if (!silent) {
      setLoading(true);
      setStatus("加载关注…");
    } else {
      setQuoting(true);
    }
    setError("");
    try {
      const data = await api<{
        symbols: FollowItem[];
        universe: string[];
        quotes_meta?: QuotesMeta;
      }>("/api/follow?quotes=1");
      setItems(data.symbols || []);
      setUniverse(data.universe || []);
      setQuotesMeta(data.quotes_meta || null);
      const n = data.symbols?.length || 0;
      const qAt = String(data.quotes_meta?.fetched_at || "")
        .replace("T", " ")
        .slice(0, 19);
      const errN = Object.keys(data.quotes_meta?.errors || {}).length;
      const liveN = (data.symbols || []).filter((s) => s.last != null).length;
      setStatus(
        qAt
          ? `关注 ${n} · 行情 ${qAt} · 现价 ${liveN}/${n}${errN ? ` · ${errN} 只失败` : ""}`
          : `关注 ${n} · 分析范围 ${data.universe?.length || 0}`
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
      if (!silent) setStatus("加载失败");
    } finally {
      inFlight.current = false;
      if (!silent) setLoading(false);
      setQuoting(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // 可见时短轮询；切走/隐藏停掉
  useEffect(() => {
    const tick = () => {
      if (document.visibilityState !== "visible") return;
      void refresh({ silent: true });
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
  }, [refresh]);

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!code.trim()) return;
    setBusy(true);
    setError("");
    try {
      await api("/api/follow", {
        method: "POST",
        body: JSON.stringify({
          code: code.trim(),
          name: name.trim() || undefined,
          kind: kind === "auto" ? undefined : kind,
        }),
      });
      setCode("");
      setName("");
      setKind("auto");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "添加失败");
    } finally {
      setBusy(false);
    }
  };

  const confirmRemove = async () => {
    if (!pendingRemove) return;
    setBusy(true);
    try {
      await api(`/api/follow/${encodeURIComponent(pendingRemove)}`, { method: "DELETE" });
      setPendingRemove(null);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <header className="stage-head">
        <div>
          <h1>关注列表</h1>
          <p className="hint">
            持仓标的会自动加入关注（已有则跳过）；也可手动添加。现价/涨跌来自腾讯·新浪公开行情。
          </p>
        </div>
        <div className="head-meta">
          <span className={`dot ${error ? "err" : loading || quoting ? "busy" : "live"}`} />
          {loading || quoting ? <Spinner size={14} className="head-meta-spinner" /> : null}
          <span>{status || "—"}</span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={loading || quoting || busy}
            onClick={() => void refresh()}
          >
            {error ? "重试" : "刷新"}
          </Button>
        </div>
      </header>

      <form className="follow-add" onSubmit={(e) => void add(e)}>
        <Input
          placeholder="代码，如 600519 或 513310.SH"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          disabled={busy}
          required
          className="min-w-[180px] flex-1"
        />
        <Input
          placeholder="名称（可选）"
          value={name}
          onChange={(e) => setName(e.target.value)}
          disabled={busy}
          className="min-w-[140px] flex-1"
        />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="outline" disabled={busy} className="min-w-[110px]">
              {KIND_LABEL[kind] || "类型"}
              <ChevronDown className="opacity-60" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            {Object.entries(KIND_LABEL).map(([k, label]) => (
              <DropdownMenuItem key={k} onSelect={() => setKind(k)}>
                {label}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
        <Button type="submit" disabled={busy}>
          <Plus /> 添加
        </Button>
      </form>
      <div className="hold-panel dash-panel">
        {(loading && !items.length) || (error && !items.length) ? (
          <LoadingState
            variant={loading && !items.length ? "overlay" : "panel"}
            loading={loading}
            error={error}
            loadingLabel="加载中…"
            onRetry={() => void refresh()}
          />
        ) : (
          <Table className="hold-table dash-table follow-quote-table min-w-[860px]">
            <TableHeader>
              <TableRow>
                <TableHead>代码</TableHead>
                <TableHead>名称</TableHead>
                <TableHead className="num">现价</TableHead>
                <TableHead className="num">涨跌额</TableHead>
                <TableHead className="num">涨跌幅</TableHead>
                <TableHead>类型</TableHead>
                <TableHead>来源</TableHead>
                <TableHead>行情时间</TableHead>
                <TableHead className="w-12" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {!items.length ? (
                <TableRow>
                  <TableCell colSpan={9}>
                    暂无关注。持仓会自动同步；也可手动添加。
                  </TableCell>
                </TableRow>
              ) : (
                items.map((it) => {
                  const dig = it.kind === "etf" || it.kind === "fund" ? 3 : 2;
                  const t = tone(it.chg_pct ?? it.chg);
                  const qErr = quotesMeta?.errors?.[it.code];
                  return (
                    <TableRow key={it.code}>
                      <TableCell>
                        <div className="code">{it.code}</div>
                      </TableCell>
                      <TableCell>
                        <div className="name">{it.name || it.code}</div>
                      </TableCell>
                      <TableCell className={`num ${t}`} title={qErr || undefined}>
                        {money(it.last, dig as 2 | 3)}
                      </TableCell>
                      <TableCell className={`num ${t}`}>
                        {signedMoney(it.chg, dig as 2 | 3)}
                      </TableCell>
                      <TableCell className={`num ${t}`}>{pct(it.chg_pct)}</TableCell>
                      <TableCell>{it.kind || "stock"}</TableCell>
                      <TableCell>
                        {it.source === "holdings" ? (
                          <span className="follow-tag" title="由持仓同步，未覆盖手动项">
                            来自持仓
                          </span>
                        ) : (
                          <span className="code">手动</span>
                        )}
                      </TableCell>
                      <TableCell className="code">
                        {String(it.quote_time || it.updated_at || "")
                          .replace("T", " ")
                          .slice(0, 19) || "—"}
                      </TableCell>
                      <TableCell>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          disabled={busy}
                          title="取消关注"
                          onClick={() => setPendingRemove(it.code)}
                        >
                          <Trash2 />
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })
              )}
            </TableBody>
          </Table>
        )}
      </div>

      <div className="dash-meta" style={{ marginTop: 12 }}>
        分析范围（持仓∪关注）：{universe.length ? universe.join(" · ") : "—"}
        {quotesMeta?.provider ? ` · 行情源 ${quotesMeta.provider}` : ""}
      </div>
      <p className="disclaimer" style={{ padding: "8px 4px" }}>
        研究信号，非投资建议；行情有延迟；可能错误；盈亏自负；请优先纸面验证。
      </p>

      <Dialog open={!!pendingRemove} onOpenChange={(o) => !o && setPendingRemove(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>取消关注</DialogTitle>
            <DialogDescription>
              确认取消关注 {pendingRemove}？不会改动持仓文件。
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setPendingRemove(null)}>
              返回
            </Button>
            <Button variant="destructive" disabled={busy} onClick={() => void confirmRemove()}>
              取消关注
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
