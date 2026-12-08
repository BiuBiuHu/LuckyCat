# ECS 部署 SSH Secrets（长期密钥）

线上：`https://ecardaily.top` · ECS `/opt/luckycat` · 原生 systemd（`luckycat-api`）+ nginx → `web/dist`。

## Secrets 名称（Cursor）

| 名称 | 值 | 说明 |
|------|-----|------|
| `LUCKYCAT_SSH_HOST` | `8.130.141.78` | ECS 公网 IP |
| `LUCKYCAT_SSH_USER` | `root` | SSH 用户 |
| `LUCKYCAT_SSH_PRIVATE_KEY` | ed25519 **私钥全文** | 注释应为 `luckycat-deploy`；含 `-----BEGIN…-----` 头尾 |

可选：`LUCKYCAT_SSH_PORT`（默认 22）、`LUCKYCAT_REMOTE_DIR`（默认 `/opt/luckycat`）、`LUCKYCAT_RESTART_WATCH=1`。

**私钥勿提交 git、勿贴聊天。** 只放在 Cursor Secrets，并绑定到本 Cloud Agent Project。

## 用户一次性操作

1. 把公钥一行追加到 ECS `/root/.ssh/authorized_keys`（注释 `luckycat-deploy`）。公钥由 Agent/协调器提供。
2. 打开 [Cursor Dashboard → Cloud Agents → Secrets](https://cursor.com/dashboard/cloud-agents)（或 Project Secrets）。
3. 新建上表三项；`LUCKYCAT_SSH_PRIVATE_KEY` 粘贴私钥全文（从安全交接文件复制一次即可）。
4. 将 Secrets **挂载/绑定到本 LuckyCat Project**，使 Cloud Agent 运行时可读取。
5. 确认 Agent 能部署后，删除本机/Store 里的私钥交接副本。

## Agent 部署命令

仓库根目录：

```bash
# Secrets 已注入环境时：
bash scripts/deploy-ecs.sh
```

脚本行为：

- 缺任一必要 Secret → 退出码 2，打印 `MISSING_SECRET`，不假装成功
- 私钥写入临时文件，进程结束即删
- 打包 **排除** `.env`、`configs/portfolio.yaml`、`internal/`、`data/`
- 远端校验 portfolio / `.env` SHA 不变；拒绝示例仓
- `npm run build` 后上传 `web/dist`，重启 `luckycat-api`，检查 `/healthz`

兼容旧入口：`deploy/aliyun/ecs-deploy.sh`（偏 Docker/frontend 路径）；**原生 React SPA 请用 `scripts/deploy-ecs.sh`。**

## 轮换

若私钥泄露：在 ECS `authorized_keys` 删除 `luckycat-deploy` 行 → 生成新密钥对 → 更新 Secret → 再追加新公钥。
