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

- **LLM 模式已接线**：默认 DeepSeek Flash（`LLM_MODEL=deepseek-flash`）；`bull/bear/judge/trader` 在 `mode=llm` 且有 Key 时走模型，失败回退 dry_run  
- 新闻/财务 API、央行 MLF/OMO、飞书 **仍未接通**；分析师节点仍是报价启发式 + 缺口标注  
- 流动性门控默认「数据不足」，可用 UI/CLI 覆盖红灯用例  

## 阻塞 / 稍后

1. GitHub 写权限 / 本机 push  
2. **ECS / `.env` 配置 `LLM_API_KEY`（或 `DEEPSEEK_API_KEY`）**  
3. 飞书 · 上海机定时  

## 下一步

1. 写入 DeepSeek Key 后在 UI 点「跑持仓复盘」验收 llm 信号  
2. 新闻/财务 Tool + 真门控数据  
3. 推远程 · 飞书推送
