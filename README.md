# LuckyCat · 招财猫（A 股）

<img src="docs/assets/luckycat-logo.svg" alt="LuckyCat 招财猫" width="96" />

个人 **A 股 / ETF 持仓复盘与买卖研究信号**：LangGraph 多 Agent → 日看板「该卖 / 该加仓 / 持有」。

仓库：[`BiuBiuHu/LuckyCat`](https://github.com/BiuBiuHu/LuckyCat)

> **研究信号 ≠ 投资建议**；默认 **纸面台账**，不自动实盘下单。  
> 流程纪律：[opc-skills](https://github.com/BiuBiuHu/opc-skills)（见 `docs/opc-skills-adoption.md`）。  
> 真实 `portfolio.yaml` / `.env` 切勿提交（已 gitignore）。

## 和参考仓的关系

公开参考：[bambuo/LuckyCat](https://github.com/bambuo/LuckyCat)（招财猫 · 加密货币多智能体交易）。我们**不 fork** 其 .NET/交易所实现，只吸收可迁移实践：

| 吸收 | 本仓落地 |
|------|----------|
| Paper / Live 隔离 | 首期 **仅 Paper**；Live 需单独授权与 fail-closed |
| 执行硬闸在本地 | `liquidity-gate` + `auditor`；**无**交易所写权限 |
| 凭据不进仓 | `.env` / 本机 Secrets；`portfolio.yaml` gitignore |
| Artifact / 信号结构化 | Signal Card schema + Auditor PASS/REVISE |
| 运行账本 | `internal/` · `data/paper-ledger/` |
| 文档落盘 | `docs/` + opc feature 目录 |

差异：标的是 **A 股（AkShare）**；编排是 **LangGraph + Python**；产品是 **持仓提示**，不是自主下单循环。

## 快速开始

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp configs/portfolio.example.yaml configs/portfolio.yaml   # 填你的持仓
cp .env.example .env                                       # LLM Key（llm 模式再用）

# 只刷新行情
PYTHONPATH=src python -m a_share_data.refresh_quotes

# 持仓复盘（首期 dry_run：无 LLM，启发式 + 审计）
PYTHONPATH=src python -m luckycat run-portfolio
PYTHONPATH=src python -m luckycat run-portfolio --gate 红    # 红灯用例
PYTHONPATH=src python -m luckycat run-symbol 600519.SH

# 本地持仓实时看板（HTTP + WebSocket，默认 http://127.0.0.1:8765 ）
PYTHONPATH=src python -m luckycat ui
# 可选：盘中每 3 分钟自动拉行情并经 WS 推送
PYTHONPATH=src python -m luckycat ui --quote-interval 180
```

产出：`docs/portfolio/{date}.md`、`docs/signals/{code}/{date}.json`。

持仓 UI：`ws://127.0.0.1:8765/ws` 推送持仓快照与刷新状态；`portfolio.yaml` 变更会立刻广播。点「刷新行情」走 AkShare 新浪现价（全市场批量，非券商 tick，可能约 1 分钟）。WS 断开时前端自动回退 HTTP 轮询。

## 上海机 / Mac Worker 部署

```bash
# 在自托管 Worker 机器上（推荐 ~/code/LuckyCat）
bash deploy/mac-bootstrap-luckycat.sh
# 或指定 Store 导出目录：
# LUCKYCAT_EXPORT=/path/to/export bash deploy/mac-bootstrap-luckycat.sh
```

装好后：`http://127.0.0.1:8765`，launchd 标签 `com.luckycat.ui`（KeepAlive）。细节见 `docs/deploy-shanghai.md`。

## 仓库结构

```text
configs/                 # portfolio.example.yaml；真持仓本地 portfolio.yaml
src/a_share_data/        # AkShare 行情（算数，非 LLM）
src/luckycat/            # LangGraph 流水线（router→gate→分析→多空→trader→auditor→digest）
docs/                    # 架构、PRD、opc、部署、提示词、日看板
internal/quotes/         # 行情缓存（默认不入库）
data/                    # 纸面台账（本地）
```

## 文档入口

- 状态：`docs/a-share-signal-agent/00-status.md`
- 技术案：`docs/a-share-signal-agent-tech-plan.md`
- 架构：`docs/architecture-overview.md`
- 部署：`docs/deploy-shanghai.md`
- 参考对照：`docs/luckycat-reference.md`

## License

私有仓；代码与文档仅供仓库所有者使用。
