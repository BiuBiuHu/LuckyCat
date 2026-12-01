# ECS 原生部署（无 Docker Hub）

目标机：`8.130.141.78` · `i-0jlhpu6mpbzqhh26j1f6` · `cn-wulanchabu` · Alibaba Cloud Linux 3 · 2C2G。

当机器拉不到 Docker Hub / 仅有 podman 时，用本机 Python 3.11 + Nginx。

## 运行时布局

| 组件 | 路径 / 端口 |
|------|-------------|
| 代码 | `/opt/luckycat` |
| venv | `/opt/luckycat/.venv` |
| API | `systemd luckycat-api` → `127.0.0.1:8000` |
| Web | Nginx → **公网 `:80`**（静态 `frontend/` + `/api` `/ws` 反代） |
| 持仓配置 | `/opt/luckycat/configs/portfolio.yaml` |

## 一次性步骤摘要

1. 上传仓库到 `/opt/luckycat`（SCP / Workbench；OSS 内网超时可绕过）
2. `dnf install python3.11 python3.11-pip nginx`（坏掉的 nodesource 源先禁用）
3. `python3.11 -m venv .venv && pip install -r backend/requirements.txt`（建议阿里云 PyPI 镜像）
4. 写入 `/etc/systemd/system/luckycat-api.service`，`WorkingDirectory=/opt/luckycat/backend`，`PYTHONPATH=/opt/luckycat/src`
5. Nginx `listen 80`，`root /opt/luckycat/frontend`，反代 `127.0.0.1:8000`
6. 安全组放行 **TCP 80**（默认往往只有 22/3389/ICMP）
7. `systemctl enable --now luckycat-api nginx`

## 验证

```bash
curl -fsS http://127.0.0.1/healthz
curl -fsS http://8.130.141.78/healthz
# 浏览器：http://8.130.141.78/
```

## 备注

- 公网入口用 **80**，不是 8080：安全组未默认开 8080。
- Workbench RAM 用户若缺 `ecs:DescribeInstances`，`workbench list` 仍会 403；实例 RAM 角色（如 `operator`）常可改安全组。
- 聊天里出现过的 AccessKey 应轮换。
