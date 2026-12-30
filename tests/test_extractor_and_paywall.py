from __future__ import annotations

from app.scraper.anti_bot import is_captcha_response
from app.scraper.extractor import extract_article_from_html


def test_detects_sgcaptcha_and_cloudflare_without_bypassing() -> None:
    sg_html = '<html><head><meta http-equiv="refresh" content="0;/.well-known/sgcaptcha/?r=%2Ffeed%2F"></head></html>'
    assert is_captcha_response(202, sg_html) is True

    cf_html = "<html><title>Just a moment...</title><body>cf-challenge-running</body></html>"
    assert is_captcha_response(403, cf_html) is True
    assert is_captcha_response(200, "<html><body><h1>Ok</h1></body></html>", {"cf-mitigated": "challenge"}) is True
    assert is_captcha_response(200, "<html><body><article><p>Noticia abierta sobre Vaca Muerta.</p></article></body></html>") is False


def test_discards_paywalled_jsonld_article() -> None:
    html = """
    <html>
      <head>
        <script type="application/ld+json">
          {"@type": "NewsArticle", "headline": "Nota paga", "isAccessibleForFree": false}
        </script>
      </head>
      <body><article><p>Inicio de nota bloqueada para suscriptores con poco texto.</p></article></body>
    </html>
    """
    extracted = extract_article_from_html(html, "https://www.lanacion.com.ar/economia/nota-paga")
    assert extracted.is_paywalled is True
    assert extracted.paywall_reason == "jsonld_not_accessible_for_free"


def test_extracts_clean_open_article_and_filters_boilerplate() -> None:
    long_p1 = (
        "Los frentes de trabajo del nuevo gasoducto de Vaca Muerta avanzan en Río Negro con una "
        "inversión millonaria orientada a ampliar la capacidad de exportación de gas natural y GNL "
        "durante el próximo año energético en la Argentina."
    )
    long_p2 = (
        "Las compañías operadoras destacaron que la obra permitirá incrementar el volumen despachado "
        "hacia los puertos del Atlántico y fortalecer la balanza energética nacional con más divisas."
    )
    long_p3 = (
        "Según fuentes oficiales de la Secretaría de Energía, las etapas restantes de soldadura y "
        "pruebas hidráulicas finalizarán antes del inicio de la temporada invernal."
    )
    html = f"""
    <html>
      <head>
        <title>Gasoducto Vaca Muerta</title>
        <meta property="og:image" content="https://example.com/images/gasoducto.jpg" />
        <script type="application/ld+json">
          {{
            "@type": "NewsArticle",
            "headline": "Avanza el gasoducto de Vaca Muerta hacia Río Negro",
            "description": "La obra ampliará la capacidad de exportación de gas natural.",
            "author": {{"@type": "Person", "name": "Redacción Energía"}},
            "datePublished": "2026-12-29T12:00:00Z",
            "isAccessibleForFree": true
          }}
        </script>
      </head>
      <body>
        <nav>Menu inicio contacto</nav>
        <article class="article-body">
          <p>You are using an outdated browser. Please upgrade your browser to improve your experience.</p>
          <p>{long_p1}</p>
          <p>{long_p2}</p>
          <p>{long_p3}</p>
          <img src="/uploads/obra.jpg" alt="Obra" />
          <p>Seguinos en Google News para más noticias.</p>
        </article>
      </body>
    </html>
    """
    extracted = extract_article_from_html(html, "https://mase.lmneuquen.com/gas/gasoducto-n123")
    assert extracted.is_paywalled is False
    assert extracted.title == "Avanza el gasoducto de Vaca Muerta hacia Río Negro"
    assert extracted.author == "Redacción Energía"
    assert "outdated browser" not in extracted.content_text.lower()
    assert "Seguinos en Google News" not in extracted.content_text
    assert "gasoducto de Vaca Muerta" in extracted.content_text
    assert extracted.main_image_url == "https://example.com/images/gasoducto.jpg"
    assert "https://mase.lmneuquen.com/uploads/obra.jpg" in extracted.images


def test_boletin_oficial_strips_inline_style_noise() -> None:
    html = """
    <html>
      <body>
        <div id="cuerpoDetalleAviso">
          <style>table tr td {border: 1px solid grey; padding: 5px;}</style>
          <p>MINISTERIO DE ECONOMÍA - SECRETARÍA DE ENERGÍA. Resolución 999/2026.</p>
          <p>Establécese la actualización de los precios de referencia de los biocombustibles y del gas natural para generación eléctrica en el Mercado Eléctrico Mayorista administrado por CAMMESA.</p>
          <p>Comuníquese, publíquese, dese a la Dirección Nacional del Registro Oficial y archívese.</p>
        </div>
      </body>
    </html>
    """
    extracted = extract_article_from_html(
        html,
        "https://www.boletinoficial.gob.ar/detalleAviso/primera/12345/20261229",
        is_boletin=True,
        fallback_title="Resolución 999/2026 - Secretaría de Energía",
    )
    assert extracted.is_paywalled is False
    assert "border: 1px solid grey" not in extracted.content_text
    assert "biocombustibles" in extracted.content_text
