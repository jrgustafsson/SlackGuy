import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Index, Integer, SmallInteger, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Learning(Base):
    __tablename__ = "learnings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    graphiti_ep_id: Mapped[str | None] = mapped_column(String(500))
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(String(20), default="global")
    channel_id: Mapped[str | None] = mapped_column(String(50))
    author_id: Mapped[str] = mapped_column(String(50), nullable=False)
    author_name: Mapped[str | None] = mapped_column(String(100))
    source_msg_ts: Mapped[str | None] = mapped_column(String(50))
    source_url: Mapped[str | None] = mapped_column(String(2000))
    source_type: Mapped[str | None] = mapped_column(String(50), default="slack")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        Index("idx_learnings_author_id", "author_id"),
        Index("idx_learnings_channel_id", "channel_id"),
        Index("idx_learnings_created_at", "created_at"),
        Index("idx_learnings_scope", "scope"),
    )

    def __repr__(self) -> str:
        return f"<Learning {self.id} by {self.author_id}>"


class QueryLog(Base):
    __tablename__ = "query_log"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text)
    user_id: Mapped[str | None] = mapped_column(String(50))
    channel_id: Mapped[str | None] = mapped_column(String(50))
    feedback: Mapped[int | None] = mapped_column(SmallInteger)
    response_time_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class Reminder(Base):
    __tablename__ = "reminders"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[str] = mapped_column(String(50), nullable=False)
    channel_id: Mapped[str | None] = mapped_column(String(50))
    thread_ts: Mapped[str | None] = mapped_column(String(50))
    reminder_text: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(500))
    remind_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recurrence: Mapped[str | None] = mapped_column(String(100))
    target: Mapped[str] = mapped_column(String(10), default="dm")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    is_delivered: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        Index("idx_reminders_user_id", "user_id"),
        Index("idx_reminders_remind_at", "remind_at"),
    )

    def __repr__(self) -> str:
        return f"<Reminder {self.id} for {self.user_id} at {self.remind_at}>"


class ConnectorDocument(Base):
    __tablename__ = "connector_documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    connector_name: Mapped[str] = mapped_column(String(100), nullable=False)
    external_id: Mapped[str] = mapped_column(String(500), nullable=False)
    external_url: Mapped[str | None] = mapped_column(String(1000))
    title: Mapped[str | None] = mapped_column(String(500))
    last_modified: Mapped[str | None] = mapped_column(String(100))
    last_synced: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    learning_id: Mapped[uuid.UUID | None] = mapped_column()
    sync_status: Mapped[str] = mapped_column(String(20), default="synced")
    error_message: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("idx_connector_docs_name_extid", "connector_name", "external_id", unique=True),
        Index("idx_connector_docs_connector", "connector_name"),
    )

    def __repr__(self) -> str:
        return f"<ConnectorDocument {self.connector_name}:{self.external_id}>"


class BotConfig(Base):
    __tablename__ = "bot_config"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class TokenUsage(Base):
    __tablename__ = "token_usage"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    operation: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("idx_token_usage_created_at", "created_at"),
        Index("idx_token_usage_operation", "operation"),
    )

    def __repr__(self) -> str:
        return f"<TokenUsage {self.operation} {self.model} in={self.input_tokens} out={self.output_tokens}>"


class MonitorItem(Base):
    __tablename__ = "monitor_items"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    monitor_name: Mapped[str] = mapped_column(String(100), nullable=False)
    external_id: Mapped[str] = mapped_column(String(500), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str | None] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(1000))
    relevance_score: Mapped[float | None] = mapped_column()
    was_posted: Mapped[bool] = mapped_column(Boolean, default=False)
    learning_id: Mapped[uuid.UUID | None] = mapped_column()
    first_seen: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("idx_monitor_items_name_extid", "monitor_name", "external_id", unique=True),
        Index("idx_monitor_items_monitor", "monitor_name"),
    )


class TaskRun(Base):
    __tablename__ = "task_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_name: Mapped[str] = mapped_column(String(100), nullable=False)
    ran_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    status: Mapped[str | None] = mapped_column(String(20))
    alerted: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (
        Index("idx_task_runs_name", "task_name"),
        Index("idx_task_runs_ran_at", "ran_at"),
    )

    def __repr__(self) -> str:
        return f"<TaskRun {self.task_name} {self.status} at {self.ran_at}>"


class CodingRun(Base):
    __tablename__ = "coding_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_name: Mapped[str] = mapped_column(String(100), nullable=False)
    work_item_id: Mapped[int] = mapped_column(Integer, nullable=False)
    work_item_title: Mapped[str | None] = mapped_column(String(500))
    ran_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    status: Mapped[str | None] = mapped_column(String(20))
    branch_name: Mapped[str | None] = mapped_column(String(200))
    pr_url: Mapped[str | None] = mapped_column(String(500))
    files_changed: Mapped[int] = mapped_column(Integer, default=0)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0)
    claude_output: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)

    # Interactive session columns
    session_id: Mapped[str | None] = mapped_column(String(200))
    conversation_state: Mapped[str | None] = mapped_column(String(20))
    slack_channel_id: Mapped[str | None] = mapped_column(String(50))
    slack_thread_ts: Mapped[str | None] = mapped_column(String(50))
    worktree_path: Mapped[str | None] = mapped_column(String(500))
    iteration_count: Mapped[int] = mapped_column(Integer, default=0)
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    project: Mapped[str | None] = mapped_column(String(100))
    repo: Mapped[str | None] = mapped_column(String(100))

    __table_args__ = (
        Index("idx_coding_runs_task_name", "task_name"),
        Index("idx_coding_runs_ran_at", "ran_at"),
        Index("idx_coding_runs_work_item", "work_item_id"),
        Index("idx_coding_runs_thread", "slack_channel_id", "slack_thread_ts"),
        Index("idx_coding_runs_state", "conversation_state"),
    )


class PublishedDocument(Base):
    __tablename__ = "published_documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    topic: Mapped[str] = mapped_column(String(500), nullable=False)
    connector_name: Mapped[str] = mapped_column(String(100), nullable=False)
    drive_id: Mapped[str] = mapped_column(String(200), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    sharepoint_item_id: Mapped[str | None] = mapped_column(String(500))
    web_url: Mapped[str | None] = mapped_column(String(2000))
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    last_published: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    auto_refresh: Mapped[bool] = mapped_column(Boolean, default=False)
    refresh_interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    created_by: Mapped[str] = mapped_column(String(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("idx_published_docs_topic", "topic"),
        Index(
            "idx_published_docs_connector_path",
            "connector_name", "file_path",
            unique=True,
        ),
    )

    def __repr__(self) -> str:
        return f"<PublishedDocument {self.topic} -> {self.file_path}>"
