import { useEffect, useState, type ReactNode } from "react";
import {
  CalendarDays,
  Eye,
  LayoutDashboard,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  Star,
} from "lucide-react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";
import luckyCatLogo from "@/assets/luckycat-logo.svg";
import { Github } from "@/components/icons/Github";
import { Button } from "@/components/ui/button";

export type AppView = "holdings" | "follow" | "watch" | "chat" | "daily" | "settings";

type Props = {
  view: AppView;
  onViewChange: (view: AppView) => void;
  statusLines?: string[];
  main: ReactNode;
  /** 仅 chat 等需要右栏时传入；大盘/日更不传则全宽主区 */
  side?: ReactNode | null;
  onLogout?: () => void;
  logoutLabel?: string;
  banner?: ReactNode;
};

const RAIL_COLLAPSE_KEY = "luckycat.rail-collapsed";

const NAV: { id: AppView; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "holdings", label: "持仓大盘", icon: LayoutDashboard },
  { id: "follow", label: "关注", icon: Star },
  { id: "watch", label: "盯盘", icon: Eye },
  { id: "chat", label: "对话 · 控制台", icon: MessageSquare },
  { id: "daily", label: "日更 · 告警", icon: CalendarDays },
];

export function Shell({
  view,
  onViewChange,
  statusLines = [],
  main,
  side = null,
  onLogout,
  logoutLabel = "退出登录",
  banner = null,
}: Props) {
  const showSide = view === "chat" && side != null;
  const { defaultLayout, onLayoutChanged } = useDefaultLayout({
    id: "luckycat-shell-main-side-v3",
    storage: localStorage,
  });
  const [railCollapsed, setRailCollapsed] = useState(() => {
    try {
      return localStorage.getItem(RAIL_COLLAPSE_KEY) === "1";
    } catch {
      return false;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem(RAIL_COLLAPSE_KEY, railCollapsed ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [railCollapsed]);

  return (
    <div
      className={`shell${view === "chat" ? " chat-mode" : ""}${
        railCollapsed ? " rail-collapsed" : ""
      }`}
    >
      <aside className="rail" aria-label="导航">
        <div className="rail-brand">
          <img
            className="rail-logo"
            src={luckyCatLogo}
            alt={railCollapsed ? "LuckyCat" : ""}
            width={40}
            height={40}
          />
          {!railCollapsed ? (
            <div>
              <div className="name">LuckyCat</div>
              <div className="tag">研究信号 · 纸面</div>
            </div>
          ) : null}
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="rail-collapse-btn"
            title={railCollapsed ? "展开导航" : "收起导航"}
            aria-label={railCollapsed ? "展开导航" : "收起导航"}
            onClick={() => setRailCollapsed((v) => !v)}
          >
            {railCollapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
          </Button>
        </div>
        <nav className="rail-nav" aria-label="主导航">
          {NAV.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                className={`nav-item${view === item.id ? " active" : ""}`}
                onClick={() => onViewChange(item.id)}
                title={item.label}
                aria-label={item.label}
              >
                <Icon size={18} strokeWidth={1.85} className="nav-ico" />
                {!railCollapsed ? <span className="nav-label">{item.label}</span> : null}
              </button>
            );
          })}
        </nav>
        <div className="rail-foot">
          <button
            type="button"
            className={`nav-item rail-settings${view === "settings" ? " active" : ""}`}
            onClick={() => onViewChange("settings")}
            title="设置"
            aria-label="设置"
          >
            <Settings size={18} strokeWidth={1.85} className="nav-ico" />
            {!railCollapsed ? <span className="nav-label">设置</span> : null}
          </button>
          {!railCollapsed
            ? statusLines.map((line) => (
                <div key={line} className="cap muted">
                  {line}
                </div>
              ))
            : null}
          <a
            className="rail-github"
            href="https://github.com/BiuBiuHu/LuckyCat"
            target="_blank"
            rel="noopener noreferrer"
            title="GitHub · 点赞 / 提 PR"
            aria-label="在新标签打开 LuckyCat GitHub 仓库"
          >
            <Github size={16} />
            {!railCollapsed ? <span>开源 · Star / PR</span> : null}
          </a>
          {onLogout ? (
            <button
              type="button"
              className="rail-logout"
              onClick={onLogout}
              title={logoutLabel}
            >
              {railCollapsed ? logoutLabel.slice(0, 2) : logoutLabel}
            </button>
          ) : null}
          {!railCollapsed ? <div className="cap muted">React SPA · API only</div> : null}
        </div>
      </aside>

      <div className="shell-body">
        {banner}
        {showSide ? (
          <Group
            id="luckycat-shell-main-side-v3"
            orientation="horizontal"
            className="shell-workspace"
            defaultLayout={defaultLayout}
            onLayoutChanged={onLayoutChanged}
          >
            <Panel id="main" minSize="40%" defaultSize="64%" className="shell-panel">
              <section className="stage chat-stage">{main}</section>
            </Panel>
            <Separator className="panel-sep" title="拖拽调整对话/主区与文件栏宽度" />
            <Panel
              id="side"
              minSize="280px"
              defaultSize="36%"
              maxSize="50%"
              className="shell-panel"
            >
              <aside className="side" aria-label="详情侧栏">
                {side}
              </aside>
            </Panel>
          </Group>
        ) : (
          <div className="shell-workspace shell-workspace-solo">
            <section className="stage">{main}</section>
          </div>
        )}
      </div>
    </div>
  );
}
