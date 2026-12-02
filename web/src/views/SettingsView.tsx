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

function Badge({ ok, okText = "已配置", badText = "未配置" }: { ok: boolean; okText?: string; badText?: string }) {
  return (
    <span className={`pill ${ok ? "add" : "hold"}`} title={ok ? okText : badText}>
      {ok ? okText : badText}
    </span>
  );
}

export function SettingsView() {
  const [data, setData] = useState<StatusPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [statusText, setStatusText] = useState("加载中…");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    setStatusText("加载设置…");
    try {
      const s = await api<StatusPayload>("/api/status");
      setData(s);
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

  const win = data?.release_window || {};
  const c = win.trading_day_count || 0;
  const t = win.target_trading_days || 3;

  return (
    <>
      <header className="stage-head">
        <div>
          <h1>设置</h1>
          <p className="hint">通知与运行环境状态集中查看；密钥仅在服务器环境变量配置，不在此录入。</p>
        </div>
        <div className="head-meta">
          <span className={`dot ${error ? "err" : loading ? "busy" : "live"}`} />
          {loading ? <Spinner size={14} className="head-meta-spinner" /> : null}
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
              <Badge
                ok={!!data?.llm_ready}
                okText="就绪"
                badText="未就绪"
              />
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
          </section>

          <p className="disclaimer" style={{ padding: "4px 2px" }}>
            研究信号 ≠ 投资建议。改环境变量后需重启 API 服务才会反映到本页。
          </p>
        </div>
      )}
    </>
  );
}
