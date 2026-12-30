from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_cron_or_admin_key
from app.database import get_db
from app.schemas import ScrapeRunOut
from app.scraper.engine import run_scrape

router = APIRouter(
    prefix="/api/v1/cron",
    tags=["Cron (Vercel)"],
    dependencies=[Depends(require_cron_or_admin_key)],
)


@router.get("/scrape", response_model=ScrapeRunOut)
async def cron_scrape(
    db: AsyncSession = Depends(get_db),
) -> ScrapeRunOut:
    """Endpoint invocado diariamente por Vercel Cron (0 10 * * * UTC = 07:00 ART)."""
    run = await run_scrape(db, trigger="cron")
    return ScrapeRunOut.model_validate(run)
