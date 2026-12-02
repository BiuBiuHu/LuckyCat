import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
import type { ConversationNode } from "@/features/files/types";

export function useConversations(refreshKey = 0) {
  const [conversations, setConversations] = useState<ConversationNode[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async (opts?: { silent?: boolean }) => {
    const silent = !!opts?.silent;
    if (!silent) setLoading(true);
    try {
      setError("");
      const data = await api<{ conversations: ConversationNode[] }>(
        "/api/conversations?limit=80"
      );
      setConversations(data.conversations || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    // refreshKey 变化时静默刷新，避免文件夹折叠/文件栏更新时会话列表闪 loading
    void refresh(refreshKey ? { silent: true } : undefined);
  }, [refresh, refreshKey]);

  return { conversations, error, loading, refresh };
}
