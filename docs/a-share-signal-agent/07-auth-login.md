---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 07 · 登录页（T-52）

> opc-skills：`manual-gated` 本批已授权 · `implementation-loop`  
> 对齐 opc-skills auth-login-e2e：登录 → me → 持久化 → 退出 → 未登录挡控制台。

## 0. 版本

| 版本 | 日期 | 内容 |
|------|------|------|
| v0.1 | 2026-12-02 | 初版：单用户会话 Cookie 登录 |

## 1. 目标 / 成功标准

- 公网打开控制台前必须登录；未登录只见登录页。
- 账号密码最小可用（单操作员）；凭据仅 ECS `.env` / Secrets。
- 登录后 cookie 持久化；刷新仍登录；可退出。
- `/healthz` 可匿名；业务 `/api/*` 需会话（auth 端点除外）。

## 2. 方案决策（调研结论）

| 选项 | 结论 |
|------|------|
| OAuth / 第三方 IdP | 首期不做（本产品单操作员控制台过重） |
| JWT localStorage | 不做（XSS 面大） |
| **HttpOnly Session Cookie + 服务端 HMAC** | **采用**：同域 SPA+API |
| 多用户表 | 首期不做；凭据来自环境变量 |

密码：PBKDF2-SHA256；`LUCKYCAT_AUTH_USER` / `LUCKYCAT_AUTH_PASSWORD`（或 `LUCKYCAT_AUTH_PASSWORD_HASH`）+ `LUCKYCAT_AUTH_SECRET`。

## 3. 变更影响

| 对象 | 影响 |
|------|------|
| `backend/app/main.py` | 鉴权中间件 + auth API |
| `src/luckycat/auth.py` | 新建 |
| React `web/` | Login 页 + AuthGate |
| Postgres / portfolio.yaml | 无迁移 / **不碰** |
| 环境变量 | 新增 AUTH_* |

## 4. 实施计划

A 文档 → B 后端 → C 前端 → D ECS 部署验证 → E 报告。  
紧急旁路：`LUCKYCAT_AUTH_DISABLED=1`（默认关）。
