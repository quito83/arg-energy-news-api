from __future__ import annotations

import os
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Argentina Energy News API"
    app_version: str = "1.0.0"

    database_url: str = ""

    read_api_key: str = ""
    admin_api_key: str = ""
    cron_secret: str = ""

    cors_origins: str = "http://localhost:3000"

    # Scraping limits tuned for Vercel Hobby (60s max execution time)
    scrape_time_budget_seconds: float = 50.0
    scrape_http_timeout_seconds: float = 8.0
    scrape_max_concurrency: int = 6
    scrape_max_articles_per_source: int = 5
    scrape_user_agent: str = (
        "Mozilla/5.0 (compatible; ArgEnergyNewsBot/1.0; "
        "+https://github.com/quito83/arg-energy-news-api)"
    )

    dedup_title_similarity_threshold: float = 0.88
    dedup_lookback_days: int = 7

    min_article_body_chars: int = 400
    min_official_body_chars: int = 200

    @property
    def is_vercel(self) -> bool:
        return bool(os.getenv("VERCEL"))

    @property
    def parsed_cors_origins(self) -> list[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        return origins or []


@lru_cache
def get_settings() -> Settings:
    return Settings()
