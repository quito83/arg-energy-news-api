from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

TRACKING_PARAM_PREFIXES = ("utm_", "ga_", "mc_", "fb_", "ref_")
TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "yclid",
    "msclkid",
    "ocid",
    "ref",
    "source",
    "output",
    "amp",
    "smid",
    "s_kwcid",
}


def normalize_url(url: str) -> str:
    """Produce a clean canonical URL stripping fragments and tracking params."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower() if parsed.scheme else "https"
    netloc = parsed.netloc.lower()
    # Strip trailing slash except root path
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    # Filter tracking query parameters
    clean_params = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=False):
        lk = k.lower()
        if lk in TRACKING_PARAMS or lk.startswith(TRACKING_PARAM_PREFIXES):
            continue
        clean_params.append((k, v))
    clean_params.sort(key=lambda pair: (pair[0], pair[1]))
    query = urlencode(clean_params)
    return urlunparse((scheme, netloc, path, "", query, ""))


def url_sha256(canonical_url: str) -> str:
    return hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()


def normalize_title(title: str) -> str:
    """Normalize a headline for similarity deduplication."""
    norm = unicodedata.normalize("NFKD", title or "")
    ascii_like = "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()
    ascii_like = re.sub(r"[^a-z0-9\s]", " ", ascii_like)
    return re.sub(r"\s+", " ", ascii_like).strip()


def slugify(text: str, *, max_length: int = 120) -> str:
    norm = unicodedata.normalize("NFKD", text or "")
    ascii_only = norm.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")
    if len(slug) > max_length:
        slug = slug[:max_length].rstrip("-")
    return slug or "noticia"


def make_unique_slug(title: str, url_hash: str) -> str:
    base = slugify(title, max_length=200)
    suffix = url_hash[:8]
    return f"{base}-{suffix}"
