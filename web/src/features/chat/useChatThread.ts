import { useCallback, useEffect, useRef, useState } from "react";
import { api, apiUrl } from "@/api/client";
import { readSseStream } from "@/api/sse";
import { appendStream, replaySteps, upsertStep } from "./processSteps";
import type {
  AssistantMessage,
  ChatResult,
  ChatStatusKind,
  PendingImage,
  SignalCard,
  ThreadMessage,
} from "./types";

function uid(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

type Opts = {
  conversationId: string;
  onConversationId: (id: string) => void;
  runMode: string;
  onComplete?: (result: ChatResult) => void;
};

export function useChatThread({
  conversationId,
  onConversationId,
  runMode,
  onComplete,
}: Opts) {
  const [messages, setMessages] = useState<ThreadMessage[]>([]);
  const [opening, setOpening] = useState(() => conversationId !== "");
  const [threadError, setThreadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [statusKind, setStatusKind] = useState<ChatStatusKind>("live");
  const [statusText, setStatusText] = useState("已连接");
  const [pendingImages, setPendingImages] = useState<PendingImage[]>([]);
  const [lastQuery, setLastQuery] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const liveIdRef = useRef<string | null>(null);
  const timerRef = useRef<number | null>(null);
  const suppressRestoreRef = useRef(false);
  const openGen = useRef(0);
  const [visibleFor, setVisibleFor] = useState(conversationId);
  const onCompleteRef = useRef(onComplete);
  onCompleteRef.current = onComplete;

  const setConversationFromStream = useCallback(
    (id: string) => {
      if (!id) return;
      suppressRestoreRef.current = true;
      onConversationId(id);
    },
    [onConversationId]
  );

  const patchAssistant = useCallback((id: string, patch: Partial<AssistantMessage>) => {
    setMessages((prev) =>
      prev.map((m) => (m.role === "assistant" && m.id === id ? { ...m, ...patch } : m))
    );
  }, []);

  const clearTimer = useCallback(() => {
    if (timerRef.current != null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const restore = useCallback(
    async (cid: string, gen: number) => {
      if (!cid) {
        if (openGen.current === gen) {
          setOpening(false);
          setThreadError("");
          setMessages([]);
        }
        return;
      }
      setOpening(true);
      setThreadError("");
      setStatusKind("live");
      setStatusText("正在打开会话…");
      const openedAt = Date.now();
      try {
        const data = await api<{
          messages: {
            role: string;
            content?: string;
            run_id?: string;
            attachments?: {
              name: string;
              title?: string;
              kind?: string;
              mime?: string;
              source?: string;
            }[];
          }[];
        }>(`/api/conversations/${encodeURIComponent(cid)}/messages`);
        const msgs = data.messages || [];
        const savedSignals = new Map<string, Record<string, SignalCard & { run_id?: string }>>();
        const signalsForRun = async (
          runId: string,
          lanes: AssistantMessage["lanes"],
          asOf?: string
        ) => {
          if (!lanes.length || !asOf) return {};
          let packed = savedSignals.get(asOf);
          if (!packed) {
            try {
              const data = await api<{ signals?: Record<string, SignalCard & { run_id?: string }> }>(
                `/api/signals?as_of=${encodeURIComponent(asOf)}`
              );
              packed = data.signals || {};
            } catch {
              packed = {};
            }
            savedSignals.set(asOf, packed);
          }
          const cards: AssistantMessage["cards"] = {};
          for (const lane of lanes) {
            const card = packed[lane.code];
            if (card && card.run_id === runId) cards[lane.code] = card;
          }
          return cards;
        };
        const built: ThreadMessage[] = await Promise.all(
          msgs.map(async (m) => {
            if (m.role === "user") {
              const attachments = (m.attachments || [])
                .filter((a) => a && a.name)
                .map((a) => ({
                  name: a.name,
                  title: a.title,
                  kind: a.kind || "image",
                  mime: a.mime,
                  source: a.source,
                }));
              return {
                id: uid("u"),
                role: "user" as const,
                content: m.content || "",
                attachments: attachments.length ? attachments : undefined,
              };
            }
            const id = uid("a");
            let steps: AssistantMessage["steps"] = [];
            let lanes: AssistantMessage["lanes"] = [];
            let cards: AssistantMessage["cards"] = {};
            let elapsedLabel = "";
            if (m.run_id) {
              try {
                const run = await api<{
                  steps?: unknown[];
                  meta?: { elapsed_s?: number | string; as_of?: string };
                }>(`/api/runs/${encodeURIComponent(m.run_id)}`);
                const replayed = replaySteps(run.steps || []);
                steps = replayed.steps;
                lanes = replayed.lanes;
                cards = Object.keys(replayed.cards).length
                  ? replayed.cards
                  : await signalsForRun(m.run_id, replayed.lanes, run.meta?.as_of);
                if (run.meta?.elapsed_s != null) {
                  elapsedLabel = `耗时 ${run.meta.elapsed_s}s`;
                }
              } catch {
                /* ignore */
              }
            }
            return {
              id,
              role: "assistant" as const,
              runId: m.run_id,
              live: false,
              steps,
              lanes,
              cards,
              stepsOpen: false,
              elapsedLabel,
              bodyText: "",
              conclusion: m.content || "",
              errorText: "",
              result: null,
              showCancel: false,
            };
          })
        );
        const remain = 280 - (Date.now() - openedAt);
        if (remain > 0) await new Promise((resolve) => window.setTimeout(resolve, remain));
        if (openGen.current !== gen) return;
        setMessages(built);
        setThreadError("");
        setStatusKind("live");
        setStatusText("已连接");
      } catch {
        if (openGen.current !== gen) return;
        setMessages([]);
        setThreadError("会话没有打开，请重试");
        setStatusKind("err");
        setStatusText("打开失败");
      } finally {
        if (openGen.current === gen) setOpening(false);
      }
    },
    []
  );

  if (visibleFor !== conversationId) {
    setVisibleFor(conversationId);
    if (suppressRestoreRef.current) {
      setOpening(false);
      setThreadError("");
    } else {
      setOpening(!!conversationId);
      setThreadError("");
      setMessages([]);
    }
  }

  useEffect(() => {
    if (suppressRestoreRef.current) {
      suppressRestoreRef.current = false;
      return;
    }
    const gen = ++openGen.current;
    void restore(conversationId, gen);
  }, [conversationId, restore]);

  const cancelChat = useCallback(async () => {
    abortRef.current?.abort();
    setStatusKind("live");
    setStatusText("已取消");
    if (conversationId) {
      try {
        await api("/api/chat/cancel", {
          method: "POST",
          body: JSON.stringify({ conversation_id: conversationId }),
        });
      } catch {
        /* ignore */
      }
    }
  }, [conversationId]);

  const sendMessage = useCallback(
    async (text: string, opts: { verify?: boolean; skipUserBubble?: boolean } = {}) => {
      const message = (text || "").trim();
      const images = pendingImages.slice(0, 3);
      if ((!message && !images.length) || busy) return;
      openGen.current += 1;
      setOpening(false);
      setThreadError("");
      setLastQuery(message);
      const userMsgId = uid("u");
      if (!opts.skipUserBubble) {
        const attachments = images.map((img, i) => ({
          name: img.name || `upload-${i + 1}`,
          title: img.name || `上传图片 ${i + 1}`,
          kind: "image",
          mime: img.mime,
          source: "web",
          preview_url: img.data_url,
        }));
        setMessages((prev) => [
          ...prev,
          {
            id: userMsgId,
            role: "user",
            content: message || `（附图 ×${images.length}）`,
            attachments: attachments.length ? attachments : undefined,
          },
        ]);
      }
      setPendingImages([]);
      setBusy(true);
      setStatusKind("busy");
      setStatusText("研究执行中…");

      const assistantId = uid("a");
      liveIdRef.current = assistantId;
      const t0 = Date.now();
      setMessages((prev) => [
        ...prev,
        {
          id: assistantId,
          role: "assistant",
          live: true,
          steps: [],
          lanes: [],
          cards: {},
          stepsOpen: true,
          elapsedLabel: "计时中…",
          bodyText: "正在执行…",
          conclusion: "",
          errorText: "",
          result: null,
          showCancel: true,
        },
      ]);
      clearTimer();
      timerRef.current = window.setInterval(() => {
        const sec = ((Date.now() - t0) / 1000).toFixed(1);
        patchAssistant(assistantId, { elapsedLabel: `已用 ${sec}s` });
      }, 200);

      const abort = new AbortController();
      abortRef.current = abort;
      let firstTokenMs: number | null = null;
      const box: {
        result: ChatResult | null;
        failed: { message?: string; step?: string } | null;
      } = { result: null, failed: null };

      try {
        const body: Record<string, unknown> = {
          message,
          mode: runMode,
          verify: !!opts.verify,
          async: false,
        };
        if (images.length) {
          body.images = images.map((img) => ({
            data_url: img.data_url,
            name: img.name,
          }));
        }
        if (conversationId) body.conversation_id = conversationId;

        const resp = await fetch(apiUrl("/api/chat/stream"), {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "text/event-stream",
          },
          body: JSON.stringify(body),
          credentials: "include",
          signal: abort.signal,
        });
        if (resp.status === 401) throw new Error("未登录");
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);

        const llmBuf: Record<string, unknown>[] = [];
        let llmFrame = 0;
        const flushLlm = () => {
          llmFrame = 0;
          const batch = llmBuf.splice(0);
          if (!batch.length) return;
          setMessages((prev) =>
            prev.map((m) => {
              if (m.role !== "assistant" || m.id !== assistantId) return m;
              let steps = m.steps;
              for (const item of batch) steps = appendStream(steps, item);
              return { ...m, steps };
            })
          );
        };
        await readSseStream(
          resp,
          (ev, raw) => {
            const payload = raw as ChatResult & {
              conversation_id?: string;
              message?: string;
              step?: string;
              label?: string;
              status?: string;
              summary?: string;
              detail?: string;
              type?: string;
              stream_type?: string;
              text?: string;
              elapsed_ms?: number;
              code?: string;
              card?: AssistantMessage["cards"][string];
              data?: { lanes?: AssistantMessage["lanes"] };
            };
            if (payload.conversation_id) {
              setConversationFromStream(payload.conversation_id);
            }
            if (ev === "step") {
              if (firstTokenMs == null) firstTokenMs = Date.now() - t0;
              const lanes = payload.step === "plan" ? payload.data?.lanes : undefined;
              setMessages((prev) =>
                prev.map((m) =>
                  m.role === "assistant" && m.id === assistantId
                    ? {
                        ...m,
                        steps: upsertStep(m.steps, payload),
                        lanes: lanes?.length ? lanes : m.lanes,
                      }
                    : m
                )
              );
            } else if (ev === "llm") {
              if (firstTokenMs == null) firstTokenMs = Date.now() - t0;
              llmBuf.push(payload);
              if (!llmFrame) llmFrame = window.requestAnimationFrame(flushLlm);
            } else if (ev === "card" && payload.card && payload.code) {
              const code = payload.code;
              const card = payload.card;
              setMessages((prev) =>
                prev.map((m) =>
                  m.role === "assistant" && m.id === assistantId
                    ? { ...m, cards: { ...m.cards, [code]: card } }
                    : m
                )
              );
            } else if (ev === "result") {
              box.result = payload;
            } else if (ev === "error") {
              box.failed = payload;
              setMessages((prev) =>
                prev.map((m) =>
                  m.role === "assistant" && m.id === assistantId
                    ? {
                        ...m,
                        steps: upsertStep(m.steps, {
                          step: payload.step || "error",
                          label: "失败",
                          status: "failed",
                          summary: payload.message || "错误",
                        }),
                      }
                    : m
                )
              );
            }
          },
          abort.signal
        );
        if (llmFrame) window.cancelAnimationFrame(llmFrame);
        flushLlm();

        clearTimer();
        const wall = ((Date.now() - t0) / 1000).toFixed(1);
        if (box.failed && !box.result) {
          const cancelled =
            box.failed.step === "cancelled" ||
            /取消|cancel/i.test(box.failed.message || "");
          if (cancelled) {
            patchAssistant(assistantId, {
              live: false,
              showCancel: false,
              stepsOpen: false,
              elapsedLabel: `耗时 ${wall}s`,
              bodyText: "已取消。",
              steps: upsertStep([], {
                step: "cancelled",
                label: "已取消",
                status: "failed",
                summary: "用户取消",
              }),
            });
            setStatusKind("live");
            setStatusText("已取消");
          } else {
            patchAssistant(assistantId, {
              live: false,
              showCancel: false,
              stepsOpen: false,
              elapsedLabel: `耗时 ${wall}s`,
              bodyText: "",
              errorText: `执行失败${box.failed.step ? `（步骤 ${box.failed.step}）` : ""}：${
                box.failed.message || ""
              }`,
            });
            setStatusKind("err");
            setStatusText("出错");
          }
        } else if (box.result) {
          const result = box.result;
          if (firstTokenMs != null) result.first_token_ms = firstTokenMs;
          result.wall_s = wall;
          if (result.conversation_id) setConversationFromStream(result.conversation_id);
          if (result.attachments?.length) {
            setMessages((prev) =>
              prev.map((m) => {
                if (m.role !== "user" || m.id !== userMsgId) return m;
                return {
                  ...m,
                  attachments: result.attachments!.map((a) => ({
                    name: a.name,
                    title: a.title || a.name,
                    kind: a.kind || "image",
                    mime: a.mime,
                    source: a.source || "web",
                  })),
                };
              })
            );
          }
          patchAssistant(assistantId, {
            live: false,
            showCancel: false,
            stepsOpen: false,
            elapsedLabel: `耗时 ${result.elapsed_s ?? wall}s`,
            bodyText: "",
            conclusion: result.assistant_text || "已完成。",
            result,
            runId: result.run_id,
          });
          setStatusKind("live");
          setStatusText(
            `完成 · 首事件 ${
              firstTokenMs != null ? (firstTokenMs / 1000).toFixed(1) : "—"
            }s · 总 ${result.elapsed_s ?? wall}s`
          );
          onCompleteRef.current?.(result);
        }
      } catch (e) {
        clearTimer();
        const wall = ((Date.now() - t0) / 1000).toFixed(1);
        if (e instanceof DOMException && e.name === "AbortError") {
          patchAssistant(assistantId, {
            live: false,
            showCancel: false,
            elapsedLabel: `耗时 ${wall}s`,
            bodyText: "已取消。",
            steps: upsertStep([], {
              step: "cancelled",
              label: "已取消",
              status: "failed",
              summary: "用户取消",
            }),
          });
          setStatusKind("live");
          setStatusText("已取消");
        } else {
          const msg = e instanceof Error ? e.message : String(e);
          patchAssistant(assistantId, {
            live: false,
            showCancel: false,
            elapsedLabel: `耗时 ${wall}s`,
            bodyText: "",
            errorText: `执行失败：${msg}`,
            steps: upsertStep([], {
              step: "error",
              label: "失败",
              status: "failed",
              summary: msg,
            }),
          });
          setStatusKind("err");
          setStatusText("出错");
        }
      } finally {
        setBusy(false);
        abortRef.current = null;
        liveIdRef.current = null;
        clearTimer();
      }
    },
    [
      busy,
      clearTimer,
      conversationId,
      patchAssistant,
      pendingImages,
      runMode,
      setConversationFromStream,
    ]
  );

  const newConversation = useCallback(() => {
    abortRef.current?.abort();
    openGen.current += 1;
    setOpening(false);
    setThreadError("");
    setMessages([]);
    setPendingImages([]);
    onConversationId("");
    localStorage.removeItem("luckycat.conversation_id");
    setStatusKind("live");
    setStatusText("已连接");
  }, [onConversationId]);

  const toggleSteps = useCallback((id: string, open: boolean) => {
    patchAssistant(id, { stepsOpen: open });
  }, [patchAssistant]);

  const retryOpen = useCallback(() => {
    const gen = ++openGen.current;
    setOpening(!!conversationId);
    setThreadError("");
    setMessages([]);
    void restore(conversationId, gen);
  }, [conversationId, restore]);

  return {
    messages,
    opening,
    threadError,
    retryOpen,
    busy,
    statusKind,
    statusText,
    pendingImages,
    setPendingImages,
    lastQuery,
    sendMessage,
    cancelChat,
    newConversation,
    restore,
    toggleSteps,
  };
}
