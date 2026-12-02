# LuckyCat Web（React SPA）

Vite + React + TypeScript。后端仍为 FastAPI，本目录只出静态资源。

## 开发

```bash
# 另开终端起 API（默认 :8000）
cd web && npm install && npm run dev
```

Vite 将 `/api` `/ws` `/healthz` 代理到 `http://127.0.0.1:8000`（可用 `VITE_PROXY_TARGET` 覆盖）。

## 构建 / 部署

```bash
npm run build   # → dist/
# nginx root → /opt/luckycat/web/dist ；现网过渡期仍用 frontend/
```

详见仓库 `docs/a-share-signal-agent/06-react-spa.md`。

## 文件区开源组件

- 树：`react-complex-tree`
- 编辑器：`@monaco-editor/react`（只读）
- Tab：「文件」常驻 + 点开文件可关多 Tab
