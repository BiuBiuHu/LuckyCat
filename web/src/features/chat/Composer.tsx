import { useRef } from "react";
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
    el.style.height = `${Math.min(140, el.scrollHeight)}px`;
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
        <button
          type="button"
          disabled={busy}
          onClick={() => onDaily?.()}
        >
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
              const next = [...pendingImages];
              for (const f of files) {
                if (next.length >= 3) break;
                if (!/^image\/(jpeg|png|gif|webp)$/i.test(f.type)) continue;
                if (f.size > 4 * 1024 * 1024) {
                  onStatus?.("err", "图片超过 4MB，请压缩后重试");
                  continue;
                }
                try {
                  const data_url = await fileToDataUrl(f);
                  next.push({ name: f.name || "upload.png", data_url, mime: f.type });
                } catch {
                  onStatus?.("err", "读取图片失败");
                }
              }
              onPendingImages(next);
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
      <p className="composer-foot">研究信号由模型生成，不构成投资建议；请谨慎参考。</p>
    </form>
  );
}
