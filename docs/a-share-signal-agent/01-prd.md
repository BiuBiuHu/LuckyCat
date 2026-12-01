---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# PRD：大A买卖信号 Agent（持仓优先）

> Feature：`a-share-signal-agent`  
> 详案仍见 [`../a-share-signal-agent-tech-plan.md`](../a-share-signal-agent-tech-plan.md)；本文是 opc-skills 要求的 **唯一产品主文档入口**（收敛版）。

## 1. 目标与用户

- **用户：** 生湖（个人投资者 / 软件工程师），自管 A 股+ETF 持仓。  
- **目标：** 每日（或按需）得到 **研究用**「哪些该卖、哪些可加仓、哪些持有」提示，并带触发/失效条件与相对成本浮盈亏。  
- **非目标：** 自动实盘、稳赚话术、无证据瞎荐冷门股。

## 2. 核心闭环（成功标准）

1. 维护 `portfolio.yaml`（代码、股数、成本）。  
2. 系统拉行情（AkShare）→ LangGraph 逐票分析 → Signal Card → 汇总看板。  
3. 产出 `docs/portfolio/YYYY-MM-DD.md`：卖 / 加仓 / 持有三区；动作变化可提示（飞书）。  
4. `liquidity_gate=红` 时压制买入/加仓，**不压制**卖出/减仓。  
5. 每次对外输出顶部免责声明。

## 3. 入口

| 入口 | 行为 |
|------|------|
| 持仓复盘（主） | `run_portfolio` |
| 单票深研 | `run_symbol` |
| 定时 cron | 交易日收盘后持仓复盘 |
| 非法荐股话术 | 拒答或规则筛池 |

## 4. 角色（Agent）

见 tech-plan §3 / architecture-overview §3。首期最小：router → gate → tech/news/fund → bull/bear → judge → trader → auditor → portfolio-digest。

## 5. 验收（DoD 摘要）

- 结构化信号卡稳定产出  
- 持仓看板三区可读  
- 红灯用例：加仓被压、卖出仍出  
- 纸面台账可对账  
- 连续交易日可无人值守（上机后）

## 6. 风险与合规

研究信号 ≠ 投资建议；盈亏自负；先纸面。不编造央行/财报数字。
