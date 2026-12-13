# 测试报告

## 已执行

2026-12-13，独立 Python 3.11.15 环境，PYTHONPATH=src:backend。

`python -m pytest -q tests/test_accounts.py tests/test_auth_api.py tests/test_tenant_isolation.py tests/test_tenant_pg.py tests/test_mailer.py tests/test_guest.py`

结果：115 passed，0 skipped，27.27 秒。PostgreSQL 使用 pgserver 创建的临时实例，非生产数据库。4 条告警均为既有 Alembic path_separator 弃用提醒。

覆盖：验证码过期、试错限制、一次使用、冷却与配额；站长/成员/邀请/禁用；API 权限；各用户文件和 PostgreSQL schema 隔离；线程上下文、WebSocket、通知密钥隔离；邮件 HTTP/业务失败、严格布尔 success、messageId、损坏响应、无自动重试；兼容新旧地址环境变量；游客行为回归。

此前原代码基线 84 passed；加入契约修正及游客回归 109 passed；加入真实 PostgreSQL 6 项后 115 passed。未执行行情、策略、模型调用的全量测试，这些代码及生产运行环境不变。

待回填：ECS 隔离预发浏览器闭环、生产真实发信登录、数据与服务 after、观察窗口。未完成前不声明生产完整验收。
