# 微信卖出/减仓提醒

持仓出现**新的卖出/减仓**或信号**升级**（如持有→减仓、减仓→卖出）时推送微信。同 `as_of:code:action` 当日不重复。未配置则跳过。

## 配置（勿提交真实密钥）

### 个人微信（推荐）

设置页选「个人微信（ClawBot 扫码）」→ 扫码连接。后端直连微信 iLink（`@tencent-weixin/openclaw-weixin` 同协议），**不依赖 OpenClaw Gateway**。

- 凭据：`internal/notify/weixin_clawbot.json`（已 gitignore）
- 登录 API：`POST /api/notify/weixin/login/start` · `…/poll` · `…/logout`
- 入站：`luckycat-api` 启动后常驻 `getupdates` 长轮询，保存 `get_updates_buf` 游标；
  收到用户消息会写入 `context_token` 并回复确认。**推送前须先在微信给 bot 发一条消息**，
  否则接口返回「需先给 bot 发一条消息」（不假装成功）。会话过期时设置页提示重新扫码。

### 其它通道

在 `.env`（ECS：`/opt/luckycat/.env`）或设置页填写：

| 变量 | 说明 |
|------|------|
| `WECHAT_PUSH_PROVIDER` | `serverchan` / `pushplus` / `wxpusher` / `wecom_bot` / `openclaw-weixin` |
| `WECHAT_PUSH_TOKEN` | Server酱 SendKey；PushPlus token；WxPusher appToken；或企微机器人 **整段 webhook URL**（ClawBot 扫码无需） |
| `WECHAT_PUSH_UIDS` | 仅 WxPusher：用户 UID，逗号分隔 |
| `PUBLIC_BASE_URL` | 详情链接前缀，默认 `https://ecardaily.top` |

改完后：`systemctl restart luckycat-api`。

`GET /api/status` → `wechat_configured: true|false`。

## 自测

```bash
PYTHONPATH=src python -m luckycat notify-test --channel wechat
# 或
curl -X POST http://127.0.0.1:8000/api/notify/test \
  -H 'Content-Type: application/json' -d '{"channel":"wechat"}'
```

## 内容模板

标的、建议动作、价位、止损、一句话理由、详情链接、免责声明。

飞书（`FEISHU_WEBHOOK`）仍可并存发摘要；是否长期保留、是否加盘中止损监控待产品拍板。
