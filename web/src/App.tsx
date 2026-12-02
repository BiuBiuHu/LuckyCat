import { useCallback, useEffect, useState } from "react";
import { api, AuthRequiredError } from "@/api/client";
import { FilesIde } from "@/features/files/FilesIde";
import type { OpenTab } from "@/features/files/types";
import { Shell, type AppView } from "@/layouts/Shell";
import { ChatView } from "@/views/ChatView";
import { DailyView } from "@/views/DailyView";
import { FollowView } from "@/views/FollowView";
import { HoldingsView } from "@/views/HoldingsView";
import { LoginView } from "@/views/LoginView";
import { WatchView } from "@/views/WatchView";

function readView(): AppView {
  try {
    const v = new URL(location.href).searchParams.get("view");
    if (
      v === "chat" ||
      v === "daily" ||
      v === "holdings" ||
      v === "follow" ||
      v === "watch"
    ) {
      return v;
    }
  } catch {
    /* ignore */
  }
  return "holdings";
}

type AuthState =
  | { status: "loading" }
  | { status: "guest"; authRequired: boolean }
  | { status: "in"; username: string; authRequired: boolean };

export default function App() {
  const [auth, setAuth] = useState<AuthState>({ status: "loading" });
  const [view, setView] = useState<AppView>(readView);
  const [conversationId, setConversationId] = useState(
    () => localStorage.getItem("luckycat.conversation_id") || ""
  );
  const [statusLines, setStatusLines] = useState<string[]>(["检测中…"]);
  const [runMode, setRunMode] = useState("dry_run");
  const [filesRefreshKey, setFilesRefreshKey] = useState(0);
  const [clearTabsKey, setClearTabsKey] = useState(0);
  const [openRequest, setOpenRequest] = useState<OpenTab | null>(null);
  const [pendingChat, setPendingChat] = useState<{
    q: string;
    verify?: boolean;
  } | null>(null);
  const [filesPanelOpen, setFilesPanelOpen] = useState(() => {
    try {
      return localStorage.getItem("luckycat.files-panel-open") !== "0";
    } catch {
      return true;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem("luckycat.files-panel-open", filesPanelOpen ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [filesPanelOpen]);

  const refreshAuth = useCallback(async () => {
    try {
      const me = await api<{
        authenticated: boolean;
        username?: string | null;
        auth_required?: boolean;
      }>("/api/auth/me");
      if (me.authenticated) {
        setAuth({
          status: "in",
          username: me.username || "user",
          authRequired: !!me.auth_required,
        });
      } else {
        setAuth({ status: "guest", authRequired: me.auth_required !== false });
      }
    } catch (e) {
      if (e instanceof AuthRequiredError) {
        setAuth({ status: "guest", authRequired: true });
      } else {
        setAuth({ status: "guest", authRequired: true });
      }
    }
  }, []);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  useEffect(() => {
    const url = new URL(location.href);
    if (view === "holdings") url.searchParams.delete("view");
    else url.searchParams.set("view", view);
    history.replaceState({}, "", url);
  }, [view]);

  useEffect(() => {
    if (conversationId) localStorage.setItem("luckycat.conversation_id", conversationId);
    else localStorage.removeItem("luckycat.conversation_id");
  }, [conversationId]);

  useEffect(() => {
    if (auth.status !== "in") return;
    api<{
      llm_model?: string;
      default_mode?: string;
      feishu_configured?: boolean;
      wechat_configured?: boolean;
      release_window?: {
        trading_day_count?: number;
        target_trading_days?: number;
        complete?: boolean;
      };
    }>("/api/status")
      .then((s) => {
        setRunMode(s.default_mode || "dry_run");
        const win = s.release_window || {};
        const c = win.trading_day_count || 0;
        const t = win.target_trading_days || 3;
        setStatusLines([
          `llm: ${s.llm_model || "—"}`,
          `mode: ${s.default_mode || "—"}`,
          `飞书 ${s.feishu_configured ? "已配置" : "未配置"} · 微信 ${
            s.wechat_configured ? "已配置" : "未配置"
          }`,
          win.complete ? `观察窗口已完成 ${c}/${t}` : `观察窗口 ${c}/${t} 交易日`,
        ]);
      })
      .catch((e) => {
        if (e instanceof AuthRequiredError) {
          setAuth({ status: "guest", authRequired: true });
          return;
        }
        setStatusLines(["API 未连通（开发时请起 FastAPI 或配代理）"]);
      });
  }, [auth.status]);

  const onConversationId = useCallback((id: string) => setConversationId(id), []);
  const onFilesRefresh = useCallback(() => setFilesRefreshKey((k) => k + 1), []);
  const onClearFileTabs = useCallback(() => setClearTabsKey((k) => k + 1), []);
  const onOpenFileTab = useCallback((tab: OpenTab) => setOpenRequest(tab), []);
  const onOpenRequestHandled = useCallback(() => setOpenRequest(null), []);

  const goChatWith = useCallback((q: string, verify = false) => {
    setPendingChat({ q, verify });
    setView("chat");
  }, []);

  const logout = useCallback(async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      /* ignore */
    }
    setAuth({ status: "guest", authRequired: true });
  }, []);

  if (auth.status === "loading") {
    return (
      <div className="login-page">
        <div className="login-card">
          <p className="hint" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span className="dot busy" />
            检查登录状态…
          </p>
        </div>
      </div>
    );
  }

  if (auth.status === "guest" && auth.authRequired) {
    return (
      <LoginView
        onLoggedIn={(username) =>
          setAuth({ status: "in", username, authRequired: true })
        }
      />
    );
  }

  let main = (
    <HoldingsView
      runMode={runMode}
      onAsk={(q) => goChatWith(q, false)}
      onVerify={(q) => goChatWith(q, true)}
    />
  );
  if (view === "chat") {
    main = (
      <ChatView
        conversationId={conversationId}
        onConversationId={onConversationId}
        runMode={runMode}
        filesRefreshKey={filesRefreshKey}
        onFilesRefresh={onFilesRefresh}
        onOpenFileTab={onOpenFileTab}
        onClearFileTabs={onClearFileTabs}
        onGoDaily={() => setView("daily")}
        pendingChat={pendingChat}
        onPendingChatHandled={() => setPendingChat(null)}
        filesPanelOpen={filesPanelOpen}
        onOpenFilesPanel={() => setFilesPanelOpen(true)}
      />
    );
  } else if (view === "follow") {
    main = <FollowView />;
  } else if (view === "watch") {
    main = <WatchView onAsk={(q) => goChatWith(q, false)} />;
  } else if (view === "daily") {
    main = <DailyView runMode={runMode} />;
  }

  const side =
    view === "chat" && filesPanelOpen ? (
      <FilesIde
        conversationId={conversationId}
        refreshKey={filesRefreshKey}
        openRequest={openRequest}
        onOpenRequestHandled={onOpenRequestHandled}
        clearTabsKey={clearTabsKey}
        onClose={() => setFilesPanelOpen(false)}
      />
    ) : null;

  const lines =
    auth.status === "in"
      ? [`用户: ${auth.username}`, ...statusLines]
      : statusLines;

  return (
    <Shell
      view={view}
      onViewChange={setView}
      statusLines={lines}
      onLogout={auth.status === "in" && auth.authRequired ? () => void logout() : undefined}
      main={main}
      side={side}
    />
  );
}
