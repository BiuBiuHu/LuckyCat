---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 大A买卖信号 Agent · 整体架构图

> 产品方向 **A**（买卖信号 + 持仓行动看板）· 编排 **LangGraph** · 行情 **AkShare**  
> 流程纪律：**opc-skills** — [`opc-skills-adoption.md`](./opc-skills-adoption.md)  
> 版本：v1.2 · 2026-12-01（Asia/Shanghai）  
> 交互图：[大A信号Agent整体架构 Canvas](https://cursor.com/canvas/store-891b5c00-a2a1-4813-b6df-b91464940bad/27268ddd-13e6-4642-b245-f4872f07b772)  
> 详案：[`a-share-signal-agent-tech-plan.md`](./a-share-signal-agent-tech-plan.md) · Feature：[`a-share-signal-agent/00-status.md`](./a-share-signal-agent/00-status.md)

---

## 1. 一句话

持仓/意图进来 → Router 分流 → 流动性门控 + AkShare 算数 → 分析师扇出 → 多空裁决 → 交易员出 Signal Card → 审计 → 汇总成「该卖 / 该加仓 / 持有」看板。

研究信号 ≠ 投资建议；先纸面台账；不自动实盘。红灯压买入/加仓，不压卖出提醒。

---

## 2. 运行时流水线（Mermaid）

```mermaid
flowchart TB
  entry["入口：持仓复盘 / 单票 / 定时"]
  router["intent-router"]
  gate["liquidity-gate：MLF·OMO 避坑灯"]
  ak["AkShare Tool：现价·日线"]
  tech["analyst-tech"]
  news["analyst-news"]
  fund["analyst-fundamentals"]
  bullNode["bull"]
  bearNode["bear"]
  judge["judge"]
  trader["trader：Signal Card"]
  auditor["auditor：PASS / REVISE"]
  digest["portfolio-digest"]
  out["输出：看板 · 信号 · 告警"]

  entry --> router --> gate --> ak
  ak --> tech
  ak --> news
  ak --> fund
  tech --> bullNode
  news --> bullNode
  fund --> bullNode
  tech --> bearNode
  news --> bearNode
  fund --> bearNode
  bullNode --> judge
  bearNode --> judge
  judge --> trader
  gate -.-> trader
  trader --> auditor --> digest --> out
```

---

## 3. 各 Agent 职责

| Agent | 负责什么 | 不做什么 |
|-------|----------|----------|
| `intent-router` | 看用户要干嘛：持仓复盘 / 单票深研 / 池扫描 / 只要宏观；非法意图直接拒 | 自己分析行情 |
| `liquidity-gate` | 读 MLF/OMO 等，打绿/黄/红灯；红灯压买入加仓 | 荐股；编造央行数字 |
| `analyst-tech` | 量价、均线等可计算技术事实（吃 AkShare） | 讲故事、下买卖令 |
| `analyst-news` | 新闻/公告事件与情绪，必须带来源 | 无来源瞎编 |
| `analyst-fundamentals` | 财务与估值事实（API/财报数字） | 预测涨跌点位 |
| `bull` | 只基于分析师事实，写多头论点 | 无视空头证据 |
| `bear` | 只基于分析师事实，写空头论点 | 无视多头证据 |
| `judge` | 综合多空，给出倾向（偏多/偏空/中性） | 直接给仓位指令 |
| `trader` | 结合持仓成本/股数，产出 **Signal Card**（买/卖/持有建议） | 自动下单 |
| `auditor` | 检查合规与一致性：PASS 放行 / REVISE 打回 | 改写投资观点本身 |
| `portfolio-digest` | 把各票卡片汇总成「该卖 / 该加仓 / 持有」日看板 | 单票深研细节 |

可选（首期可不启用）：`universe`（规则筛池，禁 LLM 凭空报代码）、`analyst-flow`（两融/北向等）、`ledger`（写纸面台账）。

---

## 3.1 分层视图

| 层 | 职责 | 现状 |
|----|------|------|
| **入口** | 持仓复盘（主）、单票深研、定时 cron、自然语言 | `configs/portfolio.yaml` 已有样例 |
| **编排** | LangGraph：`run_portfolio` / `run_symbol` | 已锁定；骨架待搭 |
| **数据（算数）** | AkShare：个股新浪现价、ETF 日线 | P0 已接入 `code/a_share_data/` |
| **门控** | 流动性绿/黄/红；红灯压买不压卖 | 框架见 `liquidity-watch-framework.md` |
| **分析/裁决** | tech/news/fund → bull/bear → judge → trader → auditor | 提示词部分就绪 |
| **输出** | `docs/portfolio/` 看板、`docs/signals/`、alerts、Canvas Demo | 看板样例 + UI Demo 已有 |

---

## 4. 数据流（持仓主路径）

**Agent 在哪：** 下图虚线框 = LangGraph；框内每个节点就是一个 Agent（角色）。AkShare / yaml / 看板文件不是 Agent，是 Tool 与 IO。

```mermaid
flowchart TB
  pf["持仓 configs/portfolio.yaml"]
  akshare["Tool: AkShare quotes.py"]
  latest["internal/quotes/latest.json"]

  subgraph agents ["LangGraph = Agent 们"]
    direction TB
    router["Agent: intent-router"]
    gate["Agent: liquidity-gate"]
    tech["Agent: analyst-tech"]
    news["Agent: analyst-news"]
    fund["Agent: analyst-fundamentals"]
    bullNode["Agent: bull"]
    bearNode["Agent: bear"]
    judge["Agent: judge"]
    trader["Agent: trader"]
    auditor["Agent: auditor"]
    digest["Agent: portfolio-digest"]
  end

  board["docs/portfolio/日看板.md"]
  alert["internal/alerts"]
  ledger["internal/paper-ledger"]

  pf --> router
  akshare --> latest
  latest --> tech
  latest --> news
  latest --> fund
  router --> gate
  gate --> tech
  gate --> news
  gate --> fund
  tech --> bullNode
  news --> bullNode
  fund --> bullNode
  tech --> bearNode
  news --> bearNode
  fund --> bearNode
  bullNode --> judge
  bearNode --> judge
  judge --> trader
  gate -.-> trader
  trader --> auditor --> digest
  digest --> board
  digest --> alert
  digest --> ledger
```

| 类型 | 是什么 | 位置 |
|------|--------|------|
| **Agent** | LangGraph 节点（LLM 角色） | §2 / 上图虚线框内；提示词在 `docs/prompts/signal/` |
| **Tool** | 算数代码（非 LLM） | `code/a_share_data/`（AkShare） |
| **IO** | 持仓真相 / 看板 / 台账 | `configs/` · `docs/portfolio/` · `internal/` |

**原则：** 数字用 Tool/代码算；LLM Agent 只做综合与表述（FinRobot 风格）。

---

## 5. 存储布局（Project Store）

```text
docs/          架构、技术案、提示词、持仓看板、信号卡
configs/       portfolio.yaml（持仓真相）
code/          a_share_data/（AkShare 刷新）
internal/      quotes · alerts · paper-ledger
media/         持仓截图等
```

正式 Git 代码仓尚未创建；生产部署时迁出 `code/` + LangGraph 图。  
**上线跑在哪：** Store 只做研发文档；生产 = **上海自备机** + cron/launchd + 飞书。手册：[`deploy-shanghai.md`](./deploy-shanghai.md)。

---

## 6. 与旧「观察体系」关系

| 文档 | 定位 |
|------|------|
| **本文 + Canvas** | **当前主产品**架构图 |
| [`a-share-signal-agent-tech-plan.md`](./a-share-signal-agent-tech-plan.md) | 落地详案 v1.1 |
| [`a-share-agent-system-architecture.md`](./a-share-agent-system-architecture.md) | 早期「持续观察 / 日报」草案（已降级，流动性框架可复用） |
| [`multi-agent-orchestration.md`](./multi-agent-orchestration.md) | 编排与意图路由讨论底稿 |
