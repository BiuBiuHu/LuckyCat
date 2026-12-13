# 自审

2026-12-13 主 Agent 自审（未启动子代理）。

运行时代码仅修改 mailer.py：按用户提供契约要求检查 HTTP 2xx、success 必须为布尔 True、messageId 必须为非空字符串；地址优先 EMAIL_SERVICE_BASE_URL，兼容 EMAIL_SERVICE_URL。接口形状、账号标识、数据库 schema、密码登录和会话签名不变。

部署工具限定 /opt/luckycat，备份必须位于 /var/backups/luckycat，配置限定七个键。密钥由 stdin 传入；无 shell 拼接执行，无输出密钥，无修改数据库/依赖/nginx/其他服务命令。发布前校验原配置和源码摘要；文件原子替换；失败恢复原邮件文件和原配置。仅 systemctl restart luckycat-api。

风险：供应商接受请求不代表送达，必须真实收信登录验收；严格拒绝缺 messageId 的响应，不自动重试。旧版验证码并发消费、代理 IP 信任策略等既有实现未扩展，本次单 worker API 和原网络配置保持不变。

所有相关 115 项测试通过。git diff --check 通过，部署脚本 py_compile 通过。仓库不包含生产 .env、密钥、私有持仓、验证码或 Cookie。
