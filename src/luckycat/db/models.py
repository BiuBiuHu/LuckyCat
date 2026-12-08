"""SQLAlchemy ORM 模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Run(Base):
    __tablename__ = "runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    as_of: Mapped[str | None] = mapped_column(String(16), nullable=True)
    symbols: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="[]")
    mode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    query: Mapped[str | None] = mapped_column(Text, nullable=True)
    verify: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="running", index=True)
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    elapsed_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    artifacts: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    meta: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    steps: Mapped[list[RunStep]] = relationship(back_populates="run", cascade="all, delete-orphan")
    nodes: Mapped[list[RunNode]] = relationship(back_populates="run", cascade="all, delete-orphan")
    llm_calls: Mapped[list[RunLlmCall]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class RunStep(Base):
    __tablename__ = "run_steps"
    __table_args__ = (Index("ix_run_steps_run_id_id", "run_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("runs.run_id", ondelete="CASCADE"), nullable=False
    )
    ts: Mapped[str | None] = mapped_column(String(40), nullable=True)
    kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")

    run: Mapped[Run] = relationship(back_populates="steps")


class RunNode(Base):
    __tablename__ = "run_nodes"

    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    node_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    snapshot: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    run: Mapped[Run] = relationship(back_populates="nodes")


class RunLlmCall(Base):
    __tablename__ = "run_llm_calls"

    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    step: Mapped[str | None] = mapped_column(String(64), nullable=True)
    system_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usage: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    parsed_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")

    run: Mapped[Run] = relationship(back_populates="llm_calls")


class FollowSymbol(Base):
    __tablename__ = "follow_symbols"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, server_default="stock")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="manual"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ChatProject(Base):
    __tablename__ = "chat_projects"

    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    conversations: Mapped[list["Conversation"]] = relationship(back_populates="project")


class Conversation(Base):
    __tablename__ = "conversations"

    conversation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    run_ids: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="[]")
    latest_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    project_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("chat_projects.project_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    meta: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    project: Mapped[ChatProject | None] = relationship(back_populates="conversations")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_id_id", "conversation_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
        nullable=False,
    )
    ts: Mapped[str | None] = mapped_column(String(40), nullable=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    extra: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Signal(Base):
    __tablename__ = "signals"
    __table_args__ = (UniqueConstraint("code", "as_of", name="uq_signals_code_as_of"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    as_of: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PortfolioDigest(Base):
    __tablename__ = "portfolio_digests"

    as_of: Mapped[str] = mapped_column(String(16), primary_key=True)
    board_md: Mapped[str | None] = mapped_column(Text, nullable=True)
    board_json: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    path: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PaperLedger(Base):
    __tablename__ = "paper_ledgers"

    as_of: Mapped[str] = mapped_column(String(16), primary_key=True)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Alert(Base):
    __tablename__ = "alerts"

    as_of: Mapped[str] = mapped_column(String(16), primary_key=True)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    latest_md: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ReleaseWindowState(Base):
    __tablename__ = "release_window_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # singleton = 1
    state: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ReleaseWindowDay(Base):
    __tablename__ = "release_window_days"

    as_of: Mapped[str] = mapped_column(String(16), primary_key=True)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WatchState(Base):
    """盘中盯盘预留表：按 key 存 JSON 状态。"""

    __tablename__ = "watch_states"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WatchRun(Base):
    """盘中盯盘一轮审计（可选 P2）。"""

    __tablename__ = "watch_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ran_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    summary: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    force: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    username: Mapped[str | None] = mapped_column(String(128), nullable=True)


class UserScheduledTask(Base):
    """用户定时任务（日历/一次性/价格提醒）。按租户 schema 隔离。"""

    __tablename__ = "user_scheduled_tasks"
    __table_args__ = (
        Index("ix_user_scheduled_tasks_status_next", "status", "next_run_at"),
        Index("ix_user_scheduled_tasks_kind_status", "kind", "status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False, server_default="")
    # 触发层：kind + schedule（trading_day_time / one_shot / price_alert …）
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    schedule: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    # 能力层：到点调用 capability_id(params)
    capability_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    params: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    channels: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default='["weixin","inbox"]')
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="active", index=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class UserScheduledTaskRun(Base):
    """定时任务触发审计；task_id+planned_for 唯一防重复。"""

    __tablename__ = "user_scheduled_task_runs"
    __table_args__ = (
        UniqueConstraint("task_id", "planned_for", name="uq_task_run_planned"),
        Index("ix_user_scheduled_task_runs_owner_started", "owner", "started_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("user_scheduled_tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    planned_for: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="running")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    push: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default="{}")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
