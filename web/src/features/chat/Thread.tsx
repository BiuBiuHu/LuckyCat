import { useMemo, useState } from "react";
import { LoadingState } from "@/components/LoadingState";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { apiUrl } from "@/api/client";
import { ChatMarkdown } from "./ChatMarkdown";
import { ProcessPanel } from "./ProcessPanel";
import { SignalCardList } from "./SignalCardList";
import { ReportCard } from "./ReportCard";
import type { MessageAttachment, ThreadMessage } from "./types";

type Props = {
  messages: ThreadMessage[];
  conversationId?: string;
  opening?: boolean;
  threadError?: string;
  onRetryOpen?: () => void;
  onCancel: () => void;
  onOpenReport: (msgId: string) => void;
  onVerify: (msgId: string) => void;
  onToggleSteps: (msgId: string, open: boolean) => void;
};

function attachmentSrc(att: MessageAttachment, conversationId?: string): string {
  if (att.preview_url) return att.preview_url;
  if (!conversationId || !att.name) return "";
  return apiUrl(
    `/api/conversations/${encodeURIComponent(conversationId)}/files/${encodeURIComponent(att.name)}`
  );
}

function displayUserText(content: string, hasAttachments: boolean): string {
  if (!hasAttachments) return content;
  return content
    .replace(/\n*\[附图片\s*×\d+\]\s*$/u, "")
    .replace(/\n*\[附图\]\s*$/u, "")
    .replace(/\n*\[识图提取\][\s\S]*$/u, "")
    .trim();
}

export function Thread({
  messages,
  conversationId = "",
  opening = false,
  threadError = "",
  onRetryOpen,
  onCancel,
  onOpenReport,
  onVerify,
  onToggleSteps,
}: Props) {
  const pending = opening || !!threadError;
  const [lightbox, setLightbox] = useState<{ url: string; title: string } | null>(
    null
  );
  const lightboxOpen = useMemo(() => !!lightbox, [lightbox]);

  return (
    <div className={`thread${pending ? " thread-loading" : ""}`} aria-live="polite" aria-busy={opening}>
      {opening ? (
        <LoadingState loading loadingLabel="正在打开会话…" />
      ) : threadError ? (
        <LoadingState error={threadError} onRetry={onRetryOpen} />
      ) : null}
      {pending
        ? null
        : messages.map((m) => {
        if (m.role === "user") {
          const attachments = m.attachments || [];
          const text = displayUserText(m.content, attachments.length > 0);
          return (
            <div className="msg user" key={m.id}>
              <div className="bubble">
                {text ? <div className="user-text">{text}</div> : null}
                {attachments.length > 0 ? (
                  <div className="user-attachments" aria-label="附图">
                    {attachments.map((att) => {
                      const src = attachmentSrc(att, conversationId);
                      if (!src) return null;
                      const title = att.title || att.name;
                      return (
                        <button
                          type="button"
                          key={`${m.id}-${att.name}`}
                          className="user-att-thumb"
                          title={title}
                          onClick={() => setLightbox({ url: src, title })}
                        >
                          <img src={src} alt={title} loading="lazy" decoding="async" />
                        </button>
                      );
                    })}
                  </div>
                ) : null}
              </div>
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
      <Dialog
        open={lightboxOpen}
        onOpenChange={(open) => {
          if (!open) setLightbox(null);
        }}
      >
        <DialogContent className="ide-image-lightbox max-w-[min(96vw,1120px)] border-0 bg-transparent p-2 shadow-none sm:max-w-[min(96vw,1120px)]">
          <DialogHeader className="sr-only">
            <DialogTitle>{lightbox?.title || "图片预览"}</DialogTitle>
          </DialogHeader>
          {lightbox ? <img src={lightbox.url} alt={lightbox.title} /> : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}
