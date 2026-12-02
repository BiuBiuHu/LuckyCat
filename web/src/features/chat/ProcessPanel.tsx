import { useState } from "react";
import type { LanePlan, ProcessStep } from "./types";

type Props = {
  steps: ProcessStep[];
  lanes?: LanePlan[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  elapsedLabel: string;
  showCancel?: boolean;
  onCancel?: () => void;
};

const FULL_ROLES = ["news", "fund", "tech", "bull", "bear", "judge", "trader", "audit"] as const;
const LITE_ROLES = ["news", "fund", "tech", "trader", "audit"] as const;
const ROLE_LABEL: Record<string, string> = {
  news: "新闻",
  fund: "财务",
  tech: "技术",
  bull: "多头",
  bear: "空头",
  judge: "裁判",
  trader: "交易",
  audit: "审计",
};

function mark(status: ProcessStep["status"]): string {
  if (status === "done") return "✓";
  if (status === "failed") return "✕";
  if (status === "running") return "…";
  return "·";
}

function StepBody({ st }: { st: ProcessStep }) {
  const stream =
    st.reasoning || st.content ? (
      <div className="step-stream">
        <div className="reasoning">{st.reasoning}</div>
        {st.content ? <div className="content">{st.content}</div> : null}
      </div>
    ) : null;
  return (
    <>
      {st.summary ? <div className="step-summary">{st.summary}</div> : null}
      {stream}
    </>
  );
}

function FlatStep({ st }: { st: ProcessStep }) {
  const ms =
    st.elapsed_ms != null
      ? `${(st.elapsed_ms / 1000).toFixed(1)}s`
      : st.status === "running"
        ? "进行中"
        : "";
  return (
    <li className={st.status} data-step={st.step}>
      <div className="step-head">
        <span>
          {st.label} {mark(st.status)}
        </span>
        <span className="step-meta">{ms}</span>
      </div>
      {st.status === "done" || st.status === "failed" ? (
        <details className="step-fold">
          <summary>{st.summary ? st.summary.slice(0, 72) : "展开详情"}</summary>
          <StepBody st={st} />
        </details>
      ) : (
        <StepBody st={st} />
      )}
    </li>
  );
}

export function ProcessPanel({
  steps,
  lanes = [],
  open,
  onOpenChange,
  elapsedLabel,
  showCancel,
  onCancel,
}: Props) {
  const [openCell, setOpenCell] = useState<string | null>(null);
  const laneCodes = new Set(lanes.map((lane) => lane.code));
  const common = steps.filter((st) => !st.lane || !laneCodes.has(st.lane));
  const byLane = (code: string, role: string) =>
    steps.find((st) => st.lane === code && (st.role === role || st.step === `${code}:${role}`));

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
      {lanes.length ? (
        <div className="lanes">
          {common.length ? (
            <ol className="lane-common">
              {common.map((st) => (
                <FlatStep key={st.step} st={st} />
              ))}
            </ol>
          ) : null}
          {lanes.map((lane) => {
            const roles = lane.depth === "lite" ? LITE_ROLES : FULL_ROLES;
            return (
              <div className="lane" key={lane.code}>
                <div className="lane-title">
                  <strong>{lane.name || lane.code}</strong>
                  <span>{lane.code}</span>
                  <em>{lane.depth === "lite" ? "精简" : "完整"}</em>
                </div>
                <div className="lane-roles">
                  {roles.map((role) => {
                    const st = byLane(lane.code, role);
                    const cell = `${lane.code}:${role}`;
                    const status = st?.status || "pending";
                    return (
                      <button
                        key={role}
                        type="button"
                        className={`role-cell ${status}`}
                        onClick={() => setOpenCell(openCell === cell ? null : cell)}
                      >
                        <span>{ROLE_LABEL[role]}</span>
                        <span>{mark(status)}</span>
                      </button>
                    );
                  })}
                </div>
                {roles.map((role) => {
                  const cell = `${lane.code}:${role}`;
                  const st = byLane(lane.code, role);
                  if (openCell !== cell || !st) return null;
                  return (
                    <div className="lane-detail" key={cell}>
                      <StepBody st={st} />
                    </div>
                  );
                })}
              </div>
            );
          })}
        </div>
      ) : (
        <ol>
          {steps.map((st) => (
            <FlatStep key={st.step} st={st} />
          ))}
        </ol>
      )}
    </details>
  );
}
