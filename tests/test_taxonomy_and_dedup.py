from __future__ import annotations

from app.database import normalize_database_url
from app.scraper.dedup import is_similar_to_any, title_similarity
from app.scraper.url_utils import normalize_title, normalize_url, url_sha256
from app.taxonomy import (
    CATEGORIES,
    classify_category,
    extract_tags,
    is_argentina_relevant,
    is_energy_relevant,
)


def test_exact_five_categories() -> None:
    assert set(CATEGORIES.keys()) == {
        "petroleo-y-gas",
        "electricidad",
        "renovables",
        "mineria-y-litio",
        "empresas-y-mercados",
    }


def test_category_classification_and_fallback() -> None:
    slug, _ = classify_category("YPF acelera exportaciones de GNL desde Vaca Muerta", "", "Shale gas y oleoductos")
    assert slug == "petroleo-y-gas"

    slug, _ = classify_category("CAMMESA reporta récord de demanda eléctrica en el SADI", "", "Alta tensión y ENRE")
    assert slug == "electricidad"

    slug, _ = classify_category("Nuevo parque eólico y solar con hidrógeno verde", "", "Energías renovables")
    assert slug == "renovables"

    slug, _ = classify_category("Inversión en carbonato de litio en un salar de Jujuy", "", "Minería energética")
    assert slug == "mineria-y-litio"

    # General energy notice without strong match in the first 4 falls back to empresas-y-mercados
    slug, _ = classify_category("Actualización del marco regulatorio del sector", "", "Resolución general.")
    assert slug == "empresas-y-mercados"


def test_energy_and_argentina_relevance_filters() -> None:
    assert is_energy_relevant("Nuevo gasoducto impulsa la producción en Vaca Muerta") is True
    assert is_energy_relevant("Aumentan las tarifas de luz de Edenor y Edesur") is True
    assert is_energy_relevant("Selección argentina ganó el partido sin energía en el segundo tiempo") is False
    assert is_energy_relevant("El precio del maíz marcó un récord", "", "", "https://www.lanacion.com.ar/economia/campo/maiz") is False

    assert is_argentina_relevant("Expansión del transporte eléctrico en Argentina rumbo a 2027") is True
    assert is_argentina_relevant("Chile establece nuevos límites para BESS", "", "Mercado chileno y europeo.") is False


def test_extract_tags() -> None:
    tags = extract_tags("YPF y Oldelval amplían oleoducto en Vaca Muerta bajo el RIGI")
    assert "Vaca Muerta" in tags
    assert "YPF" in tags
    assert "RIGI" in tags


def test_url_normalization_and_hashing() -> None:
    u1 = "https://EconoJournal.com.ar/2026/12/nota/?utm_source=twitter&fbclid=123#section"
    u2 = "https://econojournal.com.ar/2026/12/nota"
    assert normalize_url(u1) == u2
    assert url_sha256(normalize_url(u1)) == url_sha256(u2)


def test_title_dedup_similarity() -> None:
    a = "Oldelval logró el RIGI para Duplicar Norte e invertirá US$ 382 millones"
    b = "Oldelval logro el RIGI para Duplicar Norte e invertira US 382 millones"
    c = "CAMMESA licita nuevas centrales termoeléctricas en Buenos Aires"

    assert title_similarity(a, b) >= 0.88
    assert is_similar_to_any(a, [normalize_title(b)], threshold=0.88) is True
    assert is_similar_to_any(a, [normalize_title(c)], threshold=0.88) is False


def test_postgres_url_normalization_for_neon_and_supabase() -> None:
    url, kwargs, null_pool = normalize_database_url(
        "postgres://user:pass@ep-cool-pooler.us-east-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require&pgbouncer=true"
    )
    assert url == "postgresql+asyncpg://user:pass@ep-cool-pooler.us-east-1.aws.neon.tech/neondb"
    assert kwargs["ssl"] == "require"
    assert kwargs["statement_cache_size"] == 0
    assert kwargs["prepared_statement_cache_size"] == 0
    assert null_pool is True
