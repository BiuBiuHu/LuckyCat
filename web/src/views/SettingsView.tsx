import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
import { LoadingState } from "@/components/LoadingState";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { AdminPanel } from "@/features/admin/AdminPanel";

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

type ProviderOpt = { id: string; label: string };

type WechatSettingsPayload = {
  ok?: boolean;
  configured?: boolean;
  provider?: string | null;
  provider_label?: string | null;
  providers?: ProviderOpt[];
  token_set?: boolean;
  token_hint?: string | null;
  uids?: string;
  source?: string;
  env_locked?: boolean;
  env_provider_set?: boolean;
  env_token_set?: boolean;
  hint?: string;
  disclaimer?: string;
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

type Props = {
  /** 管理员（站长）才看得到「用户与邀请」 */
  isAdmin?: boolean;
  emailLogin?: boolean;
  /** 游客体验不含推送：不显示推送配置 */
  isGuest?: boolean;
};

export function SettingsView({ isAdmin = false, emailLogin = false, isGuest = false }: Props) {
  const [data, setData] = useState<StatusPayload | null>(null);
  const [watchCfg, setWatchCfg] = useState<WatchSettingsPayload | null>(null);
  const [wechat, setWechat] = useState<WechatSettingsPayload | null>(null);
  const [wxProvider, setWxProvider] = useState("");
  const [wxToken, setWxToken] = useState("");
  const [wxUids, setWxUids] = useState("");
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savingWx, setSavingWx] = useState(false);
  const [testingWx, setTestingWx] = useState(false);
  const [error, setError] = useState("");
  const [statusText, setStatusText] = useState("加载中…");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    setStatusText("加载设置…");
    try {
      const [s, w, wx] = await Promise.all([
        api<StatusPayload>("/api/status"),
        api<WatchSettingsPayload>("/api/watch/settings"),
        api<WechatSettingsPayload>("/api/notify/wechat"),
      ]);
      setData(s);
      setWatchCfg(w);
      setWechat(wx);
      setWxProvider(wx.provider || "");
      setWxToken("");
      setWxUids(wx.uids || "");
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

  const saveWechat = async () => {
    if (savingWx) return;
    setSavingWx(true);
    setStatusText("保存微信推送…");
    try {
      const body: Record<string, unknown> = {
        provider: wxProvider || null,
        uids: wxUids,
      };
      if (wxToken.trim()) body.token = wxToken.trim();
      const wx = await api<WechatSettingsPayload>("/api/notify/wechat", {
        method: "PUT",
        body: JSON.stringify(body),
      });
      setWechat(wx);
      setWxToken("");
      setWxProvider(wx.provider || "");
      setWxUids(wx.uids || "");
      // refresh status badges
      const s = await api<StatusPayload>("/api/status");
      setData(s);
      setStatusText(wx.configured ? "微信推送已保存" : "已保存（尚未配齐 Provider+Token）");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatusText(msg);
    } finally {
      setSavingWx(false);
    }
  };

  const clearWechatToken = async () => {
    if (savingWx || wechat?.env_token_set) return;
    setSavingWx(true);
    try {
      const wx = await api<WechatSettingsPayload>("/api/notify/wechat", {
        method: "PUT",
        body: JSON.stringify({
          provider: wxProvider || null,
          uids: wxUids,
          clear_token: true,
        }),
      });
      setWechat(wx);
      setWxToken("");
      const s = await api<StatusPayload>("/api/status");
      setData(s);
      setStatusText("已清除本机保存的 Token");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatusText(msg);
    } finally {
      setSavingWx(false);
    }
  };

  const testWechat = async () => {
    if (testingWx) return;
    setTestingWx(true);
    setStatusText("发送微信测试…");
    try {
      const out = await api<{ ok?: boolean; skipped?: boolean; reason?: string; error?: string; provider?: string }>(
        "/api/notify/test",
        { method: "POST", body: JSON.stringify({ channel: "wechat" }) }
      );
      if (out.ok) setStatusText(`微信测试已发送${out.provider ? ` · ${out.provider}` : ""}`);
      else if (out.skipped) setStatusText(out.reason || "已跳过（未配置）");
      else setStatusText(out.error || out.reason || "测试失败");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatusText(msg);
    } finally {
      setTestingWx(false);
    }
  };

  const win = data?.release_window || {};
  const c = win.trading_day_count || 0;
  const t = win.target_trading_days || 3;
  const fields = watchCfg?.fields || {};
  const wxLocked = !!wechat?.env_locked;
  const busyHead = loading || saving || savingWx || testingWx;

  return (
    <>
      <header className="stage-head">
        <div>
          <h1>设置</h1>
          <p className="hint">通知渠道（微信可在此配置）与盯盘安全阈值。</p>
        </div>
        <div className="head-meta">
          <span className={`dot ${error ? "err" : loading ? "busy" : "live"}`} />
          {busyHead ? <Spinner size={14} className="head-meta-spinner" /> : null}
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
          {isAdmin ? <AdminPanel emailLogin={emailLogin} /> : null}
          {isGuest ? (
            <section className="settings-card" style={{ gridColumn: "1 / -1" }}>
              <h2>推送</h2>
              <p className="hint">
                游客体验不含微信推送、每日日更和盘中提醒。注册后可以配置自己的推送通道。
              </p>
            </section>
          ) : (
            <section className="settings-card" style={{ gridColumn: "1 / -1" }}>
              <div className="daily-card-head" style={{ marginBottom: 8 }}>
                <h2 className="m-0">微信推送</h2>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={testingWx || !wechat?.configured}
                    onClick={() => void testWechat()}
                  >
                    发送测试
                  </Button>
                  <Button type="button" size="sm" disabled={savingWx || wxLocked} onClick={() => void saveWechat()}>
                    保存
                  </Button>
                </div>
              </div>
              <p className="hint">
                {wechat?.hint ||
                  "选择通道并填写 Token；密钥不会在页面回显。优先级：服务器环境变量 &gt; 本页保存。"}
              </p>
              <div className="settings-row" style={{ borderTop: 0, paddingTop: 4 }}>
                <div>
                  <div className="settings-label">状态</div>
                  <div className="code">
                    来源 {wechat?.source || "—"}
                    {wechat?.token_hint ? ` · Token ${wechat.token_hint}` : ""}
                    {wechat?.provider_label ? ` · ${wechat.provider_label}` : ""}
                  </div>
                </div>
                <Badge ok={!!(wechat?.configured ?? data?.wechat_configured)} />
              </div>

              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))",
                  gap: 12,
                  marginTop: 8,
                }}
              >
                <label className="watch-setting-field">
                  <div className="settings-label">通道 Provider</div>
                  <select
                    className="watch-setting-input"
                    disabled={savingWx || wxLocked || !!wechat?.env_provider_set}
                    value={wxProvider}
                    onChange={(e) => setWxProvider(e.target.value)}
                  >
                    <option value="">未选择</option>
                    {(wechat?.providers || []).map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="watch-setting-field">
                  <div className="settings-label">Token / SendKey / Webhook</div>
                  <input
                    className="watch-setting-input"
                    type="password"
                    autoComplete="new-password"
                    placeholder={
                      wechat?.token_set
                        ? `已保存 ${wechat.token_hint || ""}（留空则不修改）`
                        : "粘贴密钥，不会明文回显"
                    }
                    disabled={savingWx || wxLocked || !!wechat?.env_token_set}
                    value={wxToken}
                    onChange={(e) => setWxToken(e.target.value)}
                  />
                  {wechat?.token_set && !wechat?.env_token_set ? (
                    <button
                      type="button"
                      className="code"
                      style={{
                        marginTop: 4,
                        background: "transparent",
                        border: 0,
                        padding: 0,
                        cursor: "pointer",
                        textAlign: "left",
                        color: "inherit",
                      }}
                      onClick={() => void clearWechatToken()}
                    >
                      清除已保存 Token
                    </button>
                  ) : null}
                </label>

                <label className="watch-setting-field">
                  <div className="settings-label">WxPusher UIDs（可选）</div>
                  <input
                    className="watch-setting-input"
                    placeholder="UID_xxx,UID_yyy"
                    disabled={savingWx || wxLocked}
                    value={wxUids}
                    onChange={(e) => setWxUids(e.target.value)}
                  />
                </label>
              </div>

              {wxLocked ? (
                <p className="hint" style={{ marginTop: 10 }}>
                  服务器环境变量已完整配置 Provider+Token，本页只读。改 `.env` 后重启 API / luckycat-watch。
                </p>
              ) : null}
            </section>
          )}

          <section className="settings-card">
            <h2>飞书</h2>
            <p className="hint">飞书仍通过服务器 FEISHU_WEBHOOK 配置；此处仅显示是否接通。</p>
            <div className="settings-row">
              <div>
                <div className="settings-label">Webhook</div>
                <div className="code">FEISHU_WEBHOOK_URL</div>
              </div>
              <Badge ok={!!data?.feishu_configured} />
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
            <div className="watch-settings-grid">
              {EDIT_ORDER.map((key) => {
                const f = fields[key];
                if (!f) return null;
                const lockedByEnv = f.env != null;
                return (
                  <label key={key} className="watch-setting-field">
                    <div className="settings-label">{f.label || key}</div>
                    <div className="watch-setting-meta">
                      <span className="watch-setting-env">{f.env_name}</span>
                      <span>
                        生效 {String(f.effective)} · 来源 {f.source}
                      </span>
                    </div>
                    {f.type === "bool" ? (
                      <select
                        className="watch-setting-input"
                        disabled={lockedByEnv || saving}
                        value={draft[key] ?? "1"}
                        onChange={(e) => setDraft((d) => ({ ...d, [key]: e.target.value }))}
                      >
                        <option value="1">开</option>
                        <option value="0">关</option>
                      </select>
                    ) : (
                      <input
                        className="watch-setting-input"
                        inputMode="decimal"
                        disabled={lockedByEnv || saving}
                        value={draft[key] ?? ""}
                        onChange={(e) => setDraft((d) => ({ ...d, [key]: e.target.value }))}
                      />
                    )}
                    {lockedByEnv ? (
                      <div className="watch-setting-lock">已被环境变量锁定，改服务器配置后重启服务</div>
                    ) : null}
                  </label>
                );
              })}
            </div>
          </section>

          <p className="disclaimer" style={{ padding: "4px 2px" }}>
            {wechat?.disclaimer ||
              watchCfg?.disclaimer ||
              "研究信号，非投资建议；不自动下单。"}
          </p>
        </div>
      )}
    </>
  );
}
