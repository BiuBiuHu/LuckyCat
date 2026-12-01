---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 行情数据：AkShare 接入说明

> 决策：P0 行情源 = **AkShare**（2026-12-01）  
> 代码：`code/a_share_data/`  
> 原则：**价格由代码拉取**，LLM 不编造数字。

## 怎么跑

```bash
cd /cursor/stores/bc-bfdfb417-198c-4128-9099-13e8b2f86230/code
pip install -r requirements.txt
PYTHONPATH=. python -m a_share_data.refresh_quotes
```

产出：
- 更新 `configs/portfolio.yaml` 中的 `last` / `market_value` / `day_pnl*`
- 写出 `internal/quotes/latest.json`

## 接口选择（实测）

| 标的 | 接口 | 原因 |
|------|------|------|
| A 股个股 | `stock_zh_a_spot_sina` | 东财全市场 spot 易触发 push2 IP 限流 |
| ETF | **优先** `fund_etf_hist_sina`，失败再 `fund_etf_hist_em` | 取最近日线收盘；盘中可能滞后 |

## 限流注意

- 短时间多次打东财全市场接口会被限流（约 5～40 分钟）
- 刷新脚本已避开全市场东财 spot；ETF 日线调用间加 sleep
- 失败时 `errors` 有记录，持仓可回退截图价

## 持仓 vs 行情

| 数据 | 来源 |
|------|------|
| 股数、成本 | 你维护 / 截图录入 `portfolio.yaml` |
| 现价、涨跌幅 | AkShare 刷新 |

## 下一步

- LangGraph 节点 `market-sentry` / `trader` 调用本模块
- 可选：加本地缓存 TTL，避免频繁打源
