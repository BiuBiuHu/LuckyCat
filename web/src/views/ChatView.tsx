import { useCallback, useEffect, useState } from "react";
import { PanelRightOpen } from "lucide-react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";
import { api } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Composer } from "@/features/chat/Composer";
import { SessionList } from "@/features/chat/SessionList";
import { Thread } from "@/features/chat/Thread";
import { useChatThread } from "@/features/chat/useChatThread";
import { useConversations } from "@/features/chat/useConversations";
import type { ChatResult } from "@/features/chat/types";
import type { OpenTab } from "@/features/files/types";

type Props = {
  conversationId: string;
  onConversationId: (id: string) => void;
  runMode: string;
  filesRefreshKey: number;
  onFilesRefresh: () => void;
  onOpenFileTab: (tab: OpenTab) => void;
  onClearFileTabs: () => void;
  onGoDaily?: () => void;
  pendingChat?: { q: string; verify?: boolean } | null;
  onPendingChatHandled?: () => void;
  filesPanelOpen?: boolean;
  onOpenFilesPanel?: () => void;
};

export function ChatView({
  conversationId,
  onConversationId,
  runMode,
  filesRefreshKey,
  onFilesRefresh,
  onOpenFileTab,
  onClearFileTabs,
  onGoDaily,
  pendingChat = null,
  onPendingChatHandled,
  filesPanelOpen = true,
  onOpenFilesPanel,
}: Props) {
  const [draft, setDraft] = useState("");
  const {
    conversations,
    loading: sessionsLoading,
    error: sessionsError,
    refresh: refreshSessions,
  } = useConversations(filesRefreshKey);
  const { defaultLayout, onLayoutChanged } = useDefaultLayout({
    id: "luckycat-chat-sessions-thread-v2",
    storage: localStorage,
  });

  const onComplete = useCallback(
    (result: ChatResult) => {
      onFilesRefresh();
      void refreshSessions();
      if (result.report?.markdown) {
        const name = result.report.filename || "report.md";
        onOpenFileTab({
          id: `report:${name}`,
          title: result.report.title || name,
          kind: "text",
          nameHint: name,
          text: result.report.markdown,
        });
      }
    },
    [onFilesRefresh, onOpenFileTab, refreshSessions]
  );

  const chat = useChatThread({
    conversationId,
    onConversationId,
    runMode,
    onComplete,
  });

  useEffect(() => {
    // 切会话只静默同步列表，勿整栏 loading（否则像「折叠重载」）
    void refreshSessions({ silent: true });
  }, [conversationId, refreshSessions]);

  useEffect(() => {
    if (!pendingChat?.q || chat.busy) return;
    const { q, verify } = pendingChat;
    onPendingChatHandled?.();
    void chat.sendMessage(q, { verify: !!verify });
    // only react to new pendingChat payloads
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingChat]);

  const selectConversation = useCallback(
    (cid: string) => {
      if (cid === conversationId) return;
      onClearFileTabs();
      onConversationId(cid);
      localStorage.setItem("luckycat.conversation_id", cid);
    },
    [conversationId, onClearFileTabs, onConversationId]
  );

  const handleNew = useCallback(() => {
    chat.newConversation();
    onClearFileTabs();
    onFilesRefresh();
  }, [chat.newConversation, onClearFileTabs, onFilesRefresh]);

  const handleSessionsChanged = useCallback(() => {
    void refreshSessions({ silent: true });
  }, [refreshSessions]);

  const handleSessionDeleted = useCallback(
    (cid: string) => {
      if (cid === conversationId) handleNew();
    },
    [conversationId, handleNew]
  );

  const handleSessionsRetry = useCallback(() => {
    void refreshSessions();
  }, [refreshSessions]);

  const openReport = (msgId: string) => {
    const msg = chat.messages.find((m) => m.id === msgId);
    if (!msg || msg.role !== "assistant" || !msg.result?.report) return;
    const report = msg.result.report;
    const name = report.filename || "report.md";
    onOpenFileTab({
      id: `report:${name}`,
      title: report.title || name,
      kind: "text",
      nameHint: name,
      text: report.markdown || "",
    });
  };

  const verify = (msgId: string) => {
    void msgId;
    const q = chat.lastQuery || "请对上一份报告做求证复核";
    void chat.sendMessage(q, { verify: true });
  };

  const runDaily = async () => {
    try {
      await api("/api/run-daily", {
        method: "POST",
        body: JSON.stringify({ mode: runMode }),
      });
      onGoDaily?.();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      window.alert(`日更失败：${msg}`);
    }
  };

  return (
    <Group
      id="luckycat-chat-sessions-thread-v2"
      orientation="horizontal"
      className="chat-harness"
      defaultLayout={defaultLayout}
      onLayoutChanged={onLayoutChanged}
    >
      <Panel id="sessions" defaultSize="300px" minSize="240px" maxSize="42%" className="shell-panel">
        <SessionList
          conversations={conversations}
          conversationId={conversationId}
          onSelect={selectConversation}
          onNew={handleNew}
          loading={sessionsLoading}
          error={sessionsError}
          onRetry={handleSessionsRetry}
          onChanged={handleSessionsChanged}
          onDeleted={handleSessionDeleted}
        />
      </Panel>
      <Separator className="panel-sep" title="拖拽调整会话列表与对话区宽度" />
      <Panel id="thread" minSize="45%" className="shell-panel">
        <div className="chat-pane">
          <header className="stage-head chat-head">
            <div>
              <h1>主对话</h1>
              <p className="hint">
                复盘 / 深研过程在此追问
                {filesPanelOpen ? "；右侧浏览本会话文件。" : "。文件栏已关闭，可随时打开。"}
              </p>
            </div>
            <div className="head-meta">
              <span className={`dot ${chat.statusKind}`} />
              <span>{chat.statusText}</span>
              {!filesPanelOpen && onOpenFilesPanel ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={onOpenFilesPanel}
                  title="打开文件栏"
                >
                  <PanelRightOpen size={14} />
                  打开文件
                </Button>
              ) : null}
            </div>
          </header>
          <div className="suggest">结合当前持仓，可先问今日哪些该卖、哪些可加仓。</div>
          <Thread
            messages={chat.messages}
            conversationId={conversationId}
            opening={chat.opening}
            threadError={chat.threadError}
            onRetryOpen={chat.retryOpen}
            onCancel={() => void chat.cancelChat()}
            onOpenReport={openReport}
            onVerify={verify}
            onToggleSteps={chat.toggleSteps}
          />
          <Composer
            busy={chat.busy}
            value={draft}
            onChange={setDraft}
            pendingImages={chat.pendingImages}
            onPendingImages={chat.setPendingImages}
            onSend={(text) => void chat.sendMessage(text)}
            onCancel={() => void chat.cancelChat()}
            onDaily={() => void runDaily()}
          />
        </div>
      </Panel>
    </Group>
  );
}
