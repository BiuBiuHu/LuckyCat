---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 买卖信号 Agent 提示词（方向 A）

配套：
- 技术方案：[`../../a-share-signal-agent-tech-plan.md`](../../a-share-signal-agent-tech-plan.md) §3
- 架构速查：[`../../architecture-overview.md`](../../architecture-overview.md) §3

每次对外信号输出顶部必须带免责声明。  
数字来自 tool/事实摘要；禁止编造财报与成交额。  
`liquidity_gate=红` 时默认不得给出高置信「买入/加仓」（除非配置忽略门控）；**卖出/减仓提示不受红灯压制**。  
持仓主路径：`portfolio_review` → 逐票 trader → **`portfolio-digest`** → `docs/portfolio/{date}.md`。

---

## 各 Agent 职责（与提示词文件对应）

| Agent | 负责什么 | 不做什么 | 提示词文件 |
|-------|----------|----------|------------|
| `intent-router` | 分流意图：持仓复盘 / 单票 / 池 / 宏观；非法拒答 | 自己分析行情 | [`intent-router.md`](./intent-router.md) |
| `liquidity-gate` | 绿/黄/红灯；红灯压买不压卖 | 荐股；编造央行数字 | （复用 `../liquidity-radar.md` + 门控规则） |
| `analyst-tech` | 量价/均线等可算技术事实 | 讲故事、下买卖令 | [`analyst-tech.md`](./analyst-tech.md) |
| `analyst-news` | 新闻公告，必须带来源 | 无来源瞎编 | [`analyst-news.md`](./analyst-news.md) |
| `analyst-fundamentals` | 财务估值事实 | 预测涨跌点位 | [`analyst-fundamentals.md`](./analyst-fundamentals.md) |
| `bull` / `bear` | 基于事实写多空论点 | 编造数字、无视对方证据 | [`bull.md`](./bull.md) / [`bear.md`](./bear.md) |
| `judge` | 综合倾向：偏多/偏空/中性 | 直接下仓位指令 | [`judge.md`](./judge.md) |
| `trader` | 结合持仓出 Signal Card | 自动下单 | [`trader.md`](./trader.md) |
| `auditor` | PASS / REVISE | 改写投资观点本身 | [`auditor.md`](./auditor.md) |
| `portfolio-digest` | 汇总「该卖/该加仓/持有」看板 | 单票深研长文 | [`portfolio-digest.md`](./portfolio-digest.md) |

可选：`universe`、`analyst-flow`、`ledger` — 见技术方案 §3.2。
