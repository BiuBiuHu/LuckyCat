# 发现与保护范围（2026-12-13）

新专用 ed25519 公钥已由用户追加；SSH 已验证 root@8.130.141.78，实例主机名与 i-0jlhpu6mpbzqhh26j1f6 一致。密钥留在本机 .ssh，未进入仓库。

目标 `/opt/luckycat`，Python 3.11.13，systemd luckycat-api，127.0.0.1:8000；nginx 静态目录 web/dist。原 API PID 13630。邮箱开关为 0，邮件配置缺失，owner 邮箱未配置，密码登录已开启。账号表为空，原有业务记录位于 public。

生产 auth/accounts/tenant/main/mailer 与 main 96cf48af879365ed1d3a99fafd09efe8aad79e94 对应文件逐一 SHA256 相同。已有多用户实现可复用，禁止部署另一个历史的 Java 项目。

独立入口：Web https://ecardaily.top（桌面及手机浏览器），API 同域 /api，healthz 同域；无 OAuth 回调。外部邮件 https://email-service.anpai.life/api/v1。源码包只有 backend、src、web，无 Electron/Tauri/iOS/Android 原生客户端；官网与 Web 共用同一入口及产物。

数据库名 luckycat，但 public 中有一张其他 owner 的表；LuckyCat 账号不可读它。首次全库 pg_dump 因权限不足停止，未写入数据库，随后改为只备份 luckycat 角色拥有的 97 个关系（public 和既有 tenant schema），成功校验 pg_restore 清单。绝不以超级用户导出、迁移或恢复其他项目数据。

备份 `/var/backups/luckycat/email-login-20261213T031706Z/`（root 私有）：application-before.tgz 18,082,422 字节，luckycat.pgdump 3,140,744 字节，business-before.json 保存关键业务行摘要，manifest.json 保存服务及文件基线。备份内容未复制到本地或提交 Git。

原业务基线：35 会话、109 消息、7 关注标的、9 纸面账本、10 持仓摘要；原持仓文件保持原地。发布后检查所有既有关键行摘要和持仓 SHA256，不向原账户写入测试业务记录。

API 之外的 35 个原运行服务全部记录 PID、启动时间与 ActiveState；包括 nginx、PostgreSQL、cloudflared、sshd、luckycat-watch、luckycat-scheduler。只允许重启 luckycat-api，不改 nginx 配置、安全组、系统包、Python 依赖或数据库迁移。

为避免混合无共同祖先的 Java Git 历史，本次 Python 改动使用独立 GitHub 克隆 `/Users/ysh/code/ai/LuckyCat-python`，及其 codex/ecs-python-email-release 工作树。原 Java 工作树保持原样。
