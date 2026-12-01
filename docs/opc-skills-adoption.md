---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 本项目遵守 OPC Skills

> **决策（2026-12-01）：** 大A买卖信号 Agent 的规划 / 实现 / 验证 / 发布，**必须遵守** [BiuBiuHu/opc-skills](https://github.com/BiuBiuHu/opc-skills)（当前对齐 `v0.6.2`）的关键实践。  
> 通用规则以上游 `SKILL.md` 为准；本文只写 **本项目如何落地**，不复制整份 skill。

---

## 1. 模式（默认）

| 项 | 本项目取值 |
|----|------------|
| 默认规划模式 | **`manual-gated`**：未获准实施前不擅自开干大改；同范围已授权则复用，不因补文档重问 |
| 当前阶段 | 架构与方案已较齐 → 下一刀是 **implementation-loop**（等：Git 仓 + 主机确认 + 实施授权） |
| 发布 | 上主机 / 挂 cron / 飞书开通 → 走 **`release-gated`**，不做「装上就算完」 |
| Subagent | 仅用户明确允许且边界清楚时由主 Agent 派；skill 不自动开子代理 |

触发语可用：`启动 OPC Skills` / `按 opc-skills 推进本项目`。

---

## 2. 本项目必守的硬规则（从 SKILL 摘录并本地化）

1. **先保存点，再改代码** — 有 Git 仓后：从同步后的默认分支开需求分支；Store 阶段改文档亦保留版本意识。  
2. **从业务结果出发** — 成功标准 = 持仓行动看板「该卖 / 该加仓 / 持有」可追溯，不是堆 Agent 个数。  
3. **授权只核缺口** — 范围/风险扩大、生产部署、自动推送飞书等需单独确认。  
4. **隔离项目事实** — 账号、域名、SSH、LLM Key、飞书 Webhook、持仓 yaml **只在本项目事实源**（Secrets / 本机 `.env` / `configs/`），不写进通用 skill。  
5. **先调研、后实现、再验证** — AkShare / LangGraph 已调研；实现后要有冒烟证据（行情刷新 + 至少一次图运行或样板看板）。  
6. **验证真实功能** — `health`/装依赖成功 ≠ 验收；要以看板分区、红灯压买不压卖、免责声明为准。  
7. **保护高成本操作** — LLM 调用：分析师可用小模型；Trader/Auditor 用强模型；禁止无缓存狂刷全市场东财。  
8. **发布单独核销** — 上海机部署：预跑 → 定时 → 观察窗口；见 [`deploy-shanghai.md`](./deploy-shanghai.md)。  
9. **PR 默认中文** — 建仓后 Code/文档 PR 标题与正文默认中文。  
10. **文档落盘** — 本 feature 主文档在 `docs/a-share-signal-agent/`；总览图/技术案可保留为入口，结论以 feature 目录为准逐步归拢。

---

## 3. 与标准 C 端+B 端流程的映射（裁剪）

本产品首期是 **研究信号 CLI + 定时 + 看板文件**，不是完整 C 端 App + 运营台。按 opc-skills 阶段裁剪如下：

| opc-skills 阶段 | 本项目对应 | 首期是否强制 |
|-----------------|------------|--------------|
| 目标澄清 / 需求验证 | 方向 A + DoD（tech-plan §1） | ✅ 已完成骨架 |
| PRD | `docs/a-share-signal-agent/01-prd.md` | ✅ 维护 |
| UI 原型 | Canvas 看板 Demo + `portfolio/ui-demo.md` | ✅ 有 Demo；无 App UI |
| 架构 + 调用图 | `architecture-overview.md` + tech-plan §2–3 | ✅ |
| 变更影响 | 每轮实现前短记 | ✅ 开写代码后强制 |
| 实施计划 | `docs/a-share-signal-agent/04-implementation-plan.md` | ✅ |
| 本地 mock / 自动化 | AkShare 刷新 + 纸面台账；图运行单测 | ✅ |
| 预发真实链路 | 上海机试跑（非生产 cron） | ✅ 上机前 |
| 测试报告 + CR | 最小充分集 + 中文 PR | ✅ 有仓后 |
| 发布核销 | cron + 飞书 + 3 日观察 | ✅ |
| B 端运营台 | 无；持仓 yaml + 看板即「人操作面」 | ⏸ 不做 |
| 发布后双语文章 | 可选 | ⏸ 用户要再说 |

**产品硬边界（本项目事实，非 skill 通用条）：** 研究信号 ≠ 投资建议；不自动实盘；红灯压买不压卖。

---

## 4. Feature 文档目录

```text
docs/a-share-signal-agent/
  00-status.md                 # 当前模式、产物、阻塞、下一步
  01-prd.md                    # 产品需求（自 tech-plan 收敛）
  04-implementation-plan.md    # 实施计划
  （后续按需：变更影响、测试策略、发布方案、证据清单）
```

上游模板：`opc-skills/templates/*`；需要新文档时从模板拷，不发明私有结构。

---

## 5. Agent 回复格式（对本项目生效）

按 opc-skills：聊天里只给 **模式 / 产物路径 / 关键决策 / 阻塞项 / 下一步**；长文落盘，不往聊天糊整篇。

---

## 6. 安装（研发机 / 上海 Worker）

本机建议：

```bash
npx opc-skills install
npx opc-skills doctor
```

Cloud Agent / 自托管 Worker 执行本项目时：**先读本文 + `docs/a-share-signal-agent/00-status.md`**，再按需打开上游 `SKILL.md` 对应 reference（不要一次打开全部）。
