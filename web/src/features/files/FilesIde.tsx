import { useCallback, useEffect, useMemo, useState } from "react";
import Editor from "@monaco-editor/react";
import { FileCode2, FileJson, FileText, X } from "lucide-react";
import { api, apiText, apiUrl } from "@/api/client";
import { FileTree, type TreeOpenTarget } from "./FileTree";
import { MarkdownViewer } from "./MarkdownViewer";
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

function isMarkdownName(name?: string): boolean {
  return !!name && (/\.md$/i.test(name) || name.toLowerCase() === "summary.md");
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

  const onTreeOpen = useCallback(
    async (target: TreeOpenTarget) => {
      setSelectedId(target.id);
      if (openTabs.some((t) => t.id === target.id)) {
        setActiveTabId(target.id);
        return;
      }
      const file = target.file;
      const name = file.name;
      const title = file.title || name;
      const nameHint =
        file.kind === "md" && !/\.md$/i.test(name) ? `${name}.md` : name;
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
        openTextTab({ id: target.id, title, kind: "text", nameHint, text: body });
        return;
      }
      const text = await apiText(
        `/api/runs/${encodeURIComponent(target.rid)}/files/${encodeURIComponent(name)}`
      );
      openTextTab({ id: target.id, title, kind: "text", nameHint, text });
    },
    [openImageTab, openTabs, openTextTab]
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
            ) : activeTab?.kind === "text" && isMarkdownName(activeTab.nameHint) ? (
              <div className="editor-host">
                <MarkdownViewer text={activeTab.text} title={activeTab.title} />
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
