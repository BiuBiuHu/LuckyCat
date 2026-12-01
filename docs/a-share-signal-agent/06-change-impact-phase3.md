---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 变更影响 · 阶段 3 日更闭环（T-34）

## 一句话

持仓复盘从「手工跑一次出看板」升级为「交易日自动落台账/告警，并可推飞书」。

## 影响面

| 面 | 变化 |
|----|------|
| 用户可见 | 主对话「日更·告警」；控制台同 Tab；可选飞书文本 |
| 运行时 | ECS timer 16:05；写 `internal/paper-ledger` / `internal/alerts` |
| 风险 | 飞书误推：默认仅「卖出/加仓类变化」才推；可用 `LUCKYCAT_DAILY_NO_NOTIFY=1` 关掉 |
| 成本 | cron 默认 `dry_run`；改 `LUCKYCAT_DAILY_MODE=llm` 会每日打模型 |

## 回滚

`systemctl disable --now luckycat-daily.timer`；前端回退上一静态资源即可。
