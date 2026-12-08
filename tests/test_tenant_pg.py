"""多用户隔离（Postgres）：每个用户一个 schema，站长留在 public。

用 pgserver 起一个临时的真实 Postgres；没装 pgserver 时整模块跳过
（`pip install pgserver`，只在测试时需要，不进 requirements.txt）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pgserver = pytest.importorskip("pgserver")

from sqlalchemy import text  # noqa: E402

from luckycat import tenant  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
A = "u" + "a" * 16
B = "u" + "b" * 16


@pytest.fixture(scope="module")
def pg_url(tmp_path_factory):  # noqa: ANN001
    try:
        server = pgserver.get_server(tmp_path_factory.mktemp("pg"))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"pgserver 起不来：{type(e).__name__}")
    url = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    env = {**os.environ, "LUCKYCAT_DATABASE_URL": url, "PYTHONPATH": str(REPO / "src")}
    env["PYTHONPATH"] += os.pathsep + os.environ.get("PYTHONPATH", "")
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    yield url
    server.cleanup()


@pytest.fixture
def pg(multiuser, monkeypatch, pg_url):  # noqa: ANN001
    from luckycat import accounts
    from luckycat.db import engine as db_engine

    monkeypatch.setenv("LUCKYCAT_DATABASE_URL", pg_url)
    monkeypatch.setenv("LUCKYCAT_DUAL_WRITE", "false")  # 只走库，证明隔离不是靠文件
    db_engine.reset_engine()
    accounts.reset_store()
    eng = db_engine.get_engine()
    assert eng is not None
    tenant.set_strict(True)
    yield eng
    tenant.set_strict(False)
    with eng.begin() as conn:
        for schema in db_engine.list_tenant_schemas():
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        for table in ("follow_symbols", "messages", "conversations", "auth_users",
                      "auth_login_codes", "auth_invites", "auth_invite_requests",
                      "auth_guests", "auth_guest_usage"):
            conn.execute(text(f'DROP TABLE IF EXISTS public."{table}" CASCADE')) if table.startswith(
                "auth_"
            ) else conn.execute(text(f'TRUNCATE public."{table}" CASCADE'))


def _count(eng, schema: str, table: str) -> int:  # noqa: ANN001
    with eng.connect() as conn:
        return int(conn.execute(text(f'SELECT count(*) FROM "{schema}"."{table}"')).scalar() or 0)


def test_rows_land_in_each_users_schema(pg) -> None:  # noqa: ANN001
    from luckycat import follow_symbols as fs
    from luckycat.run_store import append_message, list_messages

    with tenant.use(A):
        fs.add_follow_symbol("600519.SH", name="茅台")
        append_message("conv1234abcd", role="user", content="A 的话")
    with tenant.use(B):
        fs.add_follow_symbol("300750.SZ", name="宁德")
        assert [s["code"] for s in fs.list_follow_symbols()] == ["300750.SZ"]
        assert list_messages("conv1234abcd") == []
    with tenant.use(tenant.OWNER):
        fs.add_follow_symbol("000858.SZ", name="五粮液")
        assert [s["code"] for s in fs.list_follow_symbols()] == ["000858.SZ"]
        assert list_messages("conv1234abcd") == []
    with tenant.use(A):
        assert [s["code"] for s in fs.list_follow_symbols()] == ["600519.SH"]
        assert [m["content"] for m in list_messages("conv1234abcd")] == ["A 的话"]

    assert _count(pg, f"tenant_{A}", "follow_symbols") == 1
    assert _count(pg, f"tenant_{B}", "follow_symbols") == 1
    assert _count(pg, "public", "follow_symbols") == 1
    assert _count(pg, f"tenant_{A}", "messages") == 1
    assert _count(pg, "public", "messages") == 0


def test_no_context_in_strict_mode_touches_nothing(pg) -> None:  # noqa: ANN001
    from luckycat.db.safe import db_read, db_write
    from luckycat.db import repos

    with pytest.raises(tenant.TenantContextMissing):
        db_write(lambda s: repos.upsert_watch_state(s, "heartbeat", {"x": 1}))
    with pytest.raises(tenant.TenantContextMissing):
        db_read(lambda s: repos.load_watch_state(s, "heartbeat"), default="fallback")
    assert _count(pg, "public", "watch_states") == 0


def test_tenant_schema_has_all_tables_and_is_stamped(pg, pg_url) -> None:  # noqa: ANN001
    from luckycat.db import engine as db_engine
    from luckycat.db.models import Base

    assert db_engine.ensure_tenant_schema(A) is True
    assert db_engine.list_tenant_schemas() == [f"tenant_{A}"]
    with pg.connect() as conn:
        tables = {
            r[0]
            for r in conn.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"),
                {"s": f"tenant_{A}"},
            )
        }
        version = conn.execute(text(f'SELECT version_num FROM "tenant_{A}".alembic_version')).scalar()
        head = conn.execute(text("SELECT version_num FROM public.alembic_version")).scalar()
    assert set(Base.metadata.tables) <= tables
    assert not any(t.startswith("auth_") for t in tables)  # 账号表只在 public
    assert version == head

    # 之后的迁移能对着用户的 schema 跑（现在已在最新版本，应当是空操作）
    env = {**os.environ, "LUCKYCAT_DATABASE_URL": pg_url}
    env["PYTHONPATH"] = str(REPO / "src") + os.pathsep + os.environ.get("PYTHONPATH", "")
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"tenant_schema=tenant_{A}", "upgrade", "head"],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "-x", "tenant_schema=public; DROP", "current"],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
    )
    assert r.returncode != 0


def test_accounts_live_in_public_and_provision_schema(pg) -> None:  # noqa: ANN001
    from luckycat import accounts
    from luckycat.db import engine as db_engine

    invite = accounts.create_invite()
    issued = accounts.issue_login_code("friend@example.com", invite_code=invite["code"])
    user = accounts.login_with_code("friend@example.com", issued["code"], invite_code=invite["code"])
    assert _count(pg, "public", "auth_users") == 1
    assert db_engine.list_tenant_schemas() == [f"tenant_{user['id']}"]
    assert accounts.active_tenant_ids() == [tenant.OWNER, user["id"]]


def test_guest_stays_out_of_postgres(pg, tmp_path) -> None:  # noqa: ANN001
    """游客是临时的：记录在 public 的 auth_guests，业务数据只落文件，不建 schema。"""
    from luckycat import follow_symbols as fs
    from luckycat import guests
    from luckycat.db import engine as db_engine
    from luckycat.run_store import append_message, list_messages

    gid = guests.create_guest(ip="198.51.100.1")["id"]
    assert _count(pg, "public", "auth_guests") == 1
    with tenant.use(gid):
        fs.add_follow_symbol("600519.SH", name="茅台")
        append_message("conv1234abcd", role="user", content="游客的话")
        assert "600519.SH" in [s["code"] for s in fs.list_follow_symbols()]
        assert [m["content"] for m in list_messages("conv1234abcd")] == ["游客的话"]
    with tenant.use(tenant.OWNER):
        assert "600519.SH" not in [s["code"] for s in fs.list_follow_symbols()]
        assert list_messages("conv1234abcd") == []

    assert db_engine.list_tenant_schemas() == []
    assert db_engine.ensure_tenant_schema(gid) is False
    assert _count(pg, "public", "follow_symbols") == 0
    assert _count(pg, "public", "messages") == 0
    assert (tmp_path / "tenants" / gid).is_dir()


def test_guest_quota_counts_in_postgres(pg, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import guests

    monkeypatch.setenv("LUCKYCAT_GUEST_LLM_CALLS", "2")
    gid = guests.create_guest(ip="198.51.100.1")["id"]
    assert [guests.llm_charge(gid) for _ in range(3)] == [True, True, False]
    assert guests.get_guest(gid)["llm_calls"] == 2
    assert _count(pg, "public", "auth_guest_usage") == 1
