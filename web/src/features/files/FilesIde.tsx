import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ControlledTreeEnvironment,
  Tree,
  type TreeItem,
  type TreeItemIndex,
} from "react-complex-tree";
import "react-complex-tree/lib/style-modern.css";
import Editor from "@monaco-editor/react";
import { api, apiText, apiUrl } from "@/api/client";
import type { ConversationNode, OpenTab, TreeFile } from "./types";

type Props = {
  conversationId: string;
  refreshKey?: number;
  openRequest?: OpenTab | null;
  onOpenRequestHandled?: () => void;
  clearTabsKey?: number;
};

type ItemData =
  | { type: "root" }
  | { type: "folder"; label: string }
  | { type: "cfile"; cid: string; file: TreeFile }
  | { type: "rfile"; rid: string; file: TreeFile }
  | { type: "run"; rid: string; status?: string };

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

function buildItems(focus: ConversationNode | null): Record<TreeItemIndex, TreeItem<ItemData>> {
  const items: Record<TreeItemIndex, TreeItem<ItemData>> = {
    root: { index: "root", isFolder: true, children: [], data: { type: "root" } },
  };
  if (!focus) return items;
  const cid = focus.conversation_id;
  const children: TreeItemIndex[] = [];

  (focus.files || []).forEach((f) => {
    const id = `cf:${cid}:${f.name}`;
    items[id] = {
      index: id,
      children: [],
      data: { type: "cfile", cid, file: f },
    };
    children.push(id);
  });

  const runs = focus.runs || [];
  if (runs.length) {
    const runsId = `runs:${cid}`;
    const runChildren: TreeItemIndex[] = [];
    runs.forEach((run) => {
      const rid = run.run_id;
      const runId = `run:${rid}`;
      const fileKids: TreeItemIndex[] = [];
      (run.files || []).forEach((f) => {
        const fid = `rf:${rid}:${f.name}`;
        items[fid] = {
          index: fid,
          children: [],
          data: { type: "rfile", rid, file: f },
        };
        fileKids.push(fid);
      });
      items[runId] = {
        index: runId,
        isFolder: true,
        children: fileKids,
        data: { type: "run", rid, status: run.status },
      };
      runChildren.push(runId);
    });
    items[runsId] = {
      index: runsId,
      isFolder: true,
      children: runChildren,
      data: { type: "folder", label: `runs（${runs.length}）` },
    };
    children.push(runsId);
  }

  items.root = { ...items.root, children };
  return items;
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

export function FilesIde({
  conversationId,
  refreshKey = 0,
  openRequest = null,
  onOpenRequestHandled,
  clearTabsKey = 0,
}: Props) {
  const [conversations, setConversations] = useState<ConversationNode[]>([]);
  const [error, setError] = useState("");
  const [expandedItems, setExpandedItems] = useState<TreeItemIndex[]>(["root"]);
  const [selectedItems, setSelectedItems] = useState<TreeItemIndex[]>([]);
  const [focusedItem, setFocusedItem] = useState<TreeItemIndex>();
  const [openTabs, setOpenTabs] = useState<OpenTab[]>([]);
  const [activeTabId, setActiveTabId] = useState<string>("files");

  const focus = useMemo(
    () => conversations.find((c) => c.conversation_id === conversationId) || null,
    [conversations, conversationId]
  );
  const items = useMemo(() => buildItems(focus), [focus]);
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
    if (!focus) return;
    setExpandedItems((prev) =>
      Array.from(new Set([...prev, "root", `runs:${focus.conversation_id}`]))
    );
  }, [focus]);

  useEffect(() => {
    if (!openRequest) return;
    setOpenTabs((prev) => upsertTab(prev, openRequest));
    setActiveTabId(openRequest.id);
    onOpenRequestHandled?.();
  }, [openRequest, onOpenRequestHandled]);

  useEffect(() => {
    if (!clearTabsKey) return;
    setOpenTabs([]);
    setActiveTabId("files");
  }, [clearTabsKey]);

  const activeTab = openTabs.find((t) => t.id === activeTabId) || null;

  const openTextTab = useCallback((tab: Extract<OpenTab, { kind: "text" }>) => {
    setOpenTabs((prev) => upsertTab(prev, tab));
    setActiveTabId(tab.id);
  }, []);

  const openImageTab = useCallback((tab: Extract<OpenTab, { kind: "image" }>) => {
    setOpenTabs((prev) => upsertTab(prev, tab));
    setActiveTabId(tab.id);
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
          steps?: { status?: string; kind?: string; label?: string; step?: string; detail?: string; summary?: string }[];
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

  const openNode = useCallback(
    async (item: TreeItem<ItemData>) => {
      const d = item.data;
      if (d.type === "cfile") {
        const id = String(item.index);
        const name = d.file.name;
        const title = d.file.title || name;
        if (openTabs.some((t) => t.id === id)) {
          setActiveTabId(id);
          return;
        }
        if (d.file.kind === "image" || /\.(png|jpe?g|gif|webp)$/i.test(name)) {
          openImageTab({
            id,
            title,
            kind: "image",
            url: apiUrl(
              `/api/conversations/${encodeURIComponent(d.cid)}/files/${encodeURIComponent(name)}`
            ),
          });
          return;
        }
        const text = await apiText(
          `/api/conversations/${encodeURIComponent(d.cid)}/files/${encodeURIComponent(name)}`
        );
        let body = text;
        if (/\.json$/i.test(name) && !/\.ndjson$/i.test(name)) {
          try {
            body = JSON.stringify(JSON.parse(text), null, 2);
          } catch {
            /* keep */
          }
        }
        openTextTab({ id, title, kind: "text", nameHint: name, text: body });
        return;
      }
      if (d.type === "rfile") {
        const id = String(item.index);
        if (openTabs.some((t) => t.id === id)) {
          setActiveTabId(id);
          return;
        }
        const name = d.file.name;
        const title = d.file.title || name;
        const text = await apiText(
          `/api/runs/${encodeURIComponent(d.rid)}/files/${encodeURIComponent(name)}`
        );
        openTextTab({ id, title, kind: "text", nameHint: name, text });
        return;
      }
      if (d.type === "run") {
        await openRunSummary(d.rid, d.status);
      }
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
              ×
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
                <ControlledTreeEnvironment<ItemData>
                  items={items}
                  getItemTitle={(item) => {
                    const d = item.data;
                    if (d.type === "cfile" || d.type === "rfile") {
                      return d.file.title || d.file.name;
                    }
                    if (d.type === "run") {
                      return `${shortId(d.rid)}${
                        d.status ? ` · ${statusLabel(d.status)}` : ""
                      }`;
                    }
                    if (d.type === "folder") return d.label;
                    return "files";
                  }}
                  viewState={{
                    "files-tree": { expandedItems, selectedItems, focusedItem },
                  }}
                  onExpandItem={(item) =>
                    setExpandedItems((prev) => [...prev, item.index])
                  }
                  onCollapseItem={(item) =>
                    setExpandedItems((prev) => prev.filter((i) => i !== item.index))
                  }
                  onSelectItems={(ids) => setSelectedItems(ids)}
                  onFocusItem={(item) => setFocusedItem(item.index)}
                  onPrimaryAction={(item) => {
                    void openNode(item);
                  }}
                >
                  <Tree treeId="files-tree" rootItem="root" treeLabel="本对话文件" />
                </ControlledTreeEnvironment>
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
                    fontSize: 12,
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
