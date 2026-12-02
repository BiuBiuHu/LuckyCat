import { useEffect, useRef } from "react";
import type { PendingImage } from "./types";

type Props = {
  busy: boolean;
  value: string;
  onChange: (v: string) => void;
  pendingImages: PendingImage[];
  onPendingImages: (imgs: PendingImage[]) => void;
  onSend: (text: string) => void;
  onDaily?: () => void;
  onStatus?: (kind: "err", text: string) => void;
};

const CHIPS = [
  { q: "今天持仓哪些该卖、哪些可加仓？", label: "今日复盘" },
  { q: "当前流动性门控是什么？MLF/OMO 怎么看？", label: "流动性门控" },
  { q: "513310 该不该卖？", label: "513310 深研" },
];

const MAX_IMAGES = 3;
const MAX_BYTES = 4 * 1024 * 1024;
const ACCEPT = /^image\/(jpeg|png|gif|webp)$/i;

function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

export function Composer({
  busy,
  value,
  onChange,
  pendingImages,
  onPendingImages,
  onSend,
  onDaily,
  onStatus,
}: Props) {
  const taRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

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
    const next = [...pendingImages];
    for (const f of files) {
      if (next.length >= MAX_IMAGES) {
        onStatus?.("err", `最多附带 ${MAX_IMAGES} 张图片`);
        break;
      }
      if (!ACCEPT.test(f.type)) continue;
      if (f.size > MAX_BYTES) {
        onStatus?.("err", "图片超过 4MB，请压缩后重试");
        continue;
      }
      try {
        const data_url = await fileToDataUrl(f);
        const stamp = Date.now().toString(36);
        next.push({
          name: f.name || `paste-${stamp}.png`,
          data_url,
          mime: f.type,
        });
      } catch {
        onStatus?.("err", "读取图片失败");
      }
    }
    if (next.length !== pendingImages.length) onPendingImages(next);
  };

  return (
    <form
      className="composer"
      onSubmit={(e) => {
        e.preventDefault();
        onSend(value);
        onChange("");
        requestAnimationFrame(autoGrow);
      }}
    >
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
        <label className="attach-btn" title="上传图片（DeepSeek 识别）">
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
            const fromItems = Array.from(cd.items || [])
              .filter((it) => ACCEPT.test(it.type))
              .map((it) => it.getAsFile())
              .filter((f): f is File => !!f);
            const fromFiles = Array.from(cd.files || []).filter((f) => ACCEPT.test(f.type));
            const seen = new Set<File>();
            const images: File[] = [];
            for (const f of [...fromItems, ...fromFiles]) {
              if (seen.has(f)) continue;
              seen.add(f);
              images.push(f);
            }
            if (!images.length) return;
            e.preventDefault();
            void appendImageFiles(images);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              onSend(value);
              onChange("");
              requestAnimationFrame(autoGrow);
            }
          }}
        />
        <button className="send" type="submit" disabled={busy} aria-label="发送">
          ↑
        </button>
      </div>
      <p className="composer-foot">研究信号由模型生成，不构成投资建议；请谨慎参考。可粘贴图片。</p>
    </form>
  );
}
