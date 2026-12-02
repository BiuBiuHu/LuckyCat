import { useEffect, useState } from "react";

const STORAGE_KEY = "luckycat.conversation_id";

type Props = {
  conversationId: string;
  onConversationId: (id: string) => void;
};

export function ChatView({ conversationId, onConversationId }: Props) {
  const [draft, setDraft] = useState("");

  useEffect(() => {
    if (!conversationId) {
      const saved = localStorage.getItem(STORAGE_KEY) || "";
      if (saved) onConversationId(saved);
    }
  }, [conversationId, onConversationId]);

  return (
    <div className="chat-harness">
      <aside className="session-pane" aria-label="会话列表">
        <div className="panel-title">会话</div>
        <div className="empty">
          M4 将迁入会话列表。当前 conversation_id：
          <br />
          <code>{conversationId || "（空）"}</code>
        </div>
        <button
          type="button"
          className="ghost"
          onClick={() => {
            onConversationId("");
            localStorage.removeItem(STORAGE_KEY);
          }}
        >
          新对话
        </button>
      </aside>
      <main className="chat-main" aria-label="主对话">
        <div className="panel-title">主对话</div>
        <div className="empty">
          气泡 + SSE（<code>/api/chat/stream</code>）在 M4 迁入。右侧已接开源文件 IDE 雏形。
        </div>
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="脚手架：输入框占位，暂不发送"
          rows={3}
          style={{
            width: "100%",
            marginTop: 12,
            borderRadius: 12,
            border: "1px solid var(--line)",
            padding: 10,
            resize: "vertical",
          }}
        />
      </main>
    </div>
  );
}
