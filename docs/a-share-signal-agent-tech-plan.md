---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# A股买卖信号 Agent — 完整技术方案（产品方向 A）

> **产品决策（2026-11-30）：** 用户选择 **A** — 以「荐股 / 告诉何时买、何时卖」为主目标。  
> **生产引擎：** LangGraph（已锁定）。  
> **流程纪律（2026-12-01）：** 遵守 **opc-skills**（v0.6.2）— 见 [`opc-skills-adoption.md`](./opc-skills-adoption.md)。  
> **版本：** v1.2 · Asia/Shanghai  
> **增量（v1.1）：持仓一等公民** — 每日提示「哪些该卖、哪些该加仓」。  
> **法律与风险声明（强制展示在每次信号输出顶部）：**  
> 本系统输出为 **研究用交易信号**，**不构成投资建议**；可能错误、过时或与实盘不符；**盈亏自负**；默认先 **模拟盘/纸面交易**，不开自动下单。

### 文档关系

| 文档 | 状态 |
|------|------|
| [`opc-skills-adoption.md`](./opc-skills-adoption.md) | **流程纪律（必读）** |
| [`a-share-signal-agent/00-status.md`](./a-share-signal-agent/00-status.md) | Feature 状态板（模式/阻塞/下一步） |
| [`a-share-signal-agent/01-prd.md`](./a-share-signal-agent/01-prd.md) | Feature PRD 入口 |
| **本文** | **现行技术主方案** |
| [`architecture-overview.md`](./architecture-overview.md) | 整体架构图 + 各 Agent 职责速查 |
| [`a-share-watch-tech-plan.md`](./a-share-watch-tech-plan.md) | **降级为可选子系统**：宏观流动性 / 季节性作为「风控门控」输入，不再是唯一产品 |
| [`github-ashare-research-assistants.md`](./github-ashare-research-assistants.md) | 同业对标（TradingAgents 系） |
| [`multi-agent-orchestration.md`](./multi-agent-orchestration.md) | 编排与意图路由仍适用，角色表以本文为准 |
| [`liquidity-watch-framework.md`](./liquidity-watch-framework.md) / [`cny-pre-rally-a-share.md`](./cny-pre-rally-a-share.md) | 保留为 **风险门控知识库** |

---

## 1. 产品目标

### 1.1 用户要什么

1. **单票：** 买 / 卖 / 持有等研究信号。  
2. **持仓（核心体验）：** 维护持仓列表后，系统每日（或按需）明确提示：  
   - **哪些该卖 / 减仓**（触及止损、逻辑破坏、红灯+弱势等）  
   - **哪些可加仓**（趋势仍在、未超个人仓位上限、门控非红）  
   - **哪些先拿住**（持有，附关键观察位）  
3. 每条提示带：**触发条件、失效条件、相对成本的浮盈亏（若有成本）**。

### 1.2 成功标准（DoD）

1. 输入股票代码 + 可选日期 → 稳定产出结构化信号卡。  
2. 信号含：动作、置信度（低/中/高）、触发条件、止损/失效条件、证据列表。  
3. **持仓文件**可维护；每个交易日产出 **持仓行动看板**（卖/加仓/持有分区）。  
4. 动作相对昨日报价变化时 **主动提示**（推送或看板置顶）。  
5. 纸面台账：信号 → 事后可对账（不承诺收益）。  
6. 宏观避坑灯为 **红** 时：默认压制「新开买入/加仓」，**不压制「卖出/减仓」提醒**。

### 1.3 明确不做（首期）

- 自动实盘下单 / 券商 API 跟单  
- 「稳赚」「必涨」话术  
- 无证据的 LLM 瞎荐冷门股  
- 一上来 15 个辩论角色全开（成本与维护爆炸）— **精简角色集**

---

## 2. 总体架构

```text
入口
  ├─ 单票深研
  ├─ 池扫描（可选）
  └─ 持仓复盘（主路径）：读 portfolio → 逐票信号 → 行动看板 + 提示
           │
           ▼
   intent-router
           │
           ▼
   liquidity-gate（红灯：禁/压 买入加仓；卖出提醒仍可出）
           │
           ▼
   对 portfolio 每只持仓：
     分析师扇出 → 多空 → judge → trader(持仓感知) → auditor
           │
           ▼
   portfolio-digest：汇总「该卖 / 该加仓 / 持有」
           │
           ▼
   输出：
     docs/signals/{code}/{date}.*
     docs/portfolio/YYYY-MM-DD.md   ← 持仓行动看板（用户每天先看这页）
     internal/alerts/               ← 卖出/加仓动作变化时提示
   台账：internal/paper-ledger/ + configs/portfolio.yaml
```

**原则（抄 FinRobot）：数字用 Tool/代码算；LLM 只做综合与表述。**

---

## 3. 角色表（LangGraph 节点 = Agent）

> 速查图见 [`architecture-overview.md`](./architecture-overview.md) §3。  
> **Agent** = 下表节点；**AkShare** 是 Tool（算数）；`portfolio.yaml` / 看板文件是 IO。框外没有单独的「总 Agent」。

### 3.1 首期必开

| Agent | 负责什么 | 不做什么 | 输出 |
|-------|----------|----------|------|
| `intent-router` | 判断意图：持仓复盘 / 单票深研 / 池扫描 / 只要宏观；非法意图拒答 | 自己分析行情、下买卖令 | JSON 路由 |
| `liquidity-gate` | 读 MLF/OMO 等，打绿/黄/红灯；红灯压买入加仓、不压卖出提醒 | 荐股；编造央行数字 | 灯色 + 门控说明 |
| `analyst-tech` | 量价、均线等可计算技术事实（吃 AkShare） | 讲故事、下买卖令 | 事实摘要 |
| `analyst-news` | 新闻/公告事件与情绪，必须带来源 | 无来源瞎编 | 事件列表 |
| `analyst-fundamentals` | 财务与估值事实（API/财报数字） | 预测涨跌点位 | 事实摘要 |
| `bull` | 只基于分析师事实，写多头论点 | 无视空头证据、编造数字 | 多头论点 |
| `bear` | 只基于分析师事实，写空头论点 | 无视多头证据、编造数字 | 空头论点 |
| `judge` | 综合多空，给出倾向（偏多 / 偏空 / 中性） | 直接给仓位指令或自动下单 | 倾向 + 理由 |
| `trader` | 结合持仓成本/股数，产出 **Signal Card**（买/卖/持有） | 自动实盘下单 | 结构化信号卡 |
| `auditor` | 合规与一致性检查：PASS 放行 / REVISE 打回 | 改写投资观点本身 | PASS / REVISE |
| `portfolio-digest` | 汇总各票卡片为「该卖 / 该加仓 / 持有」日看板 | 单票深研长文 | `docs/portfolio/{date}.md` |

### 3.2 可选（首期可不启用）

| Agent | 负责什么 | 不做什么 | 输出 |
|-------|----------|----------|------|
| `universe` | 确定性规则或因子筛候选池 | **LLM 凭空报代码** | 代码列表 |
| `analyst-flow` | 两融、北向、龙虎等资金面事实 | 无数据时编造流向 | 事实摘要 |
| `ledger` | 写入纸面台账，供事后对账 | 改写实盘持仓文件 | `internal/paper-ledger/` |

**首期最小闭环（含持仓）：**  
`读 portfolio.yaml → 逐票(tech+news+fundamentals → bull/bear → judge → trader → auditor) → portfolio-digest → 提示`。  
无持仓时仍可跑单票深研。

---

## 4. 数据契约

### 4.1 持仓文件（你维护，系统只读+可建议更新）

`configs/portfolio.yaml`（示例）：

```yaml
as_of: "2026-11-28"          # 持仓快照日，可手工改
cash_cny: null                 # 可选
positions:
  - code: "600519.SH"
    name: "贵州茅台"           # 可选
    shares: 100
    cost: 1650.0               # 每股成本
    max_weight_pct: 20         # 该票占组合上限%，防无脑加仓
    notes: "中线"
  - code: "300750.SZ"
    shares: 200
    cost: 180.0
    max_weight_pct: 15
```

- **没有 cost/shares：** 仍可给方向，但看板标注「缺成本，浮盈亏未知」。  
- 实盘同步：首期 **手工改 YAML**；二期再谈券商导出/导入。

### 4.2 单票 Signal Card

`docs/signals/{code}/{date}.md` + `.json`：

```json
{
  "code": "600519.SH",
  "as_of": "2026-11-28",
  "in_portfolio": true,
  "action": "买入|加仓|持有|减仓|卖出|观望",
  "confidence": "低|中|高",
  "horizon": "短线|中线|长线",
  "position_context": {
    "shares": 100,
    "cost": 1650.0,
    "last": null,
    "pnl_pct": null,
    "weight_pct": null,
    "max_weight_pct": 20
  },
  "entry_rules": ["…"],
  "exit_rules": ["止损：…", "止盈/减仓：…"],
  "add_rules": ["加仓条件：…", "加仓后不超过 max_weight"],
  "invalid_if": ["…"],
  "liquidity_gate": "绿|黄|红|数据不足",
  "evidence": [{"type": "FACT|INFERENCE", "text": "…", "source": "…"}],
  "disclaimer": "研究信号，非投资建议，盈亏自负"
}
```

- 已持仓时：`买入` 一般改为 **`加仓`**；无持仓才用 `买入`。  
- `减仓/卖出` 必须引用 `exit_rules` 或持仓止损逻辑。

### 4.3 持仓行动看板（每天先看）

`docs/portfolio/YYYY-MM-DD.md` 固定结构：

```markdown
# 持仓行动看板 YYYY-MM-DD
> 研究信号，非投资建议；盈亏自负。

**大盘/流动性门控：** 绿/黄/红

## 建议卖出 / 减仓
| 代码 | 动作 | 置信 | 浮盈亏 | 一句话原因 | 触发条件 |
|------|------|------|--------|------------|----------|

## 建议加仓
| 代码 | 置信 | 浮盈亏 | 距仓位上限 | 一句话原因 | 触发条件 |
|------|------|--------|------------|------------|----------|

## 建议持有（观察）
| 代码 | 浮盈亏 | 关键观察位 |
|------|--------|------------|

## 今日相对昨日的变化提示
- 600519：持有 → 减仓 …
```

### 4.4 硬规则

- `加仓/买入` + `liquidity_gate=红` → Auditor **REVISE**（卖出/减仓不受此限）。  
- `加仓` 若会突破 `max_weight_pct` → 改为持有或注明「已达上限不加」。  
- 高置信至少 2 条 FACT；禁止稳赚/必涨话术。  
- **提示优先级：** 卖出/减仓 > 加仓 > 持有；变化项置顶推送。

---

## 5. 技术选型

| 层 | 选型 |
|----|------|
| 编排 | **LangGraph** |
| 数据 | **AkShare（已接入 P0）** → Tushare（P1，需积分）；见 [`data-akshare.md`](./data-akshare.md) |
| 模型 | OpenAI 兼容（DeepSeek/Qwen 等）；Trader/Auditor 用强模型，Router 可用小模型 |
| 存储 | 本地 JSON/SQLite 台账；可选向量库二期 |
| 定时 | cron：**持仓复盘**（主）+ 可选自选 |
| 通知 | 飞书/Webhook：**卖出/减仓、加仓、动作较昨日变化** |
| UI | 首期 CLI + `docs/portfolio/` 看板；二期简易 Web |

对标实现可参考（思想，不整库 fork）：  
`wyh22/multi-agent-trading`、`2033121/astock-trading-agents`、TradingAgents-CN。  
许可各自核对。

### 5.1 上线后部署在哪（形态已定；机器 = 国内上海自备）

**决策（2026-12-01）：** 生产跑在用户 **国内自备机器（上海）**，不租海外 VPS。部署步骤见 [`deploy-shanghai.md`](./deploy-shanghai.md)。

**当前状态：** 研究产物在 Cursor Project Store；**正式代码仓尚未创建**。Store **不是**上线运行环境。Cloud Agent 已看到 1 台在线自托管 Worker（`U-J6XQ0RPF-0117`，macOS），是否即目标机待确认；SSH 凭据尚未配置。

**上线形态（已锁定，与选型一致）：**

```text
Git 代码仓（Python + LangGraph）
        │
        ▼
运行时主机（待选）
  ├─ cron / 云定时：每个交易日收盘后 run_portfolio
  ├─ AkShare 出网拉行情（新浪等）
  ├─ 调用 LLM API（OpenAI 兼容）
  ├─ 落盘：看板 docs/portfolio/ · 信号 · paper-ledger
  └─ 飞书/Webhook：卖出·加仓变化推送
```

| 组件 | 部署落点 | 说明 |
|------|----------|------|
| LangGraph 图 + Tools | **一台可跑 Python 的常驻环境** | 要能跑 pandas/AkShare、定时任务；不适合塞进纯边缘 Worker |
| 持仓真相 `portfolio.yaml` | 同机私密配置或密钥管理 | 不上公网仓库明文 |
| 看板 / 信号文件 | 同机磁盘或对象存储 | 首期本地文件即可 |
| 通知 | 飞书机器人 Webhook | 无需自建前端 |
| UI（二期） | 可选简易 Web（同机或另部署） | 首期不依赖 |

**已定主机策略：** 上海自备常开机 + cron/launchd；Asia/Shanghai；交易日历过滤周末与节假日。Docker 可选。

| 备选 | 何时考虑 | 注意 |
|------|----------|------|
| LangGraph/LangSmith Cloud | 想托管图、少管机器 | 仍要解决 AkShare 出网与密钥；费用另计 |
| 云函数 / Serverless 定时 | 只跑短任务 | AkShare+多 Agent 链路可能超时，首期不推荐 |
| 仅 Cursor Cloud Agent | 研发/手工跑 | **不能**当无人值守生产 |

#### 机器配置（个人持仓复盘足够）

| 项 | 建议 | 说明 |
|----|------|------|
| CPU | **2 vCPU** | 日更 cron，非高频；偶发并行分析师够用 |
| 内存 | **4 GB**（最低 2 GB） | pandas + AkShare + 一次图运行；持仓少时 2 GB 也能撑 |
| 磁盘 | **40～80 GB SSD** | 代码、日志、看板、台账、少量行情缓存 |
| GPU | **不需要** | LLM 走云端 API |
| 带宽 | 普通即可（3～5 Mbps 起） | 日更拉现价/日线，流量很小 |
| 系统 | Linux x86_64；时区 `Asia/Shanghai` | Ubuntu 22.04/24.04 LTS 常见 |
| 运行时 | Python 3.11+；可选 Docker | 见 `code/requirements.txt` |
| 并发 | 首期单进程顺序跑持仓即可 | 票多了再限流并行 |

不需要高配「量化服务器」：这是 **收盘后批处理 + LLM API**，不是盘中 tick 撮合。

#### 放国内还是海外？（推荐国内）

**推荐：中国大陆轻量云 / 家宽常开机（国内出口）。**

| 因素 | 国内 | 海外 |
|------|------|------|
| AkShare → 新浪 / 东财 | **稳、延迟低**；我们已因东财限流改走新浪 | 易慢、偶发阻断或更严 IP 限流，要额外代理/中转 |
| 飞书 Webhook | 原生顺畅 | 一般可用，偶发网络策略问题 |
| 交易日历 / 时区 | 直接 `Asia/Shanghai` | 必须显式设时区，错时区会跑错交易日 |
| LLM（DeepSeek / 通义等） | 国内 API 直连方便 | 也可用国际端点；若坚持 OpenAI 官方，海外更省事 |
| 合规与密钥 | 密钥仍要保管；持仓文件勿进公网仓 | 同左；另多一层跨境访问 A 股源的风险 |

**结论：** 数据源绑 A 股公开站 → **主机优先国内**；模型用 DeepSeek/Qwen 国内 API 即可。若人在海外、机器也在海外，需要自备 **能稳定访问新浪/东财的通路**（或改用付费国内行情 API 中转），否则行情刷新会成为第一故障点。

**上线前阻塞项：** ① 指定 Git 代码仓；② 确认目标机（现有 Worker `U-J6XQ0RPF-0117` 或另给 SSH/新 Worker）；③ 配好 LLM Key + 飞书 Webhook（Secrets）。

---

## 6. 分阶段落地

### 阶段 0 — 对齐（已完成）

- [x] 用户确认方向 A  
- [x] LangGraph  
- [ ] 代码仓路径  

### 阶段 1 — 提示词 + 持仓样板（本周优先）

1. `docs/prompts/signal/` 补全；**必含** `portfolio-digest`、持仓感知 `trader`。  
2. 建示例 `configs/portfolio.yaml`（2～3 只模拟持仓）。  
3. 手工跑 **持仓复盘** → `docs/portfolio/{date}.md` 出现「该卖 / 该加仓 / 持有」三区。  
4. 红灯用例：加仓被压、卖出提示仍出现。

### 阶段 2 — LangGraph 骨架

1. `run_symbol(code, date, position?)`；`run_portfolio(date)`。  
2. Tool：行情/基础财务；失败则该票降级观望并在看板标明。  
3. Auditor + Signal / Portfolio schema 校验。  

### 阶段 3 — 定时提示 + 台账

1. 每个交易日 cron：`run_portfolio`。  
2. 与昨日看板 diff → 推送「新出现的卖出/加仓」。  
3. `internal/paper-ledger/` 回填复盘收益。

### 阶段 4 — 池扫描（可选，新开仓）

确定性筛股 → 深研；**禁止** LLM 凭空报代码。持仓提示不依赖本阶段。

### 阶段 5 — 硬化

重试、熔断、PIT、违禁词 eval、仓位上限检查自动化。

---

## 7. 你怎么用（产品话术）

| 你说 / 你做 | 系统做 |
|-------------|--------|
| 维护 `configs/portfolio.yaml`（代码、股数、成本） | 持仓真相来源 |
| 「今天持仓哪些该卖、哪些加仓」 | `run_portfolio` → 行动看板 + 提示 |
| 「分析 600519」 | 单票卡；若在持仓则动作用加仓/减仓/卖出语义 |
| 定时（无人值守） | 每日看板；卖/加仓变化推送 |
| 「随便荐几只明天涨的」 | 拒答或规则筛池；不瞎荐 |

---

## 8. 与旧「观察方案」如何共存

- **流动性雷达 + 季节性** → 降级为 `liquidity-gate` 输入，服务买卖决策的风险开关。  
- 原 `docs/daily/` 日报可保留为「大盘环境页」，不再是主交付；主交付改为 `docs/signals/`。  
- 原 `docs/prompts/` 观察向提示词 → 归档或改写入 `prompts/watch/`；信号向用 `prompts/signal/`。

---

## 9. 待你确认

1. **实施授权：** 是否进入 opc-skills `implementation-loop`（LangGraph 骨架编码）？范围：仅骨架 / 含 Worker 试跑。  
2. **代码仓路径**（挡住脚手架）。  
3. **部署目标机确认：** 是否即在线 Worker `U-J6XQ0RPF-0117`？否则给上海 Linux 的 SSH（Secrets）或在新机上开 self-hosted worker。（见 [`deploy-shanghai.md`](./deploy-shanghai.md)）  
4. **红灯策略：** 禁止新开买入/加仓（推荐） / 仅降置信度？（**卖出提醒默认永远开启**）  

**已采纳：** 持仓监控 P0；**opc-skills 实践为必守纪律**（见 adoption 文）。

---

## 10. 一句话

**主路径是持仓行动看板：每天告诉你持仓里谁该卖、谁可加仓、谁先拿住；单票信号卡与流动性门控为其服务。研究信号，非投资建议，先纸面，不自动实盘。**
