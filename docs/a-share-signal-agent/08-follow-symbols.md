---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 08 · 关注股票/基金可添加（T-53）

> opc-skills `implementation-loop` · 本批已授权

## 目标

- UI 添加/删除股票与基金/ETF 代码。
- 持久化 Postgres（文件镜像可迁移）。
- **分析范围 = 持仓 ∪ 关注**（复盘流水线、大盘展示、盯盘输入）。
- 不改动 / 不覆盖 `portfolio.yaml`。

## 方案

| 项 | 取值 |
|----|------|
| 表 | `follow_symbols(code PK, name, kind, note, created_at, updated_at)` |
| 文件镜像 | `internal/follow_symbols.json` |
| API | `GET/POST /api/follow` · `DELETE /api/follow/{code}` |
| UI | 导航「关注」页：列表 + 添加表单 |
| 行情 | `GET /api/follow?quotes=1`（默认）附带 `last/chg/chg_pct`，源=`a_share_data.realtime`（腾讯+新浪） |
| 归一化 | 6 位码 → `.SH`/`.SZ`；5/1 开头偏 ETF/基金 |

## 变更影响

- `graph._symbols_for_run` / `fetch_quotes`：portfolio_review 并入关注码
- `holdings_dashboard_snapshot`：附加 `followed_rows`（无持仓股数）；大盘下方展示
- `load_follow_codes` 供 T-54 / 盯盘复用

## 成功标准

- 登录后可增删关注；刷新仍在。
- 跑持仓复盘时关注码进入符号列表。
- 公网截图 + ECS 部署。
