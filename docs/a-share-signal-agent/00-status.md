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
| 持仓实时看板 | `src/luckycat/ui_server.py` → `http://127.0.0.1:8765` |
| 试跑证据 | `docs/a-share-signal-agent/05-evidence-skeleton.md` |
| 样板看板 | `docs/portfolio/2026-12-01.md` |

## 阻塞 / 稍后

1. GitHub 写权限 / 本机 push  
2. LLM Key · 飞书 · 上海机  

## 下一步

1. 补 analyst/bull/bear/judge 提示词  
2. 接 LLM 模式（有 Key 后）  
3. 推远程  
4. 看板可选手动对接行动信号列（卖/加仓/持有）
