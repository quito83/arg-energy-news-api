from __future__ import annotations

from collections.abc import Iterable
from difflib import SequenceMatcher

from app.scraper.url_utils import normalize_title


def title_similarity(title_a: str, title_b: str) -> float:
    """Compute combined SequenceMatcher and Jaccard token similarity."""
    norm_a = normalize_title(title_a)
    norm_b = normalize_title(title_b)
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0

    seq_ratio = SequenceMatcher(None, norm_a, norm_b).ratio()

    tokens_a = {t for t in norm_a.split() if len(t) > 2}
    tokens_b = {t for t in norm_b.split() if len(t) > 2}
    if tokens_a and tokens_b:
        jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
    else:
        jaccard = 0.0

    return max(seq_ratio, jaccard)


def is_similar_to_any(
    candidate_title: str,
    existing_normalized_titles: Iterable[str],
    *,
    threshold: float = 0.88,
) -> bool:
    norm_candidate = normalize_title(candidate_title)
    if not norm_candidate or len(norm_candidate) < 12:
        return False
    for existing in existing_normalized_titles:
        if title_similarity(norm_candidate, existing) >= threshold:
            return True
    return False
