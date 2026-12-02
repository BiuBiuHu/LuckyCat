import { useCallback, useEffect, useMemo, useState } from "react";
import Editor from "@monaco-editor/react";
import { FileCode2, FileJson, FileText, X } from "lucide-react";
import { api, apiText, apiUrl } from "@/api/client";
import { FileTree, type TreeOpenTarget } from "./FileTree";
import type { ConversationNode, OpenTab } from "./types";

type Props = {
  conversationId: string;
  refreshKey?: number;
  openRequest?: OpenTab | null;
  onOpenRequestHandled?: () => void;
  clearTabsKey?: number;
};

function languageFor(name: string): string {
  const n = name.toLowerCase();
  if (n.endsWith(".json") || n.endsWith(".ndjson")) return "json";
  if (n.endsWith(".md")) return "markdown";
  if (n.endsWith(".yaml") || n.endsWith(".yml")) return "yaml";
  return "plaintext";
}

function shortId(id: string): string {
  return id.length > 12 ? `${id.slice(0, 8)}…` : id;
}

function statusLabel(st?: string): string {
  const m: Record<string, string> = {
    done: "完成",
    failed: "失败",
    cancelled: "取消",
    running: "运行中",
  };
  return m[st || ""] || st || "";
}

function upsertTab(prev: OpenTab[], tab: OpenTab): OpenTab[] {
  const i = prev.findIndex((t) => t.id === tab.id);
  if (i >= 0) {
    const next = prev.slice();
    next[i] = tab;
    return next;
  }
  return [...prev, tab];
}

function tabIcon(title: string, nameHint?: string) {
  const n = (nameHint || title || "").toLowerCase();
  if (n.endsWith(".json") || n.endsWith(".ndjson")) {
    return <FileJson size={14} strokeWidth={1.75} />;
  }
  if (n.endsWith(".md")) return <FileText size={14} strokeWidth={1.75} />;
  return <FileCode2 size={14} strokeWidth={1.75} />;
}

export function FilesIde({
  conversationId,
  refreshKey = 0,
  openRequest = null,
  onOpenRequestHandled,
  clearTabsKey = 0,
}: Props) {
  const [conversations, setConversations] = useState<ConversationNode[]>([]);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [openTabs, setOpenTabs] = useState<OpenTab[]>([]);
  const [activeTabId, setActiveTabId] = useState<string>("files");

  const focus = useMemo(
    () => conversations.find((c) => c.conversation_id === conversationId) || null,
    [conversations, conversationId]
  );

  const fileCount = useMemo(() => {
    if (!focus) return 0;
    return (
      (focus.files || []).length +
      (focus.runs || []).reduce((n, r) => n + (r.files || []).length, 0)
    );
  }, [focus]);

  const refresh = useCallback(async () => {
    try {
      setError("");
      const data = await api<{ conversations: ConversationNode[] }>(
        "/api/conversations?limit=40"
      );
      setConversations(data.conversations || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh, conversationId, refreshKey]);

  useEffect(() => {
    if (!openRequest) return;
    setOpenTabs((prev) => upsertTab(prev, openRequest));
    setActiveTabId(openRequest.id);
    setSelectedId(openRequest.id);
    onOpenRequestHandled?.();
  }, [openRequest, onOpenRequestHandled]);

  useEffect(() => {
    if (!clearTabsKey) return;
    setOpenTabs([]);
    setActiveTabId("files");
    setSelectedId("");
  }, [clearTabsKey]);

  const activeTab = openTabs.find((t) => t.id === activeTabId) || null;

  const openTextTab = useCallback((tab: Extract<OpenTab, { kind: "text" }>) => {
    setOpenTabs((prev) => upsertTab(prev, tab));
    setActiveTabId(tab.id);
    setSelectedId(tab.id);
  }, []);

  const openImageTab = useCallback((tab: Extract<OpenTab, { kind: "image" }>) => {
    setOpenTabs((prev) => upsertTab(prev, tab));
    setActiveTabId(tab.id);
    setSelectedId(tab.id);
  }, []);

  const closeTab = useCallback((id: string) => {
    setOpenTabs((prev) => {
      const next = prev.filter((t) => t.id !== id);
      setActiveTabId((cur) => {
        if (cur !== id) return cur;
        return next.length ? next[next.length - 1].id : "files";
      });
      return next;
    });
  }, []);

  const openRunSummary = useCallback(
    async (rid: string, status?: string) => {
      const tabId = `run:${rid}`;
      try {
        const data = await api<{
          meta?: Record<string, unknown>;
          steps?: {
            status?: string;
            kind?: string;
            label?: string;
            step?: string;
            detail?: string;
            summary?: string;
          }[];
        }>(`/api/runs/${encodeURIComponent(rid)}`);
        const meta = data.meta || {};
        const steps = data.steps || [];
        const lines = [
          `# Run ${rid}`,
          "",
          `- 状态：${statusLabel(String(meta.status || status || "")) || "—"}`,
          `- 意图：${String(meta.intent || "—")}`,
          `- 来源：${String(meta.source || "—")}`,
          `- 提问：${String(meta.query || "—")}`,
          `- 开始：${String(meta.started_at || "—")}`,
          `- 结束：${String(meta.finished_at || "—")}`,
          `- 耗时：${meta.elapsed_s != null ? `${meta.elapsed_s}s` : "—"}`,
          meta.error ? `- 错误：${String(meta.error)}` : "",
          "",
          `## 步骤（${steps.length}）`,
          "",
        ].filter(Boolean);
        steps.slice(-40).forEach((s) => {
          lines.push(
            `- [${s.status || s.kind || "step"}] ${s.label || s.step || ""}${
              s.detail || s.summary
                ? ` — ${String(s.detail || s.summary).slice(0, 120)}`
                : ""
            }`
          );
        });
        openTextTab({
          id: tabId,
          title: `run · ${shortId(rid)}`,
          kind: "text",
          nameHint: "summary.md",
          text: lines.join("\n"),
        });
      } catch {
        openTextTab({
          id: tabId,
          title: `run · ${shortId(rid)}`,
          kind: "text",
          nameHint: "meta.json",
          text: JSON.stringify({ run_id: rid, status }, null, 2),
        });
      }
    },
    [openTextTab]
  );

  const onTreeOpen = useCallback(
    async (target: TreeOpenTarget) => {
      setSelectedId(target.id);
      if (target.kind === "run") {
        await openRunSummary(target.rid, target.status);
        return;
      }
      if (openTabs.some((t) => t.id === target.id)) {
        setActiveTabId(target.id);
        return;
      }
      const file = target.file;
      const name = file.name;
      const title = file.title || name;
      if (target.kind === "cfile") {
        if (file.kind === "image" || /\.(png|jpe?g|gif|webp)$/i.test(name)) {
          openImageTab({
            id: target.id,
            title,
            kind: "image",
            url: apiUrl(
              `/api/conversations/${encodeURIComponent(target.cid)}/files/${encodeURIComponent(name)}`
            ),
          });
          return;
        }
        const text = await apiText(
          `/api/conversations/${encodeURIComponent(target.cid)}/files/${encodeURIComponent(name)}`
        );
        let body = text;
        if (/\.json$/i.test(name) && !/\.ndjson$/i.test(name)) {
          try {
            body = JSON.stringify(JSON.parse(text), null, 2);
          } catch {
            /* keep */
          }
        }
        openTextTab({ id: target.id, title, kind: "text", nameHint: name, text: body });
        return;
      }
      const text = await apiText(
        `/api/runs/${encodeURIComponent(target.rid)}/files/${encodeURIComponent(name)}`
      );
      openTextTab({ id: target.id, title, kind: "text", nameHint: name, text });
    },
    [openImageTab, openRunSummary, openTabs, openTextTab]
  );

  return (
    <div className="ide-shell">
      <div className="ide-tabbar" role="tablist" aria-label="文件与编辑器标签">
        <button
          type="button"
          className={`ide-tab${activeTabId === "files" ? " active" : ""}`}
          onClick={() => setActiveTabId("files")}
        >
          <span className="ide-tab-label">文件</span>
        </button>
        {openTabs.map((tab) => (
          <button
            key={tab.id}
            type="button"
            className={`ide-tab${activeTabId === tab.id ? " active" : ""}`}
            title={tab.title}
            onClick={() => setActiveTabId(tab.id)}
          >
            <span className="ide-tab-ico">
              {tab.kind === "text" ? tabIcon(tab.title, tab.nameHint) : <FileCode2 size={14} />}
            </span>
            <span className="ide-tab-label">{tab.title}</span>
            <span
              className="ide-tab-close"
              role="button"
              tabIndex={0}
              title="关闭"
              onClick={(e) => {
                e.stopPropagation();
                closeTab(tab.id);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.stopPropagation();
                  closeTab(tab.id);
                }
              }}
            >
              <X size={12} strokeWidth={2.25} />
            </span>
          </button>
        ))}
      </div>

      <div className="ide-body">
        {activeTabId === "files" ? (
          <div className="ide-panel">
            <div className="files-toolbar">
              <span>
                本对话文件 · <strong>{fileCount}</strong>
              </span>
              <button type="button" className="ghost" onClick={() => void refresh()}>
                刷新
              </button>
            </div>
            {error ? <div className="empty">{error}</div> : null}
            {!focus || fileCount === 0 ? (
              <div className="empty">本会话生成的报告与 run 产物会出现在这里。</div>
            ) : (
              <div className="tree-host">
                <FileTree focus={focus} selectedId={selectedId} onOpen={(t) => void onTreeOpen(t)} />
              </div>
            )}
          </div>
        ) : (
          <div className="ide-panel">
            {activeTab?.kind === "image" ? (
              <div className="editor-host" style={{ overflow: "auto", padding: 10 }}>
                <img
                  src={activeTab.url}
                  alt={activeTab.title}
                  style={{ maxWidth: "100%", borderRadius: 8 }}
                />
              </div>
            ) : (
              <div className="editor-host">
                <Editor
                  height="100%"
                  theme="vs"
                  language={languageFor(
                    activeTab?.kind === "text" ? activeTab.nameHint : ""
                  )}
                  value={activeTab?.kind === "text" ? activeTab.text : ""}
                  options={{
                    readOnly: true,
                    minimap: { enabled: false },
                    wordWrap: "on",
                    fontSize: 13,
                    lineNumbers: "on",
                    scrollBeyondLastLine: false,
                    renderLineHighlight: "none",
                    domReadOnly: true,
                    unicodeHighlight: {
                      ambiguousCharacters: false,
                      invisibleCharacters: false,
                    },
                  }}
                />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
