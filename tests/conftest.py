from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.database import configure_database_for_testing, dispose_engine, ensure_db_initialized
from app.main import create_app

TEST_READ_KEY = "test-read-key-123"
TEST_ADMIN_KEY = "test-admin-key-456"
TEST_CRON_SECRET = "test-cron-secret-789"


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncGenerator[AsyncClient, None]:
    db_path = tmp_path / "test_energy.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"

    os.environ["DATABASE_URL"] = db_url
    os.environ["READ_API_KEY"] = TEST_READ_KEY
    os.environ["ADMIN_API_KEY"] = TEST_ADMIN_KEY
    os.environ["CRON_SECRET"] = TEST_CRON_SECRET
    os.environ["CORS_ORIGINS"] = "https://noticias.example.com"
    get_settings.cache_clear()

    configure_database_for_testing(db_url)
    await ensure_db_initialized()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac

    await dispose_engine()
    get_settings.cache_clear()
