---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 实施计划：a-share-signal-agent

> 模式：获准后进入 `implementation-loop`。  
> 遵守 opc-skills：保存点 → 小步改 → 最小验证 → 证据记录。

## 阶段 A — 仓库与纪律（阻塞清除后立即做）

1. 创建/指定 Git 仓；迁入 `code/a_share_data`、prompts、configs 示例。  
2. 研发机 / Worker：`npx opc-skills install && npx opc-skills doctor`。  
3. 从默认分支开 `feat/langgraph-skeleton`（中文 PR）。

## 阶段 B — LangGraph 骨架

1. [x] `PipelineState` + 节点：router、gate、分析师包、bull/bear/judge、trader、auditor、digest（`src/luckycat/`）  
2. [x] 入口：`run_symbol` / `run_portfolio`（CLI）  
3. [x] Tool：AkShare；失败记 errors，看板仍出  
4. [x] Auditor：schema + 红灯规则（dry_run）  

**最小验证：** 见 `05-evidence-skeleton.md`（样例持仓 + 红灯用例已跑通）。

## 阶段 C — 提示词补全

- [x] `analyst-*`、`bull`/`bear`、`judge` 与 router/trader/auditor/digest（`docs/prompts/signal/`）

## 阶段 D — 上机试跑（release 预演）

- [x] ECS venv + `.env`（LLM Key 已有）+ 冒烟  
- [ ] 飞书测试消息（Webhook 仍为空）  
- [x] 证据短记（T-30～T-35 smoke docs）

## 阶段 E — release-gated

- [x] 交易日 timer 16:05 Asia/Shanghai（`luckycat-daily.timer`）  
- [x] 昨日 diff → `internal/alerts`；推送待 Webhook  
- [x] 观察窗口记账（`internal/release-window/`，目标 3 交易日）  
- [ ] 满 3 日且飞书核销后称「试运行完成」

## 明确暂缓

- B 端运营 Web  
- 池扫描新开仓（阶段可选）  
- 发布后双语文章  

## 每轮实现自检（opc）

- [ ] 保存点 / 分支干净意图  
- [ ] 变更影响一句话  
- [ ] 最小验证已跑  
- [ ] 证据路径已记  
- [ ] 未把密钥写入仓库  
