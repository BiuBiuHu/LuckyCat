import type { ConversationNode } from "@/features/files/types";

export type ChatStatusKind = "live" | "busy" | "err";

export type ProcessStep = {
  step: string;
  label: string;
  status: "pending" | "running" | "done" | "failed";
  summary: string;
  elapsed_ms: number | null;
  reasoning: string;
  content: string;
  open: boolean;
};

export type ChatReport = {
  title?: string;
  filename?: string;
  markdown?: string;
};

export type ChatResult = {
  conversation_id?: string;
  run_id?: string;
  intent?: string;
  elapsed_s?: number | string;
  wall_s?: string;
  first_token_ms?: number;
  assistant_text?: string;
  signal_update_note?: string;
  signal_updated?: boolean;
  files?: unknown[];
  report?: ChatReport;
  summary?: { gate?: string };
};

export type UserMessage = {
  id: string;
  role: "user";
  content: string;
};

export type AssistantMessage = {
  id: string;
  role: "assistant";
  runId?: string;
  live: boolean;
  steps: ProcessStep[];
  stepsOpen: boolean;
  elapsedLabel: string;
  bodyText: string;
  conclusion: string;
  errorText: string;
  result: ChatResult | null;
  showCancel: boolean;
};

export type ThreadMessage = UserMessage | AssistantMessage;

export type PendingImage = {
  name: string;
  data_url: string;
  mime: string;
};

export type { ConversationNode };
