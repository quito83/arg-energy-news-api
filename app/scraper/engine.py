from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.models import Article, ScrapeRun, ScrapeSourceLog, Source, utcnow
from app.scraper.adapters import SourceScrapeOutcome, scrape_single_source
from app.scraper.dedup import is_similar_to_any
from app.scraper.extractor import compute_reading_stats
from app.scraper.url_utils import make_unique_slug, normalize_title, normalize_url, url_sha256
from app.taxonomy import classify_category, extract_tags


async def run_scrape(
    session: AsyncSession,
    *,
    trigger: str = "manual",
    source_slug: str | None = None,
    max_per_source: int | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ScrapeRun:
    """Execute bounded-concurrency scraping across active sources within the time budget."""
    cfg = settings or get_settings()
    t0 = time.monotonic()
    deadline = t0 + max(5.0, float(cfg.scrape_time_budget_seconds))
    per_source_limit = max(1, min(int(max_per_source or cfg.scrape_max_articles_per_source), 25))

    stmt = select(Source).where(Source.is_active.is_(True)).order_by(Source.id.asc())
    if source_slug:
        stmt = select(Source).where(Source.slug == source_slug)
    sources = list((await session.execute(stmt)).scalars().all())

    scrape_run = ScrapeRun(
        trigger=trigger,
        started_at=utcnow(),
        status="running",
        details=[],
    )
    session.add(scrape_run)
    await session.flush()

    if not sources:
        scrape_run.status = "completed"
        scrape_run.finished_at = utcnow()
        scrape_run.duration_ms = int((time.monotonic() - t0) * 1000)
        await session.commit()
        return scrape_run

    # Preload known URL hashes and recent normalized titles for fast dedup
    existing_hashes_res = await session.execute(select(Article.url_hash))
    existing_hashes: set[str] = set(existing_hashes_res.scalars().all())

    lookback_cutoff = datetime.now(timezone.utc) - timedelta(days=cfg.dedup_lookback_days)
    recent_titles_res = await session.execute(
        select(Article.normalized_title).where(Article.scraped_at >= lookback_cutoff)
    )
    recent_titles: list[str] = [t for t in recent_titles_res.scalars().all() if t]

    source_by_id: dict[int, Source] = {s.id: s for s in sources}
    semaphore = asyncio.Semaphore(max(1, cfg.scrape_max_concurrency))

    async def _run_source_guarded(src: Source, client: httpx.AsyncClient) -> tuple[SourceScrapeOutcome, int]:
        src_start = time.monotonic()
        remaining = deadline - src_start
        if remaining <= 1.5:
            return (
                SourceScrapeOutcome(
                    source_id=src.id,
                    source_slug=src.slug,
                    status="timeout",
                    error="Skipped due to global scrape time budget",
                ),
                0,
            )
        async with semaphore:
            src_start = time.monotonic()
            inner_remaining = min(22.0, max(2.0, deadline - src_start))
            try:
                outcome = await asyncio.wait_for(
                    scrape_single_source(
                        src,
                        client,
                        existing_hashes=set(existing_hashes),
                        max_articles=per_source_limit,
                        timeout=min(cfg.scrape_http_timeout_seconds, inner_remaining),
                        user_agent=cfg.scrape_user_agent,
                        min_article_body_chars=cfg.min_article_body_chars,
                        min_official_body_chars=cfg.min_official_body_chars,
                    ),
                    timeout=inner_remaining,
                )
            except asyncio.TimeoutError:
                outcome = SourceScrapeOutcome(
                    source_id=src.id,
                    source_slug=src.slug,
                    status="timeout",
                    error="Source scrape exceeded time budget",
                )
            return outcome, int((time.monotonic() - src_start) * 1000)

    total_discovered = 0
    total_inserted = 0
    total_duplicate = 0
    total_paywall = 0
    total_irrelevant = 0
    errors_count = 0
    details: list[dict[str, Any]] = []

    async with httpx.AsyncClient(
        follow_redirects=True,
        verify=True,
        transport=transport,
    ) as client:
        tasks = [asyncio.create_task(_run_source_guarded(src, client)) for src in sources]

        for fut in asyncio.as_completed(tasks):
            outcome, src_duration_ms = await fut
            src = source_by_id[outcome.source_id]
            src_inserted = 0
            src_duplicates = outcome.duplicates_skipped_preflight

            for original_url, raw_canonical, extracted in outcome.articles:
                canonical = normalize_url(raw_canonical or original_url)
                u_hash = url_sha256(canonical)

                if u_hash in existing_hashes:
                    src_duplicates += 1
                    continue

                if not extracted.title or not extracted.content_text:
                    continue

                # Official resolutions legitimately share templated titles differing only by number.
                if src.source_type != "official" and is_similar_to_any(
                    extracted.title,
                    recent_titles,
                    threshold=cfg.dedup_title_similarity_threshold,
                ):
                    src_duplicates += 1
                    continue

                cat_slug, cat_name = classify_category(
                    extracted.title,
                    extracted.subtitle or "",
                    extracted.content_text,
                    default_slug=src.default_category_slug,
                )
                tags = extract_tags(
                    extracted.title,
                    extracted.subtitle or "",
                    extracted.content_text,
                )
                word_count, reading_time = compute_reading_stats(extracted.content_text)
                norm_title = normalize_title(extracted.title)
                slug = make_unique_slug(extracted.title, u_hash)

                article = Article(
                    slug=slug,
                    url_hash=u_hash,
                    original_url=original_url[:1000],
                    canonical_url=canonical[:1000],
                    title=extracted.title[:500],
                    normalized_title=norm_title[:500],
                    subtitle=extracted.subtitle,
                    content_text=extracted.content_text,
                    content_html=extracted.content_html,
                    author=extracted.author,
                    published_at=extracted.published_at or utcnow(),
                    scraped_at=utcnow(),
                    main_image_url=extracted.main_image_url[:1000] if extracted.main_image_url else None,
                    images=extracted.images or [],
                    category_slug=cat_slug,
                    category_name=cat_name,
                    tags=tags,
                    word_count=word_count,
                    reading_time_minutes=reading_time,
                    source_id=src.id,
                    is_published=True,
                    is_hidden=False,
                    is_edited=False,
                )
                session.add(article)
                existing_hashes.add(u_hash)
                if norm_title:
                    recent_titles.append(norm_title)
                src_inserted += 1

            src.last_scraped_at = utcnow()
            src.last_status = outcome.status
            src.last_error = outcome.error

            if outcome.status != "ok":
                errors_count += 1

            total_discovered += outcome.discovered
            total_inserted += src_inserted
            total_duplicate += src_duplicates
            total_paywall += outcome.discarded_paywall
            total_irrelevant += outcome.discarded_irrelevant

            log_entry = ScrapeSourceLog(
                scrape_run_id=scrape_run.id,
                source_id=src.id,
                source_slug=src.slug,
                status=outcome.status,
                discovered=outcome.discovered,
                inserted=src_inserted,
                duplicates=src_duplicates,
                discarded_paywall=outcome.discarded_paywall,
                discarded_irrelevant=outcome.discarded_irrelevant,
                duration_ms=src_duration_ms,
                error=outcome.error,
            )
            session.add(log_entry)

            details.append(
                {
                    "source_slug": src.slug,
                    "status": outcome.status,
                    "discovered": outcome.discovered,
                    "inserted": src_inserted,
                    "duplicates": src_duplicates,
                    "discarded_paywall": outcome.discarded_paywall,
                    "discarded_irrelevant": outcome.discarded_irrelevant,
                    "duration_ms": src_duration_ms,
                    "error": outcome.error,
                }
            )

    if errors_count == 0:
        final_status = "completed"
    elif errors_count < len(sources):
        final_status = "partial"
    else:
        final_status = "failed"

    scrape_run.status = final_status
    scrape_run.finished_at = utcnow()
    scrape_run.sources_processed = len(sources)
    scrape_run.articles_discovered = total_discovered
    scrape_run.articles_inserted = total_inserted
    scrape_run.articles_duplicate = total_duplicate
    scrape_run.articles_discarded_paywall = total_paywall
    scrape_run.articles_discarded_irrelevant = total_irrelevant
    scrape_run.errors_count = errors_count
    scrape_run.duration_ms = int((time.monotonic() - t0) * 1000)
    scrape_run.details = sorted(details, key=lambda d: d["source_slug"])

    await session.commit()
    await session.refresh(scrape_run)
    return scrape_run
