import type { ConversationNode } from "@/features/files/types";

type Props = {
  conversations: ConversationNode[];
  conversationId: string;
  onSelect: (id: string) => void;
  onNew: () => void;
};

function shortId(id: string): string {
  return id.length > 12 ? `${id.slice(0, 8)}…` : id;
}

function fileCount(c: ConversationNode): number {
  return (
    (c.files || []).length + (c.runs || []).reduce((n, r) => n + (r.files || []).length, 0)
  );
}

export function SessionList({ conversations, conversationId, onSelect, onNew }: Props) {
  return (
    <aside className="session-pane" aria-label="会话列表">
      <div className="session-pane-head">
        <strong>会话</strong>
        <button type="button" className="ghost" onClick={onNew} title="新开对话">
          新对话
        </button>
      </div>
      <div className="session-list">
        {!conversations.length ? (
          <div className="empty">暂无会话，发送一条消息开始。</div>
        ) : (
          conversations.map((c) => {
            const cid = c.conversation_id;
            return (
              <button
                key={cid}
                type="button"
                className={`session-item${cid === conversationId ? " active" : ""}`}
                onClick={() => onSelect(cid)}
              >
                <div className="t">{c.title || shortId(cid)}</div>
                <div className="m">
                  {shortId(cid)} · {fileCount(c)} 文件 ·{" "}
                  {String(c.updated_at || "").replace("T", " ").slice(0, 16)}
                </div>
              </button>
            );
          })
        )}
      </div>
    </aside>
  );
}
