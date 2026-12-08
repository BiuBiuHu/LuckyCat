import { useCallback, useEffect, useRef, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { api } from "@/api/client";
import { LoadingState } from "@/components/LoadingState";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { AdminPanel } from "@/features/admin/AdminPanel";

/** iLink 返回的 qrcode_img_content 实际是扫码链接，不是图片；仅 data:/图片 URL 才当 <img>。 */
function isQrImageSrc(value: string): boolean {
  const v = value.trim();
  if (v.startsWith("data:image/")) return true;
  if (/^https?:\/\//i.test(v) && /\.(png|jpe?g|gif|webp|svg)(\?|#|$)/i.test(v)) return true;
  return false;
}

function WeixinLoginQr({ value }: { value: string }) {
  if (isQrImageSrc(value)) {
    return (
      <img
        src={value}
        alt="微信登录二维码"
        width={220}
        height={220}
        style={{
          width: 220,
          height: 220,
          background: "#fff",
          borderRadius: 8,
          objectFit: "contain",
        }}
      />
    );
  }
  return (
    <div
      role="img"
      aria-label="微信登录二维码"
      style={{
        width: 220,
        height: 220,
        padding: 12,
        boxSizing: "border-box",
        background: "#fff",
        borderRadius: 8,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      <QRCodeSVG value={value} size={196} level="M" bgColor="#ffffff" fgColor="#000000" />
    </div>
  );
}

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

type ClawbotPublic = {
  connected?: boolean;
  bot_id?: string | null;
  user_id_hint?: string | null;
  token_hint?: string | null;
  updated_at?: string | null;
  has_context_token?: boolean;
  needs_relogin?: boolean;
  need_user_message?: boolean;
  ready_to_push?: boolean;
  inbound_running?: boolean;
  session_expired_reason?: string | null;
};

type WechatSettingsPayload = {
  ok?: boolean;
  configured?: boolean;
  provider?: string | null;
  provider_label?: string | null;
  providers?: ProviderOpt[];
  token_set?: boolean;
  token_hint?: string | null;
  uids?: string;
  uids_label?: string;
  uids_placeholder?: string;
  source?: string;
  env_locked?: boolean;
  env_provider_set?: boolean;
  env_token_set?: boolean;
  hint?: string;
  disclaimer?: string;
  clawbot?: ClawbotPublic;
};

type WeixinLoginStart = {
  ok?: boolean;
  session_id?: string;
  qrcode_url?: string;
  expires_in_s?: number;
  message?: string;
};

type WeixinLoginPoll = {
  ok?: boolean;
  status?: string;
  connected?: boolean;
  qrcode_url?: string;
  need_verify_code?: boolean;
  message?: string;
  user_id_hint?: string | null;
  bot_id?: string | null;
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
  const [qrSession, setQrSession] = useState<string | null>(null);
  const [qrUrl, setQrUrl] = useState<string | null>(null);
  const [qrBusy, setQrBusy] = useState(false);
  const [qrMsg, setQrMsg] = useState("");
  const [needVerify, setNeedVerify] = useState(false);
  const [verifyCode, setVerifyCode] = useState("");
  const verifyCodeRef = useRef("");
  const [pollNonce, setPollNonce] = useState(0);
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

  const stopQr = useCallback(() => {
    setQrSession(null);
    setQrUrl(null);
    setQrBusy(false);
    setNeedVerify(false);
    setVerifyCode("");
  }, []);

  const refreshWechat = useCallback(async () => {
    const wx = await api<WechatSettingsPayload>("/api/notify/wechat");
    setWechat(wx);
    setWxProvider(wx.provider || "");
    setWxUids(wx.uids || "");
    const s = await api<StatusPayload>("/api/status");
    setData(s);
    return wx;
  }, []);

  const startWeixinQr = useCallback(async () => {
    if (qrBusy) return;
    setQrBusy(true);
    setError("");
    setQrMsg("正在获取二维码…");
    setStatusText("获取微信登录二维码…");
    try {
      // 先切到个人微信通道
      if (wxProvider !== "openclaw-weixin") {
        const wx = await api<WechatSettingsPayload>("/api/notify/wechat", {
          method: "PUT",
          body: JSON.stringify({ provider: "openclaw-weixin" }),
        });
        setWechat(wx);
        setWxProvider(wx.provider || "openclaw-weixin");
      }
      const started = await api<WeixinLoginStart>("/api/notify/weixin/login/start", {
        method: "POST",
        body: JSON.stringify({ force: true }),
      });
      if (!started.session_id || !started.qrcode_url) {
        throw new Error(started.message || "获取二维码失败");
      }
      setQrSession(started.session_id);
      setQrUrl(started.qrcode_url);
      setQrMsg(started.message || "请用手机微信扫码");
      setNeedVerify(false);
      setStatusText("请用手机微信扫描二维码");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setQrMsg(msg);
      setStatusText(msg);
      stopQr();
    } finally {
      setQrBusy(false);
    }
  }, [qrBusy, stopQr, wxProvider]);

  // 长轮询扫码状态：一次结束立刻下一次，过期由后端刷新二维码
  useEffect(() => {
    if (!qrSession) return;
    let cancelled = false;
    const sessionId = qrSession;

    const tick = async () => {
      while (!cancelled && sessionId) {
        try {
          const body: Record<string, unknown> = { session_id: sessionId };
          const code = verifyCodeRef.current.trim();
          if (code) body.verify_code = code;
          const polled = await api<WeixinLoginPoll>("/api/notify/weixin/login/poll", {
            method: "POST",
            body: JSON.stringify(body),
          });
          if (cancelled) return;
          if (polled.qrcode_url) setQrUrl(polled.qrcode_url);
          setNeedVerify(!!polled.need_verify_code);
          setQrMsg(polled.message || "");
          if (polled.status === "gone" || polled.status === "expired") {
            setStatusText(polled.message || "二维码已过期");
            stopQr();
            return;
          }
          if (polled.connected) {
            setStatusText(polled.message || "已连接到微信");
            stopQr();
            await refreshWechat();
            return;
          }
          if (polled.status === "refreshed") {
            setStatusText("二维码已刷新，请重新扫描");
            verifyCodeRef.current = "";
            setVerifyCode("");
          } else if (polled.need_verify_code) {
            setStatusText("请输入手机微信显示的验证数字");
            // 等用户点提交后再继续（pollNonce）
            return;
          } else {
            // 验证码已被服务端接受时清掉本地暂存
            if (polled.status === "scaned" && verifyCodeRef.current) {
              verifyCodeRef.current = "";
              setVerifyCode("");
            }
            setStatusText(polled.message || "等待扫码…");
          }
        } catch (e) {
          if (cancelled) return;
          const msg = e instanceof Error ? e.message : String(e);
          setQrMsg(msg);
          await new Promise((r) => setTimeout(r, 1500));
        }
      }
    };
    void tick();
    return () => {
      cancelled = true;
    };
  }, [qrSession, pollNonce, stopQr, refreshWechat]);

  const submitVerifyCode = () => {
    if (!qrSession || !verifyCode.trim()) return;
    verifyCodeRef.current = verifyCode.trim();
    setNeedVerify(false);
    setStatusText("提交验证码…");
    setPollNonce((n) => n + 1);
  };

  const logoutWeixin = async () => {
    setSavingWx(true);
    try {
      const out = await api<{ wechat?: WechatSettingsPayload }>("/api/notify/weixin/logout", {
        method: "POST",
        body: "{}",
      });
      if (out.wechat) {
        setWechat(out.wechat);
        setWxProvider(out.wechat.provider || "");
        setWxUids(out.wechat.uids || "");
      } else {
        await refreshWechat();
      }
      stopQr();
      setStatusText("已断开本机微信连接");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      setStatusText(msg);
    } finally {
      setSavingWx(false);
    }
  };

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
  const isClawbot = wxProvider === "openclaw-weixin";
  const clawConnected = !!wechat?.clawbot?.connected;
  const clawNeedsRelogin = !!wechat?.clawbot?.needs_relogin;
  const clawNeedUserMsg = !!wechat?.clawbot?.need_user_message;
  const clawReady = !!wechat?.clawbot?.ready_to_push;
  const busyHead = loading || saving || savingWx || testingWx || qrBusy || !!qrSession;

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
                  disabled={
                    testingWx ||
                    !wechat?.configured ||
                    (isClawbot && (clawNeedsRelogin || clawNeedUserMsg))
                  }
                  onClick={() => void testWechat()}
                  title={
                    isClawbot && clawNeedUserMsg
                      ? "请先在微信里给招财猫发一条消息"
                      : isClawbot && clawNeedsRelogin
                        ? "会话已过期，请重新扫码"
                        : undefined
                  }
                >
                  发送测试
                </Button>
                {!isClawbot ? (
                  <Button type="button" size="sm" disabled={savingWx || wxLocked} onClick={() => void saveWechat()}>
                    保存
                  </Button>
                ) : null}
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
                  {isClawbot
                    ? clawNeedsRelogin
                      ? " · 需重新扫码"
                      : clawConnected
                        ? ` · 已连接 ${wechat?.clawbot?.user_id_hint || ""}${
                            clawReady ? " · 可推送" : " · 待发首条消息"
                          }`
                        : " · 未扫码"
                    : wechat?.token_hint
                      ? ` · Token ${wechat.token_hint}`
                      : ""}
                  {wechat?.provider_label ? ` · ${wechat.provider_label}` : ""}
                </div>
              </div>
              <Badge
                ok={
                  isClawbot
                    ? clawReady
                    : !!(wechat?.configured ?? data?.wechat_configured)
                }
                okText={isClawbot ? "可推送" : "已配置"}
                badText={
                  isClawbot
                    ? clawNeedsRelogin
                      ? "需重新扫码"
                      : clawConnected
                        ? "待发消息"
                        : "未配置"
                    : "未配置"
                }
              />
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
                  onChange={(e) => {
                    setWxProvider(e.target.value);
                    if (e.target.value !== "openclaw-weixin") stopQr();
                  }}
                >
                  <option value="">未选择</option>
                  {(wechat?.providers || []).map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </label>

              {!isClawbot ? (
                <>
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
                    <div className="settings-label">{wechat?.uids_label || "WxPusher UIDs（可选）"}</div>
                    <input
                      className="watch-setting-input"
                      placeholder={wechat?.uids_placeholder || "UID_xxx,UID_yyy"}
                      disabled={savingWx || wxLocked}
                      value={wxUids}
                      onChange={(e) => setWxUids(e.target.value)}
                    />
                  </label>
                </>
              ) : null}
            </div>

            {isClawbot ? (
              <div style={{ marginTop: 14 }}>
                <div className="settings-label" style={{ marginBottom: 8 }}>
                  个人微信扫码登录
                </div>
                <p className="hint" style={{ marginTop: 0 }}>
                  二维码绑定到当前登录的招财猫账号；游客不可绑定。凭据按账号隔离存放。
                  扫码后请先在微信发一条消息以启用推送；之后微信提问会进入网页「微信顾问」对话。
                </p>
                {clawNeedsRelogin ? (
                  <p className="hint" style={{ color: "var(--destructive, #b91c1c)" }}>
                    {wechat?.clawbot?.session_expired_reason || "微信会话已过期，请重新扫码登录。"}
                  </p>
                ) : null}
                {clawConnected && clawNeedUserMsg ? (
                  <p className="hint" style={{ color: "var(--warning, #a16207)" }}>
                    已扫码，但尚未取得会话。请先在微信给 bot 发一条消息（需先给 bot 发一条消息）。
                  </p>
                ) : null}
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
                  <Button
                    type="button"
                    size="sm"
                    disabled={qrBusy || wxLocked}
                    onClick={() => void startWeixinQr()}
                  >
                    {clawConnected ? "重新扫码" : qrSession ? "刷新二维码" : "扫码连接微信"}
                  </Button>
                  {clawConnected ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={savingWx}
                      onClick={() => void logoutWeixin()}
                    >
                      断开连接
                    </Button>
                  ) : null}
                  {qrSession ? (
                    <Button type="button" variant="outline" size="sm" onClick={stopQr}>
                      取消扫码
                    </Button>
                  ) : null}
                </div>
                {qrUrl ? (
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: 16,
                      alignItems: "flex-start",
                    }}
                  >
                    <WeixinLoginQr value={qrUrl} />
                    <div style={{ minWidth: 200, flex: 1 }}>
                      <div className="code">{qrMsg || "等待扫码…"}</div>
                      {needVerify ? (
                        <div style={{ marginTop: 10, display: "flex", gap: 8, flexWrap: "wrap" }}>
                          <input
                            className="watch-setting-input"
                            style={{ maxWidth: 160 }}
                            inputMode="numeric"
                            placeholder="验证数字"
                            value={verifyCode}
                            onChange={(e) => setVerifyCode(e.target.value)}
                          />
                          <Button type="button" size="sm" onClick={submitVerifyCode}>
                            提交验证码
                          </Button>
                        </div>
                      ) : null}
                    </div>
                  </div>
                ) : clawConnected || clawNeedsRelogin ? (
                  <div className="code">
                    {clawNeedsRelogin ? "需重新扫码" : "已连接"}
                    {wechat?.clawbot?.bot_id ? ` · bot ${wechat.clawbot.bot_id}` : ""}
                    {wechat?.clawbot?.user_id_hint ? ` · ${wechat.clawbot.user_id_hint}` : ""}
                    {clawReady ? " · 可推送" : clawConnected ? " · 待微信发首条消息" : ""}
                    {wechat?.clawbot?.inbound_running ? " · 入站监听中" : ""}
                    {wechat?.clawbot?.updated_at ? ` · ${wechat.clawbot.updated_at}` : ""}
                  </div>
                ) : null}
              </div>
            ) : null}

            {wxLocked && !isClawbot ? (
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
