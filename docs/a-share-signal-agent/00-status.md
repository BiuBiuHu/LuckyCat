---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# Feature：a-share-signal-agent · 状态板

> 遵守 [`../opc-skills-adoption.md`](../opc-skills-adoption.md)

## 模式

**`implementation-loop`**（用户授权先开发，Git 写权限稍后）

## 关键决策

- 仓：https://github.com/BiuBiuHu/LuckyCat（远程推送稍后）  
- 本地树：`export/LuckyCat/`  

## 本轮产物

| 项 | 路径 |
|----|------|
| LangGraph 包 | `src/luckycat/` |
| CLI | `python -m luckycat run-portfolio` / `run-symbol` / `ui` |
| 前后端分离 | `frontend/` + `backend/` FastAPI + Nginx/Docker |
| 控制台 Web（旧一体） | `ui` → 持仓 / 行动看板 / 信号卡 / 流水线（WS） |
| 提示词草稿 | `docs/prompts/signal/`（含 analyst/bull/bear/judge） |
| 试跑证据 | `docs/a-share-signal-agent/05-evidence-skeleton.md` |
| 样板看板 | `docs/portfolio/2026-12-01.md` |

## 诚实边界

- **LLM 模式已接线**：默认通义千问 **Qwen-Flash**（百炼 `compatible-mode`）；`bull/bear/judge/trader` 在 `mode=llm` 且有 Key 时走模型，失败回退 dry_run  
- **新闻 Tool（T-30）**：`a_share_data.news` → `stock_news_em`，条目带 source/url；接入 `analyst-news`  
- **财务/估值（T-31）**：`a_share_data.fundamentals` → `stock_value_em` + `stock_financial_abstract`；接入 `analyst-fund`  
- **流动性门控（T-32）**：`a_share_data.liquidity` 拉 PBOC OMO + FDR007/FR007（+ 可选 MLF 早餐转述）；输出绿/黄/红/数据不足；红灯压加仓不压卖出；可用 UI/CLI/ENV 覆盖  
- **主对话壳（T-33）**：默认首页为自然语言研究壳（执行过程 / Markdown 报告卡 / 本对话文件 / 求证）；旧 Tab 控制台在 `/console`  
- 飞书 **仍未接通**；tech 仍是报价启发式 

## 阻塞 / 稍后

1. GitHub 写权限 / 本机 push  
2. **ECS / `.env` 配置 `LLM_API_KEY` 或 `DASHSCOPE_API_KEY`（百炼 Key）**  
3. 飞书 · 上海机定时  

## 下一步

1. 写入百炼 Key 后在 UI 点「跑持仓复盘」验收 llm 信号  
2. 新闻/财务 Tool + 真门控数据  
3. 推远程 · 飞书推送
