from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    source_type: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False
    )  # "specialized" | "national_daily" | "official"
    adapter_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # "wp_api" | "rss" | "html_list" | "boletin_oficial"
    feed_url: Mapped[str] = mapped_column(String(500), nullable=False)
    fallback_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    base_url: Mapped[str] = mapped_column(String(300), nullable=False)
    link_pattern: Mapped[str | None] = mapped_column(String(300), nullable=True)
    requires_energy_filter: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requires_argentina_filter: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    default_category_slug: Mapped[str | None] = mapped_column(String(60), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True, nullable=False)
    last_scraped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    articles: Mapped[list["Article"]] = relationship("Article", back_populates="source")


class Article(Base):
    __tablename__ = "articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(280), unique=True, index=True, nullable=False)
    url_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    original_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    canonical_url: Mapped[str] = mapped_column(String(1000), unique=True, nullable=False)

    title: Mapped[str] = mapped_column(String(500), index=True, nullable=False)
    normalized_title: Mapped[str] = mapped_column(String(500), index=True, nullable=False)
    subtitle: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(String(200), nullable=True)

    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    scraped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    main_image_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    images: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)

    category_slug: Mapped[str] = mapped_column(String(60), index=True, nullable=False)
    category_name: Mapped[str] = mapped_column(String(120), nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)

    word_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reading_time_minutes: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True, nullable=False)
    source: Mapped["Source"] = relationship("Source", back_populates="articles")

    is_published: Mapped[bool] = mapped_column(Boolean, default=True, index=True, nullable=False)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    is_edited: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ScrapeRun(Base):
    __tablename__ = "scrape_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    trigger: Mapped[str] = mapped_column(String(32), nullable=False)  # "cron" | "manual"
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), default="running", nullable=False
    )  # "running" | "completed" | "partial" | "failed"
    sources_processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    articles_discovered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    articles_inserted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    articles_duplicate: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    articles_discarded_paywall: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    articles_discarded_irrelevant: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    errors_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)

    source_logs: Mapped[list["ScrapeSourceLog"]] = relationship(
        "ScrapeSourceLog",
        back_populates="scrape_run",
        cascade="all, delete-orphan",
    )


class ScrapeSourceLog(Base):
    __tablename__ = "scrape_source_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    scrape_run_id: Mapped[int] = mapped_column(
        ForeignKey("scrape_runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), index=True, nullable=True
    )
    source_slug: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    discovered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    inserted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicates: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    discarded_paywall: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    discarded_irrelevant: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    scrape_run: Mapped["ScrapeRun"] = relationship("ScrapeRun", back_populates="source_logs")
