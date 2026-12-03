import { useCallback, useEffect, useState } from "react";
import { api, AuthRequiredError } from "@/api/client";
import { FilesIde } from "@/features/files/FilesIde";
import type { OpenTab } from "@/features/files/types";
import { Shell, type AppView } from "@/layouts/Shell";
import { ChatView } from "@/views/ChatView";
import { DailyView } from "@/views/DailyView";
import { FollowView } from "@/views/FollowView";
import { HoldingsView } from "@/views/HoldingsView";
import { LoginView, type AuthMethods } from "@/views/LoginView";
import { SettingsView } from "@/views/SettingsView";
import { WatchView } from "@/views/WatchView";

function readView(): AppView {
  try {
    const v = new URL(location.href).searchParams.get("view");
    if (
      v === "chat" ||
      v === "daily" ||
      v === "holdings" ||
      v === "follow" ||
      v === "watch" ||
      v === "settings"
    ) {
      return v;
    }
  } catch {
    /* ignore */
  }
  return "holdings";
}

const NO_METHODS: AuthMethods = { email: false, password: true };
const LAST_USER_KEY = "luckycat.user";

type AuthState =
  | { status: "loading" }
  | { status: "guest"; authRequired: boolean; methods: AuthMethods }
  | {
      status: "in";
      username: string;
      role: string;
      authRequired: boolean;
      methods: AuthMethods;
    };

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
        email?: string | null;
        role?: string | null;
        auth_required?: boolean;
        methods?: AuthMethods;
      }>("/api/auth/me");
      const methods = me.methods || NO_METHODS;
      if (me.authenticated) {
        setAuth({
          status: "in",
          username: me.email || me.username || "user",
          role: me.role || "owner",
          authRequired: !!me.auth_required,
          methods,
        });
      } else {
        setAuth({ status: "guest", authRequired: me.auth_required !== false, methods });
      }
    } catch {
      setAuth((prev) => ({
        status: "guest",
        authRequired: true,
        methods: prev.status === "loading" ? NO_METHODS : prev.methods,
      }));
    }
  }, []);

  // 同一个浏览器换了账号：上一个人的当前会话指针不带过来
  useEffect(() => {
    if (auth.status !== "in") return;
    try {
      const last = localStorage.getItem(LAST_USER_KEY);
      if (last && last !== auth.username) setConversationId("");
      localStorage.setItem(LAST_USER_KEY, auth.username);
    } catch {
      /* ignore */
    }
  }, [auth]);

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
        // 飞书/微信配置态不进侧栏，统一在「设置」页
        setStatusLines([
          `mode: ${s.default_mode || "—"}`,
          win.complete ? `观察窗口已完成 ${c}/${t}` : `观察窗口 ${c}/${t} 交易日`,
        ]);
      })
      .catch((e) => {
        if (e instanceof AuthRequiredError) {
          void refreshAuth();
          return;
        }
        setStatusLines(["API 未连通（开发时请起 FastAPI 或配代理）"]);
      });
  }, [auth.status, refreshAuth]);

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
    setConversationId("");
    await refreshAuth();
  }, [refreshAuth]);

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
        methods={auth.methods}
        onLoggedIn={(user) =>
          setAuth({
            status: "in",
            username: user.email || user.username,
            role: user.role,
            authRequired: true,
            methods: auth.methods,
          })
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
  } else if (view === "settings") {
    main = (
      <SettingsView
        isAdmin={auth.status === "in" && auth.role === "owner"}
        emailLogin={auth.status === "in" && auth.methods.email}
      />
    );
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
      ? [`${auth.role === "owner" ? "管理员" : "用户"}: ${auth.username}`, ...statusLines]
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
