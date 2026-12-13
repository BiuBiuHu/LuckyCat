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
  lane: string;
  role: string;
};

export type LanePlan = {
  code: string;
  name: string;
  depth: "full" | "lite";
  held: boolean;
  reason?: string;
};

export type SignalCard = {
  code: string;
  name?: string;
  action?: string;
  confidence?: string;
  one_liner?: string | null;
  depth?: "full" | "lite";
  generated_at?: string;
  in_portfolio?: boolean;
  fallback?: string[];
  stop_loss?: number | null;
  take_profit?: number | null;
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
  attachments?: MessageAttachment[];
  report?: ChatReport;
  summary?: { gate?: string };
};

export type MessageAttachment = {
  name: string;
  title?: string;
  kind?: string;
  mime?: string;
  source?: string;
  /** 发送瞬间本地预览；落盘后改用会话文件 URL */
  preview_url?: string;
};

export type UserMessage = {
  id: string;
  role: "user";
  content: string;
  attachments?: MessageAttachment[];
};

export type AssistantMessage = {
  id: string;
  role: "assistant";
  runId?: string;
  live: boolean;
  steps: ProcessStep[];
  lanes: LanePlan[];
  cards: Record<string, SignalCard>;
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
