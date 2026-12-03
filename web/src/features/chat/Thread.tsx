import { ChatMarkdown } from "./ChatMarkdown";
import { ProcessPanel } from "./ProcessPanel";
import { SignalCardList } from "./SignalCardList";
import { ReportCard } from "./ReportCard";
import type { ThreadMessage } from "./types";

type Props = {
  messages: ThreadMessage[];
  onCancel: () => void;
  onOpenReport: (msgId: string) => void;
  onVerify: (msgId: string) => void;
  onToggleSteps: (msgId: string, open: boolean) => void;
};

export function Thread({
  messages,
  onCancel,
  onOpenReport,
  onVerify,
  onToggleSteps,
}: Props) {
  return (
    <div className="thread" aria-live="polite">
      {messages.map((m) => {
        if (m.role === "user") {
          return (
            <div className="msg user" key={m.id}>
              <div className="bubble">{m.content}</div>
            </div>
          );
        }
        return (
          <div className="msg assistant" key={m.id}>
            <div className="meta-line">
              LuckyCat · 研究助手{m.runId ? ` · run ${m.runId}` : ""}
            </div>
            <div className="bubble">
              {m.conclusion ? (
                <div className="conclusion-first">
                  <div className="kicker">结论</div>
                  <ChatMarkdown text={m.conclusion} />
                </div>
              ) : null}
              <SignalCardList
                cards={m.cards}
                order={m.lanes.map((lane) => lane.code)}
              />
              {(m.steps.length > 0 || m.lanes.length > 0 || m.live) && (
                <div className="exec-wrap">
                  <ProcessPanel
                    steps={m.steps}
                    lanes={m.lanes}
                    open={m.stepsOpen}
                    onOpenChange={(open) => onToggleSteps(m.id, open)}
                    elapsedLabel={m.elapsedLabel}
                    showCancel={m.showCancel}
                    onCancel={onCancel}
                  />
                </div>
              )}
              {m.bodyText ? (
                <div className="body-text">
                  <ChatMarkdown text={m.bodyText} />
                </div>
              ) : null}
              {m.errorText ? <div className="body-text">{m.errorText}</div> : null}
              {m.result ? (
                <ReportCard
                  result={m.result}
                  onOpenSide={() => onOpenReport(m.id)}
                  onVerify={() => onVerify(m.id)}
                />
              ) : null}
              <div className="disclaimer">
                研究信号 ≠ 投资建议；可能错误或过时；盈亏自负。
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}
