export type SseHandler = (event: string, data: unknown) => void;

/** 解析 fetch ReadableStream 的 text/event-stream（含 Cloudflare keepalive 注释）。 */
export async function readSseStream(
  resp: Response,
  onEvent: SseHandler,
  signal?: AbortSignal
): Promise<void> {
  if (!resp.body) throw new Error("无响应体");
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    if (signal?.aborted) {
      try {
        await reader.cancel();
      } catch {
        /* ignore */
      }
      throw new DOMException("Aborted", "AbortError");
    }
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const chunks = buf.split("\n\n");
    buf = chunks.pop() || "";
    for (const chunk of chunks) {
      if (!chunk.trim() || chunk.trimStart().startsWith(":")) continue;
      const lines = chunk.split("\n");
      let ev = "message";
      let data = "";
      for (const line of lines) {
        if (line.startsWith("event:")) ev = line.slice(6).trim();
        if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (!data) continue;
      try {
        onEvent(ev, JSON.parse(data));
      } catch {
        /* ignore bad json */
      }
    }
  }
}
