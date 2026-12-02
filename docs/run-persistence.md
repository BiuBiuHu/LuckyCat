# 运行过程落盘与保留策略

## 结构

每次对话研究 / 流水线运行生成 `run_id = YYYYMMDD-HHMMSS-{8hex}`，目录：

```
internal/runs/{run_id}/
  meta.json          # 来源、conversation_id、as_of、标的、模型、起止、状态、artifacts
  steps.ndjson       # 与推给前端同源的步骤/LLM 增量事件（一行一事件）
  nodes/*.json       # 节点中间快照（新闻/财务/技术、多空、信号、审计）
  llm/{seq}.json     # 提示、reasoning、正文、耗时、usage（无密钥）
```

对话消息：

```
internal/conversations/{conversation_id}/
  messages.ndjson    # user/assistant 完整历史，含 run_id 回链
  meta.json          # 含 run_ids[]、latest_run_id
```

信号卡 JSON 写入 `run_id` 字段；告警/对话报告经 `artifacts` / `messages` 回链同一 `run_id`。

## API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/runs` | 列表（`limit`/`conversation_id`/`status`）；含 `retention_days` |
| GET | `/api/runs/{run_id}` | 回放包：meta + steps + nodes + llm |
| GET | `/api/conversations/{id}/messages` | 消息历史 |
| POST | `/api/chat/stream` | SSE 实时步骤 + LLM 增量（与 steps.ndjson 同源） |
| POST | `/api/chat/cancel` | 取消进行中的对话研究 |

## 实时通道

- **主路径**：`POST /api/chat/stream`（SSE `event: step|llm|result|error|done`）
- **兼容**：WebSocket `chat_step` / `chat_llm`（同事件对象）
- 落盘与推送共用 `RunRecorder.emit_step` / `emit_llm_delta`，不做第二套协议

## 保留策略

- 默认保留 **30 天**
- 环境变量：`LUCKYCAT_RUN_RETENTION_DAYS`（整数，最小 1）
- 每次 run 结束时惰性清理过期目录与 Postgres 行（`run_store.purge_old_runs` / `scripts/purge_old_runs_sql.py`）

## Postgres

见 `docs/a-share-signal-agent/05-postgres-persist.md`（仓库内同步说明）与 Project store 同名文档。  
连接串：`LUCKYCAT_DATABASE_URL` 或 `DATABASE_URL`；过渡期默认双写文件，读优先库。

## 部署注意

打包脚本已排除 `docs/signals`、`docs/portfolio`、`internal/`、`data/`、`.env`、`configs/portfolio.yaml`，避免覆盖线上运行数据。
