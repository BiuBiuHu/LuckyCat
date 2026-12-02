---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 本项目遵守 OPC Skills

> **决策（2026-12-01）：** 大A买卖信号 Agent 的规划 / 实现 / 验证 / 发布，**必须遵守** [BiuBiuHu/opc-skills](https://github.com/BiuBiuHu/opc-skills)（当前对齐 `v0.6.2`，实践回写持续）的关键实践。  
> 通用规则以上游 `SKILL.md` 为准；本文只写 **本项目如何落地**，不复制整份 skill。  
> **禁止**把 LLM Key、Auth 密码、Webhook、真实 `portfolio.yaml` 写进本文或上游 skill。

---

## 1. 模式（默认）

| 项 | 本项目取值 |
|----|------------|
| 默认规划模式 | **`manual-gated`**：未获准实施前不擅自开干大改；同范围已授权则复用，不因补文档重问 |
| 当前阶段 | **`implementation-loop`**（本批 T-52/53/54 + shadcn/字体已授权并交付核销） |
| 发布 | ECS / cron / 通道开通 → **`release-gated`**，不做「装上就算完」 |
| Subagent | 仅边界清楚时由主 Agent 派（截图/浏览器核销等） |

触发语可用：`启动 OPC Skills` / `按 opc-skills 推进本项目`。

---

## 2. 本项目必守的硬规则（本地化）

1. **先保存点，再改代码** — 需求分支自同步后的默认分支开出；**每个功能点完成即 `git commit`（再 push）**。  
2. **从业务结果出发** — 成功标准 = 持仓/关注行动「该卖 / 该加仓 / 持有」可追溯 + 公网可截图。  
3. **授权只核缺口** — 范围/风险扩大、生产部署、自动推送等需单独确认。  
4. **隔离项目事实** — 账号、域名、SSH、LLM Key、飞书/微信、**真实持仓 yaml** 只在 Secrets / ECS `.env` / 被 ignore 的本地文件；**不进 Git、不进通用 skill、不进聊天**。  
5. **先调研、后实现、再验证** — 实现后要有冒烟证据（API + UI 截图）。  
6. **验证真实功能** — `health` ≠ 验收；登录门禁、关注宇宙、盯盘分桶、免责声明为准。  
7. **保护高成本操作** — LLM 限频；禁止无缓存狂刷全市场。  
8. **发布单独核销** — ECS 部署 + 公网截图；观察窗口见 release-window。  
9. **PR 默认中文**。  
10. **文档落盘** — `docs/a-share-signal-agent/`；Store 镜像同步关键结论。  
11. **敏感信息门禁** — `.gitignore` 必须覆盖 `.env`、`configs/portfolio.yaml`、`configs/watchlist.yaml`、私钥等；发现入仓立即清除并轮换。

---

## 3. 阶段裁剪映射

| opc-skills 阶段 | 本项目对应 | 状态 |
|-----------------|------------|------|
| 目标澄清 / 需求验证 | 方向 A + DoD | ✅ |
| PRD | `01-prd.md` | ✅ |
| UI | React SPA + shadcn（登录/关注/盯盘）+ Shell/Monaco | ✅ 本批 |
| 架构 | architecture + tech-plan | ✅ |
| 变更影响 | 每轮短记 / feature doc | ✅ |
| 实施计划 | `04-implementation-plan.md` | ✅ |
| 本地验证 | API + 公网截图 `media/ux-audit/` | ✅ |
| 发布核销 | ECS + Cloudflare Tunnel | ✅ 进行中观察窗 |
| B 端运营台 | 不做 | ⏸ |

**产品硬边界：** 研究信号 ≠ 投资建议；不自动实盘；红灯压买不压卖。

---

## 4. Feature 文档目录

```text
docs/a-share-signal-agent/
  00-status.md
  01-prd.md … 07-auth-login.md
  08-follow-symbols.md
  09-watch-board.md
  10-shadcn-ui.md
```

上游 adoption 模板：`opc-skills/templates/project-adoption-template.md`（回写后）。

---

## 5. Agent 回复格式

聊天里只给 **模式 / 产物路径 / 关键决策 / 阻塞 / 下一步**；长文落盘。

---

## 6. 安装

```bash
npx opc-skills install
npx opc-skills doctor
```

Cloud Agent：先读本文 + `00-status.md`，再按需打开上游 reference。
