from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.database import get_session_factory
from app.models import Article, Source
from app.scraper.url_utils import normalize_title, url_sha256
from tests.conftest import TEST_ADMIN_KEY, TEST_CRON_SECRET, TEST_READ_KEY


@pytest.mark.asyncio
async def test_health_and_seeded_16_sources(client) -> None:
    res = await client.get("/api/v1/health")
    assert res.status_code == 200
    assert res.json()["database"] == "connected"

    res_root = await client.get("/")
    assert res_root.status_code == 200
    assert res_root.json()["active_sources"] == 16

    res_sources = await client.get("/api/v1/admin/sources", headers={"X-API-Key": TEST_ADMIN_KEY})
    assert res_sources.status_code == 200
    slugs = {s["slug"] for s in res_sources.json()}
    assert len(slugs) == 16
    assert "runrun-energetico" not in slugs
    assert "google-news" not in slugs


@pytest.mark.asyncio
async def test_auth_separation(client) -> None:
    # No key -> 401
    assert (await client.get("/api/v1/articles")).status_code == 401
    assert (await client.get("/api/v1/admin/sources")).status_code == 401
    assert (await client.get("/api/v1/cron/scrape")).status_code == 401

    # Wrong key -> 403
    assert (await client.get("/api/v1/articles", headers={"X-API-Key": "wrong"})).status_code == 403

    # READ_API_KEY works on reader endpoints, blocked on admin & cron
    assert (await client.get("/api/v1/articles", headers={"X-API-Key": TEST_READ_KEY})).status_code == 200
    assert (await client.get("/api/v1/articles", headers={"Authorization": f"Bearer {TEST_READ_KEY}"})).status_code == 200
    assert (await client.get("/api/v1/admin/sources", headers={"X-API-Key": TEST_READ_KEY})).status_code == 403
    assert (await client.get("/api/v1/cron/scrape", headers={"Authorization": f"Bearer {TEST_READ_KEY}"})).status_code == 403

    # ADMIN_API_KEY works on both reader and admin
    assert (await client.get("/api/v1/articles", headers={"X-API-Key": TEST_ADMIN_KEY})).status_code == 200
    assert (await client.get("/api/v1/admin/sources", headers={"X-API-Key": TEST_ADMIN_KEY})).status_code == 200

    # CRON_SECRET works on cron endpoint (first disable sources so no live HTTP call runs)
    factory = get_session_factory()
    async with factory() as session:
        for s in (await session.execute(select(Source))).scalars().all():
            s.is_active = False
        await session.commit()

    cron_res = await client.get(
        "/api/v1/cron/scrape",
        headers={"Authorization": f"Bearer {TEST_CRON_SECRET}"},
    )
    assert cron_res.status_code == 200
    assert cron_res.json()["trigger"] == "cron"
    assert cron_res.json()["status"] == "completed"


@pytest.mark.asyncio
async def test_articles_filtering_search_and_admin_moderation(client) -> None:
    factory = get_session_factory()
    async with factory() as session:
        src = (await session.execute(select(Source).where(Source.slug == "econojournal"))).scalar_one()
        art = Article(
            slug="inversion-litio-salta-abcd1234",
            url_hash=url_sha256("https://econojournal.com.ar/litio-salta"),
            original_url="https://econojournal.com.ar/litio-salta",
            canonical_url="https://econojournal.com.ar/litio-salta",
            title="Inversión millonaria en litio en Salta",
            normalized_title=normalize_title("Inversión millonaria en litio en Salta"),
            subtitle="Nueva planta de carbonato de litio.",
            content_text="Texto completo abierto sobre el proyecto minero energético de litio en Salta. " * 10,
            content_html="<p>Texto completo abierto sobre litio.</p>",
            author="Redacción",
            published_at=datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc),
            main_image_url="https://econojournal.com.ar/litio.jpg",
            images=["https://econojournal.com.ar/litio.jpg"],
            category_slug="mineria-y-litio",
            category_name="Minería Energética y Litio",
            tags=["Litio", "Salta"],
            word_count=120,
            reading_time_minutes=1,
            source_id=src.id,
        )
        session.add(art)
        await session.commit()
        art_id = art.id

    headers_read = {"X-API-Key": TEST_READ_KEY}
    headers_admin = {"X-API-Key": TEST_ADMIN_KEY}

    # Public list with include_content=false omits content body
    res_cards = await client.get(
        "/api/v1/articles?category=mineria-y-litio&tag=Litio&q=Salta&include_content=false",
        headers=headers_read,
    )
    assert res_cards.status_code == 200
    body = res_cards.json()
    assert body["total"] == 1
    assert body["items"][0]["content_text"] is None

    # Fetch by slug returns full text
    res_detail = await client.get("/api/v1/articles/inversion-litio-salta-abcd1234", headers=headers_read)
    assert res_detail.status_code == 200
    assert "Texto completo abierto" in res_detail.json()["content_text"]

    # Admin edit changes title & category and marks is_edited=True
    patch_res = await client.patch(
        f"/api/v1/admin/articles/{art_id}",
        headers=headers_admin,
        json={"title": "Título actualizado de litio", "category_slug": "empresas-y-mercados"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["is_edited"] is True
    assert patch_res.json()["category_slug"] == "empresas-y-mercados"

    # Hide removes from public API
    hide_res = await client.post(f"/api/v1/admin/articles/{art_id}/hide", headers=headers_admin)
    assert hide_res.status_code == 200
    assert hide_res.json()["is_hidden"] is True
    assert (await client.get(f"/api/v1/articles/{art_id}", headers=headers_read)).status_code == 404

    # Still visible in admin API
    admin_list = await client.get("/api/v1/admin/articles?is_hidden=true", headers=headers_admin)
    assert admin_list.status_code == 200
    assert admin_list.json()["total"] == 1

    # Unhide restores public visibility
    assert (await client.post(f"/api/v1/admin/articles/{art_id}/unhide", headers=headers_admin)).status_code == 200
    assert (await client.get(f"/api/v1/articles/{art_id}", headers=headers_read)).status_code == 200

    # Stats & categories
    stats = await client.get("/api/v1/stats", headers=headers_read)
    assert stats.status_code == 200
    assert stats.json()["total_published_articles"] == 1


@pytest.mark.asyncio
async def test_admin_source_crud_and_ssrf_protection(client) -> None:
    headers_admin = {"X-API-Key": TEST_ADMIN_KEY}

    # SSRF: localhost & private IPs must be rejected
    bad_local = await client.post(
        "/api/v1/admin/sources",
        headers=headers_admin,
        json={
            "slug": "bad-local",
            "name": "Bad Local",
            "source_type": "specialized",
            "adapter_type": "rss",
            "feed_url": "http://127.0.0.1:8080/feed.xml",
            "base_url": "http://localhost:8080",
        },
    )
    assert bad_local.status_code == 422

    # Valid new source
    create_res = await client.post(
        "/api/v1/admin/sources",
        headers=headers_admin,
        json={
            "slug": "energia-custom",
            "name": "Energía Custom",
            "source_type": "specialized",
            "adapter_type": "rss",
            "feed_url": "https://energia-custom.example.com/feed.xml",
            "base_url": "https://energia-custom.example.com",
            "is_active": True,
        },
    )
    assert create_res.status_code == 201
    src_id = create_res.json()["id"]

    # Toggle inactive
    patch_res = await client.patch(
        f"/api/v1/admin/sources/{src_id}",
        headers=headers_admin,
        json={"is_active": False},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["is_active"] is False

    # Delete clean source
    del_res = await client.delete(f"/api/v1/admin/sources/{src_id}", headers=headers_admin)
    assert del_res.status_code == 204
