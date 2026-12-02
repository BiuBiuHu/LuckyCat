/**
 * 聊天附图压缩（粘贴 / 选图共用）。
 *
 * 库：browser-image-compression（成熟、浏览器 Canvas + 可选 WebWorker）
 * 目标：体积明显下降，OCR/观感尽量不掉；不改后端 vision `detail`。
 *
 * 默认参数（OCR 可读优先）：
 * - maxWidthOrHeight: 1920（长边；保留常见手机/桌面截图可读性）
 * - initialQuality: 0.88（JPEG/WebP 起点偏高，少糊小字）
 * - maxSizeMB: 1.2（压后目标体积；库可能多轮逼近）
 * - useWebWorker: true
 * - 保留原 MIME（不强制转 JPEG，PNG 截图锐度更好）
 * - GIF：跳过压缩（动图/编解码支持弱，原样走门禁）
 */
import imageCompression from "browser-image-compression";

/** 压前可接受的原文件上限（先压再卡 4MB 出门） */
export const RAW_MAX_BYTES = 12 * 1024 * 1024;
/** 压后仍须 ≤ 此值才可附带（与历史 4MB 门禁衔接） */
export const OUT_MAX_BYTES = 4 * 1024 * 1024;
/** 过小图跳过（图标/表情）；截图即使 <1MB 仍可能因长边需缩小 */
export const SKIP_IF_UNDER_BYTES = 80 * 1024;

export const CHAT_IMAGE_COMPRESS = {
  maxWidthOrHeight: 1920,
  maxSizeMB: 1.2,
  initialQuality: 0.88,
  useWebWorker: true,
} as const;

export type CompressChatImageResult = {
  file: File;
  data_url: string;
  mime: string;
  bytes_before: number;
  bytes_after: number;
  skipped: boolean;
  reason?: string;
};

function renameKeepingStem(original: string, mime: string): string {
  const stem = (original || "paste").replace(/\.[^.]+$/, "") || "paste";
  const ext =
    mime === "image/jpeg"
      ? ".jpg"
      : mime === "image/png"
        ? ".png"
        : mime === "image/webp"
          ? ".webp"
          : mime === "image/gif"
            ? ".gif"
            : "";
  return `${stem}${ext}`;
}

async function fileToDataUrl(file: File): Promise<string> {
  return imageCompression.getDataUrlFromFile(file);
}

/**
 * 压缩单张聊天附图。GIF 原样；过小则跳过；失败时回退原文件（仍由调用方做 OUT 门禁）。
 */
export async function compressChatImage(file: File): Promise<CompressChatImageResult> {
  const bytes_before = file.size;
  const mimeIn = (file.type || "").toLowerCase();

  if (mimeIn === "image/gif") {
    const data_url = await fileToDataUrl(file);
    return {
      file,
      data_url,
      mime: mimeIn,
      bytes_before,
      bytes_after: file.size,
      skipped: true,
      reason: "gif-passthrough",
    };
  }

  if (bytes_before <= SKIP_IF_UNDER_BYTES) {
    // 小图仍跑一遍「仅当超长边」代价低；库会按 maxWidthOrHeight 判断。
    // 为减少无意义重编码，小图直接跳过。
    const data_url = await fileToDataUrl(file);
    return {
      file,
      data_url,
      mime: mimeIn || "image/jpeg",
      bytes_before,
      bytes_after: file.size,
      skipped: true,
      reason: "already-small",
    };
  }

  try {
    const compressed = await imageCompression(file, {
      maxSizeMB: CHAT_IMAGE_COMPRESS.maxSizeMB,
      maxWidthOrHeight: CHAT_IMAGE_COMPRESS.maxWidthOrHeight,
      initialQuality: CHAT_IMAGE_COMPRESS.initialQuality,
      useWebWorker: CHAT_IMAGE_COMPRESS.useWebWorker,
      // 不设 fileType：尽量保留 PNG/JPEG/WebP 原格式
    });
    const mime = (compressed.type || mimeIn || "image/jpeg").toLowerCase();
    const named = new File([compressed], renameKeepingStem(file.name, mime), {
      type: mime,
      lastModified: Date.now(),
    });
    // 若压后反而更大，保留原文件
    const chosen = named.size < bytes_before ? named : file;
    const data_url = await fileToDataUrl(chosen);
    return {
      file: chosen,
      data_url,
      mime: (chosen.type || mime).toLowerCase(),
      bytes_before,
      bytes_after: chosen.size,
      skipped: chosen === file,
      reason: chosen === file ? "compress-grew" : undefined,
    };
  } catch {
    const data_url = await fileToDataUrl(file);
    return {
      file,
      data_url,
      mime: mimeIn || "image/jpeg",
      bytes_before,
      bytes_after: file.size,
      skipped: true,
      reason: "compress-failed",
    };
  }
}
