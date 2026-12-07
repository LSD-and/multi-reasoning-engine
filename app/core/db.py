"""异步数据库引擎与会话工厂。"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from starlette.requests import Request


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


def _sqlite_pragmas(dbapi_connection, _record) -> None:  # pragma: no cover - 依赖驱动
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


def _ensure_run_columns(connection) -> None:
    """轻量迁移：create_all 不会给已有表补列，这里补新增字段。"""
    from sqlalchemy import inspect

    inspector = inspect(connection)
    if "debate_runs" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("debate_runs")}
    if "attachments_json" not in columns:
        connection.execute(
            text("ALTER TABLE debate_runs ADD COLUMN attachments_json TEXT")
        )
    if "mode" not in columns:
        connection.execute(
            text("ALTER TABLE debate_runs ADD COLUMN mode VARCHAR(16) DEFAULT 'debate'")
        )
    extra_columns = {
        "template_name": "VARCHAR(200)",
        "template_text": "TEXT",
        "template_data": "TEXT",
        "report_md": "TEXT",
        "report_json": "TEXT",
    }
    for name, ddl in extra_columns.items():
        if name not in columns:
            connection.execute(
                text(f"ALTER TABLE debate_runs ADD COLUMN {name} {ddl}")
            )


class Database:
    """封装引擎生命周期，便于在 FastAPI lifespan 中统一管理。"""

    def __init__(self, url: str, *, echo: bool = False) -> None:
        kwargs: dict = {"echo": echo, "pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"timeout": 30}
        self.engine: AsyncEngine = create_async_engine(url, **kwargs)
        if url.startswith("sqlite"):
            event.listen(self.engine.sync_engine, "connect", _sqlite_pragmas)
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine, expire_on_commit=False, class_=AsyncSession
        )

    async def create_all(self) -> None:
        # 延迟导入，确保所有模型已注册到 Base.metadata
        from app.db import models  # noqa: F401

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(_ensure_run_columns)

    async def ping(self) -> None:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：每个请求一个会话。"""
    factory: async_sessionmaker[AsyncSession] = request.app.state.db.session_factory
    async with factory() as session:
        yield session
