import { useState, type ReactNode } from "react";
import {
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileJson,
  FileText,
  Folder,
  FolderOpen,
  Image as ImageIcon,
  PlayCircle,
} from "lucide-react";
import type { ConversationNode, TreeFile } from "./types";

export type TreeOpenTarget =
  | { kind: "cfile"; cid: string; file: TreeFile; id: string }
  | { kind: "rfile"; rid: string; file: TreeFile; id: string }
  | { kind: "run"; rid: string; status?: string; id: string };

type Props = {
  focus: ConversationNode;
  selectedId?: string;
  onOpen: (target: TreeOpenTarget) => void;
};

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

function fileIcon(file: TreeFile): ReactNode {
  const name = (file.name || "").toLowerCase();
  const kind = file.kind || "";
  if (kind === "image" || /\.(png|jpe?g|gif|webp|svg)$/i.test(name)) {
    return <ImageIcon size={16} strokeWidth={1.75} className="ft-icon ft-icon-image" />;
  }
  if (kind === "md" || name.endsWith(".md")) {
    return <FileText size={16} strokeWidth={1.75} className="ft-icon ft-icon-md" />;
  }
  if (name.endsWith(".json") || name.endsWith(".ndjson") || kind === "json") {
    return <FileJson size={16} strokeWidth={1.75} className="ft-icon ft-icon-json" />;
  }
  return <FileCode2 size={16} strokeWidth={1.75} className="ft-icon ft-icon-file" />;
}

function Row({
  depth,
  selected,
  onClick,
  icon,
  label,
  meta,
  twist,
}: {
  depth: number;
  selected?: boolean;
  onClick: () => void;
  icon: ReactNode;
  label: string;
  meta?: string;
  twist?: ReactNode;
}) {
  return (
    <button
      type="button"
      className={`ft-row${selected ? " active" : ""}`}
      style={{ paddingLeft: 8 + depth * 14 }}
      onClick={onClick}
      title={label}
    >
      <span className="ft-twist">{twist || <span className="ft-twist-spacer" />}</span>
      <span className="ft-ico">{icon}</span>
      <span className="ft-label">{label}</span>
      {meta ? <span className="ft-meta">{meta}</span> : null}
    </button>
  );
}

export function FileTree({ focus, selectedId, onOpen }: Props) {
  const cid = focus.conversation_id;
  const [openFolders, setOpenFolders] = useState<Record<string, boolean>>(() => ({
    [`runs:${cid}`]: true,
  }));

  const toggle = (key: string) => {
    setOpenFolders((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const runs = focus.runs || [];
  const files = focus.files || [];

  return (
    <div className="ft-tree" role="tree" aria-label="本对话文件">
      {files.map((f) => {
        const id = `cf:${cid}:${f.name}`;
        return (
          <Row
            key={id}
            depth={0}
            selected={selectedId === id}
            icon={fileIcon(f)}
            label={f.title || f.name}
            meta={f.mtime || f.kind || ""}
            onClick={() => onOpen({ kind: "cfile", cid, file: f, id })}
          />
        );
      })}

      {runs.length ? (
        <>
          <Row
            depth={0}
            icon={
              openFolders[`runs:${cid}`] ? (
                <FolderOpen size={16} strokeWidth={1.75} className="ft-icon ft-icon-folder" />
              ) : (
                <Folder size={16} strokeWidth={1.75} className="ft-icon ft-icon-folder" />
              )
            }
            label={`runs（${runs.length}）`}
            twist={
              openFolders[`runs:${cid}`] ? (
                <ChevronDown size={14} strokeWidth={2} />
              ) : (
                <ChevronRight size={14} strokeWidth={2} />
              )
            }
            onClick={() => toggle(`runs:${cid}`)}
          />
          {openFolders[`runs:${cid}`]
            ? runs.map((run) => {
                const rid = run.run_id;
                const runKey = `run:${rid}`;
                const open = !!openFolders[runKey];
                return (
                  <div key={runKey}>
                    <Row
                      depth={1}
                      selected={selectedId === runKey}
                      icon={
                        open ? (
                          <FolderOpen
                            size={16}
                            strokeWidth={1.75}
                            className="ft-icon ft-icon-folder"
                          />
                        ) : (
                          <PlayCircle
                            size={16}
                            strokeWidth={1.75}
                            className="ft-icon ft-icon-run"
                          />
                        )
                      }
                      label={shortId(rid)}
                      meta={statusLabel(run.status)}
                      twist={
                        (run.files || []).length ? (
                          open ? (
                            <ChevronDown size={14} strokeWidth={2} />
                          ) : (
                            <ChevronRight size={14} strokeWidth={2} />
                          )
                        ) : undefined
                      }
                      onClick={() => {
                        if ((run.files || []).length) toggle(runKey);
                        onOpen({ kind: "run", rid, status: run.status, id: runKey });
                      }}
                    />
                    {open
                      ? (run.files || []).map((f) => {
                          const id = `rf:${rid}:${f.name}`;
                          return (
                            <Row
                              key={id}
                              depth={2}
                              selected={selectedId === id}
                              icon={fileIcon(f)}
                              label={f.title || f.name}
                              meta={f.kind || ""}
                              onClick={() => onOpen({ kind: "rfile", rid, file: f, id })}
                            />
                          );
                        })
                      : null}
                  </div>
                );
              })
            : null}
        </>
      ) : null}
    </div>
  );
}
