import { useCallback, useEffect, useState } from "react";
import { api } from "@/api/client";
import type { ConversationNode } from "@/features/files/types";

export function useConversations(refreshKey = 0) {
  const [conversations, setConversations] = useState<ConversationNode[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setError("");
      const data = await api<{ conversations: ConversationNode[] }>(
        "/api/conversations?limit=80"
      );
      setConversations(data.conversations || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh, refreshKey]);

  return { conversations, error, loading, refresh };
}
