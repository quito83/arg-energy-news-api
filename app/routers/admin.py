from __future__ import annotations

import math

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import require_admin_key
from app.database import get_db
from app.models import Article, ScrapeRun, Source
from app.schemas import (
    ArticleAdminOut,
    ArticleAdminUpdate,
    ArticleSourceRef,
    PaginatedAdminArticles,
    ScrapeRunOut,
    SourceAdminOut,
    SourceCreate,
    SourceUpdate,
)
from app.scraper.engine import run_scrape
from app.scraper.extractor import compute_reading_stats
from app.scraper.url_utils import normalize_title
from app.taxonomy import CATEGORIES, is_valid_category

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["Administración"],
    dependencies=[Depends(require_admin_key)],
)


def _serialize_admin_article(article: Article) -> ArticleAdminOut:
    return ArticleAdminOut(
        id=article.id,
        slug=article.slug,
        url_hash=article.url_hash,
        normalized_title=article.normalized_title,
        title=article.title,
        subtitle=article.subtitle,
        content_text=article.content_text,
        content_html=article.content_html,
        author=article.author,
        published_at=article.published_at,
        scraped_at=article.scraped_at,
        updated_at=article.updated_at,
        original_url=article.original_url,
        canonical_url=article.canonical_url,
        main_image_url=article.main_image_url,
        images=list(article.images or []),
        category_slug=article.category_slug,
        category_name=article.category_name,
        tags=list(article.tags or []),
        word_count=article.word_count,
        reading_time_minutes=article.reading_time_minutes,
        is_published=article.is_published,
        is_hidden=article.is_hidden,
        is_edited=article.is_edited,
        source=ArticleSourceRef(
            id=article.source.id,
            slug=article.source.slug,
            name=article.source.name,
            source_type=article.source.source_type,
            base_url=article.source.base_url,
        ),
    )


# --- Moderation & Editorial Endpoints ---


@router.get("/articles", response_model=PaginatedAdminArticles)
async def admin_list_articles(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    is_hidden: bool | None = None,
    is_published: bool | None = None,
    is_edited: bool | None = None,
    category: str | None = None,
    source: str | None = None,
    q: str | None = Query(default=None, min_length=1, max_length=200),
    db: AsyncSession = Depends(get_db),
) -> PaginatedAdminArticles:
    filters = []
    if is_hidden is not None:
        filters.append(Article.is_hidden.is_(is_hidden))
    if is_published is not None:
        filters.append(Article.is_published.is_(is_published))
    if is_edited is not None:
        filters.append(Article.is_edited.is_(is_edited))
    if category:
        filters.append(Article.category_slug == category.strip().lower())
    if source:
        filters.append(Source.slug == source.strip().lower())
    if q:
        term = f"%{q.strip()}%"
        filters.append(
            or_(
                Article.title.ilike(term),
                Article.subtitle.ilike(term),
                Article.content_text.ilike(term),
            )
        )

    count_stmt = (
        select(func.count(Article.id))
        .join(Source, Article.source_id == Source.id)
        .where(*filters)
    )
    total = int((await db.execute(count_stmt)).scalar_one() or 0)

    offset = (page - 1) * page_size
    stmt = (
        select(Article)
        .join(Source, Article.source_id == Source.id)
        .options(selectinload(Article.source))
        .where(*filters)
        .order_by(Article.published_at.desc(), Article.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    pages = math.ceil(total / page_size) if total else 0
    return PaginatedAdminArticles(
        items=[_serialize_admin_article(a) for a in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.get("/articles/{article_id}", response_model=ArticleAdminOut)
async def admin_get_article(
    article_id: int,
    db: AsyncSession = Depends(get_db),
) -> ArticleAdminOut:
    stmt = select(Article).options(selectinload(Article.source)).where(Article.id == article_id)
    article = (await db.execute(stmt)).scalar_one_or_none()
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")
    return _serialize_admin_article(article)


@router.patch("/articles/{article_id}", response_model=ArticleAdminOut)
async def admin_update_article(
    article_id: int,
    payload: ArticleAdminUpdate,
    db: AsyncSession = Depends(get_db),
) -> ArticleAdminOut:
    stmt = select(Article).options(selectinload(Article.source)).where(Article.id == article_id)
    article = (await db.execute(stmt)).scalar_one_or_none()
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")

    data = payload.model_dump(exclude_unset=True)
    if not data:
        return _serialize_admin_article(article)

    if "category_slug" in data and data["category_slug"] is not None:
        slug = data["category_slug"].strip().lower()
        if not is_valid_category(slug):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid category_slug. Allowed: {sorted(CATEGORIES.keys())}",
            )
        article.category_slug = slug
        article.category_name = CATEGORIES[slug]
        data.pop("category_slug")

    for field_name, value in data.items():
        setattr(article, field_name, value)

    if "title" in data and article.title:
        article.normalized_title = normalize_title(article.title)[:500]
    if "content_text" in data and article.content_text:
        words, minutes = compute_reading_stats(article.content_text)
        article.word_count = words
        article.reading_time_minutes = minutes

    article.is_edited = True
    await db.commit()
    await db.refresh(article)
    # Reload with source relation
    refreshed = (
        await db.execute(
            select(Article).options(selectinload(Article.source)).where(Article.id == article_id)
        )
    ).scalar_one()
    return _serialize_admin_article(refreshed)


@router.post("/articles/{article_id}/hide", response_model=ArticleAdminOut)
async def admin_hide_article(
    article_id: int,
    db: AsyncSession = Depends(get_db),
) -> ArticleAdminOut:
    stmt = select(Article).options(selectinload(Article.source)).where(Article.id == article_id)
    article = (await db.execute(stmt)).scalar_one_or_none()
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")
    article.is_hidden = True
    article.is_edited = True
    await db.commit()
    await db.refresh(article)
    return _serialize_admin_article(article)


@router.post("/articles/{article_id}/unhide", response_model=ArticleAdminOut)
async def admin_unhide_article(
    article_id: int,
    db: AsyncSession = Depends(get_db),
) -> ArticleAdminOut:
    stmt = select(Article).options(selectinload(Article.source)).where(Article.id == article_id)
    article = (await db.execute(stmt)).scalar_one_or_none()
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")
    article.is_hidden = False
    article.is_edited = True
    await db.commit()
    await db.refresh(article)
    return _serialize_admin_article(article)


@router.delete("/articles/{article_id}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_article(
    article_id: int,
    db: AsyncSession = Depends(get_db),
) -> Response:
    article = (await db.execute(select(Article).where(Article.id == article_id))).scalar_one_or_none()
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")
    await db.delete(article)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Sources Management ---


@router.get("/sources", response_model=list[SourceAdminOut])
async def admin_list_sources(db: AsyncSession = Depends(get_db)) -> list[SourceAdminOut]:
    sources = list((await db.execute(select(Source).order_by(Source.id.asc()))).scalars().all())
    return [SourceAdminOut.model_validate(s) for s in sources]


@router.post("/sources", response_model=SourceAdminOut, status_code=status.HTTP_201_CREATED)
async def admin_create_source(
    payload: SourceCreate,
    db: AsyncSession = Depends(get_db),
) -> SourceAdminOut:
    existing = (
        await db.execute(select(Source).where(Source.slug == payload.slug))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Source slug '{payload.slug}' already exists",
        )
    if payload.default_category_slug and not is_valid_category(payload.default_category_slug):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid default_category_slug. Allowed: {sorted(CATEGORIES.keys())}",
        )
    source = Source(**payload.model_dump())
    db.add(source)
    await db.commit()
    await db.refresh(source)
    return SourceAdminOut.model_validate(source)


@router.patch("/sources/{source_id}", response_model=SourceAdminOut)
async def admin_update_source(
    source_id: int,
    payload: SourceUpdate,
    db: AsyncSession = Depends(get_db),
) -> SourceAdminOut:
    source = (await db.execute(select(Source).where(Source.id == source_id))).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found")
    data = payload.model_dump(exclude_unset=True)
    if "default_category_slug" in data and data["default_category_slug"]:
        if not is_valid_category(data["default_category_slug"]):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid default_category_slug. Allowed: {sorted(CATEGORIES.keys())}",
            )
    for k, v in data.items():
        setattr(source, k, v)
    await db.commit()
    await db.refresh(source)
    return SourceAdminOut.model_validate(source)


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def admin_delete_source(
    source_id: int,
    db: AsyncSession = Depends(get_db),
) -> Response:
    source = (await db.execute(select(Source).where(Source.id == source_id))).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found")
    article_count = int(
        (await db.execute(select(func.count(Article.id)).where(Article.source_id == source_id))).scalar_one()
        or 0
    )
    if article_count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete source with associated articles. Disable it via PATCH is_active=false instead.",
        )
    await db.delete(source)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Manual Scraping & Runs History ---


@router.post("/scrape", response_model=ScrapeRunOut)
async def admin_trigger_scrape(
    source_slug: str | None = Query(default=None, description="Opcional: slug de una sola fuente"),
    max_per_source: int | None = Query(default=None, ge=1, le=25),
    db: AsyncSession = Depends(get_db),
) -> ScrapeRunOut:
    if source_slug:
        exists = (
            await db.execute(select(Source).where(Source.slug == source_slug))
        ).scalar_one_or_none()
        if exists is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Source '{source_slug}' not found",
            )
    run = await run_scrape(
        db,
        trigger="manual",
        source_slug=source_slug,
        max_per_source=max_per_source,
    )
    return ScrapeRunOut.model_validate(run)


@router.get("/scrape-runs", response_model=list[ScrapeRunOut])
async def admin_list_scrape_runs(
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> list[ScrapeRunOut]:
    runs = list(
        (
            await db.execute(
                select(ScrapeRun).order_by(ScrapeRun.started_at.desc(), ScrapeRun.id.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [ScrapeRunOut.model_validate(r) for r in runs]
