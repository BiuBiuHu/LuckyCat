import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ControlledTreeEnvironment,
  Tree,
  type TreeItem,
  type TreeItemIndex,
} from "react-complex-tree";
import "react-complex-tree/lib/style-modern.css";
import Editor from "@monaco-editor/react";
import { api, apiUrl } from "@/api/client";
import type { ConversationNode, OpenTab, TreeFile } from "./types";

type Props = {
  conversationId: string;
};

type ItemData =
  | { type: "root" }
  | { type: "folder"; label: string }
  | {
      type: "cfile";
      cid: string;
      file: TreeFile;
    }
  | {
      type: "rfile";
      rid: string;
      file: TreeFile;
    }
  | {
      type: "run";
      rid: string;
      status?: string;
    };

function languageFor(name: string): string {
  const n = name.toLowerCase();
  if (n.endsWith(".json") || n.endsWith(".ndjson")) return "json";
  if (n.endsWith(".md")) return "markdown";
  if (n.endsWith(".ts") || n.endsWith(".tsx")) return "typescript";
  if (n.endsWith(".js")) return "javascript";
  if (n.endsWith(".yaml") || n.endsWith(".yml")) return "yaml";
  return "plaintext";
}

function shortId(id: string): string {
  return id.length > 12 ? `${id.slice(0, 8)}…` : id;
}

function buildItems(focus: ConversationNode | null): Record<TreeItemIndex, TreeItem<ItemData>> {
  const items: Record<TreeItemIndex, TreeItem<ItemData>> = {
    root: {
      index: "root",
      isFolder: true,
      children: [],
      data: { type: "root" },
    },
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

  items.root = {
    ...items.root,
    children,
  };
  return items;
}

export function FilesIde({ conversationId }: Props) {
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
  }, [refresh, conversationId]);

  useEffect(() => {
    if (!focus) return;
    const next = [`root`, `runs:${focus.conversation_id}`];
    setExpandedItems((prev) => Array.from(new Set([...prev, ...next])));
  }, [focus]);

  const activeTab = openTabs.find((t) => t.id === activeTabId) || null;

  const openTextTab = useCallback((tab: Extract<OpenTab, { kind: "text" }>) => {
    setOpenTabs((prev) => {
      if (prev.some((t) => t.id === tab.id)) return prev;
      return [...prev, tab];
    });
    setActiveTabId(tab.id);
  }, []);

  const openImageTab = useCallback((tab: Extract<OpenTab, { kind: "image" }>) => {
    setOpenTabs((prev) => {
      if (prev.some((t) => t.id === tab.id)) return prev;
      return [...prev, tab];
    });
    setActiveTabId(tab.id);
  }, []);

  const closeTab = useCallback(
    (id: string) => {
      setOpenTabs((prev) => {
        const next = prev.filter((t) => t.id !== id);
        setActiveTabId((cur) => {
          if (cur !== id) return cur;
          return next.length ? next[next.length - 1].id : "files";
        });
        return next;
      });
    },
    []
  );

  const openNode = useCallback(
    async (item: TreeItem<ItemData>) => {
      const d = item.data;
      if (d.type === "cfile") {
        const id = String(item.index);
        const name = d.file.name;
        const title = d.file.title || name;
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
        const text = await api<string>(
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
        const name = d.file.name;
        const title = d.file.title || name;
        const text = await api<string>(
          `/api/runs/${encodeURIComponent(d.rid)}/files/${encodeURIComponent(name)}`
        );
        openTextTab({ id, title, kind: "text", nameHint: name, text });
      }
    },
    [openImageTab, openTextTab]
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
                      return `${shortId(d.rid)}${d.status ? ` · ${d.status}` : ""}`;
                    }
                    if (d.type === "folder") return d.label;
                    return "files";
                  }}
                  viewState={{
                    "files-tree": {
                      expandedItems,
                      selectedItems,
                      focusedItem,
                    },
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
                  language={languageFor(activeTab?.kind === "text" ? activeTab.nameHint : "")}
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
