import type { ProcessStep } from "./types";

type StepEvt = {
  step?: string;
  label?: string;
  status?: string;
  summary?: string;
  detail?: string;
  elapsed_ms?: number | null;
  lane?: string;
  role?: string;
  data?: { lanes?: import("./types").LanePlan[] };
};

type LlmEvt = {
  step?: string;
  type?: string;
  stream_type?: string;
  text?: string;
};

function normStatus(raw: string | undefined): ProcessStep["status"] {
  let status = raw || "running";
  if (status === "run") status = "running";
  if (status === "error") return "failed";
  if (status === "pending" || status === "running" || status === "done" || status === "failed") {
    return status;
  }
  return "running";
}

export function upsertStep(steps: ProcessStep[], evt: StepEvt): ProcessStep[] {
  const step = evt.step || "step";
  const label = evt.label || step;
  const status = normStatus(evt.status);
  const next = steps.map((s) => ({ ...s }));

  let st = next.find((s) => s.step === step);
  if (!st) {
    st = {
      step,
      label,
      status,
      summary: "",
      elapsed_ms: null,
      reasoning: "",
      content: "",
      open: false,
      lane: evt.lane || "",
      role: evt.role || "",
    };
    next.push(st);
  }
  st.label = label;
  st.status = status;
  if (evt.lane) st.lane = evt.lane;
  if (evt.role) st.role = evt.role;
  if (evt.summary) st.summary = evt.summary;
  else if (evt.detail) st.summary = evt.detail;
  if (evt.elapsed_ms != null) st.elapsed_ms = evt.elapsed_ms;
  if (status === "done" || status === "failed") {
    st.open = false;
  }
  return next;
}

export function appendStream(steps: ProcessStep[], evt: LlmEvt): ProcessStep[] {
  const next = steps.map((s) => ({ ...s }));
  const known = evt.step && next.some((s) => s.step === evt.step);
  const running = [...next].reverse().find((s) => s.status === "running");
  const step = known
    ? evt.step
    : evt.step
      ? undefined
      : running?.step || next[next.length - 1]?.step;
  if (!step) return steps;
  const st = next.find((s) => s.step === step);
  if (!st) return steps;
  const typ = evt.type || evt.stream_type;
  const text = evt.text || "";
  if (typ === "restart") {
    st.reasoning = "";
    st.content = "";
  } else if (typ === "reasoning_delta") st.reasoning += text;
  else if (typ === "content_delta") st.content += text;
  st.open = true;
  return next;
}

export function replaySteps(list: unknown[]): {
  steps: ProcessStep[];
  lanes: import("./types").LanePlan[];
  cards: Record<string, import("./types").SignalCard>;
} {
  let steps: ProcessStep[] = [];
  let lanes: import("./types").LanePlan[] = [];
  const cards: Record<string, import("./types").SignalCard> = {};
  for (const e of list || []) {
    const row = e as Record<string, unknown>;
    if (row.kind === "card") {
      const card = (row.card || {}) as import("./types").SignalCard;
      const code = String(row.code || card.code || "");
      if (code) cards[code] = card;
      continue;
    }
    if (row.kind === "llm") {
      steps = appendStream(steps, row as LlmEvt);
    } else {
      const evt = row as StepEvt;
      steps = upsertStep(steps, evt);
      const planLanes = evt.data?.lanes;
      if (evt.step === "plan" && Array.isArray(planLanes)) lanes = planLanes;
    }
  }
  return { steps, lanes, cards };
}
