from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup

# Anti-bot / CAPTCHA markers. When detected, we NEVER attempt to solve or bypass:
# we abort that URL/source and log status "blocked_by_captcha".
CAPTCHA_BODY_MARKERS: tuple[str, ...] = (
    "/.well-known/sgcaptcha/",
    "sgcaptcha",
    "cf-challenge-running",
    "challenges.cloudflare.com/turnstile",
    "__cf_chl_opt",
    "cf-turnstile",
    "g-recaptcha",
    "hcaptcha.com/1/api.js",
    "verify you are human",
    "checking your browser before accessing",
    "just a moment...",
    "ddos-guard",
    "captcha-delivery.com",
)

PAYWALL_CSS_SELECTORS: tuple[str, ...] = (
    ".paywall",
    ".pw-wall",
    ".content-lock",
    ".article-paywall",
    ".subscription-wall",
    ".metered-wall",
    "#paywall",
    "#pase-paywall",
    "[data-paywall='true']",
    "[data-testid='paywall']",
    ".tp-modal",
    ".pn-boilerplate__modal",
    ".ln-paywall",
    ".clarin-paywall",
)

PAYWALL_TEXT_MARKERS: tuple[str, ...] = (
    "suscribite para seguir leyendo",
    "suscríbete para seguir leyendo",
    "contenido exclusivo para suscriptores",
    "nota exclusiva para suscriptores",
    "esta nota es exclusiva para suscriptores",
    "para continuar leyendo, suscribite",
    "para seguir leyendo, suscribite",
    "llegaste al límite de notas",
    "llegaste al limite de notas",
    "iniciá sesión o suscribite para leer",
    "inicia sesion o suscribite para leer",
    "creá tu cuenta gratis para seguir leyendo",
    "ya sos suscriptor? ingresá",
    "contenido solo para suscriptores",
)


def is_captcha_response(
    status_code: int,
    html: str,
    headers: dict[str, str] | None = None,
) -> bool:
    """Detect CAPTCHA or anti-bot challenge responses without ever attempting to bypass."""
    lower_headers = {k.lower(): v.lower() for k, v in (headers or {}).items()}
    if "cf-mitigated" in lower_headers and "challenge" in lower_headers["cf-mitigated"]:
        return True

    sample = (html or "")[:15000].lower()
    if status_code in {202, 403, 429, 503}:
        for marker in CAPTCHA_BODY_MARKERS:
            if marker in sample:
                return True
        if "<title>attention required" in sample or "<title>just a moment" in sample:
            return True
    else:
        # SiteGround sometimes returns HTTP 200/202 with a tiny meta-refresh sgcaptcha stub
        if "/.well-known/sgcaptcha/" in sample or (
            len(sample) < 2000 and "sgcaptcha" in sample
        ):
            return True
    return False


def _json_ld_is_paywalled(obj: Any) -> bool:
    if isinstance(obj, list):
        return any(_json_ld_is_paywalled(item) for item in obj)
    if not isinstance(obj, dict):
        return False

    accessible = obj.get("isAccessibleForFree")
    if accessible is False:
        return True
    if isinstance(accessible, str) and accessible.strip().lower() in {"false", "no", "0"}:
        return True

    graph = obj.get("@graph")
    if graph and _json_ld_is_paywalled(graph):
        return True

    # Schema.org paywall marker via hasPart.cssSelector + isAccessibleForFree=false
    has_part = obj.get("hasPart")
    if has_part and _json_ld_is_paywalled(has_part):
        return True
    return False


def detect_paywall_in_html(html: str, soup: BeautifulSoup | None = None) -> tuple[bool, str | None]:
    """Return ``(is_paywalled, reason)`` if HTML indicates a paywalled/locked article."""
    if not html:
        return False, None

    if soup is None:
        soup = BeautifulSoup(html, "lxml")

    # 1. Check JSON-LD structured data (most reliable across Argentine newspapers)
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        if _json_ld_is_paywalled(data):
            return True, "jsonld_not_accessible_for_free"

    # 2. Inline script flag fallback (e.g. "isAccessibleForFree":false)
    if re.search(r'"isAccessibleForFree"\s*:\s*(?:false|"false")', html, re.I):
        return True, "inline_is_accessible_for_free_false"

    # 3. Known paywall meta tags
    meta_pw = soup.find("meta", attrs={"name": re.compile(r"^(pw|paywall|cXenseParse:paywall)", re.I)})
    if meta_pw and str(meta_pw.get("content", "")).lower() in {"true", "1", "locked", "paid", "suscriptores"}:
        return True, "meta_paywall_flag"

    # 4. Known paywall DOM containers that are rendered inside the article flow
    for selector in PAYWALL_CSS_SELECTORS:
        if soup.select_one(selector):
            return True, f"dom_selector:{selector}"

    # 5. Only inspect visible body text for explicit paywall lock messages
    lower_body = soup.get_text(" ", strip=True).lower()
    for phrase in PAYWALL_TEXT_MARKERS:
        if phrase in lower_body:
            return True, f"text_marker:{phrase[:40]}"

    return False, None
