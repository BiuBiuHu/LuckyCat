# 入口与影响闭包

Web/手机浏览器与官网共用 https://ecardaily.top；邮件入口依赖 /api/auth/me.methods.email；静态产物不变，版本由本次 API/config 激活与 web/dist/index.html SHA256 共同确定。生产 index SHA256 2e1fd760273e47d36d5d648390a4e4ea2bfddb773a945d684292314f0a2f08b7。

后端同域 /api 与 /healthz，目标 luckycat-api localhost:8000。无 OAuth/BFF/额外回调。外部邮件服务只调用发送接口，不部署。本项目仓库无桌面/移动原生应用。luckycat-watch/scheduler 共享既有源码但不调用被改 mailer 文件，现有进程与全部其他服务保持运行。

仅启用明确站长邮箱，普通新用户继续遵循现有邀请机制，各用户独立目录和 PostgreSQL schema；游客开关显式保持关闭。前端源码未改，构建验证 tsc/vite 成功（既有 bundle size 提醒）。
