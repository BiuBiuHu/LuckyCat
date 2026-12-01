---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 前后端分离 + 阿里云部署说明

配套脚本：[`../deploy/aliyun/README.md`](../deploy/aliyun/README.md)

## 状态（诚实）

- **已完成：** FastAPI API、`frontend/` 静态控制台、Nginx 反代、`docker-compose.yml`、`deploy/aliyun/ecs-deploy.sh`
- **未完成：** 真实上线到用户 ECS（等待 Cursor Secrets：`LUCKYCAT_SSH_*`）
- **并行存在：** Mac Worker 一体式 `luckycat ui :8765`（旧入口，继续可用于本机）

## 目录

```text
backend/app/main.py     FastAPI + /ws
frontend/               静态站
docker-compose.yml      web + api
deploy/aliyun/          ECS 发布脚本
src/luckycat/           业务核心（两端共用）
```
