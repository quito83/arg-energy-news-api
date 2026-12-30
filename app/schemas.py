from __future__ import annotations

import ipaddress
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

SourceType = Literal["specialized", "national_daily", "official"]
AdapterType = Literal["wp_api", "rss", "html_list", "boletin_oficial"]


def validate_public_http_url(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("URL must use http:// or https://")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("URL must include a valid hostname")
    if hostname in {"localhost", "localhost.localdomain", "metadata.google.internal"}:
        raise ValueError("Localhost and internal hostnames are not allowed")
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None
    if ip is not None and (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
    ):
        raise ValueError("Private or reserved IP addresses are not allowed")
    return cleaned


class SourceSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    source_type: str
    base_url: str
    last_scraped_at: datetime | None = None
    article_count: int = 0


class SourceAdminOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    source_type: str
    adapter_type: str
    feed_url: str
    fallback_url: str | None = None
    base_url: str
    link_pattern: str | None = None
    requires_energy_filter: bool
    requires_argentina_filter: bool
    default_category_slug: str | None = None
    is_active: bool
    last_scraped_at: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class SourceCreate(BaseModel):
    slug: str = Field(..., min_length=2, max_length=80, pattern=r"^[a-z0-9-]+$")
    name: str = Field(..., min_length=2, max_length=150)
    source_type: SourceType
    adapter_type: AdapterType
    feed_url: str = Field(..., min_length=8, max_length=500)
    fallback_url: str | None = Field(default=None, max_length=500)
    base_url: str = Field(..., min_length=8, max_length=300)
    link_pattern: str | None = Field(default=None, max_length=300)
    requires_energy_filter: bool = False
    requires_argentina_filter: bool = False
    default_category_slug: str | None = Field(default=None, max_length=60)
    is_active: bool = True

    @field_validator("feed_url", "base_url")
    @classmethod
    def _validate_required_url(cls, value: str) -> str:
        validated = validate_public_http_url(value)
        if not validated:
            raise ValueError("URL cannot be empty")
        return validated

    @field_validator("fallback_url")
    @classmethod
    def _validate_optional_url(cls, value: str | None) -> str | None:
        return validate_public_http_url(value)


class SourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    source_type: SourceType | None = None
    adapter_type: AdapterType | None = None
    feed_url: str | None = Field(default=None, min_length=8, max_length=500)
    fallback_url: str | None = Field(default=None, max_length=500)
    base_url: str | None = Field(default=None, min_length=8, max_length=300)
    link_pattern: str | None = Field(default=None, max_length=300)
    requires_energy_filter: bool | None = None
    requires_argentina_filter: bool | None = None
    default_category_slug: str | None = Field(default=None, max_length=60)
    is_active: bool | None = None

    @field_validator("feed_url", "fallback_url", "base_url")
    @classmethod
    def _validate_urls(cls, value: str | None) -> str | None:
        return validate_public_http_url(value)


class ArticleSourceRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    source_type: str
    base_url: str


class ArticleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    title: str
    subtitle: str | None = None
    content_text: str | None = None
    content_html: str | None = None
    author: str | None = None
    published_at: datetime
    scraped_at: datetime
    updated_at: datetime
    original_url: str
    canonical_url: str
    main_image_url: str | None = None
    images: list[str] = Field(default_factory=list)
    category_slug: str
    category_name: str
    tags: list[str] = Field(default_factory=list)
    word_count: int
    reading_time_minutes: int
    source: ArticleSourceRef


class ArticleAdminOut(ArticleOut):
    url_hash: str
    normalized_title: str
    is_published: bool
    is_hidden: bool
    is_edited: bool


class ArticleAdminUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=500)
    subtitle: str | None = None
    content_text: str | None = Field(default=None, min_length=1)
    content_html: str | None = None
    author: str | None = Field(default=None, max_length=200)
    main_image_url: str | None = Field(default=None, max_length=1000)
    images: list[str] | None = None
    category_slug: str | None = Field(default=None, max_length=60)
    tags: list[str] | None = None
    published_at: datetime | None = None
    is_published: bool | None = None
    is_hidden: bool | None = None


class PaginatedArticles(BaseModel):
    items: list[ArticleOut]
    total: int
    page: int
    page_size: int
    pages: int


class PaginatedAdminArticles(BaseModel):
    items: list[ArticleAdminOut]
    total: int
    page: int
    page_size: int
    pages: int


class CategoryOut(BaseModel):
    slug: str
    name: str
    article_count: int = 0


class StatsOut(BaseModel):
    total_published_articles: int
    total_active_sources: int
    last_scraped_at: datetime | None = None
    by_category: list[CategoryOut]
    by_source: list[SourceSummary]


class ScrapeSourceSummaryOut(BaseModel):
    source_slug: str
    status: str
    discovered: int = 0
    inserted: int = 0
    duplicates: int = 0
    discarded_paywall: int = 0
    discarded_irrelevant: int = 0
    duration_ms: int = 0
    error: str | None = None


class ScrapeRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    trigger: str
    started_at: datetime
    finished_at: datetime | None = None
    status: str
    sources_processed: int
    articles_discovered: int
    articles_inserted: int
    articles_duplicate: int
    articles_discarded_paywall: int
    articles_discarded_irrelevant: int
    errors_count: int
    duration_ms: int
    details: list[dict[str, Any]] = Field(default_factory=list)
