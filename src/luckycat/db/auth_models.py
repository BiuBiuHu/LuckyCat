"""账号相关的全局表（所有用户共用，不随用户切 schema）。

只用通用列类型：线上放 Postgres 的 public schema，没配库时落到本机 SQLite 文件。
时间一律存 UTC 秒（整数），两种库行为一致。
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class AuthBase(DeclarativeBase):
    pass


class AuthUser(AuthBase):
    __tablename__ = "auth_users"

    # 也是租户标识：站长固定为 "owner"，其他用户为 u + 16 位十六进制
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="member")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    invite_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_login_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AuthLoginCode(AuthBase):
    __tablename__ = "auth_login_codes"
    __table_args__ = (
        Index("ix_auth_login_codes_email_created", "email", "created_at"),
        Index("ix_auth_login_codes_ip_created", "ip", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    used_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AuthInvite(AuthBase):
    __tablename__ = "auth_invites"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    # 绑定邮箱后只有这个邮箱能用，且注册时不用再手输邀请码（等同白名单）
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    max_uses: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AuthInviteRequest(AuthBase):
    __tablename__ = "auth_invite_requests"
    __table_args__ = (Index("ix_auth_invite_requests_email_created", "email", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    invite_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    handled_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AuthGuest(AuthBase):
    """游客：不用注册的临时体验空间，到期连数据一起清掉。"""

    __tablename__ = "auth_guests"
    __table_args__ = (Index("ix_auth_guests_ip_created", "ip", "created_at"),)

    # 也是租户标识：g + 16 位十六进制
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # 这位游客用掉的模型调用次数（用的是站长的 Key，所以要限量）
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AuthGuestUsage(AuthBase):
    """全体游客每天合计用掉的模型调用次数。"""

    __tablename__ = "auth_guest_usage"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
