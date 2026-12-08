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

**在 Cursor Secrets 配好凭据之前，不要声称已上线。**

## 怎么连你这台 ECS（两种）

目标机（截图）：公网 `8.130.141.78` · 实例 `i-0jlhpu6mpbzqhh26j1f6` · 地域 **华北6 乌兰察布** `cn-wulanchabu` · Alibaba Cloud Linux 3 · 2C2G。

### A. Workbench CLI（推荐，Agent 原生；可不靠公网 SSH）

本环境已安装：`workbench`（`/usr/local/bin/workbench`）。

```bash
# 1) Secrets 里放 RAM 用户 AK（最小权限见阿里云文档 ecs-workbench:* 等）
#    ALIBABA_CLOUD_ACCESS_KEY_ID
#    ALIBABA_CLOUD_ACCESS_KEY_SECRET
bash deploy/aliyun/workbench-auth.sh          # 写入 ~/.workbench/config.json
workbench list ecs -r cn-wulanchabu           # 应能看到实例
workbench exec -r cn-wulanchabu -i i-0jlhpu6mpbzqhh26j1f6 -c "uname -a"
bash deploy/aliyun/workbench-deploy.sh        # 上传 + docker compose
```

### B. 经典 SSH（公网 IP）

Secrets：`LUCKYCAT_SSH_HOST=8.130.141.78`、`LUCKYCAT_SSH_USER`、`LUCKYCAT_SSH_PRIVATE_KEY`（长期密钥注释 `luckycat-deploy`）  

- **原生 SPA（推荐）**：`bash scripts/deploy-ecs.sh` — 详见 [`docs/deploy-ecs-ssh-secrets.md`](../../docs/deploy-ecs-ssh-secrets.md)
- Docker / 旧 frontend 路径：`bash deploy/aliyun/ecs-deploy.sh`

## Secrets（勿贴聊天）

| 名 | 用途 |
|----|------|
| `ALIBABA_CLOUD_ACCESS_KEY_ID` / `SECRET` | Workbench AK（推荐） |
| 或 `LUCKYCAT_ALIYUN_AK_ID` / `LUCKYCAT_ALIYUN_AK_SECRET` | 同上别名 |
| `LUCKYCAT_SSH_HOST` | ECS 公网 IP（SSH 路径；可用 `8.130.141.78`） |
| `LUCKYCAT_SSH_USER` | SSH 用户 |
| `LUCKYCAT_SSH_PRIVATE_KEY` | 私钥全文 |
| 可选 `LUCKYCAT_ECS_INSTANCE_ID` | 默认 `i-0jlhpu6mpbzqhh26j1f6` |
| 可选 `LUCKYCAT_ALIYUN_REGION` | 默认 `cn-wulanchabu` |
| 可选 `LUCKYCAT_HTTP_PORT` | 默认 8080 |

安全组需放行该 HTTP 端口；SSH 路径还需放行 22。

> **实测：** 本机 Docker Hub 不可达时，用原生部署（`native-deploy-notes.md`）。公网入口落在 **:80**（默认安全组往往未开 8080）。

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
