from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="luckycat", description="LuckyCat A股信号 Agent")
    sub = p.add_subparsers(dest="cmd", required=True)

    pp = sub.add_parser("run-portfolio", help="持仓复盘 → 行动看板")
    pp.add_argument("--as-of", default=None)
    pp.add_argument("--gate", default=None, help="覆盖流动性灯：绿|黄|红|数据不足")
    pp.add_argument("--mode", default="dry_run", choices=["dry_run", "llm"])

    pd = sub.add_parser(
        "run-daily",
        help="交易日日更：复盘 + 纸面台账 + alerts + 微信/飞书通知",
    )
    pd.add_argument("--as-of", default=None)
    pd.add_argument("--gate", default=None, help="覆盖流动性灯：绿|黄|红|数据不足")
    pd.add_argument("--mode", default="dry_run", choices=["dry_run", "llm"])
    pd.add_argument(
        "--force",
        action="store_true",
        help="非交易日也跑（节假日调试用）",
    )
    pd.add_argument(
        "--no-notify",
        action="store_true",
        help="不推微信/飞书（仍写 alerts 文件）",
    )
    pd.add_argument(
        "--notify-always",
        action="store_true",
        help="即使无卖出/加仓变化也推飞书摘要（微信仍仅卖出/减仓升级）",
    )

    ppm = sub.add_parser(
        "run-premarket",
        help="交易日盘前复盘：昨收 vs 盘前/开盘初，落盘并可选推微信",
    )
    ppm.add_argument("--as-of", default=None)
    ppm.add_argument(
        "--owner",
        default=None,
        help="用户名或 tenant id；默认站长",
    )
    ppm.add_argument(
        "--force",
        action="store_true",
        help="非交易日也跑",
    )
    ppm.add_argument(
        "--no-notify",
        action="store_true",
        help="不推微信（仍落盘）",
    )
    ppm.add_argument(
        "--all-users",
        action="store_true",
        help="站长 + 其他活跃用户各跑一遍",
    )

    pn = sub.add_parser(
        "notify-test",
        help="手动发一条测试通知（wechat|feishu）",
    )
    pn.add_argument(
        "--channel",
        default="wechat",
        choices=["wechat", "feishu"],
        help="默认 wechat",
    )

    pw = sub.add_parser(
        "watch-once",
        help="盘中盯盘手动跑一轮（规则 → 触发才调模型 → alerts + 微信）",
    )
    pw.add_argument(
        "--force",
        action="store_true",
        help="忽略交易日、时段和 WATCH_ENABLED（调试用）",
    )
    pw.add_argument("--no-notify", action="store_true", help="不推微信（仍写 alerts）")
    pw.add_argument("--no-llm", action="store_true", help="不调模型，只按规则")

    sub.add_parser("watch-loop", help="盘中盯盘常驻进程（systemd luckycat-watch 调用）")
    sub.add_parser("watch-status", help="盯盘状态（同 GET /api/watch/status）")
    sub.add_parser(
        "schedule-loop",
        help="用户定时任务常驻调度（systemd luckycat-scheduler；需 Postgres）",
    )
    sub.add_parser("schedule-once", help="手动扫一遍到期日历任务（调试）")
    psl = sub.add_parser("schedule-list", help="列出某用户定时任务")
    psl.add_argument("--owner", default="owner", help="租户 id 或站长映射名")

    ps = sub.add_parser("run-symbol", help="单票深研")
    ps.add_argument("code")
    ps.add_argument("--as-of", default=None)
    ps.add_argument("--mode", default="dry_run", choices=["dry_run", "llm"])

    pu = sub.add_parser(
        "ui",
        help="旧一体式控制台（:8765）。线上/Docker 请用 frontend+backend 分离栈",
    )
    pu.add_argument("--host", default="127.0.0.1")
    pu.add_argument("--port", type=int, default=8765)
    pu.add_argument("--open", action="store_true", help="尝试自动打开浏览器")
    pu.add_argument(
        "--quote-interval",
        type=float,
        default=0,
        help="自动拉行情秒数；0=仅手动。新浪全市场较慢，建议 ≥120",
    )

    pi = sub.add_parser("invite-create", help="发一个邀请码（邮箱注册用）")
    pi.add_argument("--email", default=None, help="只给这个邮箱用（对方直接用邮箱登录，不用填码）")
    pi.add_argument("--note", default=None)
    pi.add_argument("--max-uses", type=int, default=1)
    pi.add_argument("--expires-days", type=int, default=30)
    sub.add_parser("invite-list", help="邀请码列表")
    sub.add_parser("user-list", help="已注册用户")
    sub.add_parser("invite-requests", help="待处理的邀请码申请")

    sub.add_parser(
        "migrate-tenants",
        help="数据库迁移：先跑站长的 public，再对每个用户的 schema 各跑一遍 alembic upgrade head",
    )
    pm = sub.add_parser(
        "migrate-portfolios",
        help="把 internal/portfolios/<owner>/ 遗留持仓迁到 tenant 规范路径（dry-run 默认）",
    )
    pm.add_argument(
        "--apply",
        action="store_true",
        help="真正执行迁移；默认只打印将要迁移的目录",
    )
    pm.add_argument(
        "--force",
        action="store_true",
        help="规范路径已存在时仍覆盖（危险；站长全局仓慎用）",
    )

    from .cli_research import add_parsers as add_research_parsers

    add_research_parsers(sub)

    args = p.parse_args(argv)
    if args.cmd in ("data", "ledger", "eval"):
        from .cli_research import dispatch

        return dispatch(args)
    if args.cmd == "migrate-portfolios":
        from . import portfolio_store as pstore

        owners = pstore.list_legacy_portfolio_owners()
        rows = []
        for o in owners:
            if not args.apply:
                rows.append({"owner": o, "action": "dry-run", "legacy": str(pstore.legacy_portfolio_path(o))})
                continue
            try:
                dest = pstore.migrate_legacy_portfolio(o, force=bool(args.force))
                rows.append(
                    {
                        "owner": o,
                        "ok": True,
                        "migrated": dest is not None,
                        "path": str(dest) if dest else None,
                    }
                )
            except Exception as e:  # noqa: BLE001
                rows.append({"owner": o, "ok": False, "error": str(e)[:200]})
        print(json.dumps({"apply": bool(args.apply), "count": len(owners), "rows": rows}, ensure_ascii=False))
        return 0 if all(r.get("ok", True) for r in rows) else 1

    if args.cmd == "migrate-tenants":
        import subprocess

        from . import paths
        from .db.engine import list_tenant_schemas

        failed = []
        for schema in [None, *list_tenant_schemas()]:
            cmd = [sys.executable, "-m", "alembic"]
            if schema:
                cmd += ["-x", f"tenant_schema={schema}"]
            r = subprocess.run([*cmd, "upgrade", "head"], cwd=str(paths.REPO_ROOT))
            print(json.dumps({"schema": schema or "public", "ok": r.returncode == 0}))
            if r.returncode != 0:
                failed.append(schema or "public")
        return 1 if failed else 0

    if args.cmd in ("invite-create", "invite-list", "user-list", "invite-requests"):
        from . import accounts

        try:
            if args.cmd == "invite-create":
                out: object = accounts.create_invite(
                    email=args.email,
                    note=args.note,
                    max_uses=args.max_uses,
                    expires_days=args.expires_days,
                    created_by="cli",
                )
            elif args.cmd == "invite-list":
                out = accounts.list_invites()
            elif args.cmd == "user-list":
                out = accounts.list_users()
            else:
                out = accounts.list_invite_requests("pending")
        except accounts.AuthError as e:
            print(json.dumps({"ok": False, "code": e.code, "error": e.message}, ensure_ascii=False))
            return 1
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "run-portfolio":
        from .graph import run_portfolio

        out = run_portfolio(mode=args.mode, as_of=args.as_of, liquidity_gate=args.gate)
        actions = {}
        for k, v in (out.get("signals") or {}).items():
            label = f"{v.get('name') or k}({k})"
            actions[label] = v.get("action")
        print(json.dumps(
            {
                "board_path": out.get("board_path"),
                "gate": out.get("liquidity_gate"),
                "symbols": list((out.get("signals") or {}).keys()),
                "actions": actions,
                "ledger": out.get("ledger"),
                "alerts": out.get("alerts"),
                "errors": out.get("errors"),
            },
            ensure_ascii=False,
            indent=2,
        ))
        return 0 if out.get("board_path") else 1

    if args.cmd == "run-daily":
        from .daily_job import run_daily_all

        out = run_daily_all(
            mode=args.mode,
            as_of=args.as_of,
            liquidity_gate=args.gate,
            force=args.force,
            notify=not args.no_notify,
            notify_even_if_unchanged=args.notify_always,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        if out.get("skipped"):
            return 0
        return 0 if out.get("ok") else 1

    if args.cmd == "run-premarket":
        from .capabilities import ensure_builtin_capabilities_loaded, run_capability
        from .portfolio_store import primary_owner
        from .premarket_review import run_premarket_all

        ensure_builtin_capabilities_loaded()
        if args.all_users:
            out = run_premarket_all(force=args.force, notify=not args.no_notify)
        else:
            # 与对话同一能力入口；CLI 默认推微信（可用 --no-notify 关掉）
            out = run_capability(
                "premarket_review",
                owner=(args.owner or primary_owner()).strip(),
                as_of=args.as_of,
                force=args.force,
                notify=not args.no_notify,
            )
        # 打印时去掉过长正文可选；保留摘要字段
        printable = dict(out)
        if isinstance(printable.get("assistant_text"), str) and len(printable["assistant_text"]) > 800:
            printable["assistant_text_preview"] = printable["assistant_text"][:800] + "…"
            printable.pop("assistant_text", None)
        print(json.dumps(printable, ensure_ascii=False, indent=2))
        if out.get("skipped"):
            return 0
        return 0 if out.get("ok") else 1

    if args.cmd == "notify-test":
        from .notify import send_test_message

        out = send_test_message(args.channel)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        if out.get("skipped"):
            return 2
        return 0 if out.get("ok") else 1

    if args.cmd == "watch-once":
        from .intraday_watch import run_once

        out = run_once(
            force=args.force,
            notify=False if args.no_notify else None,
            use_llm=False if args.no_llm else None,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1

    if args.cmd == "watch-loop":
        from .intraday_watch import run_loop

        run_loop()
        return 0

    if args.cmd == "watch-status":
        from .intraday_watch import status

        print(json.dumps(status(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "schedule-loop":
        from .scheduler import run_loop as schedule_run_loop

        schedule_run_loop()
        return 0

    if args.cmd == "schedule-once":
        from .scheduler import run_once_all

        print(json.dumps(run_once_all(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "schedule-list":
        from . import tenant
        from .schedule_store import list_tasks
        from .weixin_clawbot import resolve_tenant_for_owner

        tid = resolve_tenant_for_owner(args.owner)
        with tenant.use(tid):
            rows = list_tasks(owner=tid, include_cancelled=True)
        print(json.dumps({"owner": tid, "tasks": rows}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "run-symbol":
        from .graph import run_symbol

        out = run_symbol(args.code, mode=args.mode, as_of=args.as_of)
        card = (out.get("signals") or {}).get(args.code) or out.get("signal")
        print(json.dumps(card, ensure_ascii=False, indent=2))
        return 0 if card else 1

    if args.cmd == "ui":
        from .ui_server import serve

        interval = args.quote_interval if args.quote_interval and args.quote_interval > 0 else None
        serve(
            host=args.host,
            port=args.port,
            open_browser=args.open,
            quote_interval_sec=interval,
        )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
