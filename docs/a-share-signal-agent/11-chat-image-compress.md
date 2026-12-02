---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 11 · 聊天附图前端压缩

完整说明见 Agent Store `docs/a-share-signal-agent/11-chat-image-compress.md`。

- 库：`browser-image-compression`
- 入口：`web/src/features/chat/compressChatImage.ts` → `Composer.tsx`
- 默认：长边 1920 · quality 0.88 · maxSizeMB 1.2 · 保留 MIME · GIF 跳过
- 门禁：压前 ≤12MB，压后 ≤4MB；不改后端 vision `detail`
