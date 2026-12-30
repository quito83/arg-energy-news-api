from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape, unescape
from typing import Any
from urllib.parse import urljoin

import trafilatura
from bs4 import BeautifulSoup, Tag

from app.scraper.anti_bot import detect_paywall_in_html

# Boilerplate paragraphs observed across Argentine news sites
BOILERPLATE_SUBSTRINGS: tuple[str, ...] = (
    "you are using an outdated browser",
    "please upgrade your browser",
    "iniciar sesión",
    "iniciá sesión",
    "suscribite al newsletter",
    "seguinos en google news",
    "seguinos en whatsapp",
    "también te puede interesar",
    "lee también",
    "leé también",
    "mira también",
    "mirá también",
    "todos los derechos reservados",
    "copyright ©",
)

BAD_IMAGE_SUBSTRINGS: tuple[str, ...] = (
    "logo",
    "icon",
    "favicon",
    "avatar",
    "sprite",
    "pixel",
    "1x1",
    "placeholder",
    "blank.gif",
    "data:image",
)

STRIP_TAGS: tuple[str, ...] = (
    "script",
    "style",
    "noscript",
    "iframe",
    "svg",
    "form",
    "button",
    "nav",
    "footer",
    "aside",
    "header",
)

ARTICLE_BODY_SELECTORS: tuple[str, ...] = (
    "#cuerpoDetalleAviso",  # Boletín Oficial
    ".cuerpo-nota",
    ".nota-cuerpo",
    ".article-body",
    ".article__body",
    ".entry-content",
    ".post-content",
    ".detail-body",
    ".body-article",
    ".nd-body-article",
    "[itemprop='articleBody']",
    "article",
    "main",
)

ALLOWED_HTML_TAGS = {
    "p",
    "h2",
    "h3",
    "h4",
    "ul",
    "ol",
    "li",
    "blockquote",
    "strong",
    "em",
    "b",
    "i",
    "br",
    "a",
    "img",
    "figure",
    "figcaption",
}


@dataclass
class ExtractedArticle:
    title: str
    subtitle: str | None = None
    content_text: str = ""
    content_html: str = ""
    author: str | None = None
    published_at: datetime | None = None
    main_image_url: str | None = None
    images: list[str] = field(default_factory=list)
    canonical_url: str | None = None
    is_paywalled: bool = False
    paywall_reason: str | None = None


def parse_datetime_safe(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    raw = str(value).strip()
    if not raw:
        return None
    # Handle ISO 8601 with trailing Z
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    # RFC 2822 fallback
    try:
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _extract_json_ld_objects(soup: BeautifulSoup) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, list):
            for el in data:
                if isinstance(el, dict):
                    items.append(el)
        elif isinstance(data, dict):
            if "@graph" in data and isinstance(data["@graph"], list):
                for el in data["@graph"]:
                    if isinstance(el, dict):
                        items.append(el)
            else:
                items.append(data)
    return items


def _find_news_json_ld(objects: list[dict[str, Any]]) -> dict[str, Any]:
    preferred_types = {"newsarticle", "article", "reportagenewsarticle", "blogposting"}
    for obj in objects:
        t = obj.get("@type")
        if isinstance(t, str) and t.lower() in preferred_types:
            return obj
        if isinstance(t, list) and any(str(x).lower() in preferred_types for x in t):
            return obj
    return objects[0] if objects else {}


def _clean_text(text: str) -> str:
    text = unescape(text or "")
    lines = []
    for line in text.splitlines():
        cleaned = re.sub(r"[ \t\r\f\v]+", " ", line).strip()
        if not cleaned:
            continue
        lower = cleaned.lower()
        if any(b in lower for b in BOILERPLATE_SUBSTRINGS):
            continue
        lines.append(cleaned)
    return "\n\n".join(lines).strip()


def _is_valid_image_url(url: str) -> bool:
    if not url:
        return False
    low = url.lower().strip()
    if not low.startswith(("http://", "https://")):
        return False
    return not any(bad in low for bad in BAD_IMAGE_SUBSTRINGS)


def _extract_image_from_json_ld(value: Any, base_url: str) -> list[str]:
    urls: list[str] = []
    if isinstance(value, str):
        full = urljoin(base_url, value)
        if _is_valid_image_url(full):
            urls.append(full)
    elif isinstance(value, dict):
        u = value.get("url") or value.get("contentUrl")
        if isinstance(u, str):
            full = urljoin(base_url, u)
            if _is_valid_image_url(full):
                urls.append(full)
    elif isinstance(value, list):
        for item in value:
            urls.extend(_extract_image_from_json_ld(item, base_url))
    return urls


def _extract_author_from_json_ld(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()[:200]
    if isinstance(value, dict):
        name = value.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()[:200]
    if isinstance(value, list) and value:
        names = []
        for item in value:
            a = _extract_author_from_json_ld(item)
            if a and a not in names:
                names.append(a)
        if names:
            return ", ".join(names)[:200]
    return None


def sanitize_html_fragment(fragment_html: str, base_url: str) -> tuple[str, str, list[str]]:
    """Return ``(clean_text, clean_html, image_urls)`` from an HTML fragment."""
    soup = BeautifulSoup(fragment_html or "", "lxml")
    for tag in soup.find_all(STRIP_TAGS):
        tag.decompose()

    images: list[str] = []
    for img in soup.find_all("img"):
        src = img.get("data-src") or img.get("src") or ""
        if src:
            full = urljoin(base_url, src)
            if _is_valid_image_url(full) and full not in images:
                images.append(full)
                img["src"] = full

    # Remove attributes except safe href/src/alt
    for tag in list(soup.find_all(True)):
        if tag.name in {"html", "body"}:
            continue
        if tag.name not in ALLOWED_HTML_TAGS:
            tag.unwrap()
            continue
        allowed_attrs: dict[str, Any] = {}
        if tag.name == "a" and tag.get("href"):
            href = urljoin(base_url, str(tag["href"]))
            if href.startswith(("http://", "https://")):
                allowed_attrs["href"] = href
        elif tag.name == "img" and tag.get("src"):
            allowed_attrs["src"] = str(tag["src"])
            if tag.get("alt"):
                allowed_attrs["alt"] = str(tag["alt"])[:250]
        tag.attrs = allowed_attrs

    paragraphs: list[str] = []
    for p in soup.find_all(["p", "h2", "h3", "h4", "li", "blockquote"]):
        txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if not txt or len(txt) < 15:
            continue
        lower = txt.lower()
        if any(b in lower for b in BOILERPLATE_SUBSTRINGS):
            continue
        paragraphs.append(txt)

    if not paragraphs:
        fallback_txt = _clean_text(soup.get_text("\n", strip=True))
    else:
        fallback_txt = "\n\n".join(paragraphs)

    body = soup.body
    clean_html = "".join(str(child) for child in body.children).strip() if body else str(soup).strip()
    return fallback_txt, clean_html, images


def _pick_body_container(soup: BeautifulSoup) -> Tag | None:
    best: Tag | None = None
    best_len = 0
    for selector in ARTICLE_BODY_SELECTORS:
        for node in soup.select(selector):
            # Clone-free length check skipping nested boilerplate
            text_len = len(node.get_text(" ", strip=True))
            if selector == "#cuerpoDetalleAviso" and text_len > 100:
                return node
            if text_len > best_len and text_len > 200:
                best = node
                best_len = text_len
        if best is not None and selector not in {"article", "main"} and best_len >= 400:
            return best
    return best


def compute_reading_stats(content_text: str) -> tuple[int, int]:
    words = len((content_text or "").split())
    minutes = max(1, round(words / 200)) if words else 1
    return words, minutes


def extract_article_from_html(
    html: str,
    url: str,
    *,
    is_boletin: bool = False,
    fallback_title: str | None = None,
    fallback_subtitle: str | None = None,
    fallback_published_at: datetime | None = None,
    fallback_image: str | None = None,
    fallback_author: str | None = None,
) -> ExtractedArticle:
    """Extract clean article text, clean HTML, images, metadata, and paywall status."""
    soup = BeautifulSoup(html or "", "lxml")

    is_paywalled, paywall_reason = detect_paywall_in_html(html, soup=soup)
    if is_paywalled:
        return ExtractedArticle(
            title=fallback_title or "",
            is_paywalled=True,
            paywall_reason=paywall_reason,
        )

    ld_objects = _extract_json_ld_objects(soup)
    news_ld = _find_news_json_ld(ld_objects)

    # Canonical URL
    canonical = None
    link_canon = soup.find("link", rel=lambda x: x and "canonical" in x)
    if link_canon and link_canon.get("href"):
        canonical = urljoin(url, str(link_canon["href"]).strip())

    # Title
    og_title = soup.find("meta", property="og:title")
    h1 = soup.find("h1")
    title_candidates = [
        fallback_title if is_boletin else None,
        news_ld.get("headline"),
        og_title.get("content") if og_title else None,
        h1.get_text(" ", strip=True) if h1 else None,
        soup.title.get_text(" ", strip=True) if soup.title else None,
        fallback_title,
    ]
    title = next((unescape(str(t)).strip() for t in title_candidates if t and str(t).strip()), "")
    if is_boletin and not title:
        # Boletín Oficial uses h1/h2/h3 inside #tituloDetalleAviso
        det_title = soup.select_one("#tituloDetalleAviso")
        if det_title:
            title = re.sub(r"\s+", " ", det_title.get_text(" - ", strip=True)).strip()

    # Subtitle / description
    og_desc = soup.find("meta", property="og:description")
    meta_desc = soup.find("meta", attrs={"name": "description"})
    sub_candidates = [
        news_ld.get("description"),
        og_desc.get("content") if og_desc else None,
        meta_desc.get("content") if meta_desc else None,
        fallback_subtitle,
    ]
    subtitle = next((unescape(str(s)).strip() for s in sub_candidates if s and str(s).strip()), None)

    # Author
    meta_author = soup.find("meta", attrs={"name": "author"})
    author = (
        _extract_author_from_json_ld(news_ld.get("author"))
        or (meta_author.get("content").strip() if meta_author and meta_author.get("content") else None)
        or fallback_author
    )

    # Published date
    meta_pub = soup.find("meta", property="article:published_time")
    time_tag = soup.find("time", attrs={"datetime": True})
    published_at = (
        parse_datetime_safe(news_ld.get("datePublished"))
        or parse_datetime_safe(meta_pub.get("content") if meta_pub else None)
        or parse_datetime_safe(time_tag.get("datetime") if time_tag else None)
        or fallback_published_at
        or datetime.now(timezone.utc)
    )

    # Main / gallery images from metadata
    images: list[str] = []
    og_img = soup.find("meta", property="og:image")
    if og_img and og_img.get("content"):
        u = urljoin(url, str(og_img["content"]).strip())
        if _is_valid_image_url(u):
            images.append(u)
    for ld_img in _extract_image_from_json_ld(news_ld.get("image"), url):
        if ld_img not in images:
            images.append(ld_img)
    if fallback_image:
        fb = urljoin(url, fallback_image)
        if _is_valid_image_url(fb) and fb not in images:
            images.append(fb)

    # Extract article body HTML & text
    content_text = ""
    content_html = ""
    body_images: list[str] = []

    if is_boletin:
        bo_node = soup.select_one("#cuerpoDetalleAviso")
        if bo_node is not None:
            content_text, content_html, body_images = sanitize_html_fragment(str(bo_node), url)
    else:
        container = _pick_body_container(soup)
        if container is not None:
            content_text, content_html, body_images = sanitize_html_fragment(str(container), url)

        # Trafilatura fallback / quality boost when DOM container looks noisy or short
        trafi_text = trafilatura.extract(
            html,
            include_comments=False,
            include_tables=False,
            include_images=False,
            favor_precision=True,
        )
        trafi_text_clean = _clean_text(trafi_text or "")
        if len(trafi_text_clean) >= max(300, int(len(content_text) * 0.65)):
            if not content_text or len(trafi_text_clean) > len(content_text) or (
                any(bad in content_text.lower() for bad in BOILERPLATE_SUBSTRINGS)
            ):
                content_text = trafi_text_clean
                # Build clean paragraph HTML from clean text
                content_html = "".join(
                    f"<p>{escape(para)}</p>" for para in content_text.split("\n\n") if para.strip()
                )

        # JSON-LD articleBody as last resort if openly provided and longer
        ld_body = news_ld.get("articleBody")
        if isinstance(ld_body, str):
            ld_clean = _clean_text(ld_body)
            if len(ld_clean) > len(content_text) and len(ld_clean) >= 300:
                content_text = ld_clean
                content_html = "".join(
                    f"<p>{escape(para)}</p>" for para in content_text.split("\n\n") if para.strip()
                )

    for img_url in body_images:
        if img_url not in images:
            images.append(img_url)

    main_image_url = images[0] if images else None
    return ExtractedArticle(
        title=title[:500],
        subtitle=subtitle[:1000] if subtitle else None,
        content_text=content_text,
        content_html=content_html,
        author=author[:200] if author else None,
        published_at=published_at,
        main_image_url=main_image_url,
        images=images[:20],
        canonical_url=canonical,
        is_paywalled=False,
    )
