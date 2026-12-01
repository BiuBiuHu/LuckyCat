---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 前后端分离 + 阿里云部署说明

配套脚本：[`../deploy/aliyun/README.md`](../deploy/aliyun/README.md)

## 状态（诚实）

- **已完成：** FastAPI API、`frontend/` 静态控制台、Nginx 反代、`docker-compose.yml`、`deploy/aliyun/ecs-deploy.sh`
- **已上线（原生）：** ECS `8.130.141.78` 因 Docker Hub 不可达，改为 Python3.11 venv + 系统 Nginx；公网入口 **http://8.130.141.78/**（`:80`）。细节见 [`../deploy/aliyun/native-deploy-notes.md`](../deploy/aliyun/native-deploy-notes.md)
- **并行存在：** Mac Worker 一体式 `luckycat ui :8765`（旧入口，继续可用于本机）
- **残留：** Workbench RAM 用户仍缺 `ecs:DescribeInstances` 时 `workbench list` 会 403；聊天暴露过的 AK 需轮换

## 目录

```text
backend/app/main.py     FastAPI + /ws
frontend/               静态站
docker-compose.yml      web + api
deploy/aliyun/          ECS 发布脚本
src/luckycat/           业务核心（两端共用）
```
