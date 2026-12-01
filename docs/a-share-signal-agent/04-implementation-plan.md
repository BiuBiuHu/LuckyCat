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

补 `analyst-*`、`bull`/`bear`、`judge`；已有 router/trader/auditor/digest 对齐 schema。

## 阶段 D — 上海机试跑（release 预演，非宣告上线）

1. Worker 或 SSH：venv、`.env`、portfolio、冒烟 refresh_quotes。  
2. 手工 `run_portfolio`；飞书测试消息（若已配）。  
3. 证据：命令输出 + 看板路径写入 `evidence` 短记。

## 阶段 E — release-gated

1. 交易日 cron/launchd 16:05 Asia/Shanghai。  
2. 与昨日 diff → 推送。  
3. 观察窗口 **3 个交易日** 后方可称「试运行完成」。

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
