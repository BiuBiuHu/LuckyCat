import { useCallback, useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { api } from "@/api/client";

type FollowItem = {
  code: string;
  name?: string;
  kind?: string;
  note?: string | null;
  updated_at?: string | null;
};

export function FollowView() {
  const [items, setItems] = useState<FollowItem[]>([]);
  const [universe, setUniverse] = useState<string[]>([]);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState("auto");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setError("");
    try {
      const data = await api<{ symbols: FollowItem[]; universe: string[] }>("/api/follow");
      setItems(data.symbols || []);
      setUniverse(data.universe || []);
      setStatus(`关注 ${data.symbols?.length || 0} · 分析范围 ${data.universe?.length || 0}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    }
  }, []);

  useEffect(() => {
    void refresh();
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

  const remove = async (c: string) => {
    if (!window.confirm(`取消关注 ${c}？`)) return;
    setBusy(true);
    try {
      await api(`/api/follow/${encodeURIComponent(c)}`, { method: "DELETE" });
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
            添加股票 / 基金 / ETF 代码后，复盘与盯盘分析范围 = 持仓 ∪ 关注。
          </p>
        </div>
        <div className="head-meta">
          <span className="dot live" />
          <span>{status || "—"}</span>
          <button type="button" className="ghost" onClick={() => void refresh()}>
            刷新
          </button>
        </div>
      </header>

      <form className="follow-add" onSubmit={(e) => void add(e)}>
        <input
          placeholder="代码，如 600519 或 513310.SH"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          disabled={busy}
          required
        />
        <input
          placeholder="名称（可选）"
          value={name}
          onChange={(e) => setName(e.target.value)}
          disabled={busy}
        />
        <select value={kind} onChange={(e) => setKind(e.target.value)} disabled={busy}>
          <option value="auto">自动类型</option>
          <option value="stock">股票</option>
          <option value="etf">ETF</option>
          <option value="fund">基金</option>
        </select>
        <button type="submit" className="send" disabled={busy}>
          <Plus size={16} /> 添加
        </button>
      </form>
      {error ? <div className="empty" style={{ color: "var(--bad)" }}>{error}</div> : null}

      <div className="hold-panel dash-panel">
        <table className="hold-table dash-table">
          <thead>
            <tr>
              <th>代码</th>
              <th>名称</th>
              <th>类型</th>
              <th>更新</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {!items.length ? (
              <tr>
                <td colSpan={5}>暂无关注。添加后会出现在分析范围（与持仓合并）。</td>
              </tr>
            ) : (
              items.map((it) => (
                <tr key={it.code}>
                  <td>
                    <div className="code">{it.code}</div>
                  </td>
                  <td>
                    <div className="name">{it.name || it.code}</div>
                  </td>
                  <td>{it.kind || "stock"}</td>
                  <td className="code">
                    {String(it.updated_at || "").replace("T", " ").slice(0, 16)}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="ghost"
                      disabled={busy}
                      title="取消关注"
                      onClick={() => void remove(it.code)}
                    >
                      <Trash2 size={14} />
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      <div className="dash-meta" style={{ marginTop: 12 }}>
        分析范围（持仓∪关注）：{universe.length ? universe.join(" · ") : "—"}
      </div>
      <p className="disclaimer" style={{ padding: "8px 4px" }}>
        研究信号，非投资建议；可能错误；盈亏自负；请优先纸面验证。
      </p>
    </>
  );
}
