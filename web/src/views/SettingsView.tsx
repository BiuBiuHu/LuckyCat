import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
import { LoadingState } from "@/components/LoadingState";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";

type StatusPayload = {
  llm_ready?: boolean;
  llm_model?: string;
  default_mode?: string;
  feishu_configured?: boolean;
  wechat_configured?: boolean;
  wechat_provider?: string | null;
  db_configured?: boolean;
  db_enabled?: boolean;
  db?: { ok?: boolean } | null;
  release_window?: {
    trading_day_count?: number;
    target_trading_days?: number;
    complete?: boolean;
  };
};

type FieldInfo = {
  label?: string;
  type?: string;
  default?: number | boolean;
  override?: number | boolean | null;
  env?: number | boolean | null;
  env_name?: string;
  effective?: number | boolean;
  source?: string;
  min?: number;
  max?: number;
};

type WatchSettingsPayload = {
  fields?: Record<string, FieldInfo>;
  overrides?: Record<string, number | boolean>;
  disclaimer?: string;
  ok?: boolean;
};

function Badge({ ok, okText = "已配置", badText = "未配置" }: { ok: boolean; okText?: string; badText?: string }) {
  return (
    <span className={`pill ${ok ? "add" : "hold"}`} title={ok ? okText : badText}>
      {ok ? okText : badText}
    </span>
  );
}

const EDIT_ORDER = [
  "interval_sec",
  "stop_loss_pct",
  "day_drop_pct",
  "day_drop_pct_20cm",
  "no_chase_pct",
  "no_chase_pct_20cm",
  "volume_ratio",
  "volume_drop_pct",
  "volume_warmup_min",
  "sector_move_pct",
  "step_pct",
  "open_max_weight_pct",
  "llm_daily_max",
  "gate_refresh_min",
  "llm_enabled",
  "llm_buy_enabled",
  "push_without_llm",
  "notify",
  "buy_push",
] as const;

export function SettingsView() {
  const [data, setData] = useState<StatusPayload | null>(null);
  const [watchCfg, setWatchCfg] = useState<WatchSettingsPayload | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [statusText, setStatusText] = useState("加载中…");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    setStatusText("加载设置…");
    try {
      const [s, w] = await Promise.all([
        api<StatusPayload>("/api/status"),
        api<WatchSettingsPayload>("/api/watch/settings"),
      ]);
      setData(s);
      setWatchCfg(w);
      const next: Record<string, string> = {};
      for (const key of EDIT_ORDER) {
        const f = w.fields?.[key];
        if (!f) continue;
        const v = f.override ?? f.effective ?? f.default;
        next[key] = f.type === "bool" ? (v ? "1" : "0") : String(v ?? "");
      }
      setDraft(next);
      setStatusText("已更新");
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
      setStatusText("加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const saveWatch = async () => {
    if (saving || !watchCfg?.fields) return;
    setSaving(true);
    setStatusText("保存盯盘阈值…");
    try {
      const overrides: Record<string, number | boolean> = {};
      for (const key of EDIT_ORDER) {
        const f = watchCfg.fields[key];
        if (!f) continue;
        const raw = draft[key];
        if (f.type === "bool") {
          overrides[key] = raw === "1" || raw === "true";
        } else {
          const n = Number(raw);
          if (!Number.isFinite(n)) throw new Error(`${f.label || key} 须为数字`);
          overrides[key] = n;
        }
      }
      const w = await api<WatchSettingsPayload>("/api/watch/settings", {
        method: "PUT",
        body: JSON.stringify({ overrides }),
      });
      setWatchCfg(w);
      setStatusText("盯盘阈值已保存（env 仍优先于覆盖）");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatusText(msg);
    } finally {
      setSaving(false);
    }
  };

  const win = data?.release_window || {};
  const c = win.trading_day_count || 0;
  const t = win.target_trading_days || 3;
  const fields = watchCfg?.fields || {};

  return (
    <>
      <header className="stage-head">
        <div>
          <h1>设置</h1>
          <p className="hint">
            通知状态与盯盘安全阈值；密钥仅在服务器环境变量配置，不在此录入。
          </p>
        </div>
        <div className="head-meta">
          <span className={`dot ${error ? "err" : loading ? "busy" : "live"}`} />
          {loading || saving ? <Spinner size={14} className="head-meta-spinner" /> : null}
          <span>{statusText}</span>
          <Button type="button" variant="outline" size="sm" onClick={() => void load()}>
            {error ? "重试" : "刷新"}
          </Button>
        </div>
      </header>

      {loading && !data ? (
        <LoadingState loading loadingLabel="加载中…" onRetry={() => void load()} />
      ) : error && !data ? (
        <LoadingState error={error} onRetry={() => void load()} />
      ) : (
        <div className="settings-grid">
          <section className="settings-card">
            <h2>通知渠道</h2>
            <p className="hint">飞书 Webhook / 微信推送在 ECS `.env` 配置；主界面不再展示「未配置」。</p>
            <div className="settings-row">
              <div>
                <div className="settings-label">飞书</div>
                <div className="code">FEISHU_WEBHOOK_URL</div>
              </div>
              <Badge ok={!!data?.feishu_configured} />
            </div>
            <div className="settings-row">
              <div>
                <div className="settings-label">微信</div>
                <div className="code">
                  {data?.wechat_provider
                    ? `provider · ${data.wechat_provider}`
                    : "WECHAT_PUSH_PROVIDER / TOKEN"}
                </div>
              </div>
              <Badge ok={!!data?.wechat_configured} />
            </div>
          </section>

          <section className="settings-card">
            <h2>模型与模式</h2>
            <div className="settings-row">
              <div>
                <div className="settings-label">LLM</div>
                <div className="code">{data?.llm_model || "—"}</div>
              </div>
              <Badge ok={!!data?.llm_ready} okText="就绪" badText="未就绪" />
            </div>
            <div className="settings-row">
              <div>
                <div className="settings-label">默认模式</div>
                <div className="code">{data?.default_mode || "—"}</div>
              </div>
            </div>
          </section>

          <section className="settings-card">
            <h2>数据与观察窗</h2>
            <div className="settings-row">
              <div>
                <div className="settings-label">Postgres</div>
                <div className="code">
                  {data?.db_configured ? (data.db_enabled ? "已启用" : "已配置未启用") : "未配置"}
                </div>
              </div>
              <Badge
                ok={!!(data?.db?.ok ?? data?.db_configured)}
                okText={data?.db?.ok ? "连通" : "已配置"}
                badText="异常/未配"
              />
            </div>
            <div className="settings-row">
              <div>
                <div className="settings-label">观察窗口</div>
                <div className="code">
                  {win.complete ? `已完成 ${c}/${t}` : `${c}/${t} 交易日`}
                </div>
              </div>
            </div>
            <div className="settings-row">
              <div>
                <div className="settings-label">纸面现金</div>
                <div className="code">请到「持仓大盘」填写；仓位按总资产计</div>
              </div>
            </div>
          </section>

          <section className="settings-card" style={{ gridColumn: "1 / -1" }}>
            <div className="daily-card-head" style={{ marginBottom: 8 }}>
              <h2 className="m-0">盯盘安全阈值</h2>
              <Button type="button" size="sm" disabled={saving} onClick={() => void saveWatch()}>
                保存覆盖
              </Button>
            </div>
            <p className="hint">
              可改安全子集（止损兜底、急跌、不追涨、买侧推送、模型日上限等）。优先级：
              <span className="code">环境变量 &gt; 本页覆盖 &gt; 默认</span>
              。不含 API Key / Webhook。
            </p>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))",
                gap: 10,
                marginTop: 10,
              }}
            >
              {EDIT_ORDER.map((key) => {
                const f = fields[key];
                if (!f) return null;
                const lockedByEnv = f.env != null;
                return (
                  <label key={key} className="settings-row" style={{ display: "block", padding: 8 }}>
                    <div className="settings-label">{f.label || key}</div>
                    <div className="code" style={{ marginBottom: 4 }}>
                      {f.env_name} · 生效 {String(f.effective)} · 来源 {f.source}
                    </div>
                    {f.type === "bool" ? (
                      <select
                        className="code"
                        style={{ width: "100%" }}
                        disabled={lockedByEnv || saving}
                        value={draft[key] ?? "1"}
                        onChange={(e) =>
                          setDraft((d) => ({ ...d, [key]: e.target.value }))
                        }
                      >
                        <option value="1">开</option>
                        <option value="0">关</option>
                      </select>
                    ) : (
                      <input
                        className="code"
                        style={{ width: "100%" }}
                        inputMode="decimal"
                        disabled={lockedByEnv || saving}
                        value={draft[key] ?? ""}
                        onChange={(e) =>
                          setDraft((d) => ({ ...d, [key]: e.target.value }))
                        }
                      />
                    )}
                    {lockedByEnv ? (
                      <div className="code">已被环境变量锁定，改 .env 后重启服务</div>
                    ) : null}
                  </label>
                );
              })}
            </div>
          </section>

          <p className="disclaimer" style={{ padding: "4px 2px" }}>
            {watchCfg?.disclaimer ||
              "研究信号 ≠ 投资建议。改环境变量后需重启 API / luckycat-watch 才会对常驻进程完全生效。"}
          </p>
        </div>
      )}
    </>
  );
}
