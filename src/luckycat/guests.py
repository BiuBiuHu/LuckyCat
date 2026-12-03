"""游客体验：不注册就能进来试用的临时空间。

每位游客是一个独立的临时租户（`g` + 16 位十六进制）：

- 进来时拿到一份示例持仓，可以自己增删改、加关注、跑复盘、对话，互相看不到，也看不到任何注册用户的数据；
- 数据只落文件（不进 Postgres），到期整目录删除；
- 不参与定时日更和盘中盯盘，不能配置推送；
- 模型调用用的是站长的 Key，所以每位游客和全体游客每天都有次数上限，用完后退回规则版结果。
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from . import paths, tenant
from .accounts import TZ, AuthError, _iso, _now, _session
from .db.auth_models import AuthGuest, AuthGuestUsage

GUEST_MAX_PER_IP_PER_DAY = 5
QUOTA_MESSAGE = "游客的模型体验次数用完了，下面是规则版结果。注册后可以继续用模型分析。"

_PURGE_GRACE_S = 600
_PURGE_EVERY_S = 600
_CACHE_TTL_S = 30.0

_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_purge_lock = threading.Lock()
_last_purge = 0.0


def _env_int(name: str, default: int, *, lo: int, hi: int) -> int:
    try:
        value = int((os.environ.get(name) or "").strip() or default)
    except ValueError:
        value = default
    return max(lo, min(hi, value))


def ttl_s() -> int:
    """游客空间保留多久（小时，默认 24，最长 7 天）。"""
    return _env_int("LUCKYCAT_GUEST_TTL_HOURS", 24, lo=1, hi=168) * 3600


def max_guests_per_day() -> int:
    return _env_int("LUCKYCAT_GUEST_MAX_PER_DAY", 100, lo=1, hi=100_000)


def llm_calls_per_guest() -> int:
    """每位游客能用的模型调用次数；0 表示游客只看规则版结果。"""
    return _env_int("LUCKYCAT_GUEST_LLM_CALLS", 40, lo=0, hi=100_000)


def llm_calls_per_day() -> int:
    """全体游客每天合计能用的模型调用次数；0 表示游客只看规则版结果。"""
    return _env_int("LUCKYCAT_GUEST_LLM_CALLS_PER_DAY", 400, lo=0, hi=1_000_000)


def _today() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def reset_cache() -> None:
    global _last_purge
    _cache.clear()
    _last_purge = 0.0


def _day_used(s: Any) -> int:
    row = s.get(AuthGuestUsage, _today())
    return int(row.llm_calls) if row else 0


def _guest_dict(g: AuthGuest, day_used: int) -> dict[str, Any]:
    left = min(llm_calls_per_guest() - int(g.llm_calls), llm_calls_per_day() - day_used)
    return {
        "id": g.id,
        "created_at": _iso(g.created_at),
        "expires_at": _iso(g.expires_at),
        "expires_ts": int(g.expires_at),
        "llm_calls": int(g.llm_calls),
        "llm_left": max(0, left),
    }


def create_guest(*, ip: str = "") -> dict[str, Any]:
    """开一个游客空间。同一 IP 和全站每天都有名额上限。"""
    purge_expired()
    now = _now()
    since = now - 86400
    with _session() as s:
        if ip:
            mine = s.scalar(
                select(func.count())
                .select_from(AuthGuest)
                .where(AuthGuest.ip == ip, AuthGuest.created_at > since)
            )
            if int(mine or 0) >= GUEST_MAX_PER_IP_PER_DAY:
                raise AuthError(
                    "GUEST_RATE_LIMIT", "今天开的游客体验太多了，明天再来，或者申请邀请码注册", 429
                )
        total = s.scalar(
            select(func.count()).select_from(AuthGuest).where(AuthGuest.created_at > since)
        )
        if int(total or 0) >= max_guests_per_day():
            raise AuthError(
                "GUEST_RATE_LIMIT", "今天的游客体验名额用完了，明天再来，或者申请邀请码注册", 429
            )
        guest = AuthGuest(
            id=tenant.new_guest_id(),
            ip=(ip or "")[:64],
            created_at=now,
            expires_at=now + ttl_s(),
            llm_calls=0,
        )
        s.add(guest)
        s.flush()
        out = _guest_dict(guest, _day_used(s))
    _provision(out["id"])
    return out


def _provision(guest_id: str) -> None:
    """游客的目录和一份示例持仓（让人一进来就有东西可看）。"""
    from .portfolio_view import _write_portfolio, empty_portfolio

    with tenant.use(guest_id):
        for d in (paths.CONFIGS, paths.DOCS, paths.INTERNAL, paths.DATA):
            d.mkdir(parents=True, exist_ok=True)
        if paths.PORTFOLIO.exists():
            return
        example = paths.PORTFOLIO_EXAMPLE
        if example.exists():
            paths.PORTFOLIO.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            _write_portfolio(paths.PORTFOLIO, empty_portfolio())


def get_guest(guest_id: str) -> dict[str, Any] | None:
    """还在有效期内的游客；过期或不存在返回 None。"""
    if not tenant.is_guest(guest_id):
        return None
    with _session() as s:
        g = s.get(AuthGuest, guest_id)
        if g is None or int(g.expires_at) <= _now():
            return None
        return _guest_dict(g, _day_used(s))


def get_guest_cached(guest_id: str) -> dict[str, Any] | None:
    """给每个请求的鉴权用，只看在不在有效期内（额度别用这个，它有 30 秒缓存）。"""
    hit = _cache.get(guest_id)
    now = time.monotonic()
    if hit and now - hit[0] < _CACHE_TTL_S:
        guest = hit[1]
    else:
        guest = get_guest(guest_id)
        _cache[guest_id] = (now, guest)
    if guest and guest["expires_ts"] <= _now():
        return None
    return guest


def llm_allowed(guest_id: str) -> bool:
    try:
        guest = get_guest(guest_id)
    except Exception:  # noqa: BLE001
        return False
    return bool(guest and guest["llm_left"] > 0)


def llm_charge(guest_id: str) -> bool:
    """记一次模型调用。额度用完、游客过期或账号库出错都返回 False（不放行）。"""
    per_guest = llm_calls_per_guest()
    per_day = llm_calls_per_day()
    if per_guest <= 0 or per_day <= 0 or not tenant.is_guest(guest_id):
        return False
    day = _today()
    try:
        try:
            with _session() as s:
                if s.get(AuthGuestUsage, day) is None:
                    s.add(AuthGuestUsage(day=day, llm_calls=0))
        except IntegrityError:
            pass  # 别的请求刚建好今天这一行
        with _session() as s:
            # 两条都是带上限条件的原子自增，并发时也不会超
            mine = s.execute(
                update(AuthGuest)
                .where(
                    AuthGuest.id == guest_id,
                    AuthGuest.llm_calls < per_guest,
                    AuthGuest.expires_at > _now(),
                )
                .values(llm_calls=AuthGuest.llm_calls + 1)
            )
            if mine.rowcount != 1:
                return False
            total = s.execute(
                update(AuthGuestUsage)
                .where(AuthGuestUsage.day == day, AuthGuestUsage.llm_calls < per_day)
                .values(llm_calls=AuthGuestUsage.llm_calls + 1)
            )
            if total.rowcount != 1:
                s.rollback()
                return False
        return True
    except Exception:  # noqa: BLE001
        return False


def _remove_space(guest_id: str) -> None:
    if not tenant.is_guest(guest_id):
        return
    root = paths.tenant_root(guest_id)
    base = paths.tenants_dir().resolve()
    try:
        if root.resolve().parent != base:
            return
    except OSError:
        return
    shutil.rmtree(root, ignore_errors=True)


def purge_expired(*, force: bool = False) -> int:
    """删掉过期游客的数据。创建游客时顺带跑，最多 10 分钟一次。"""
    global _last_purge
    now_mono = time.monotonic()
    with _purge_lock:
        if not force and _last_purge and now_mono - _last_purge < _PURGE_EVERY_S:
            return 0
        _last_purge = now_mono
    now = _now()
    removed = 0
    with _session() as s:
        rows = s.scalars(select(AuthGuest)).all()
        live = {g.id for g in rows if int(g.expires_at) + _PURGE_GRACE_S > now}
        for g in rows:
            if g.id in live:
                continue
            _remove_space(g.id)
            _cache.pop(g.id, None)
            removed += 1
            # 记录多留一天，按 IP 的每日名额才数得准
            if int(g.created_at) < now - 86400:
                s.delete(g)
        for usage in s.scalars(select(AuthGuestUsage)).all():
            if usage.day < _today():
                s.delete(usage)
    # 账号库里已经没有记录的游客目录（比如换过库）也清掉
    try:
        base = paths.tenants_dir()
        if base.is_dir():
            for child in base.iterdir():
                if child.is_dir() and tenant.is_guest(child.name) and child.name not in live:
                    if child.exists():
                        _remove_space(child.name)
    except OSError:
        pass
    return removed
