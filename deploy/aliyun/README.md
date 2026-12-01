# 阿里云 ECS · 前后端分离部署

## 架构

```text
浏览器
  → Nginx(:80/8080)  [frontend 容器]
       ├─ /           静态页（index.html / app.js）
       ├─ /api/*      反代 → api:8000
       └─ /ws         WebSocket 反代 → api:8000
  → FastAPI           [api 容器，PYTHONPATH=src]
       └─ luckycat 业务（行情 / 看板 / dry_run 流水线）
```

与 **Mac 自托管 Worker 上的旧一体式 UI**（`python -m luckycat ui`，默认 `:8765`）是**两套入口**：

| | Mac 旧 UI | 本方案（线上目标） |
|--|-----------|-------------------|
| 形态 | 单进程 HTTP+手写 WS | Nginx + FastAPI 分离 |
| 端口 | 8765 | 8080（可改） |
| 适用 | 本机/Worker 试跑 | ECS / Docker 公网访问 |
| 配置 | 本地 `portfolio.yaml` | 同左，经 compose volume |

**在 Cursor Secrets 配好 `LUCKYCAT_SSH_*` 之前，不要声称已上线。**

## Secrets（勿贴聊天）

| 名 | 用途 |
|----|------|
| `LUCKYCAT_SSH_HOST` | ECS 公网 IP / 域名 |
| `LUCKYCAT_SSH_USER` | SSH 用户 |
| `LUCKYCAT_SSH_PRIVATE_KEY` | 私钥全文 |
| 可选 `LUCKYCAT_SSH_PORT` | 默认 22 |
| 可选 `LUCKYCAT_REMOTE_DIR` | 默认 `/opt/luckycat` |
| 可选 `LUCKYCAT_HTTP_PORT` | 默认 8080 |

安全组需放行该 HTTP 端口（及 SSH）。

## 本机先验证（无需 Secrets）

```bash
# 在仓库根目录
docker compose up -d --build
curl -fsS http://127.0.0.1:8080/healthz
open http://127.0.0.1:8080/
```

无 Docker 时：

```bash
# 终端 1 — API
pip install -r backend/requirements.txt
cd backend && PYTHONPATH=../src uvicorn app.main:app --host 127.0.0.1 --port 8000

# 终端 2 — 静态前端（把 API 指到 8000）
# 编辑 frontend/index.html 里 window.__LUCKYCAT__.apiBase = "http://127.0.0.1:8000"
python3 -m http.server 8080 --directory frontend --bind 127.0.0.1
```

## Secrets 就绪后上 ECS

```bash
export LUCKYCAT_SSH_HOST=...
export LUCKYCAT_SSH_USER=...
export LUCKYCAT_SSH_PRIVATE_KEY="..."   # 或 LUCKYCAT_SSH_IDENTITY_FILE=
bash deploy/aliyun/ecs-deploy.sh
```

脚本缺任一必要 Secret 会以退出码 2 失败并打印 `MISSING_SECRET`，**不会**假装部署成功。
