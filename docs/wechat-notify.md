# 微信卖出/减仓提醒

持仓出现**新的卖出/减仓**或信号**升级**（如持有→减仓、减仓→卖出）时推送微信。同 `as_of:code:action` 当日不重复。未配置则跳过。

## 配置（勿提交真实密钥）

在 `.env`（ECS：`/opt/luckycat/.env`）填写：

| 变量 | 说明 |
|------|------|
| `WECHAT_PUSH_PROVIDER` | `serverchan` / `pushplus` / `wxpusher` / `wecom_bot` |
| `WECHAT_PUSH_TOKEN` | Server酱 SendKey；PushPlus token；WxPusher appToken；或企微机器人 **整段 webhook URL** |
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
