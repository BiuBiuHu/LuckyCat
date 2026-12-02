---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 09 · 盯盘买卖信号页（T-54）

完整方案见 Agent Store：`docs/a-share-signal-agent/09-watch-board.md`。

## 分期

| 期 | 状态 | tip |
|----|------|-----|
| P0 板像盯盘 | ✅ | `0e93188` |
| P1 买卖+现金+跑一轮 | ✅ | `d331295` |
| P2 Settings 阈值 + PG 硬化 | ✅ | `de68e6e` / Settings `a56f6a0` |

## P2 要点

- `GET/PUT /api/watch/settings`：安全子集可改（env > 覆盖 > 默认；无密钥）
- `watch_states` 双写：`state:{date}` / `heartbeat` / `last_run` / `settings:overrides`
- `watch_runs` 审计表（alembic `20261202_0005`）
- 卖侧微信详情链 → `/?view=watch`
- **后续（本期不做）：** 持仓 WebSocket 与板行情合并；只读角色 403（现网单操作员）

## 成功标准

- Settings 可改 no_chase / llm_daily_max 等并生效优先级正确
- 有库时 state/alerts/watch_runs 落 PG；读失败回文件
- 公网部署 + `media/watch-board-p2-*` 证据
