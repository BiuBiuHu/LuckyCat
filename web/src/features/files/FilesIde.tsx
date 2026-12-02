import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Editor from "@monaco-editor/react";
import { FileCode2, FileJson, FileText, PanelRightClose, X } from "lucide-react";
import { api, apiText, apiUrl } from "@/api/client";
import { LoadingState } from "@/components/LoadingState";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Spinner } from "@/components/ui/spinner";
import { FileTree, type TreeOpenTarget } from "./FileTree";
import { MarkdownViewer } from "./MarkdownViewer";
import type { ConversationNode, OpenTab } from "./types";

type Props = {
  conversationId: string;
  refreshKey?: number;
  openRequest?: OpenTab | null;
  onOpenRequestHandled?: () => void;
  clearTabsKey?: number;
  onClose?: () => void;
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

function prettyJsonIfNeeded(name: string, text: string): string {
  if (/\.json$/i.test(name) && !/\.ndjson$/i.test(name)) {
    try {
      return JSON.stringify(JSON.parse(text), null, 2);
    } catch {
      /* keep */
    }
  }
  return text;
}

function tabIcon(title: string, nameHint?: string) {
  const n = (nameHint || title || "").toLowerCase();
  if (n.endsWith(".json") || n.endsWith(".ndjson")) {
    return <FileJson size={14} strokeWidth={1.75} />;
  }
  if (n.endsWith(".md")) return <FileText size={14} strokeWidth={1.75} />;
  return <FileCode2 size={14} strokeWidth={1.75} />;
}

function treeOpenKey(cid: string): string {
  return `luckycat.file-tree-open:${cid || "_"}`;
}

function readTreeOpen(cid: string): Record<string, boolean> {
  const fallback = cid ? { [`runs:${cid}`]: true } : {};
  try {
    const raw = localStorage.getItem(treeOpenKey(cid));
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? { ...fallback, ...parsed } : fallback;
  } catch {
    return fallback;
  }
}

function writeTreeOpen(cid: string, map: Record<string, boolean>) {
  if (!cid) return;
  try {
    localStorage.setItem(treeOpenKey(cid), JSON.stringify(map));
  } catch {
    /* ignore */
  }
}

export function FilesIde({
  conversationId,
  refreshKey = 0,
  openRequest = null,
  onOpenRequestHandled,
  clearTabsKey = 0,
  onClose,
}: Props) {
  const [conversations, setConversations] = useState<ConversationNode[]>([]);
  const [error, setError] = useState("");
  const [treeLoading, setTreeLoading] = useState(true);
  const [selectedId, setSelectedId] = useState("");
  const [openTabs, setOpenTabs] = useState<OpenTab[]>([]);
  const [activeTabId, setActiveTabId] = useState<string>("files");
  const [lightbox, setLightbox] = useState<{ url: string; title: string } | null>(
    null
  );
  const [openFolders, setOpenFolders] = useState<Record<string, boolean>>(() =>
    readTreeOpen(conversationId)
  );
  const contentCache = useRef(new Map<string, string>());
  const inflight = useRef(new Map<string, Promise<string>>());
  const treeReq = useRef(0);
  const tabEpoch = useRef(0);
  const openTabsRef = useRef<OpenTab[]>([]);
  const foldersCidRef = useRef(conversationId);
  openTabsRef.current = openTabs;

  useEffect(() => {
    foldersCidRef.current = conversationId;
    setOpenFolders(readTreeOpen(conversationId));
  }, [conversationId]);

  useEffect(() => {
    // 仅在当前会话的折叠态变化时落盘，避免切会话瞬间把旧 map 写到新 cid
    if (foldersCidRef.current !== conversationId) return;
    writeTreeOpen(conversationId, openFolders);
  }, [conversationId, openFolders]);

  const toggleFolder = useCallback((key: string) => {
    setOpenFolders((prev) => ({ ...prev, [key]: !prev[key] }));
  }, []);

  const ensureFolderOpen = useCallback((...keys: string[]) => {
    setOpenFolders((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const k of keys) {
        if (!next[k]) {
          next[k] = true;
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, []);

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

  const resetTabs = useCallback(() => {
    tabEpoch.current += 1;
    setOpenTabs([]);
    setActiveTabId("files");
    setSelectedId("");
    contentCache.current.clear();
    inflight.current.clear();
  }, []);

  const refresh = useCallback(async (opts?: { silent?: boolean }) => {
    const req = ++treeReq.current;
    const silent = !!opts?.silent;
    if (!silent) setTreeLoading(true);
    try {
      setError("");
      const data = await api<{ conversations: ConversationNode[] }>(
        "/api/conversations?limit=40"
      );
      if (req !== treeReq.current) return;
      setConversations(data.conversations || []);
    } catch (e) {
      if (req !== treeReq.current) return;
      setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      if (req === treeReq.current && !silent) setTreeLoading(false);
    }
  }, []);

  // 切会话：清空 Tab，避免串会话；再刷树（首屏可出 loading）
  useEffect(() => {
    resetTabs();
    void refresh();
  }, [conversationId, refresh, resetTabs]);

  // 外部 refreshKey：静默刷新，勿卸掉文件树（折叠态与会话消息不受影响）
  useEffect(() => {
    if (!refreshKey) return;
    void refresh({ silent: true });
  }, [refreshKey, refresh]);

  useEffect(() => {
    if (!openRequest) return;
    // 外部打开的报告等：仍挂在当前会话 Tab 下
    setOpenTabs((prev) => upsertTab(prev, openRequest));
    setActiveTabId(openRequest.id);
    setSelectedId(openRequest.id);
    if (openRequest.kind === "text") {
      contentCache.current.set(openRequest.id, openRequest.text);
    }
    onOpenRequestHandled?.();
  }, [openRequest, onOpenRequestHandled]);

  useEffect(() => {
    if (!clearTabsKey) return;
    resetTabs();
  }, [clearTabsKey, resetTabs]);

  const activeTab = openTabs.find((t) => t.id === activeTabId) || null;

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

  const loadTextCached = useCallback(async (cacheKey: string, path: string) => {
    const hit = contentCache.current.get(cacheKey);
    if (hit != null) return hit;
    const pending = inflight.current.get(cacheKey);
    if (pending) return pending;
    const p = apiText(path)
      .then((text) => {
        contentCache.current.set(cacheKey, text);
        inflight.current.delete(cacheKey);
        return text;
      })
      .catch((err) => {
        inflight.current.delete(cacheKey);
        throw err;
      });
    inflight.current.set(cacheKey, p);
    return p;
  }, []);

  const onTreeOpen = useCallback(
    async (target: TreeOpenTarget) => {
      const epoch = tabEpoch.current;
      const applyTab = (tab: OpenTab) => {
        if (epoch !== tabEpoch.current) return;
        setOpenTabs((prev) => upsertTab(prev, tab));
        setActiveTabId(tab.id);
      };

      setSelectedId(target.id);
      // 打开文件时保持父目录展开（避免切 Tab 卸载后丢失展开态）
      if (target.kind === "rfile") {
        ensureFolderOpen(`runs:${conversationId}`, `run:${target.rid}`);
      } else if (conversationId) {
        ensureFolderOpen(`runs:${conversationId}`);
      }

      // 已开 Tab / 有缓存：瞬间切过去，不重复请求
      if (
        openTabsRef.current.some((t) => t.id === target.id) ||
        contentCache.current.has(target.id)
      ) {
        const cached = contentCache.current.get(target.id);
        if (cached != null) {
          const file = target.file;
          const name = file.name;
          const title = file.title || name;
          const nameHint =
            file.kind === "md" && !/\.md$/i.test(name) ? `${name}.md` : name;
          applyTab({
            id: target.id,
            title,
            kind: "text",
            nameHint,
            text: prettyJsonIfNeeded(name, cached),
          });
        } else if (epoch === tabEpoch.current) {
          setActiveTabId(target.id);
        }
        return;
      }

      const file = target.file;
      const name = file.name;
      const title = file.title || name;
      const nameHint =
        file.kind === "md" && !/\.md$/i.test(name) ? `${name}.md` : name;

      if (target.kind === "cfile") {
        if (file.kind === "image" || /\.(png|jpe?g|gif|webp|svg|bmp)$/i.test(name)) {
          const url = apiUrl(
            `/api/conversations/${encodeURIComponent(target.cid)}/files/${encodeURIComponent(name)}`
          );
          applyTab({ id: target.id, title, kind: "image", url });
          return;
        }

        // 先开 loading Tab，再填内容（体感快）
        applyTab({
          id: target.id,
          title,
          kind: "text",
          nameHint,
          text: "加载中…",
        });

        try {
          const path = `/api/conversations/${encodeURIComponent(target.cid)}/files/${encodeURIComponent(name)}`;
          const text = prettyJsonIfNeeded(name, await loadTextCached(target.id, path));
          applyTab({ id: target.id, title, kind: "text", nameHint, text });
        } catch (e) {
          const msg = e instanceof Error ? e.message : "加载失败";
          applyTab({
            id: target.id,
            title,
            kind: "text",
            nameHint,
            text: `加载失败：${msg}`,
          });
        }
        return;
      }

      if (file.kind === "image" || /\.(png|jpe?g|gif|webp|svg|bmp)$/i.test(name)) {
        const url = apiUrl(
          `/api/runs/${encodeURIComponent(target.rid)}/files/${encodeURIComponent(name)}`
        );
        applyTab({ id: target.id, title, kind: "image", url });
        return;
      }

      applyTab({
        id: target.id,
        title,
        kind: "text",
        nameHint,
        text: "加载中…",
      });

      try {
        const path = `/api/runs/${encodeURIComponent(target.rid)}/files/${encodeURIComponent(name)}`;
        const text = await loadTextCached(target.id, path);
        applyTab({ id: target.id, title, kind: "text", nameHint, text });
      } catch (e) {
        const msg = e instanceof Error ? e.message : "加载失败";
        applyTab({
          id: target.id,
          title,
          kind: "text",
          nameHint,
          text: `加载失败：${msg}`,
        });
      }
    },
    [conversationId, ensureFolderOpen, loadTextCached]
  );

  return (
    <div className="ide-shell">
      <div className="ide-toolbar">
        <strong className="ide-toolbar-title">文件</strong>
        {onClose ? (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="ide-close-panel"
            title="关闭文件栏"
            aria-label="关闭文件栏"
            onClick={onClose}
          >
            <PanelRightClose size={16} />
          </Button>
        ) : null}
      </div>
      <div className="ide-tabbar" role="tablist" aria-label="文件与编辑器标签">
        <button
          type="button"
          className={`ide-tab${activeTabId === "files" ? " active" : ""}`}
          onClick={() => setActiveTabId("files")}
        >
          <span className="ide-tab-label">本会话</span>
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
        <div
          className="ide-panel"
          hidden={activeTabId !== "files"}
          aria-hidden={activeTabId !== "files"}
        >
          <div className="files-toolbar">
            <span>
              本对话文件 · <strong>{fileCount}</strong>
            </span>
            {treeLoading ? <Spinner size={14} label="加载中" /> : null}
            <button type="button" className="ghost" onClick={() => void refresh()}>
              {error ? "重试" : "刷新"}
            </button>
          </div>
          {error && !focus ? (
            <LoadingState
              compact
              error={error}
              onRetry={() => void refresh()}
            />
          ) : treeLoading && !focus ? (
            <LoadingState compact loading loadingLabel="加载中…" onRetry={() => void refresh()} />
          ) : !focus || fileCount === 0 ? (
            <div className="empty">本会话生成的报告与 run 产物会出现在这里。</div>
          ) : (
            <div className="tree-host" hidden={false}>
              <FileTree
                focus={focus}
                selectedId={selectedId}
                openFolders={openFolders}
                onToggleFolder={toggleFolder}
                onOpen={(t) => void onTreeOpen(t)}
              />
            </div>
          )}
        </div>
        <div
          className="ide-panel"
          hidden={activeTabId === "files"}
          aria-hidden={activeTabId === "files"}
        >
          {activeTab?.kind === "image" ? (
            <div className="editor-host ide-image-host">
              <img
                className="ide-image-preview"
                src={activeTab.url}
                alt={activeTab.title}
                title="点击查看大图"
                onClick={() =>
                  setLightbox({ url: activeTab.url, title: activeTab.title })
                }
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
      </div>

      <Dialog
        open={!!lightbox}
        onOpenChange={(open) => {
          if (!open) setLightbox(null);
        }}
      >
        <DialogContent className="ide-image-lightbox max-w-[min(96vw,1120px)] border-0 bg-transparent p-2 shadow-none sm:max-w-[min(96vw,1120px)]">
          <DialogHeader className="sr-only">
            <DialogTitle>{lightbox?.title || "图片预览"}</DialogTitle>
          </DialogHeader>
          {lightbox ? (
            <img src={lightbox.url} alt={lightbox.title} />
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}
