from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def normalize_database_url(raw_url: str | None, *, is_vercel: bool = False) -> tuple[str, dict[str, Any], bool]:
    """Normalize PostgreSQL or SQLite URL for SQLAlchemy async engines.

    Handles Neon / Vercel Postgres / Supabase URLs cleanly with ``asyncpg``:
    - Converts ``postgres://`` or ``postgresql://`` to ``postgresql+asyncpg://``.
    - Strips ``sslmode``, ``channel_binding``, and ``pgbouncer`` query params
      (which cause ``asyncpg`` to crash) and maps SSL to ``connect_args['ssl']``.
    - Disables asyncpg prepared statement caching for PgBouncer transaction poolers.

    Returns ``(normalized_url, connect_args, use_null_pool)``.
    """
    url = (raw_url or "").strip()
    if not url:
        if is_vercel:
            return "sqlite+aiosqlite:////tmp/arg_energy_news.db", {}, True
        return "sqlite+aiosqlite:///./arg_energy_news.db", {}, False

    if url.startswith("sqlite"):
        if url.startswith("sqlite://") and not url.startswith("sqlite+aiosqlite://"):
            url = url.replace("sqlite://", "sqlite+aiosqlite://", 1)
        return url, {}, is_vercel

    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    connect_args: dict[str, Any] = {}
    if url.startswith("postgresql+asyncpg://"):
        parsed = urlparse(url)
        query_items = parse_qsl(parsed.query, keep_blank_values=True)
        filtered_items: list[tuple[str, str]] = []
        sslmode_value: str | None = None
        for key, value in query_items:
            lower_key = key.lower()
            if lower_key == "sslmode":
                sslmode_value = value.lower()
            elif lower_key in {"channel_binding", "pgbouncer"}:
                continue
            else:
                filtered_items.append((key, value))

        if sslmode_value is not None and sslmode_value != "disable":
            connect_args["ssl"] = "require"

        # Required for Supabase Transaction Pooler / Neon Pooler (PgBouncer)
        connect_args["statement_cache_size"] = 0
        connect_args["prepared_statement_cache_size"] = 0

        url = urlunparse(parsed._replace(query=urlencode(filtered_items)))
        return url, connect_args, True

    return url, connect_args, is_vercel


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_init_lock = asyncio.Lock()
_db_initialized = False


def get_engine() -> AsyncEngine:
    global _engine, _session_factory
    if _engine is None:
        settings = get_settings()
        url, connect_args, use_null_pool = normalize_database_url(
            settings.database_url or os.getenv("DATABASE_URL"),
            is_vercel=settings.is_vercel,
        )
        engine_kwargs: dict[str, Any] = {
            "echo": False,
            "future": True,
            "connect_args": connect_args,
        }
        if use_null_pool:
            engine_kwargs["poolclass"] = NullPool
        _engine = create_async_engine(url, **engine_kwargs)
        _session_factory = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory


def configure_database_for_testing(database_url: str) -> None:
    """Replace the engine/session factory cleanly (used by pytest fixtures)."""
    global _engine, _session_factory, _db_initialized
    url, connect_args, _ = normalize_database_url(database_url, is_vercel=False)
    _engine = create_async_engine(
        url,
        echo=False,
        future=True,
        connect_args=connect_args,
        poolclass=NullPool,
    )
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    _db_initialized = False


async def ensure_db_initialized() -> None:
    """Create tables and idempotently seed initial sources (safe for serverless cold starts)."""
    global _db_initialized
    if _db_initialized:
        return
    async with _init_lock:
        if _db_initialized:
            return
        # Import models so metadata is populated before create_all
        from app import models  # noqa: F401
        from app.seed import seed_initial_sources

        engine = get_engine()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        factory = get_session_factory()
        async with factory() as session:
            await seed_initial_sources(session)
            await session.commit()

        _db_initialized = True


async def dispose_engine() -> None:
    global _engine, _session_factory, _db_initialized
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _db_initialized = False


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    await ensure_db_initialized()
    factory = get_session_factory()
    async with factory() as session:
        yield session
