import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
import { WhyPanel } from "@/features/holdings/WhyPanel";
import type { HoldingRow } from "@/features/holdings/types";
import { FilesIde } from "@/features/files/FilesIde";
import type { OpenTab } from "@/features/files/types";
import { Shell, type AppView } from "@/layouts/Shell";
import { ChatView } from "@/views/ChatView";
import { DailyView } from "@/views/DailyView";
import { HoldingsView } from "@/views/HoldingsView";

function readView(): AppView {
  try {
    const v = new URL(location.href).searchParams.get("view");
    if (v === "chat" || v === "daily" || v === "holdings") return v;
  } catch {
    /* ignore */
  }
  return "holdings";
}

export default function App() {
  const [view, setView] = useState<AppView>(readView);
  const [conversationId, setConversationId] = useState(
    () => localStorage.getItem("luckycat.conversation_id") || ""
  );
  const [statusLines, setStatusLines] = useState<string[]>(["检测中…"]);
  const [runMode, setRunMode] = useState("dry_run");
  const [filesRefreshKey, setFilesRefreshKey] = useState(0);
  const [clearTabsKey, setClearTabsKey] = useState(0);
  const [openRequest, setOpenRequest] = useState<OpenTab | null>(null);
  const [whyRow, setWhyRow] = useState<HoldingRow | null>(null);
  const [whyIdx, setWhyIdx] = useState<number | null>(null);
  const [pendingChat, setPendingChat] = useState<{
    q: string;
    verify?: boolean;
  } | null>(null);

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
      .catch(() => setStatusLines(["API 未连通（开发时请起 FastAPI 或配代理）"]));
  }, []);

  const onConversationId = useCallback((id: string) => setConversationId(id), []);
  const onFilesRefresh = useCallback(() => setFilesRefreshKey((k) => k + 1), []);
  const onClearFileTabs = useCallback(() => setClearTabsKey((k) => k + 1), []);
  const onOpenFileTab = useCallback((tab: OpenTab) => setOpenRequest(tab), []);
  const onOpenRequestHandled = useCallback(() => setOpenRequest(null), []);

  const goChatWith = useCallback((q: string, verify = false) => {
    setPendingChat({ q, verify });
    setView("chat");
  }, []);

  let main = (
    <HoldingsView
      runMode={runMode}
      selectedIdx={whyIdx}
      onSelectRow={(row, idx) => {
        setWhyRow(row);
        setWhyIdx(idx);
      }}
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
      />
    );
  } else if (view === "daily") {
    main = <DailyView runMode={runMode} />;
  }

  const side =
    view === "chat" ? (
      <FilesIde
        conversationId={conversationId}
        refreshKey={filesRefreshKey}
        openRequest={openRequest}
        onOpenRequestHandled={onOpenRequestHandled}
        clearTabsKey={clearTabsKey}
      />
    ) : view === "holdings" ? (
      <WhyPanel
        row={whyRow}
        onAsk={(q) => goChatWith(q, false)}
        onVerify={(q) => goChatWith(q, true)}
      />
    ) : (
      <div style={{ padding: 14 }}>
        <div className="empty">日更侧栏 · 详情见主区卡片</div>
      </div>
    );

  return (
    <Shell
      view={view}
      onViewChange={(v) => {
        setView(v);
        if (v !== "holdings") {
          /* keep why selection for return */
        }
      }}
      statusLines={statusLines}
      main={main}
      side={side}
    />
  );
}
