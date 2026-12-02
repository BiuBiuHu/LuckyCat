import type { ProcessStep } from "./types";

type Props = {
  steps: ProcessStep[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  elapsedLabel: string;
  showCancel?: boolean;
  onCancel?: () => void;
};

function mark(status: ProcessStep["status"]): string {
  if (status === "done") return "✓";
  if (status === "failed") return "✕";
  if (status === "running") return "…";
  return "·";
}

export function ProcessPanel({
  steps,
  open,
  onOpenChange,
  elapsedLabel,
  showCancel,
  onCancel,
}: Props) {
  return (
    <details
      className="exec"
      open={open}
      onToggle={(e) => onOpenChange((e.target as HTMLDetailsElement).open)}
    >
      <summary>
        <span>执行过程</span>
        <span className="exec-actions">
          {showCancel ? (
            <button type="button" className="btn-cancel" onClick={onCancel}>
              取消
            </button>
          ) : null}
          <span className="elapsed">{elapsedLabel}</span>
        </span>
      </summary>
      <ol>
        {steps.map((st) => {
          const ms =
            st.elapsed_ms != null
              ? `${(st.elapsed_ms / 1000).toFixed(1)}s`
              : st.status === "running"
                ? "进行中"
                : "";
          const stream =
            st.reasoning || st.content ? (
              <div className="step-stream">
                <div className="reasoning">{st.reasoning}</div>
                {st.content ? <div className="content">{st.content}</div> : null}
              </div>
            ) : null;
          const body = (
            <>
              {st.summary ? <div className="step-summary">{st.summary}</div> : null}
              {stream}
            </>
          );
          return (
            <li key={st.step} className={st.status} data-step={st.step}>
              <div className="step-head">
                <span>
                  {st.label} {mark(st.status)}
                </span>
                <span className="step-meta">{ms}</span>
              </div>
              {st.status === "done" || st.status === "failed" ? (
                <details className="step-fold" open={st.open}>
                  <summary>{st.summary ? st.summary.slice(0, 72) : "展开详情"}</summary>
                  {body}
                </details>
              ) : (
                body
              )}
            </li>
          );
        })}
      </ol>
    </details>
  );
}
