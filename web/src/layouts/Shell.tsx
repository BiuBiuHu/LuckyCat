import type { ReactNode } from "react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";

export type AppView = "holdings" | "chat" | "daily";

type Props = {
  view: AppView;
  onViewChange: (view: AppView) => void;
  statusLines?: string[];
  main: ReactNode;
  side: ReactNode;
};

const NAV: { id: AppView; label: string }[] = [
  { id: "holdings", label: "持仓大盘" },
  { id: "chat", label: "对话 · 控制台" },
  { id: "daily", label: "日更 · 告警" },
];

export function Shell({ view, onViewChange, statusLines = [], main, side }: Props) {
  const { defaultLayout, onLayoutChanged } = useDefaultLayout({
    id: "luckycat-shell-main-side-v2",
    storage: localStorage,
  });

  return (
    <div className={`shell${view === "chat" ? " chat-mode" : ""}`}>
      <aside className="rail" aria-label="导航">
        <div className="rail-brand">
          <div className="mark">LC</div>
          <div>
            <div className="name">LuckyCat</div>
            <div className="tag">研究信号 · 纸面</div>
          </div>
        </div>
        <nav className="rail-nav">
          {NAV.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`nav-item${view === item.id ? " active" : ""}`}
              onClick={() => onViewChange(item.id)}
            >
              {item.label}
            </button>
          ))}
        </nav>
        <div className="rail-foot">
          {statusLines.map((line) => (
            <div key={line} className="cap muted">
              {line}
            </div>
          ))}
          <div className="cap muted">React SPA · API only</div>
        </div>
      </aside>

      <Group
        id="luckycat-shell-main-side-v2"
        orientation="horizontal"
        className="shell-workspace"
        defaultLayout={defaultLayout}
        onLayoutChanged={onLayoutChanged}
      >
        <Panel id="main" minSize="40%" defaultSize="64%" className="shell-panel">
          <section className={`stage${view === "chat" ? " chat-stage" : ""}`}>{main}</section>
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
    </div>
  );
}
