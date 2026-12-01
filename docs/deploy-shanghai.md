---
cursor:
  subagentId: "bc-1753a4a2-d391-5ef7-b2db-d389986c853e"
---

# 国内上海机器 · 部署手册

> 决策（2026-12-01）：生产跑在用户 **国内自备机器（上海）**，不做海外 VPS。  
> 配套：[`a-share-signal-agent-tech-plan.md`](./a-share-signal-agent-tech-plan.md) §5.1

---

## 1. 现状（Cloud Agent 视角）

| 项 | 状态 |
|----|------|
| Project Store | 有完整 `export/LuckyCat` + `mac-bootstrap-luckycat.sh` + bundle/tgz |
| 正式 Git 代码仓 | `BiuBiuHu/LuckyCat` 已建；**云端 push 仍 403**（需 Mac `gh` 或写权限 PAT） |
| 本仓库部署脚本 | `deploy/mac-bootstrap-luckycat.sh` · `scripts/start-ui.sh` · launchd 模板 |
| SSH 到上海机 | **当前会话未配置**主机/密钥 |
| Cursor 自托管 Worker | `U-J6XQ0RPF-0117` / `08679427-8e0f-5170-b6e8-d2eb870bc87d`（darwin，approved，可派子 Agent） |

因此：**生产安装 = 派活到自托管 Worker 跑 bootstrap**（或本机手动执行脚本）；云端 VM 只能做试跑。

---

## 2. 两条部署通路（二选一）

### 通路 A — Cursor 自托管 Worker（优先，若就是这台上海机）

适合：机器上已跑 `agent worker`，Cloud Agent 可往这台机派活。

```text
本对话 / 协调器
    → 在 worker U-J6XQ0RPF-0117 上起子 Agent
    → git clone 代码仓（或先本地建仓）
    → Python venv + pip install
    → 写入 .env（LLM Key / 飞书 Webhook）— 密钥不进 git
    → 试跑：refresh_quotes → 手工 run_portfolio（骨架就绪后）
    → 挂 launchd/cron（交易日 16:05 Asia/Shanghai）
```

**注意：** 当前在线 Worker 是 **macOS**。个人日更可以；若你指的是另一台 **Linux 云主机**，请在那台上也装 Cursor self-hosted worker，或改用通路 B。

### 通路 B — SSH / 云主机（标准 Linux 轻量机）

适合：独立的上海轻量云 / 家宽 Linux。

```text
1. 你提供：SSH 主机、用户、认证方式
   - 推荐：把私钥或 deploy key 放进 Cursor Secrets（不要贴到聊天）
   - 或：机器上安装 self-hosted worker，回到通路 A
2. 我侧：ssh 登录 → 建目录 → clone → venv → .env → systemd timer / cron
3. 冒烟：AkShare 拉现价成功 + 一次图运行落盘看板
4. 飞书 Webhook 收一条测试「部署完成」
```

---

## 3. 机器上装什么（最小）

| 组件 | 要求 |
|------|------|
| OS | Linux x86_64 **或** 现有 Mac（通路 A） |
| 时区 | `Asia/Shanghai` |
| Python | 3.11+ |
| 进程 | 首期：cron/launchd 调 CLI；不必常驻 Web |
| 出网 | 能访问新浪行情 + DeepSeek/Qwen API + 飞书 |
| 磁盘 | 代码 + `data/`（看板、台账、quotes 缓存） |

目录建议：

```text
~/ashare-signal/          # 或 /opt/ashare-signal
  repo/                   # git clone
  .venv/
  .env                    # 密钥，chmod 600
  data/
    portfolio.yaml
    portfolio/            # 日看板输出
    quotes/
    paper-ledger/
  logs/
```

---

## 4. 部署步骤（代码仓就绪后的标准顺序）

1. **建 Git 仓**，迁入 `code/a_share_data` + 即将写的 LangGraph 骨架 + prompts。  
2. **在目标机 clone**，`python -m venv .venv && pip install -r requirements.txt`。  
3. **配置 `.env`：** `LLM_API_KEY`、`LLM_BASE_URL`、`FEISHU_WEBHOOK`（可选）。  
4. **放持仓：** `data/portfolio.yaml`（从 Store 的 `configs/portfolio.yaml` 拷）。  
5. **冒烟：**  
   - `python -m a_share_data.refresh_quotes`  
   - （骨架后）`python -m ashare_signal run_portfolio --date today`  
6. **定时：** 工作日 16:05（收盘后）跑持仓复盘；跳过法定节假日。  
7. **通知：** 与昨日看板 diff → 飞书推「新卖出/新加仓」。  
8. **验收：** 连续 3 个交易日无人值守产出看板。

---

## 5. 我这边现在就能做的 / 需要你给的

**我现在就能做：**

- 写好本手册与技术案锁定「上海自备机」  
- 若确认通路 A：在已连接的 Worker 上起子 Agent，探测环境、建目录、装依赖（仍缺正式 Git 仓时先同步 Store 里的 `code/`）  
- 脚手架 LangGraph（有仓之后）

**需要你给（缺一则上不了生产）：**

1. **确认目标机** = 当前 Worker `U-J6XQ0RPF-0117`，还是另一台上海 Linux？  
2. 若另一台：SSH 可达信息（经 Secrets）**或** 在那台上启动 self-hosted worker。  
3. Git 代码仓地址（新建空仓也行）。  
4. LLM API Key（Secrets）；飞书 Webhook（可后补）。

---

## 6. 能不能就用自托管 Worker？

**可以。** 你看到的自托管 Worker **就是你自己的机器**（本会话里是 `U-J6XQ0RPF-0117`），不是 Cursor 云端另给的公用机。

| 用法 | 行不行 | 说明 |
|------|--------|------|
| 让 Cloud Agent **派活到这台机**上装依赖、跑脚本、写看板 | ✅ | 通路 A；机器要保持 `agent worker` 在线 |
| 在这台机上挂 **日更定时**（launchd/cron） | ✅ | 适合个人；关机/休眠时任务会停 |
| 当「永远在线的生产机」 | ⚠️ | Mac/个人机可先跑通；要无人值守更稳，再迁独立 Linux 常开箱 |
| 不装 Worker、只开着电脑 | ❌ | Cloud Agent 到不了你磁盘；需 Worker 或 SSH |

**和「上海另一台云主机」的关系：** 先用现有 Worker 把链路跑通完全 OK；以后要更稳再迁，配置可复用。

---

## 7. 一句话

**部署方式 = 在你上海那台常开机上跑 Python CLI + 定时任务**；我通过 **你的 Cursor 自托管 Worker 派活** 或 **SSH** 上去装。当前已看到 1 台 Mac Worker 在线——**可以直接当研发/试运行机用**；正式无人值守前再确认是否换独立 Linux。
