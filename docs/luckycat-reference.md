---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 参考：bambuo/LuckyCat（招财猫）

> 查阅日：2026-12-01（Asia/Shanghai）  
> 源仓：https://github.com/bambuo/LuckyCat  
> 说明：用户要求「看看 LuckyCat」后，对照建本仓。**本仓不 fork 其代码。**

## 对方是什么

- **加密货币** AI 交易系统（.NET 10 / Blazor / A2A 智能体协议）  
- 角色链：研究 → 提案 → 风控 →（本地）执行；另有复盘员  
- Paper / Live 隔离；执行 12 步硬闸；凭据本机 0600，不进仓库  
- 控制台看板 + SSE + 运行账本  

## 我们吸收 / 不吸收

| 吸收 | 不吸收（首期） |
|------|----------------|
| Paper 优先、Live fail-closed | 自动连交易所下单 |
| 角色职责分离 + 产物 schema 校验 | A2A .NET / MQTT 历史栈 |
| 凭据与持仓事实本地化 | 多交易所 Agent 进程管理 |
| 审计账本与可回放周期 | 加密行情与杠杆风控细节 |
| 文档目录化（需求/流程/架构） | Blazor 控制台（我们先文件看板） |

## 映射到本仓 Agent

| LuckyCat 概念 | 本仓 |
|---------------|------|
| 研究智能体 | analyst-tech / news / fundamentals |
| 提案（交易员） | trader → Signal Card |
| 风控官 | liquidity-gate + auditor |
| 执行员 | **不做实盘**；仅纸面 ledger |
| 复盘员 | portfolio-digest + paper-ledger |
| 看板 | `docs/portfolio/` / 日后可选 Web |
