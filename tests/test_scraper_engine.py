from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.database import get_session_factory
from app.models import Article, Source
from app.scraper.engine import run_scrape


@pytest.mark.asyncio
async def test_engine_handles_wp_api_captcha_paywall_and_dedup(client) -> None:
    long_text = (
        "YPF y sus socias confirmaron un nuevo hito operativo en Vaca Muerta con una producción récord "
        "de shale oil y gas natural destinada a abastecer el mercado interno y multiplicar las exportaciones "
        "de GNL desde la costa atlántica de Río Negro durante los próximos años. "
    ) * 3

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "econojournal.com.ar/wp-json" in url:
            payload = [
                {
                    "link": "https://econojournal.com.ar/2026/12/hito-vaca-muerta/?utm_source=test",
                    "title": {"rendered": "YPF alcanza récord de producción en Vaca Muerta"},
                    "excerpt": {"rendered": "<p>La petrolera sumó nuevos pozos en Neuquén.</p>"},
                    "content": {"rendered": f"<p>{long_text}</p>"},
                    "date_gmt": "2026-12-29T14:00:00",
                    "_embedded": {
                        "author": [{"name": "Redacción EconoJournal"}],
                        "wp:featuredmedia": [{"source_url": "https://econojournal.com.ar/img/ypf.jpg"}],
                    },
                },
                {
                    # Similar headline duplicate (should be deduplicated!)
                    "link": "https://econojournal.com.ar/2026/12/hito-vaca-muerta-copia",
                    "title": {"rendered": "YPF alcanza record de produccion en Vaca Muerta"},
                    "excerpt": {"rendered": "<p>Copia similar.</p>"},
                    "content": {"rendered": f"<p>{long_text}</p>"},
                    "date_gmt": "2026-12-29T14:05:00",
                },
            ]
            return httpx.Response(200, text=json.dumps(payload), headers={"Content-Type": "application/json"})

        if "lanacion.com.ar/arc/outboundfeeds/rss" in url:
            rss = """<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0"><channel><title>LN</title>
            <item>
              <title>Nota cerrada sobre tarifas de gas natural</title>
              <link>https://www.lanacion.com.ar/economia/nota-cerrada-gas/</link>
              <description>Aumentos de tarifas de gas natural para usuarios.</description>
            </item>
            </channel></rss>"""
            return httpx.Response(200, text=rss, headers={"Content-Type": "application/xml"})

        if "lanacion.com.ar/economia/nota-cerrada-gas" in url:
            html = """<html><head><script type="application/ld+json">{"@type":"NewsArticle","isAccessibleForFree":false}</script></head><body><p>Bloqueada</p></body></html>"""
            return httpx.Response(200, text=html)

        if "ambito.com/rss" in url:
            return httpx.Response(
                202,
                text='<html><head><meta http-equiv="refresh" content="0;/.well-known/sgcaptcha/?r=x"></head></html>',
            )

        return httpx.Response(404, text="Not found")

    transport = httpx.MockTransport(handler)
    factory = get_session_factory()
    async with factory() as session:
        # Disable other sources so test focuses on econojournal, la-nacion, ambito
        srcs = list((await session.execute(select(Source))).scalars().all())
        for s in srcs:
            s.is_active = s.slug in {"econojournal", "la-nacion", "ambito"}
        await session.commit()

        run = await run_scrape(
            session,
            trigger="manual",
            settings=get_settings(),
            transport=transport,
        )
        assert run.status == "partial"
        assert run.sources_processed == 3
        assert run.articles_inserted == 1
        assert run.articles_duplicate >= 1
        assert run.articles_discarded_paywall >= 1

        articles = list((await session.execute(select(Article))).scalars().all())
        assert len(articles) == 1
        assert articles[0].category_slug == "petroleo-y-gas"
        assert articles[0].is_published is True
        assert articles[0].is_hidden is False

        ambito = (await session.execute(select(Source).where(Source.slug == "ambito"))).scalar_one()
        assert ambito.last_status == "blocked_by_captcha"

        # Simulate admin edit on the article, then re-scrape -> edit MUST be preserved
        articles[0].title = "Título editado manualmente"
        articles[0].is_hidden = True
        articles[0].is_edited = True
        await session.commit()

        run2 = await run_scrape(
            session,
            trigger="manual",
            source_slug="econojournal",
            settings=get_settings(),
            transport=transport,
        )
        assert run2.articles_inserted == 0
        await session.refresh(articles[0])
        assert articles[0].title == "Título editado manualmente"
        assert articles[0].is_hidden is True
        assert articles[0].is_edited is True
