import { useEffect, useRef } from "react";
import {
  compressChatImage,
  OUT_MAX_BYTES,
  RAW_MAX_BYTES,
} from "./compressChatImage";
import type { PendingImage } from "./types";

type Props = {
  busy: boolean;
  value: string;
  onChange: (v: string) => void;
  pendingImages: PendingImage[];
  onPendingImages: (imgs: PendingImage[]) => void;
  onSend: (text: string) => void;
  onCancel?: () => void;
  onDaily?: () => void;
  onStatus?: (kind: "err", text: string) => void;
};

const CHIPS = [
  { q: "今天持仓哪些该卖、哪些可加仓？", label: "今日复盘" },
  {
    q: "当前大环境风险灯色是什么？绿/黄/红分别意味着什么？MLF/OMO 怎么看？",
    label: "大环境风险",
  },
  { q: "513310 该不该卖？", label: "513310 深研" },
];

const MAX_IMAGES = 3;
const ACCEPT = /^image\/(jpeg|png|gif|webp)$/i;

function fileKey(f: File): string {
  return `${f.type}|${f.size}|${f.lastModified}|${f.name}`;
}

function fmtKb(n: number): string {
  return `${Math.max(1, Math.round(n / 1024))}KB`;
}

export function Composer({
  busy,
  value,
  onChange,
  pendingImages,
  onPendingImages,
  onSend,
  onCancel,
  onDaily,
  onStatus,
}: Props) {
  const taRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const pendingRef = useRef(pendingImages);
  pendingRef.current = pendingImages;
  const pasteLock = useRef(false);

  const autoGrow = () => {
    const el = taRef.current;
    if (!el) return;
    el.style.height = "auto";
    const next = Math.min(140, el.scrollHeight);
    el.style.height = `${next}px`;
    // 仅真正超出最大高度时才出现竖滚动条，避免空态/单行假溢出
    el.style.overflowY = el.scrollHeight > 140 ? "auto" : "hidden";
  };

  useEffect(() => {
    autoGrow();
  }, [value]);

  const appendImageFiles = async (files: File[]) => {
    if (!files.length) return;
    const next = [...pendingRef.current];
    const seenData = new Set(next.map((p) => p.data_url));
    const seenKeys = new Set<string>();

    for (const f of files) {
      const key = fileKey(f);
      if (seenKeys.has(key)) continue;
      seenKeys.add(key);

      if (next.length >= MAX_IMAGES) {
        onStatus?.("err", `最多附带 ${MAX_IMAGES} 张图片`);
        break;
      }
      if (!ACCEPT.test(f.type)) continue;
      if (f.size > RAW_MAX_BYTES) {
        onStatus?.("err", "图片超过 12MB，请先缩小后重试");
        continue;
      }
      try {
        const compressed = await compressChatImage(f);
        if (compressed.bytes_after > OUT_MAX_BYTES) {
          onStatus?.(
            "err",
            `压缩后仍超过 4MB（${fmtKb(compressed.bytes_before)}→${fmtKb(compressed.bytes_after)}），请换图`
          );
          continue;
        }
        if (seenData.has(compressed.data_url)) continue;
        seenData.add(compressed.data_url);
        const stamp = Date.now().toString(36);
        next.push({
          name: compressed.file.name || f.name || `paste-${stamp}.jpg`,
          data_url: compressed.data_url,
          mime: compressed.mime,
        });
      } catch {
        onStatus?.("err", "读取或压缩图片失败");
      }
    }
    if (next.length !== pendingRef.current.length) {
      pendingRef.current = next;
      onPendingImages(next);
    }
  };

  const collectPasteImages = (cd: DataTransfer): File[] => {
    // Prefer FileList; items often duplicate the same blob as a second File.
    const fromFiles = Array.from(cd.files || []).filter((f) => ACCEPT.test(f.type));
    if (fromFiles.length) {
      const seen = new Set<string>();
      return fromFiles.filter((f) => {
        const k = fileKey(f);
        if (seen.has(k)) return false;
        seen.add(k);
        return true;
      });
    }
    const seen = new Set<string>();
    const out: File[] = [];
    for (const it of Array.from(cd.items || [])) {
      if (!ACCEPT.test(it.type)) continue;
      const f = it.getAsFile();
      if (!f) continue;
      const k = fileKey(f);
      if (seen.has(k)) continue;
      seen.add(k);
      out.push(f);
    }
    return out;
  };

  return (
    <form
      className="composer"
      onSubmit={(e) => {
        e.preventDefault();
        if (busy) return;
        onSend(value);
        onChange("");
        requestAnimationFrame(autoGrow);
      }}
    >
      {!pendingImages.length ? (
        <div className="chips">
          {CHIPS.map((c) => (
            <button
              key={c.label}
              type="button"
              disabled={busy}
              onClick={() => {
                onChange(c.q);
                onSend(c.q);
                onChange("");
              }}
            >
              {c.label}
            </button>
          ))}
          <button type="button" disabled={busy} onClick={() => onDaily?.()}>
            跑日更（台账+告警）
          </button>
        </div>
      ) : null}
      {pendingImages.length ? (
        <div className="attach-row">
          {pendingImages.map((img, i) => (
            <div className="attach-thumb" key={`${img.name}-${i}`}>
              <img src={img.data_url} alt={img.name} />
              <button
                type="button"
                aria-label="移除"
                onClick={() => onPendingImages(pendingImages.filter((_, j) => j !== i))}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      ) : null}
      <div className="composer-capsule">
        <label className="attach-btn" title="上传图片（自动压缩后 DeepSeek 识别）">
          <input
            ref={fileRef}
            type="file"
            accept="image/jpeg,image/png,image/gif,image/webp"
            multiple
            hidden
            onChange={async () => {
              const files = Array.from(fileRef.current?.files || []);
              if (fileRef.current) fileRef.current.value = "";
              await appendImageFiles(files);
            }}
          />
          +
        </label>
        <textarea
          ref={taRef}
          rows={1}
          value={value}
          disabled={busy}
          placeholder="分配任务或提出任何问题…"
          autoComplete="off"
          onChange={(e) => {
            onChange(e.target.value);
            autoGrow();
          }}
          onPaste={(e) => {
            const cd = e.clipboardData;
            if (!cd) return;
            const images = collectPasteImages(cd);
            if (!images.length) return;
            e.preventDefault();
            if (pasteLock.current) return;
            pasteLock.current = true;
            void appendImageFiles(images).finally(() => {
              window.setTimeout(() => {
                pasteLock.current = false;
              }, 250);
            });
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              if (busy) return;
              onSend(value);
              onChange("");
              requestAnimationFrame(autoGrow);
            }
          }}
        />
        {busy ? (
          <button
            className="send send-stop"
            type="button"
            aria-label="停止"
            title="停止生成"
            onClick={() => onCancel?.()}
          >
            <span className="send-stop-icon" aria-hidden />
          </button>
        ) : (
          <button className="send" type="submit" aria-label="发送">
            ↑
          </button>
        )}
      </div>
      <p className="composer-foot">
        研究信号由模型生成，不构成投资建议；请谨慎参考。可粘贴图片（自动压缩）。
      </p>
    </form>
  );
}
