---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# Feature：a-share-signal-agent · 状态板

> 遵守 [`../opc-skills-adoption.md`](../opc-skills-adoption.md)（opc-skills v0.6.2 本地化）。

## 模式

`manual-gated`（默认）→ 待用户授权后切 `implementation-loop` 搭 LangGraph 骨架；上机挂 cron 时切 `release-gated`。

## 关键决策（已锁定）

- 产品方向 **A**：买卖信号 + 持仓行动看板  
- 编排：**LangGraph**  
- 行情：**AkShare**（新浪个股；ETF 日线）  
- 部署：**上海自备机**；可用 Cursor 自托管 Worker 试跑  
- 流程纪律：**opc-skills** 硬门禁  
- 代码仓：**https://github.com/BiuBiuHu/LuckyCat**

## 产物路径

| 产物 | 路径 |
|------|------|
| 遵守声明 | `docs/opc-skills-adoption.md` |
| 本状态板 | `docs/a-share-signal-agent/00-status.md` |
| PRD | `docs/a-share-signal-agent/01-prd.md` |
| 实施计划 | `docs/a-share-signal-agent/04-implementation-plan.md` |
| 技术详案 | `docs/a-share-signal-agent-tech-plan.md` |
| 架构图 | `docs/architecture-overview.md` + Canvas |
| 部署手册 | `docs/deploy-shanghai.md` |
| 提示词 | `docs/prompts/signal/` |
| AkShare 代码 | `src/a_share_data/` |
| 持仓样板 | `configs/portfolio.example.yaml` |

## 阻塞项

1. ~~Git 仓~~ → [BiuBiuHu/LuckyCat](https://github.com/BiuBiuHu/LuckyCat)  
2. 目标机未最终确认（Worker `U-J6XQ0RPF-0117` vs 其它上海机）  
3. LLM Key / 飞书 Webhook（Secrets）未配  
4. **实施授权**：是否进入 LangGraph 骨架编码  

## 下一步动作

1. 确认初稿已推到 LuckyCat  
2. 进入 `implementation-loop`：补 prompts → LangGraph 骨架 → AkShare 冒烟  
3. 选定上海 Worker / 主机试跑  
