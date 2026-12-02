import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type MouseEvent as ReactMouseEvent,
} from "react";
import {
  ChevronDown,
  ChevronRight,
  Folder,
  FolderOpen,
  FolderPlus,
  MoreHorizontal,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";
import { api } from "@/api/client";
import { LoadingState } from "@/components/LoadingState";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { ChatProject, ConversationNode } from "@/features/files/types";

type Props = {
  conversations: ConversationNode[];
  conversationId: string;
  onSelect: (id: string) => void;
  onNew: () => void;
  onChanged?: () => void;
  onDeleted?: (cid: string) => void;
  loading?: boolean;
  error?: string;
  onRetry?: () => void;
};

const COLLAPSE_KEY = "luckycat.chat-project-collapsed";

/** 跨 remount 保活，避免折叠时若父级重挂载把项目列表闪空再 fetch */
let projectsCache: ChatProject[] | null = null;

function shortId(id: string): string {
  return id.length > 12 ? `${id.slice(0, 8)}…` : id;
}

function fileCount(c: ConversationNode): number {
  return (
    (c.files || []).length + (c.runs || []).reduce((n, r) => n + (r.files || []).length, 0)
  );
}

function sortByUpdated(a: ConversationNode, b: ConversationNode): number {
  return String(b.updated_at || "").localeCompare(String(a.updated_at || ""));
}

function readCollapsed(): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem(COLLAPSE_KEY) || "{}") || {};
  } catch {
    return {};
  }
}

function writeCollapsed(map: Record<string, boolean>) {
  try {
    localStorage.setItem(COLLAPSE_KEY, JSON.stringify(map));
  } catch {
    /* ignore */
  }
}

export const SessionList = memo(function SessionList({
  conversations,
  conversationId,
  onSelect,
  onNew,
  onChanged,
  onDeleted,
  loading = false,
  error = "",
  onRetry,
}: Props) {
  const [projects, setProjects] = useState<ChatProject[]>(
    () => projectsCache || []
  );
  const [projectsLoading, setProjectsLoading] = useState(() => !projectsCache);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>(readCollapsed);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fetchGen = useRef(0);

  const refreshProjects = useCallback(async (opts?: { silent?: boolean }) => {
    const silent = !!opts?.silent || !!projectsCache;
    const gen = ++fetchGen.current;
    if (!silent) setProjectsLoading(true);
    try {
      const data = await api<{ projects: ChatProject[] }>("/api/chat-projects");
      if (gen !== fetchGen.current) return;
      const next = data.projects || [];
      projectsCache = next;
      setProjects(next);
    } catch {
      /* keep list; sessions may still show */
    } finally {
      if (gen === fetchGen.current && !silent) setProjectsLoading(false);
    }
  }, []);

  // 仅首次无缓存时拉项目；折叠绝不能触发此路径
  useEffect(() => {
    if (projectsCache) {
      setProjects(projectsCache);
      setProjectsLoading(false);
      return;
    }
    void refreshProjects();
  }, [refreshProjects]);

  const byProject = useMemo(() => {
    const map = new Map<string, ConversationNode[]>();
    const ungrouped: ConversationNode[] = [];
    const known = new Set(projects.map((p) => p.project_id));
    for (const c of conversations) {
      const pid = c.project_id || "";
      if (pid && known.has(pid)) {
        const list = map.get(pid) || [];
        list.push(c);
        map.set(pid, list);
      } else {
        ungrouped.push(c);
      }
    }
    for (const [k, list] of map) {
      map.set(k, list.slice().sort(sortByUpdated));
    }
    ungrouped.sort(sortByUpdated);
    return { map, ungrouped };
  }, [conversations, projects]);

  /** 只改本地 expanded + localStorage；零网络、不调 onChanged */
  const toggleCollapse = useCallback((id: string, e?: ReactMouseEvent) => {
    e?.preventDefault();
    e?.stopPropagation();
    setCollapsed((prev) => {
      const next = { ...prev, [id]: !prev[id] };
      writeCollapsed(next);
      return next;
    });
  }, []);

  const createProject = async () => {
    const name = window.prompt("项目名称", "新项目");
    if (!name || !name.trim()) return;
    setBusy(true);
    try {
      await api("/api/chat-projects", {
        method: "POST",
        body: JSON.stringify({ name: name.trim() }),
      });
      await refreshProjects();
      onChanged?.();
    } catch (e) {
      window.alert(e instanceof Error ? e.message : "创建失败");
    } finally {
      setBusy(false);
    }
  };

  const renameProject = async (p: ChatProject) => {
    const name = window.prompt("重命名项目", p.name);
    if (!name || !name.trim() || name.trim() === p.name) return;
    setBusy(true);
    try {
      await api(`/api/chat-projects/${encodeURIComponent(p.project_id)}`, {
        method: "PATCH",
        body: JSON.stringify({ name: name.trim() }),
      });
      await refreshProjects({ silent: true });
    } catch (e) {
      window.alert(e instanceof Error ? e.message : "重命名失败");
    } finally {
      setBusy(false);
    }
  };

  const deleteProject = async (p: ChatProject) => {
    const ok = window.confirm(
      `删除项目「${p.name}」？其中的会话将回到「未分组」，不会删除会话本身。`
    );
    if (!ok) return;
    setBusy(true);
    try {
      await api(`/api/chat-projects/${encodeURIComponent(p.project_id)}?ungroup=true`, {
        method: "DELETE",
      });
      await refreshProjects({ silent: true });
      onChanged?.();
    } catch (e) {
      window.alert(e instanceof Error ? e.message : "删除失败");
    } finally {
      setBusy(false);
    }
  };

  const moveConversation = async (cid: string, projectId: string | null) => {
    setBusy(true);
    try {
      await api(`/api/conversations/${encodeURIComponent(cid)}/project`, {
        method: "PATCH",
        body: JSON.stringify({ project_id: projectId }),
      });
      onChanged?.();
    } catch (e) {
      window.alert(e instanceof Error ? e.message : "移动失败");
    } finally {
      setBusy(false);
    }
  };

  const deleteConversation = async (c: ConversationNode) => {
    const title = c.title || shortId(c.conversation_id);
    const ok = window.confirm(`确认删除会话「${title}」？消息与本会话文件将删除，不可恢复。`);
    if (!ok) return;
    setBusy(true);
    try {
      await api(`/api/conversations/${encodeURIComponent(c.conversation_id)}`, {
        method: "DELETE",
      });
      onDeleted?.(c.conversation_id);
      onChanged?.();
    } catch (e) {
      window.alert(e instanceof Error ? e.message : "删除失败");
    } finally {
      setBusy(false);
    }
  };

  const onDropTo = async (projectId: string | null, e: DragEvent) => {
    e.preventDefault();
    setDropTarget(null);
    const cid = e.dataTransfer.getData("text/luckycat-conversation");
    if (!cid) return;
    await moveConversation(cid, projectId);
  };

  const dropHandlers = (key: string, projectId: string | null) => ({
    onDragOver: (e: DragEvent) => {
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      setDropTarget(key);
    },
    onDragLeave: () => setDropTarget((cur) => (cur === key ? null : cur)),
    onDrop: (e: DragEvent) => void onDropTo(projectId, e),
  });

  const renderSession = (c: ConversationNode) => {
    const cid = c.conversation_id;
    return (
      <div
        key={cid}
        className={`session-item-wrap${cid === conversationId ? " active" : ""}`}
        draggable
        onDragStart={(e) => {
          e.dataTransfer.setData("text/luckycat-conversation", cid);
          e.dataTransfer.effectAllowed = "move";
        }}
      >
        <button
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
        <div className="session-item-actions">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="session-more"
                disabled={busy}
                title="会话菜单"
                aria-label={`会话「${c.title || shortId(cid)}」菜单`}
                onClick={(e) => e.stopPropagation()}
              >
                <MoreHorizontal size={14} />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" onClick={(e) => e.stopPropagation()}>
              <DropdownMenuItem onSelect={() => void moveConversation(cid, null)}>
                移到未分组
              </DropdownMenuItem>
              {projects.map((p) => (
                <DropdownMenuItem
                  key={p.project_id}
                  onSelect={() => void moveConversation(cid, p.project_id)}
                >
                  移到「{p.name}」
                </DropdownMenuItem>
              ))}
              <DropdownMenuSeparator />
              <DropdownMenuItem
                className="text-destructive focus:text-destructive"
                disabled={busy}
                onSelect={() => void deleteConversation(c)}
              >
                <Trash2 size={14} /> 删除
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    );
  };

  return (
    <aside className="session-pane" aria-label="会话列表">
      <div className="session-pane-head">
        <strong>会话</strong>
        <div className="session-pane-actions">
          <button
            type="button"
            className="ghost"
            disabled={busy}
            onClick={() => void createProject()}
            title="新建项目"
          >
            <FolderPlus size={14} strokeWidth={2} />
          </button>
          <button type="button" className="ghost" onClick={onNew} title="新开对话">
            <Plus size={14} strokeWidth={2} />
            <span>新对话</span>
          </button>
        </div>
      </div>
      <div className="session-list">
        {(loading || projectsLoading) && !conversations.length && !projects.length ? (
          <LoadingState compact loading loadingLabel="加载中…" onRetry={onRetry} />
        ) : null}
        {error && !conversations.length ? (
          <LoadingState
            compact
            error={error}
            onRetry={onRetry || (() => void refreshProjects())}
          />
        ) : null}
        {!loading && !projectsLoading && !error && !conversations.length && !projects.length ? (
          <div className="empty">暂无会话，发送一条消息开始。也可先建项目分组。</div>
        ) : null}

        {projects.map((p) => {
          const open = !collapsed[p.project_id];
          const items = byProject.map.get(p.project_id) || [];
          return (
            <div
              key={p.project_id}
              className={`session-project${dropTarget === p.project_id ? " is-drop-target" : ""}`}
              {...dropHandlers(p.project_id, p.project_id)}
            >
              <div className="session-project-head">
                <button
                  type="button"
                  className="session-project-toggle"
                  aria-expanded={open}
                  onClick={(e) => toggleCollapse(p.project_id, e)}
                >
                  {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  {open ? (
                    <FolderOpen size={16} className="session-folder-ico" />
                  ) : (
                    <Folder size={16} className="session-folder-ico" />
                  )}
                  <span className="session-project-name">{p.name}</span>
                  <span className="session-project-count">{items.length}</span>
                </button>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="session-more"
                      disabled={busy}
                      title="项目菜单"
                      aria-label={`项目「${p.name}」菜单`}
                      onClick={(e) => e.stopPropagation()}
                    >
                      <MoreHorizontal size={14} />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" onClick={(e) => e.stopPropagation()}>
                    <DropdownMenuItem onSelect={() => void renameProject(p)}>
                      <Pencil size={14} /> 重命名
                    </DropdownMenuItem>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      className="text-destructive focus:text-destructive"
                      onSelect={() => void deleteProject(p)}
                    >
                      <Trash2 size={14} /> 删除项目…
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
              {/* 保活 DOM：折叠只用 hidden，避免会话项卸载/重挂像「重载」 */}
              <div
                className="session-project-body"
                hidden={!open}
                aria-hidden={!open}
              >
                {items.length ? items.map(renderSession) : (
                  <div className="session-drop-hint">拖入会话到此项目</div>
                )}
              </div>
            </div>
          );
        })}

        <div
          className={`session-project session-ungrouped${
            dropTarget === "__ungrouped__" ? " is-drop-target" : ""
          }`}
          {...dropHandlers("__ungrouped__", null)}
        >
          <div className="session-project-head">
            <button
              type="button"
              className="session-project-toggle"
              aria-expanded={!collapsed.__ungrouped__}
              onClick={(e) => toggleCollapse("__ungrouped__", e)}
            >
              {!collapsed.__ungrouped__ ? (
                <ChevronDown size={14} />
              ) : (
                <ChevronRight size={14} />
              )}
              <Folder size={16} className="session-folder-ico muted" />
              <span className="session-project-name">未分组</span>
              <span className="session-project-count">{byProject.ungrouped.length}</span>
            </button>
          </div>
          <div
            className="session-project-body"
            hidden={!!collapsed.__ungrouped__}
            aria-hidden={!!collapsed.__ungrouped__}
          >
            {byProject.ungrouped.length
              ? byProject.ungrouped.map(renderSession)
              : (
                  <div className="empty">暂无未分组会话</div>
                )}
          </div>
        </div>
      </div>
    </aside>
  );
});
