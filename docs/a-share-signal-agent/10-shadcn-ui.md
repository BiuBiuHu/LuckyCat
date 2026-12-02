---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 10 · shadcn/ui + Radix 接入

> 偏好已定：React 业务 UI 用 **shadcn/ui + Radix**，不用 Ant Design / MUI。

## 范围（本批）

- Tailwind CSS v4（`@tailwindcss/vite`）+ `src/styles/globals.css` 主题变量对齐 shell 青绿纸面色板。
- Primitives：`Button` · `Input` · `Label` · `Table` · `Tabs` · `Dialog` · `DropdownMenu`。
- 优先改写：**登录**、**关注添加**、**盯盘**页。
- **保留**：Shell 自写布局、`react-resizable-panels`、Monaco、`lucide-react`、既有 chat/holdings CSS。
- 不做整站一次重写。

## 路径

| 项 | 位置 |
|----|------|
| 配置 | `web/components.json` |
| 工具 | `web/src/lib/utils.ts`（`cn`） |
| 组件 | `web/src/components/ui/*` |
