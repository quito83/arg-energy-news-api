from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import dispose_engine, ensure_db_initialized, get_db
from app.models import Source
from app.routers import admin, cron, public


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    await ensure_db_initialized()
    try:
        yield
    finally:
        await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "API en Python + FastAPI para scrapear, clasificar, deduplicar y servir "
            "noticias de texto completo abierto sobre energía en Argentina."
        ),
        lifespan=lifespan,
    )

    if settings.parsed_cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.parsed_cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["*"],
        )

    application.include_router(public.router)
    application.include_router(admin.router)
    application.include_router(cron.router)

    @application.get("/", tags=["Sistema"])
    async def root(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
        active_sources = int(
            (await db.execute(select(func.count(Source.id)).where(Source.is_active.is_(True)))).scalar_one()
            or 0
        )
        return {
            "service": settings.app_name,
            "version": settings.app_version,
            "docs_url": "/docs",
            "health_url": "/api/v1/health",
            "active_sources": active_sources,
        }

    @application.get("/api/v1/health", tags=["Sistema"])
    async def health(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
        await db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected", "version": settings.app_version}

    return application


app = create_app()
