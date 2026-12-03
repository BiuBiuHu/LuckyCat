import type { TreeFile } from "./types";

const ARTIFACT_EXT = /\.(md|png|jpe?g|gif|webp)$/i;
const PROCESS_NAMES = new Set(["meta.json", "messages.ndjson", "latest_summary.json"]);

/** 报告和图片是分析产物。消息流水、摘要缓存、运行步骤不进文件栏。 */
export function isArtifactFile(file: { name?: string; kind?: string }): boolean {
  const name = file.name || "";
  if (!name || PROCESS_NAMES.has(name) || name.endsWith(".ndjson")) return false;
  if (file.kind === "md" || file.kind === "image") return true;
  return ARTIFACT_EXT.test(name);
}

export function artifactFiles(files?: TreeFile[]): TreeFile[] {
  return (files || []).filter(isArtifactFile);
}
