from __future__ import annotations

import math
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import require_read_key
from app.database import get_db
from app.models import Article, Source
from app.schemas import (
    ArticleOut,
    ArticleSourceRef,
    CategoryOut,
    PaginatedArticles,
    SourceSummary,
    StatsOut,
)
from app.taxonomy import CATEGORIES

router = APIRouter(
    prefix="/api/v1",
    tags=["Noticias (Lectura)"],
    dependencies=[Depends(require_read_key)],
)


def _serialize_article(article: Article, *, include_content: bool = True) -> ArticleOut:
    return ArticleOut(
        id=article.id,
        slug=article.slug,
        title=article.title,
        subtitle=article.subtitle,
        content_text=article.content_text if include_content else None,
        content_html=article.content_html if include_content else None,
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
        source=ArticleSourceRef(
            id=article.source.id,
            slug=article.source.slug,
            name=article.source.name,
            source_type=article.source.source_type,
            base_url=article.source.base_url,
        ),
    )


def _parse_filter_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid ISO date/datetime: {raw}",
        ) from exc


@router.get("/articles", response_model=PaginatedArticles)
async def list_articles(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    category: str | None = Query(default=None, description="Slug de categoría"),
    source: str | None = Query(default=None, description="Slug de fuente"),
    source_type: str | None = Query(
        default=None, description="specialized | national_daily | official"
    ),
    tag: str | None = Query(default=None, description="Filtra por etiqueta"),
    q: str | None = Query(default=None, min_length=1, max_length=200, description="Búsqueda de texto"),
    date_from: str | None = Query(default=None, description="Fecha/hora ISO mínima"),
    date_to: str | None = Query(default=None, description="Fecha/hora ISO máxima"),
    include_content: bool = Query(
        default=True,
        description="Si es false omite content_text/content_html para listados livianos",
    ),
    db: AsyncSession = Depends(get_db),
) -> PaginatedArticles:
    filters = [
        Article.is_published.is_(True),
        Article.is_hidden.is_(False),
    ]
    if category:
        filters.append(Article.category_slug == category.strip().lower())
    if source:
        filters.append(Source.slug == source.strip().lower())
    if source_type:
        filters.append(Source.source_type == source_type.strip().lower())
    if q:
        term = f"%{q.strip()}%"
        filters.append(
            or_(
                Article.title.ilike(term),
                Article.subtitle.ilike(term),
                Article.content_text.ilike(term),
            )
        )
    dt_from = _parse_filter_date(date_from)
    if dt_from is not None:
        filters.append(Article.published_at >= dt_from)
    dt_to = _parse_filter_date(date_to)
    if dt_to is not None:
        filters.append(Article.published_at <= dt_to)

    base_stmt = (
        select(Article)
        .join(Source, Article.source_id == Source.id)
        .options(selectinload(Article.source))
        .where(*filters)
        .order_by(Article.published_at.desc(), Article.id.desc())
    )

    if tag:
        # Filter tags in Python for cross-DB portability (JSON arrays behave differently on SQLite vs Postgres)
        all_rows = list((await db.execute(base_stmt)).scalars().all())
        tag_norm = tag.strip().lower()
        filtered_rows = [
            a
            for a in all_rows
            if any(str(t).strip().lower() == tag_norm for t in (a.tags or []))
        ]
        total = len(filtered_rows)
        start = (page - 1) * page_size
        page_rows = filtered_rows[start : start + page_size]
    else:
        count_stmt = (
            select(func.count(Article.id))
            .join(Source, Article.source_id == Source.id)
            .where(*filters)
        )
        total = int((await db.execute(count_stmt)).scalar_one() or 0)
        offset = (page - 1) * page_size
        page_rows = list((await db.execute(base_stmt.offset(offset).limit(page_size))).scalars().all())

    pages = math.ceil(total / page_size) if total else 0
    return PaginatedArticles(
        items=[_serialize_article(a, include_content=include_content) for a in page_rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.get("/articles/{id_or_slug}", response_model=ArticleOut)
async def get_article(
    id_or_slug: str,
    db: AsyncSession = Depends(get_db),
) -> ArticleOut:
    base_filters = [Article.is_published.is_(True), Article.is_hidden.is_(False)]
    if id_or_slug.isdigit():
        stmt = (
            select(Article)
            .options(selectinload(Article.source))
            .where(Article.id == int(id_or_slug), *base_filters)
        )
    else:
        stmt = (
            select(Article)
            .options(selectinload(Article.source))
            .where(Article.slug == id_or_slug.strip(), *base_filters)
        )
    article = (await db.execute(stmt)).scalar_one_or_none()
    if article is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Article not found")
    return _serialize_article(article, include_content=True)


@router.get("/categories", response_model=list[CategoryOut])
async def list_categories(db: AsyncSession = Depends(get_db)) -> list[CategoryOut]:
    rows = await db.execute(
        select(Article.category_slug, func.count(Article.id))
        .where(Article.is_published.is_(True), Article.is_hidden.is_(False))
        .group_by(Article.category_slug)
    )
    counts = {slug: int(cnt) for slug, cnt in rows.all()}
    return [
        CategoryOut(slug=slug, name=name, article_count=counts.get(slug, 0))
        for slug, name in CATEGORIES.items()
    ]


@router.get("/sources", response_model=list[SourceSummary])
async def list_sources(db: AsyncSession = Depends(get_db)) -> list[SourceSummary]:
    sources = list(
        (await db.execute(select(Source).where(Source.is_active.is_(True)).order_by(Source.name.asc())))
        .scalars()
        .all()
    )
    count_rows = await db.execute(
        select(Article.source_id, func.count(Article.id))
        .where(Article.is_published.is_(True), Article.is_hidden.is_(False))
        .group_by(Article.source_id)
    )
    counts = {src_id: int(cnt) for src_id, cnt in count_rows.all()}
    return [
        SourceSummary(
            id=s.id,
            slug=s.slug,
            name=s.name,
            source_type=s.source_type,
            base_url=s.base_url,
            last_scraped_at=s.last_scraped_at,
            article_count=counts.get(s.id, 0),
        )
        for s in sources
    ]


@router.get("/stats", response_model=StatsOut)
async def get_stats(db: AsyncSession = Depends(get_db)) -> StatsOut:
    total_articles = int(
        (
            await db.execute(
                select(func.count(Article.id)).where(
                    Article.is_published.is_(True), Article.is_hidden.is_(False)
                )
            )
        ).scalar_one()
        or 0
    )
    active_sources = await list_sources(db)
    categories = await list_categories(db)
    last_scraped = (
        await db.execute(select(func.max(Source.last_scraped_at)))
    ).scalar_one_or_none()
    return StatsOut(
        total_published_articles=total_articles,
        total_active_sources=len(active_sources),
        last_scraped_at=last_scraped,
        by_category=categories,
        by_source=active_sources,
    )
