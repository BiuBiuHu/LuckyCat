# 用户可对话管理的定时任务 — 设计与拍板

> 实现基线：PR #13 能力注册表（`register_capability` / `run_capability` / `list_capabilities`）+ 本分支调度层。

## 已拍板（2026-12-08）

- P0：交易日定时、收盘后（默认 **15:30**）、一次性；价格提醒并入现有盯盘轮询（不单独扫）。
- 盘前复盘默认建议时刻 **09:00**（`premarket_review.SUGGESTED_DEFAULT_TIME` / `LUCKYCAT_PREMARKET_TIME`）。
- 触发默认短答（**flash**）；用户明确要求完整复盘时能力 `params.mode=full`。
- 调度触发上下文：**只读+提醒**，禁用 `update_portfolio` / `undo_portfolio`；可变能力不可挂定时。
- 每用户最多 20 条 active；每日触发上限；游客禁用；Postgres 权威；`luckycat-scheduler` 常驻；交易日历；Asia/Shanghai；`task_id+planned_for` 防重；失败退避；超限通知。
- 日更 timer **暂不迁移**，与 scheduler 并存。
- **架构**：一套能力注册表（PR #13）；调度侧用冻结 `invoke`/`register` 适配，不另起第二套表。

---

## 两层模型

```
┌─────────────────────────────────────────────┐
│  Trigger（触发规则）                         │
│  kind + schedule                             │
│  trading_day_time | one_shot | price_alert   │
└──────────────────┬──────────────────────────┘
                   │ due / hit
                   ▼
┌─────────────────────────────────────────────┐
│  Capability（能力调用）                      │
│  capability_id + params                      │
│  → capabilities.invoke(...)                  │
│    └─ run_capability / 冻结 context handler  │
└─────────────────────────────────────────────┘
```

- **调度器**只：算 due → claim run → `capabilities.invoke` → 推送微信/站内 → 写 next_run。
- **新增业务**：`register_capability`（原生）或 `register`（冻结 handler）——**不改** scheduler。
- 顾问建任务：`list_capabilities` → `schedule_task(kind, schedule, capability_id, params)`。

### 表字段（`user_scheduled_tasks`）

| 字段 | 含义 |
|------|------|
| `kind` / `schedule` | 触发规则（交易日时刻 / 一次性 / 价格条件） |
| `capability_id` | 能力注册表 id |
| `params` | 能力参数 JSON（如 `{prompt, mode}`） |
| `channels` | `weixin` / `inbox` |
| `next_run_at` | 日历类下次触发；价格类为 null（盯盘评估） |

`user_scheduled_task_runs`：`UNIQUE(task_id, planned_for)` 防重复。

---

## 能力注册接口（对接契约）

模块：`luckycat.capabilities`（与 PR #13 **同一注册表**）

### 原生 API（PR #13）

```python
from luckycat.capabilities import (
    CapabilitySpec,
    register_capability,
    run_capability,
    list_capabilities,
    get_capability,
    ensure_builtin_capabilities_loaded,
)

register_capability(CapabilitySpec(id=..., title=..., ...), handler)
# handler(owner=..., **params) -> dict

run_capability("premarket_review", owner=tid, notify=False, persist=True)
list_capabilities()  # list[dict]
```

### 调度侧冻结 API（适配层，同一 `_REGISTRY`）

```python
from luckycat.capabilities import register, get, invoke, list_capability_summaries

def my_cap(*, owner: str, params: dict, context: dict) -> dict:
    """
    context 含：
      schedule_trigger: bool
      readonly: bool
      tenant_id: str
      task_id / kind / schedule（可选）
    返回：
      {"ok": True, "text": "推送正文（勿带免责声明）", "meta": {...}}
      或 {"ok": False, "error": "..."}
    """
    ...

register(
    "closing_review",
    name="盘后总结",
    description="...",
    params_schema={...},
    readonly=True,
    default_mode="flash",
    handler=my_cap,
    replace=True,
)

invoke("closing_review", owner=tid, params={...}, context={"schedule_trigger": True, "tenant_id": tid})
```

对原生能力（如 `premarket_review`），`invoke` 只把 `params` 传给 `run_capability`，**不会**把 context 键塞进 `**params`（避免 TypeError）；调度触发时默认 `notify=False`（由 scheduler 统一推送）。

### Handler 签名（冻结约定）

```text
handler(*, owner: str, params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]
```

- **只读**：`readonly=True`；定时触发时若 `readonly=False` 直接拒绝。
- **正文**：`text` 供微信推送；**不要**附加免责声明（通道侧也会剥）。
- **模式**：默认 `flash`；完整图仅 `params.mode == "full"`。
- **租户**：在 handler 内用 `tenant.use(context["tenant_id"])`；站长 tid=`owner`。

### 内置能力

| id | 名称 | 注册方 |
|----|------|--------|
| `premarket_review` | 盘前复盘 | PR #13 `premarket_review.py`（原生签名） |
| `advisor_prompt` | 自由提问 | `schedule_capabilities.py`（冻结签名） |
| `holdings_snapshot` | 持仓快照 | 同上 |
| `price_alert` | 价格提醒通知 | 同上 |
| `closing_review` | 盘后总结 | 同上 |

### 盘前接入

1. 已部署：`run_capability("premarket_review", owner=..., ...)`。
2. 用户对话：`schedule_task(kind=trading_day_time, capability_id=premarket_review)` → 默认 **09:00**。
3. 无需改 `scheduler.py`。

---

## 触发与执行路径

| 触发 | 谁评估 | 然后 |
|------|--------|------|
| 交易日时刻 / 一次性 | `luckycat-scheduler` | claim → invoke → 推送 |
| 价格条件 | `luckycat-watch` 轮询行情后 `process_price_hits` | 同上（不另起扫价进程） |

---

## 与日更 / 盯盘

- 日更 timer、盯盘 service **并存**；用户「收盘总结」走 `closing_review` 能力，与 16:05 系统日更去重策略后续再定。
- 价格提醒条件在任务 `schedule`，命中后 invoke 任务上的 `capability_id`（默认 `price_alert`）。

---

## 顾问工具

- `list_capabilities`
- `schedule_task`（kind + schedule 字段 + capability_id + params）
- `list_tasks` / `cancel_task`
