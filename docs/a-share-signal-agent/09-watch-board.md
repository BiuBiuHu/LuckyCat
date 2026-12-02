---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 09 · 盯盘买卖信号页（T-54）

> opc-skills `implementation-loop` · 本批已授权

## 目标

- 一页看清 **该卖 / 可买(加仓) / 持有**。
- 衔接已有 `/api/board` 信号卡分桶 + `/api/watch/status` 盘中循环。
- 分析范围含 T-53 关注（持仓 ∪ 关注）；不自动下单。

## 方案

| 项 | 取值 |
|----|------|
| UI | 导航「盯盘」：三栏行动板 + 盯盘状态条 + 最近盘中提醒 |
| API | 复用 `GET /api/board` · `GET /api/watch/status` · `GET /api/follow` |
| 盯盘循环 | `load_follow_codes` 并入报价扫描（卖出仍仅持仓触发） |

## 成功标准

- 登录后可见三栏买卖信号与盯盘心跳。
- 公网部署 + 截图。
