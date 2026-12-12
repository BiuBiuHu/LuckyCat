# LuckyCat · 招财猫（A 股）

<img src="web/src/assets/luckycat-logo.svg" alt="LuckyCat 招财猫" width="96" />

个人 **A 股 / ETF 持仓复盘与买卖研究信号**：LangGraph 多 Agent → 日看板「该卖 / 该加仓 / 持有」。

仓库：[`BiuBiuHu/LuckyCat`](https://github.com/BiuBiuHu/LuckyCat)

> **研究信号 ≠ 投资建议**；默认 **纸面台账**，不自动实盘下单。  
> 流程纪律：[opc-skills](https://github.com/BiuBiuHu/opc-skills)（见 `docs/opc-skills-adoption.md`）。  
> 真实 `portfolio.yaml` / `.env` 切勿提交（已 gitignore）。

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

# 交易日日更（台账 + alerts；卖出/减仓升级推微信，可选飞书）
PYTHONPATH=src python -m luckycat run-daily --mode dry_run
PYTHONPATH=src python -m luckycat run-daily --force --no-notify   # 节假日调试
PYTHONPATH=src python -m luckycat notify-test --channel wechat    # 手动测微信通道
# ECS：bash deploy/systemd/install-daily-timer.sh  → 工作日 16:05 Asia/Shanghai
# 微信：.env 填 WECHAT_PUSH_PROVIDER + WECHAT_PUSH_TOKEN（见 .env.example）

# 盘中盯盘（交易日 9:30-11:30、13:00-15:00，默认每 5 分钟；规则触发才调模型；只推卖出/减仓）
PYTHONPATH=src python -m luckycat watch-once                      # 手动跑一轮（时段外自动跳过）
PYTHONPATH=src python -m luckycat watch-once --force --no-notify  # 时段外调试，不推微信
PYTHONPATH=src python -m luckycat watch-status                    # 同 GET /api/watch/status
# ECS：bash deploy/systemd/install-watch-service.sh → 常驻服务 luckycat-watch
# 阈值、间隔、模型日调用上限：.env 的 WATCH_*（见 .env.example）；关注板块：configs/watchlist.yaml

# —— 推荐：前后端分离（本地 Docker / 未来阿里云 ECS）——
docker compose up -d --build
# 浏览器 http://127.0.0.1:8080  → Nginx 静态前端 + 反代 FastAPI(/api,/ws)

# 无 Docker：API
pip install -r backend/requirements.txt
cd backend && PYTHONPATH=../src uvicorn app.main:app --host 127.0.0.1 --port 8000

# —— 旧入口：一体式 UI（Mac Worker / 本机试跑，默认 :8765）——
PYTHONPATH=src python -m luckycat ui
```

产出：`docs/portfolio/{date}.md`、`docs/signals/{code}/{date}.json`。

| 入口 | 地址 | 说明 |
|------|------|------|
| **新 · 分离架构** | `:8080` | `frontend/` + `backend/` + Nginx；阿里云目标形态 |
| **旧 · 一体式** | `:8765` | `luckycat ui`；Mac bootstrap / launchd 仍用此入口 |

分析默认 **dry_run**；LLM 默认 **DeepSeek `deepseek-v4-pro`**（`DEEPSEEK_API_KEY` + `LLM_BASE_URL=https://api.deepseek.com`）。  
通知：微信卖出/减仓见 `WECHAT_PUSH_*`；飞书可选 `FEISHU_WEBHOOK`。未配置时跳过，`/api/status` 含 `wechat_configured` / `llm_ready`。  
产出补充：`internal/paper-ledger/`、`internal/alerts/`（相对昨日卖出/加仓变化）。  
**阿里云上线**见 `deploy/aliyun/README.md`；公网域名经 Cloudflare Tunnel。

## 信号台账与评估

流水线每出一张信号卡，都会追加进本用户的信号台账 `data/ledger/signals.sqlite`（只追加，带策略/提示词/模型版本）。专家观点也可以录进来，用同一把尺子打分。口径与路线图见 [`docs/upgrade-plan.md`](docs/upgrade-plan.md)。

```bash
# 同步日线（不复权价 + 后复权因子 + 交易日历 + 沪深300），默认含持仓和台账里出现过的代码
PYTHONPATH=src python -m luckycat data sync 600519.SH 510300.SH

# 录入专家观点（同一来源同一天同一票只保留第一条）
PYTHONPATH=src python -m luckycat ledger add 600519.SH 买入 --who 老王 --confidence 高 --note "回踩20日线企稳"
# 补录历史观点：填专家实际发出的时间，评估从那之后的开盘算起
PYTHONPATH=src python -m luckycat ledger add 300750.SZ 卖出 --who 老王 --as-of 2026-12-01 --recorded-at 2026-12-01T20:15+08:00
# 导入历史 docs/signals 卡片
PYTHONPATH=src python -m luckycat ledger import-docs

# 评估：T+1/5/20 收益、相对沪深300超额、扣费后收益、胜率、IC → docs/evaluation/{date}.md
PYTHONPATH=src python -m luckycat eval --sync
```

单元测试：`PYTHONPATH=src:backend python -m pytest -q`（CI 同口径）。

## 登录与多用户

`web/` 控制台支持邮箱验证码登录（无密码，首次验证即注册）。每个用户一套独立数据：持仓、关注、对话、信号、盯盘状态、推送设置互相看不到；部署者（站长）的数据仍在仓库根目录，其他用户在 `data/tenants/<用户 id>/` 与 Postgres 的 `tenant_<用户 id>` schema。

- 开启条件：`.env` 里有 `LUCKYCAT_AUTH_SECRET`、`LUCKYCAT_OWNER_EMAIL`（站长邮箱，用它登录即管理员）和一个发信通道（`EMAIL_SERVICE_URL` + `EMAIL_SERVICE_API_KEY`，或 Resend / SMTP）。变量说明见 `.env.example`。
- 注册凭邀请：陌生邮箱在登录页点「申请邀请码」，站长收到邮件后在「设置 → 用户与邀请」里批准；也可以直接发邀请或生成一次性邀请码。
- 命令行：`python -m luckycat invite-create [--email …]`、`invite-list`、`invite-requests`、`user-list`、`migrate-tenants`（表结构升级后给每个用户的 schema 跑迁移）。
- 站长密码登录（`LUCKYCAT_AUTH_PASSWORD_HASH`）保留作应急入口；`LUCKYCAT_EMAIL_LOGIN=0` 可临时关掉邮箱登录。
- 日更和盯盘会给每个有持仓或关注的用户各跑一遍；用模型的调用都走站长的 LLM Key。
- 游客体验：登录页点「不注册，先以游客身份体验」，得到一份示例持仓的临时空间，可以自己改持仓、加关注、跑复盘、对话，别人看不到。约 24 小时后连数据一起清除；不含日更、盯盘提醒和推送。游客的模型调用有上限（默认每人 40 次、全体每天 400 次），用完后退回规则版结果。`LUCKYCAT_GUEST_LOGIN=0` 关闭，其余开关见 `.env.example`。

## 上海机 / Mac Worker（旧一体式 UI）

```bash
bash deploy/mac-bootstrap-luckycat.sh
```

装好后本机：`http://127.0.0.1:8765`。与 ECS 前后端分离栈分开维护。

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

- 升级计划：`docs/upgrade-plan.md`
- 状态：`docs/a-share-signal-agent/00-status.md`
- 技术案：`docs/a-share-signal-agent-tech-plan.md`
- 架构：`docs/architecture-overview.md`
- 部署：`docs/deploy-shanghai.md`

## 许可证 / License

本项目采用 [MIT 许可证](LICENSE)。第三方依赖仍适用各自的许可证。
