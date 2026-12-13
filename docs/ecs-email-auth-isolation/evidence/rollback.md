# 回滚点

服务器私有备份：/var/backups/luckycat/email-login-20261213T031706Z。application-before.tgz 含原 src/luckycat/mailer.py、.env、持仓、文件数据和前端；luckycat.pgdump 只包含 LuckyCat 自有 97 个关系。备份验证 pg_restore 清单成功。

自动回滚：激活脚本保存原 mailer/env 字节并原子恢复，只重启 luckycat-api。恢复后核验 /healthz 和旧登录方式。人工回滚从 application-before.tgz 仅提取原 mailer.py 与 .env 恢复；不整包覆盖、不自动导入 pgdump，避免覆盖合法新写入。原有业务数据无需迁移或回滚。
