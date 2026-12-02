import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
import { FilesIde } from "@/features/files/FilesIde";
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

  useEffect(() => {
    const url = new URL(location.href);
    if (view === "holdings") url.searchParams.delete("view");
    else url.searchParams.set("view", view);
    history.replaceState({}, "", url);
  }, [view]);

  useEffect(() => {
    if (conversationId) localStorage.setItem("luckycat.conversation_id", conversationId);
  }, [conversationId]);

  useEffect(() => {
    api<{
      llm_model?: string;
      mode?: string;
      feishu_configured?: boolean;
      wechat_configured?: boolean;
    }>("/api/status")
      .then((s) => {
        setStatusLines([
          `llm: ${s.llm_model || "—"}`,
          `mode: ${s.mode || "—"}`,
          `飞书 ${s.feishu_configured ? "已配置" : "未配置"} · 微信 ${
            s.wechat_configured ? "已配置" : "未配置"
          }`,
        ]);
      })
      .catch(() => setStatusLines(["API 未连通（开发时请起 FastAPI 或配代理）"]));
  }, []);

  const onConversationId = useCallback((id: string) => setConversationId(id), []);

  let main = <HoldingsView />;
  if (view === "chat") {
    main = (
      <ChatView conversationId={conversationId} onConversationId={onConversationId} />
    );
  } else if (view === "daily") {
    main = <DailyView />;
  }

  const side =
    view === "chat" ? (
      <FilesIde conversationId={conversationId} />
    ) : view === "holdings" ? (
      <div style={{ padding: 14 }}>
        <h2 style={{ margin: "0 0 8px", fontSize: "0.95rem" }}>为什么这么判断</h2>
        <div className="empty">点持仓行的「为何」查看 FACT、推理与失效条件。（M5）</div>
      </div>
    ) : (
      <div style={{ padding: 14 }}>
        <div className="empty">日更侧栏占位</div>
      </div>
    );

  return (
    <Shell
      view={view}
      onViewChange={setView}
      statusLines={statusLines}
      main={main}
      side={side}
    />
  );
}
