---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 证据：LangGraph 骨架试跑（dry_run）

> 时间：2026-12-01（Asia/Shanghai）· 模式 `implementation-loop` / dry_run

## 命令

```bash
cd export/LuckyCat
PYTHONPATH=src python -m luckycat run-portfolio --gate 数据不足
PYTHONPATH=src python -m luckycat run-portfolio --as-of 2026-12-01 --gate 红
```

## 结果

| 用例 | 结果 |
|------|------|
| 样例持仓复盘 | 产出看板；600519.SH / 300750.SZ → 持有；errors=[] |
| 红灯 | 门控=红；动作仍为持有（未出高置信加仓）；auditor 对「红+高置信加仓」返回 REVISE |
| 产物路径 | `docs/portfolio/2026-12-01.md`、`docs/signals/*/*.json` |

## 未覆盖（下轮）

- LLM 模式（需 API Key）
- 新闻/财务真实源
- 央行 MLF 自动抓取
- Git 远程 push（权限稍后配置）
