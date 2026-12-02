import type { ProcessStep } from "./types";

type StepEvt = {
  step?: string;
  label?: string;
  status?: string;
  summary?: string;
  detail?: string;
  elapsed_ms?: number | null;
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
  let current = next.find((s) => s.status === "running")?.step || null;

  if (status === "running" && current && current !== step) {
    const prev = next.find((s) => s.step === current);
    if (prev && prev.status === "running") {
      prev.status = "done";
      prev.summary = prev.summary || "（已切换）";
      prev.open = false;
    }
  }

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
      open: status === "running",
    };
    next.push(st);
  }
  st.label = label;
  st.status = status;
  if (evt.summary) st.summary = evt.summary;
  else if (evt.detail) st.summary = evt.detail;
  if (evt.elapsed_ms != null) st.elapsed_ms = evt.elapsed_ms;
  if (status === "running") {
    st.open = true;
  }
  if (status === "done" || status === "failed") {
    st.open = false;
  }
  return next;
}

export function appendStream(steps: ProcessStep[], evt: LlmEvt): ProcessStep[] {
  const next = steps.map((s) => ({ ...s }));
  const running = [...next].reverse().find((s) => s.status === "running");
  const step =
    evt.step && next.some((s) => s.step === evt.step)
      ? evt.step
      : running?.step || next[next.length - 1]?.step;
  if (!step) return steps;
  const st = next.find((s) => s.step === step);
  if (!st) return steps;
  const typ = evt.type || evt.stream_type;
  const text = evt.text || "";
  if (typ === "reasoning_delta") st.reasoning += text;
  else if (typ === "content_delta") st.content += text;
  st.open = true;
  return next;
}

export function replaySteps(list: unknown[]): ProcessStep[] {
  let steps: ProcessStep[] = [];
  for (const e of list || []) {
    const row = e as Record<string, unknown>;
    if (row.kind === "llm") {
      steps = appendStream(steps, row as LlmEvt);
    } else {
      steps = upsertStep(steps, row as StepEvt);
    }
  }
  return steps;
}
