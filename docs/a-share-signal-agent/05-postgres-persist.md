# Postgres 持久化（仓库副本）

权威部署说明写在 Project store：

`docs/a-share-signal-agent/05-postgres-persist.md`（Agent Store）。

本文件便于 GitHub 审阅：schema、双写、Alembic、导入与 ECS 接手清单与 store 文档一致。

## 连接

| 变量 | 说明 |
|------|------|
| `LUCKYCAT_DATABASE_URL` / `DATABASE_URL` | `postgresql+psycopg://user:pass@host:5432/luckycat` |
| `LUCKYCAT_DUAL_WRITE` | 默认 `true`：库为主写，文件仍写 |
| `LUCKYCAT_DB_READ` | 默认 `true`：读优先库，缺则回退文件 |
| `LUCKYCAT_RUN_RETENTION_DAYS` | 默认 30，清理 SQL + 文件 |

真实密码只进 ECS `.env`，勿进 git / 聊天。

## 表

`runs` · `run_steps` · `run_nodes` · `run_llm_calls` · `conversations` · `messages` · `signals` · `portfolio_digests` · `paper_ledgers` · `alerts` · `release_window_state` · `release_window_days` · `watch_states`（盯盘预留）

迁移：`alembic upgrade head`（幂等）。

## 导入与清理

```bash
PYTHONPATH=src python scripts/import_file_store_to_postgres.py --root /opt/luckycat
PYTHONPATH=src python scripts/purge_old_runs_sql.py
```

## 安全

研究信号 ≠ 投资建议；无自动下单；禁止落盘 `api_key` 等密钥字段。
