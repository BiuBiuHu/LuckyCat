# 测试报告

## 已执行

2026-12-13，独立 Python 3.11.15 环境，PYTHONPATH=src:backend。

`python -m pytest -q tests/test_accounts.py tests/test_auth_api.py tests/test_tenant_isolation.py tests/test_tenant_pg.py tests/test_mailer.py tests/test_guest.py`

结果：115 passed，0 skipped，27.27 秒。PostgreSQL 使用 pgserver 创建的临时实例，非生产数据库。4 条告警均为既有 Alembic path_separator 弃用提醒。

覆盖：验证码过期、试错限制、一次使用、冷却与配额；站长/成员/邀请/禁用；API 权限；各用户文件和 PostgreSQL schema 隔离；线程上下文、WebSocket、通知密钥隔离；邮件 HTTP/业务失败、严格布尔 success、messageId、损坏响应、无自动重试；兼容新旧地址环境变量；游客行为回归。

此前原代码基线 84 passed；加入契约修正及游客回归 109 passed；加入真实 PostgreSQL 6 项后 115 passed。未执行行情、策略、模型调用的全量测试，这些代码及生产运行环境不变。

待回填：ECS 隔离预发浏览器闭环、生产真实发信登录、数据与服务 after、观察窗口。未完成前不声明生产完整验收。

## ECS 隔离预发

使用生产现有 Python 3.11.13 虚拟环境、独立目录和独立数据库，生产库未用于预发。浏览器完成验证码登录、进入持仓、刷新、新页面恢复同一 owner 身份、退出后 401；Alice/Bob API 完成独立账户、现金隔离、权限拒绝和验证码重放拒绝。证据 evidence/preview.json、preview-restored.png。行情提供方在隔离预发不可达，身份和数据断言通过，行情代码不在改动范围。

前端 tsc/vite 构建成功；本次保留现网静态产物。

## 生产

真实收信、邮箱登录、原 owner 数据归属、刷新/新页面身份恢复、OTP 重放拒绝、备用密码登录、Cookie 属性与退出 401 均通过。原始用户业务数据及 135 个文件摘要不变，其他 35 个运行服务不变；证据 evidence/production.md 和相邻 JSON。已清理隔离预发资源。
