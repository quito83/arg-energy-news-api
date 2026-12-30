from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import unescape
from typing import Any
from urllib.parse import urljoin

import feedparser
import httpx
from bs4 import BeautifulSoup

from app.models import Source
from app.scraper.anti_bot import detect_paywall_in_html, is_captcha_response
from app.scraper.extractor import (
    ExtractedArticle,
    extract_article_from_html,
    parse_datetime_safe,
    sanitize_html_fragment,
)
from app.scraper.url_utils import normalize_url, url_sha256
from app.taxonomy import is_argentina_relevant, is_energy_relevant

BOLETIN_ENERGY_KEYWORDS: tuple[str, ...] = (
    "energ",
    "hidrocarburo",
    "petroleo",
    "petróleo",
    "gas ",
    "gasoducto",
    "oleoducto",
    "gnl",
    "enre",
    "enargas",
    "enrege",
    "electric",
    "eléctric",
    "combustible",
    "biocombustible",
    "biodiesel",
    "bioetanol",
    "litio",
    "minería",
    "mineria",
    "cammesa",
    "nuclear",
    "renovable",
    "eólica",
    "eolica",
    "solar",
    "tarifa",
    "edenor",
    "edesur",
    "ypf",
    "enarsa",
    "sadi",
)


class CaptchaBlockedError(Exception):
    """Raised when a remote host presents a CAPTCHA or anti-bot challenge."""


@dataclass
class SourceScrapeOutcome:
    source_id: int
    source_slug: str
    status: str = "ok"  # "ok" | "blocked_by_captcha" | "error" | "timeout"
    discovered: int = 0
    duplicates_skipped_preflight: int = 0
    discarded_paywall: int = 0
    discarded_irrelevant: int = 0
    articles: list[tuple[str, str, ExtractedArticle]] = field(
        default_factory=list
    )  # (original_url, canonical_url, extracted)
    error: str | None = None


def _build_headers(user_agent: str) -> dict[str, str]:
    return {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
        "Accept-Language": "es-AR,es;q=0.9,en;q=0.5",
    }


async def _fetch_text(
    client: httpx.AsyncClient,
    url: str,
    *,
    timeout: float,
    user_agent: str,
) -> tuple[int, str, str, dict[str, str]]:
    resp = await client.get(
        url,
        headers=_build_headers(user_agent),
        timeout=timeout,
        follow_redirects=True,
    )
    text = resp.text or ""
    headers_dict = {k: v for k, v in resp.headers.items()}
    if is_captcha_response(resp.status_code, text, headers_dict):
        raise CaptchaBlockedError(f"CAPTCHA / anti-bot challenge detected at {url} (HTTP {resp.status_code})")
    return resp.status_code, str(resp.url), text, headers_dict


def _extract_wp_image(post: dict[str, Any]) -> str | None:
    embedded = post.get("_embedded") or {}
    media_list = embedded.get("wp:featuredmedia") or []
    if media_list and isinstance(media_list, list):
        first = media_list[0]
        if isinstance(first, dict):
            src = first.get("source_url")
            if isinstance(src, str) and src.startswith(("http://", "https://")):
                return src
    yoast = post.get("yoast_head_json") or {}
    og_images = yoast.get("og_image") or []
    if og_images and isinstance(og_images, list) and isinstance(og_images[0], dict):
        u = og_images[0].get("url")
        if isinstance(u, str) and u.startswith(("http://", "https://")):
            return u
    return None


def _extract_wp_author(post: dict[str, Any]) -> str | None:
    embedded = post.get("_embedded") or {}
    authors = embedded.get("author") or []
    if authors and isinstance(authors, list) and isinstance(authors[0], dict):
        name = authors[0].get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()[:200]
    return None


async def scrape_wp_api(
    source: Source,
    client: httpx.AsyncClient,
    *,
    existing_hashes: set[str],
    max_articles: int,
    timeout: float,
    user_agent: str,
    min_body_chars: int,
) -> SourceScrapeOutcome:
    outcome = SourceScrapeOutcome(source_id=source.id, source_slug=source.slug)
    status_code, _final_url, body, _headers = await _fetch_text(
        client, source.feed_url, timeout=timeout, user_agent=user_agent
    )
    if status_code >= 400:
        if source.fallback_url:
            return await scrape_rss(
                source,
                client,
                feed_url_override=source.fallback_url,
                existing_hashes=existing_hashes,
                max_articles=max_articles,
                timeout=timeout,
                user_agent=user_agent,
                min_body_chars=min_body_chars,
            )
        outcome.status = "error"
        outcome.error = f"HTTP {status_code} from WP API"
        return outcome

    import json

    try:
        posts = json.loads(body)
    except json.JSONDecodeError as exc:
        if source.fallback_url:
            return await scrape_rss(
                source,
                client,
                feed_url_override=source.fallback_url,
                existing_hashes=existing_hashes,
                max_articles=max_articles,
                timeout=timeout,
                user_agent=user_agent,
                min_body_chars=min_body_chars,
            )
        outcome.status = "error"
        outcome.error = f"Invalid JSON from WP API: {exc}"
        return outcome

    if not isinstance(posts, list):
        outcome.status = "ok"
        return outcome

    for post in posts[: max_articles * 2]:
        if len(outcome.articles) >= max_articles:
            break
        if not isinstance(post, dict):
            continue
        link = str(post.get("link") or "").strip()
        if not link:
            continue
        outcome.discovered += 1
        canonical = normalize_url(link)
        if url_sha256(canonical) in existing_hashes:
            outcome.duplicates_skipped_preflight += 1
            continue

        title_raw = (post.get("title") or {}).get("rendered") or ""
        title = BeautifulSoup(unescape(title_raw), "lxml").get_text(" ", strip=True)
        excerpt_raw = (post.get("excerpt") or {}).get("rendered") or ""
        subtitle = BeautifulSoup(unescape(excerpt_raw), "lxml").get_text(" ", strip=True) or None
        content_raw = (post.get("content") or {}).get("rendered") or ""

        is_pw, _reason = detect_paywall_in_html(content_raw)
        if is_pw:
            outcome.discarded_paywall += 1
            continue

        content_text, content_html, body_images = sanitize_html_fragment(content_raw, link)
        if len(content_text) < min_body_chars:
            outcome.discarded_paywall += 1
            continue

        if source.requires_energy_filter and not is_energy_relevant(
            title, subtitle or "", content_text, link
        ):
            outcome.discarded_irrelevant += 1
            continue
        if source.requires_argentina_filter and not is_argentina_relevant(
            title, subtitle or "", content_text, link
        ):
            outcome.discarded_irrelevant += 1
            continue

        published_at = (
            parse_datetime_safe(post.get("date_gmt"))
            or parse_datetime_safe(post.get("date"))
            or datetime.now(timezone.utc)
        )
        images: list[str] = []
        featured = _extract_wp_image(post)
        if featured:
            images.append(featured)
        for img in body_images:
            if img not in images:
                images.append(img)

        extracted = ExtractedArticle(
            title=title[:500],
            subtitle=subtitle[:1000] if subtitle else None,
            content_text=content_text,
            content_html=content_html,
            author=_extract_wp_author(post),
            published_at=published_at,
            main_image_url=images[0] if images else None,
            images=images[:20],
            canonical_url=canonical,
            is_paywalled=False,
        )
        outcome.articles.append((link, canonical, extracted))

    return outcome


def _rss_entry_image(entry: Any) -> str | None:
    media_content = getattr(entry, "media_content", None) or []
    for m in media_content:
        if isinstance(m, dict) and m.get("url"):
            u = str(m["url"])
            if u.startswith(("http://", "https://")):
                return u
    media_thumb = getattr(entry, "media_thumbnail", None) or []
    for m in media_thumb:
        if isinstance(m, dict) and m.get("url"):
            u = str(m["url"])
            if u.startswith(("http://", "https://")):
                return u
    enclosures = getattr(entry, "enclosures", None) or []
    for enc in enclosures:
        if isinstance(enc, dict) and enc.get("href"):
            u = str(enc["href"])
            if u.startswith(("http://", "https://")) and "image" in str(enc.get("type", "image")):
                return u
    return None


def _rss_entry_datetime(entry: Any) -> datetime | None:
    for attr in ("published", "updated"):
        dt = parse_datetime_safe(getattr(entry, attr, None))
        if dt is not None:
            return dt
    struct = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
    if struct:
        try:
            return datetime(*struct[:6], tzinfo=timezone.utc)
        except Exception:
            return None
    return None


async def scrape_rss(
    source: Source,
    client: httpx.AsyncClient,
    *,
    existing_hashes: set[str],
    max_articles: int,
    timeout: float,
    user_agent: str,
    min_body_chars: int,
    feed_url_override: str | None = None,
) -> SourceScrapeOutcome:
    outcome = SourceScrapeOutcome(source_id=source.id, source_slug=source.slug)
    target_feed = feed_url_override or source.feed_url
    status_code, _final_url, xml_text, _headers = await _fetch_text(
        client, target_feed, timeout=timeout, user_agent=user_agent
    )
    if status_code >= 400:
        outcome.status = "error"
        outcome.error = f"HTTP {status_code} from RSS feed"
        return outcome

    parsed = feedparser.parse(xml_text)
    entries = parsed.entries or []
    fetched_count = 0
    max_fetches = max_articles * 2

    for entry in entries:
        if len(outcome.articles) >= max_articles or fetched_count >= max_fetches:
            break
        link = str(getattr(entry, "link", "") or "").strip()
        if not link:
            continue
        title = unescape(str(getattr(entry, "title", "") or "")).strip()
        summary_raw = str(getattr(entry, "summary", "") or getattr(entry, "description", "") or "")
        summary_text = BeautifulSoup(unescape(summary_raw), "lxml").get_text(" ", strip=True)

        # Preflight relevance filter BEFORE making an HTTP request to the article page
        if source.requires_energy_filter and not is_energy_relevant(title, summary_text, "", link):
            outcome.discarded_irrelevant += 1
            continue

        outcome.discovered += 1
        canonical = normalize_url(link)
        if url_sha256(canonical) in existing_hashes:
            outcome.duplicates_skipped_preflight += 1
            continue

        rss_image = _rss_entry_image(entry)
        rss_pub = _rss_entry_datetime(entry)
        rss_author = getattr(entry, "author", None)

        # Check if RSS content:encoded already provides full open article HTML
        encoded_html = ""
        contents = getattr(entry, "content", None) or []
        if contents and isinstance(contents, list) and isinstance(contents[0], dict):
            encoded_html = str(contents[0].get("value") or "")

        extracted: ExtractedArticle | None = None
        if len(encoded_html) >= 1200:
            is_pw, pw_reason = detect_paywall_in_html(encoded_html)
            if is_pw:
                outcome.discarded_paywall += 1
                continue
            txt, clean_html, body_imgs = sanitize_html_fragment(encoded_html, link)
            if len(txt) >= max(min_body_chars, 700):
                imgs = [rss_image] if rss_image else []
                for im in body_imgs:
                    if im not in imgs:
                        imgs.append(im)
                extracted = ExtractedArticle(
                    title=title[:500],
                    subtitle=summary_text[:1000] if summary_text else None,
                    content_text=txt,
                    content_html=clean_html,
                    author=str(rss_author)[:200] if rss_author else None,
                    published_at=rss_pub or datetime.now(timezone.utc),
                    main_image_url=imgs[0] if imgs else None,
                    images=imgs[:20],
                    canonical_url=canonical,
                )

        if extracted is None:
            fetched_count += 1
            try:
                art_status, final_art_url, art_html, _ = await _fetch_text(
                    client, link, timeout=timeout, user_agent=user_agent
                )
            except CaptchaBlockedError:
                outcome.discarded_paywall += 1
                continue
            except httpx.HTTPError:
                continue
            if art_status >= 400:
                continue
            extracted = extract_article_from_html(
                art_html,
                final_art_url,
                fallback_title=title,
                fallback_subtitle=summary_text or None,
                fallback_published_at=rss_pub,
                fallback_image=rss_image,
                fallback_author=str(rss_author) if rss_author else None,
            )
            canonical = normalize_url(extracted.canonical_url or final_art_url or link)

        if extracted.is_paywalled or len(extracted.content_text) < min_body_chars:
            outcome.discarded_paywall += 1
            continue

        if source.requires_energy_filter and not is_energy_relevant(
            extracted.title, extracted.subtitle or "", extracted.content_text, link
        ):
            outcome.discarded_irrelevant += 1
            continue
        if source.requires_argentina_filter and not is_argentina_relevant(
            extracted.title, extracted.subtitle or "", extracted.content_text, link
        ):
            outcome.discarded_irrelevant += 1
            continue

        outcome.articles.append((link, canonical, extracted))

    return outcome


async def scrape_html_list(
    source: Source,
    client: httpx.AsyncClient,
    *,
    existing_hashes: set[str],
    max_articles: int,
    timeout: float,
    user_agent: str,
    min_body_chars: int,
) -> SourceScrapeOutcome:
    outcome = SourceScrapeOutcome(source_id=source.id, source_slug=source.slug)
    status_code, final_url, html, _headers = await _fetch_text(
        client, source.feed_url, timeout=timeout, user_agent=user_agent
    )
    if status_code >= 400:
        outcome.status = "error"
        outcome.error = f"HTTP {status_code} from listing page"
        return outcome

    soup = BeautifulSoup(html, "lxml")
    pattern = re.compile(source.link_pattern, re.I) if source.link_pattern else None

    candidate_links: list[str] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        full_url = urljoin(final_url, href)
        clean_full = normalize_url(full_url)
        if clean_full in seen:
            continue
        if pattern is not None:
            if not pattern.match(clean_full) and not pattern.match(full_url):
                continue
        seen.add(clean_full)
        candidate_links.append(full_url)

    fetched_count = 0
    # For regional portals like Energía Estratégica, scan slightly more candidates to find AR news
    scan_limit = max_articles * 4 if source.requires_argentina_filter else max_articles * 2

    for link in candidate_links:
        if len(outcome.articles) >= max_articles or fetched_count >= scan_limit:
            break
        # Fast pre-check on slug when Argentina filter is required (saves HTTP calls)
        if source.requires_argentina_filter:
            slug_hint = link.lower()
            # Keep if slug hints Argentina OR we still haven't hit max fetches on first few items
            if any(
                foreign in slug_hint
                for foreign in ("espana", "espanol", "mexico", "chile", "colombia", "peru", "europa", "brasil", "costa-rica")
            ) and "argentina" not in slug_hint:
                outcome.discarded_irrelevant += 1
                continue

        outcome.discovered += 1
        canonical = normalize_url(link)
        if url_sha256(canonical) in existing_hashes:
            outcome.duplicates_skipped_preflight += 1
            continue

        fetched_count += 1
        try:
            art_status, final_art_url, art_html, _ = await _fetch_text(
                client, link, timeout=timeout, user_agent=user_agent
            )
        except CaptchaBlockedError:
            outcome.discarded_paywall += 1
            continue
        except httpx.HTTPError:
            continue
        if art_status >= 400:
            continue

        extracted = extract_article_from_html(art_html, final_art_url)
        if extracted.is_paywalled or len(extracted.content_text) < min_body_chars:
            outcome.discarded_paywall += 1
            continue

        canonical = normalize_url(extracted.canonical_url or final_art_url or link)
        if source.requires_energy_filter and not is_energy_relevant(
            extracted.title, extracted.subtitle or "", extracted.content_text, link
        ):
            outcome.discarded_irrelevant += 1
            continue
        if source.requires_argentina_filter and not is_argentina_relevant(
            extracted.title, extracted.subtitle or "", extracted.content_text, link
        ):
            outcome.discarded_irrelevant += 1
            continue

        outcome.articles.append((link, canonical, extracted))

    return outcome


async def scrape_boletin_oficial(
    source: Source,
    client: httpx.AsyncClient,
    *,
    existing_hashes: set[str],
    max_articles: int,
    timeout: float,
    user_agent: str,
    min_body_chars: int,
) -> SourceScrapeOutcome:
    outcome = SourceScrapeOutcome(source_id=source.id, source_slug=source.slug)
    status_code, final_url, html, _headers = await _fetch_text(
        client, source.feed_url, timeout=timeout, user_agent=user_agent
    )
    if status_code >= 400:
        outcome.status = "error"
        outcome.error = f"HTTP {status_code} from Boletín Oficial"
        return outcome

    soup = BeautifulSoup(html, "lxml")
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()
    link_re = re.compile(r"^/detalleAviso/primera/\d+/\d+$")

    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if "anexos=" in href or not link_re.match(href):
            continue
        card_text = re.sub(r"\s+", " ", a.get_text(" - ", strip=True)).strip()
        if not card_text:
            continue
        lower_card = card_text.lower()
        if not any(kw in lower_card for kw in BOLETIN_ENERGY_KEYWORDS):
            outcome.discarded_irrelevant += 1
            continue
        full_url = urljoin(final_url, href)
        canonical = normalize_url(full_url)
        if canonical in seen:
            continue
        seen.add(canonical)
        candidates.append((full_url, card_text))

    for full_url, card_text in candidates[: max_articles * 2]:
        if len(outcome.articles) >= max_articles:
            break
        outcome.discovered += 1
        canonical = normalize_url(full_url)
        if url_sha256(canonical) in existing_hashes:
            outcome.duplicates_skipped_preflight += 1
            continue
        try:
            art_status, final_art_url, art_html, _ = await _fetch_text(
                client, full_url, timeout=timeout, user_agent=user_agent
            )
        except CaptchaBlockedError:
            outcome.discarded_paywall += 1
            continue
        except httpx.HTTPError:
            continue
        if art_status >= 400:
            continue

        extracted = extract_article_from_html(
            art_html,
            final_art_url,
            is_boletin=True,
            fallback_title=card_text[:480],
        )
        if len(extracted.content_text) < min_body_chars:
            outcome.discarded_paywall += 1
            continue
        if not is_energy_relevant(
            extracted.title, extracted.subtitle or "", extracted.content_text, full_url
        ):
            outcome.discarded_irrelevant += 1
            continue

        outcome.articles.append((full_url, canonical, extracted))

    return outcome


async def scrape_single_source(
    source: Source,
    client: httpx.AsyncClient,
    *,
    existing_hashes: set[str],
    max_articles: int,
    timeout: float,
    user_agent: str,
    min_article_body_chars: int,
    min_official_body_chars: int,
) -> SourceScrapeOutcome:
    min_chars = min_official_body_chars if source.source_type == "official" else min_article_body_chars
    try:
        if source.adapter_type == "wp_api":
            return await scrape_wp_api(
                source,
                client,
                existing_hashes=existing_hashes,
                max_articles=max_articles,
                timeout=timeout,
                user_agent=user_agent,
                min_body_chars=min_chars,
            )
        if source.adapter_type == "rss":
            return await scrape_rss(
                source,
                client,
                existing_hashes=existing_hashes,
                max_articles=max_articles,
                timeout=timeout,
                user_agent=user_agent,
                min_body_chars=min_chars,
            )
        if source.adapter_type == "boletin_oficial":
            return await scrape_boletin_oficial(
                source,
                client,
                existing_hashes=existing_hashes,
                max_articles=max_articles,
                timeout=timeout,
                user_agent=user_agent,
                min_body_chars=min_chars,
            )
        return await scrape_html_list(
            source,
            client,
            existing_hashes=existing_hashes,
            max_articles=max_articles,
            timeout=timeout,
            user_agent=user_agent,
            min_body_chars=min_chars,
        )
    except CaptchaBlockedError as exc:
        return SourceScrapeOutcome(
            source_id=source.id,
            source_slug=source.slug,
            status="blocked_by_captcha",
            error=str(exc),
        )
    except httpx.TimeoutException as exc:
        return SourceScrapeOutcome(
            source_id=source.id,
            source_slug=source.slug,
            status="timeout",
            error=f"Timeout: {exc}",
        )
    except Exception as exc:
        return SourceScrapeOutcome(
            source_id=source.id,
            source_slug=source.slug,
            status="error",
            error=f"{type(exc).__name__}: {exc}",
        )
