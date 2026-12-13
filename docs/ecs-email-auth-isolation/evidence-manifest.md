# 发布证据索引

生产源 commit：ca89c8eb9ef05cec6e535b89f864994424185fda（Code PR #22）；发布验收 PR #23 已归并。

- 范围、目标与备份：[discovery](evidence/discovery.md)、[rollback](evidence/rollback.md)。
- 专项测试：115 passed、0 skipped，见 [test-report](test-report.md)；[自审](code-review.md)。
- 独立 ECS 预发：[preview.json](evidence/preview.json)、[浏览器截图](evidence/preview-restored.png)。
- 生产实际产物：[activation-receipt](evidence/activation-receipt.json)。
- 真实浏览器登录和身份恢复：[production-browser](evidence/production-browser.json)。
- 账号、OTP 消费、备用登录与退出：[production-auth](evidence/production-auth.json)。
- 原数据、135 个原用户文件及其他 35 服务：[final-verification](evidence/final-verification.json)。
- 无副作用生产探针：[synthetic-probes](evidence/synthetic-probes.json)；持续观察：[observation](evidence/observation.json)。
- 主干、临时资源和工作树清理：[worktree-cleanup](evidence/worktree-cleanup.md)。

发布前执行 check_release_integrity.sh，带 --release-matrix 和 --stage preflight，退出 0。收尾执行同一脚本 --stage complete，退出 0，passed=true、completionAllowed=true；原始报告存本机 /Users/ysh/.codex/luckycat-releases/20261213/completion-gate.json，并绑定最终 release-matrix SHA256。最终状态更新后重新运行完整门禁，防止使用旧报告。

私钥、邮件 Key、真实验证码、Cookie 和生产财务截图均未提交。私有备份保留服务器 root 专用目录。
