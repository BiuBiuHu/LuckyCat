---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 06 · React SPA 前后端分离迁移方案

任务：T-51「React 前端前后端分离」  
仓库：https://github.com/BiuBiuHu/LuckyCat  
线上：`https://ecardaily.top` · `/opt/luckycat` · nginx + `luckycat-api`  
安全边界不变：研究信号 ≠ 投资建议；无自动下单；密钥不进代码 / 日志 / git / 前端包。

## 1. 目标架构

```
浏览器 ──静态──▶ nginx (/opt/luckycat/web/dist)
       ──/api/*──▶ FastAPI :8000（仅 JSON / SSE / WS）
       ──/ws──────▶ FastAPI
```

| 层 | 技术 | 职责 |
|----|------|------|
| 前端 | **Vite + React 18 + TypeScript** | 全部 UI：持仓 / 对话三栏 / 日更 / 右栏文件 IDE |
| 后端 | **现有 Python FastAPI**（`backend/app` + `src/luckycat`） | 只提供 API；不再托管业务 HTML（`console.html` 已下线） |
| 网关 | nginx | `try_files` SPA；`/api` `/ws` `/healthz` 反代；SSE 长超时 |

## 2. 目录结构（目标）

```
LuckyCat/
  web/                          # React SPA（Vite）
    package.json
    vite.config.ts
    index.html
    src/
      main.tsx
      App.tsx
      api/                      # fetch / SSE 封装，apiBase 可配置
      styles/                   # 从 chat.css 抽 token + 布局
      layouts/Shell.tsx         # 左 rail + 主舞台 + 右栏
      views/
        HoldingsView.tsx
        ChatView.tsx            # 左会话 / 中气泡+胶囊 / 右文件 IDE
        DailyView.tsx
      features/
        chat/                   # thread、composer、SSE
        files/                  # 文件树 Tab + 多文件 Tab + 编辑器
        holdings/
        daily/
      components/               # 通用 UI
    public/
  backend/                      # 不变：FastAPI 入口
  src/luckycat/                 # 不变：领域逻辑
  frontend/                     # 过渡期：现网静态壳（IDE Tab 先在此落地）
                                # SPA 切流后改为只读归档或删除
  deploy/nginx-luckycat.conf    # root → web/dist
```

过渡期允许 `frontend/` 与 `web/` 并存；**nginx root 切到 `web/dist` 即算 SPA 上线**。

## 3. Vite / React 约定

- 包管理：`npm`（与云环境 Node 22 对齐）
- 路径别名：`@/` → `src/`
- 开发代理：`vite.config.ts` 把 `/api` `/ws` `/healthz` 转到 `http://127.0.0.1:8000`
- 生产：`npm run build` → `web/dist`；无 SSR
- 环境变量：仅 `VITE_API_BASE`（默认 `""` 走同域）；**禁止**任何 `VITE_*KEY*` / secret
- React 模式：函数组件 + hooks；列表/树用成熟库，不自研半吊子 IDE

## 4. API 边界（后端只出 API）

前端只消费现有路由（契约保持，可加字段不可删）：

| 区域 | 方法 | 路径 |
|------|------|------|
| 健康 / 状态 | GET | `/healthz` `/api/status` |
| 持仓大盘 | GET | `/api/dashboard` `/api/holdings` `/api/board` |
| 刷新 / 复盘 | POST | `/api/refresh` `/api/run-portfolio` `/api/run-symbol` |
| 日更 / 账本 | GET | `/api/alerts` `/api/ledger` `/api/release-window` `/api/watch/status` |
| 日更跑批 | POST | `/api/run-daily` `/api/notify/test` |
| 对话 | POST | `/api/chat` `/api/chat/stream`（SSE） `/api/chat/cancel` |
| 会话 / 文件 | GET | `/api/conversations` `…/messages` `…/files` `…/files/{name}` |
| Run 产物 | GET | `/api/runs` `/api/runs/{id}` `…/files` `…/files/{name}` |
| 实时 | WS | `/ws` |

规则：

1. FastAPI **不再** `FileResponse` 业务前端；静态一律 nginx。
2. CORS：生产同域，无需放宽；本地 Vite 用代理。
3. SSE：nginx 已 `proxy_buffering off` + 900s；前端用 `fetch` + `ReadableStream`（与现 `chat.js` 一致）。
4. 文件内容：文本走 API 字符串；图片用同域 URL 进 `<img>` / Monaco 不承载二进制。
5. 密钥与交易：前端零密钥；无下单 API；`dry_run` 默认不变。

## 5. 与现网 UI 的对应

| 现网（`frontend/`） | React SPA |
|---------------------|-----------|
| `.shell` + `.rail` 三视图 | `<Shell>` + `HoldingsView` / `ChatView` / `DailyView` |
| Harness：`.session-pane` / `.thread` / `.files` | `ChatView` 三栏 |
| 右栏「本对话文件」列表 + 下方预览 | **IDE Tab 栏**：固定「文件」Tab（仅树）+ 点开文件旁开可关 Tab |
| DIY `tree-row` + CodeMirror 单例预览 | **开源**：树 `react-complex-tree`（或 jsTree 过渡）+ 编辑器 `@monaco-editor/react`（过渡期 CodeMirror 5）+ Tab 条自建极薄壳或 `dockview` |
| `chat.css` 色板 / Fraunces+DM Sans | 抽 CSS variables，禁止紫白仪表盘套路 |
| `window.__LUCKYCAT__.apiBase` | `import.meta.env.VITE_API_BASE` |
| `?v=cache-bust` | Vite 内容哈希 |

### 5.1 文件区交互（产品不变）

1. 「文件」是右栏常驻 Tab，**只放树**（会话文件 + `runs/`）。
2. 单击文件 → 若未打开则 **在旁新建 Tab**；已打开则聚焦。
3. Tab 可关；关完后回到「文件」。
4. 文本 Tab：**全高**只读编辑器（行号、换行）；图片 Tab：全高媒体区。
5. 树刷新不关掉已打开 Tab（按 `conversationId/runId/name` 为稳定 id）。

### 5.2 开源组件选型

| 能力 | 过渡期（现 `frontend/`） | React 目标 |
|------|-------------------------|------------|
| 文件树 | **jsTree 3.3**（jQuery 插件，CDN） | **lucide-react** 图标 + 现代 FileTree（字号加大） |
| 编辑器 | **CodeMirror 5**（已用） | **Monaco**（`@monaco-editor/react`）只读 |
| 分栏 | 固定宽 | **react-resizable-panels**（对话区 ↔ 文件栏可拖） |
| Tab 栏 | 轻量 IDE tab strip（可关、多开） | 同交互 + lucide 文件类型图标 |
| Markdown 气泡 | marked | `react-markdown` + 消毒 |

原则：树图标 / 编辑器 / 分栏用成熟开源；FileTree 仅为 lucide 组合壳。

## 6. nginx / 部署

```nginx
root /opt/luckycat/web/dist;
index index.html;
location / { try_files $uri $uri/ /index.html; }
# /api /api/chat/stream /ws /healthz 保持现配置
```

发布步骤：

1. `cd web && npm ci && npm run build`
2. rsync/scp `web/dist` → ECS `/opt/luckycat/web/dist`
3. 更新 nginx `root`（一次）并 `nginx -t && reload`
4. 后端照旧：`luckycat-api` systemd，不打包进前端

回滚：nginx `root` 切回 `/opt/luckycat/frontend`。

## 7. 里程碑

| # | 里程碑 | 状态 | 完成标准 |
|---|--------|------|----------|
| M1 | 现网 IDE 文件 Tab | **完成**（`?v=20261202-ide-tabs`） | 「文件」Tab 仅 jsTree；点文件旁开可关 Tab；CodeMirror 全高；ECS 截图 |
| M2 | 本方案文档 | **完成** | 本文件 |
| M3 | Vite/React 脚手架 | **完成** | `web/` 可 `npm run build`；代理 `/api`；Shell 三视图 + FilesIde（react-complex-tree + Monaco） |
| M4 | 迁对话+文件 IDE | **完成**（`web/`） | Chat 三栏 + `/api/chat/stream` SSE + FilesIde（树 Tab / 多文件 Tab / Monaco）对齐 M1 |
| M5 | 迁持仓 / 日更 | **完成**（`web/`） | 持仓大盘+为何侧栏；日更 alerts/ledger/window/md；跑复盘/日更 |
| M6 | nginx 切 `web/dist` | **完成** | 公网默认 SPA（含可拖分栏 + lucide 文件树）；`frontend/` 留作回滚 |

安全与产品红线全程不变。每完成一里程碑向 T-51 回报。

## 8. 非目标（本迁移不做）

- 不改 LLM 模型 / thinking 策略
- 不引入自动交易
- 不把 Postgres / 密钥逻辑挪到前端
- 不做 SSR / Next 全栈（部署面保持「静态 + Python API」）
