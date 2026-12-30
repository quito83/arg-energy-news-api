from __future__ import annotations

import re
import unicodedata

# Exact 5 categories confirmed by the user.
CATEGORIES: dict[str, str] = {
    "petroleo-y-gas": "Petróleo y Gas / Vaca Muerta / GNL",
    "electricidad": "Electricidad (Generación, Transporte, Distribución, CAMMESA)",
    "renovables": "Energías Renovables y Transición (Solar, Eólica, Hidrógeno, Biocombustibles)",
    "mineria-y-litio": "Minería Energética y Litio",
    "empresas-y-mercados": "Empresas, Inversiones y Mercados",
}

DEFAULT_CATEGORY_SLUG = "empresas-y-mercados"


def _fold(text: str) -> str:
    """Lowercase and strip accents for resilient Spanish keyword matching."""
    normalized = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped.lower()).strip()


def _keyword_score(folded_text: str, keywords: dict[str, int]) -> int:
    score = 0
    for kw, weight in keywords.items():
        if re.search(rf"\b{re.escape(kw)}\b", folded_text):
            score += weight
    return score


CATEGORY_KEYWORDS: dict[str, dict[str, int]] = {
    "petroleo-y-gas": {
        "vaca muerta": 4,
        "petroleo": 3,
        "petrolera": 3,
        "petrolero": 3,
        "petroleras": 3,
        "gas natural": 3,
        "gnl": 4,
        "gasoducto": 4,
        "oleoducto": 4,
        "hidrocarburos": 3,
        "shale oil": 4,
        "shale gas": 4,
        "shale": 2,
        "barriles": 3,
        "ypf": 2,
        "oldelval": 4,
        "tgs": 2,
        "tgn": 2,
        "enargas": 2,
        "metrogas": 3,
        "camuzzi": 3,
        "naturgy": 2,
        "brent": 3,
        "crudo": 3,
        "nafta": 2,
        "gasoil": 2,
        "gnc": 3,
        "combustibles": 2,
        "refineria": 3,
        "fractura": 2,
        "fracking": 3,
        "pozo": 2,
        "estaciones de servicio": 3,
        "shell": 2,
        "axion": 2,
        "vista energy": 3,
        "tecpetrol": 3,
        "pan american energy": 3,
        "pae": 2,
        "pluspetrol": 3,
        "enarsa": 2,
        "southern energy": 3,
        "cuenca neuquina": 4,
        "anielo": 3,
        "sierra grande": 2,
        "punta colorada": 3,
    },
    "electricidad": {
        "electricidad": 4,
        "electrica": 3,
        "electrico": 3,
        "electricas": 3,
        "cammesa": 4,
        "enre": 4,
        "enrege": 3,
        "edenor": 4,
        "edesur": 4,
        "edelap": 4,
        "edea": 3,
        "eden": 2,
        "transener": 4,
        "sadi": 4,
        "alta tension": 3,
        "transporte electrico": 4,
        "distribucion electrica": 4,
        "generacion electrica": 4,
        "centrales termoelectricas": 4,
        "termoelectrica": 3,
        "hidroelectrica": 3,
        "represa": 2,
        "yacyreta": 3,
        "salto grande": 3,
        "atucha": 3,
        "nuclear": 2,
        "nucleoelectrica": 3,
        "apagon": 3,
        "corte de luz": 3,
        "sin luz": 3,
        "subestacion": 3,
        "transformador": 2,
        "demanda electrica": 4,
        "potencia firme": 4,
        "central puerto": 3,
        "almagba": 4,
        "baterias": 2,
        "bess": 3,
        "almacenamiento": 2,
        "mw": 2,
        "gw": 2,
        "mwh": 3,
        "gwh": 3,
        "mem": 2,
    },
    "renovables": {
        "renovable": 4,
        "renovables": 4,
        "energia solar": 4,
        "parque solar": 4,
        "fotovoltaica": 4,
        "fotovoltaico": 4,
        "energia eolica": 4,
        "parque eolico": 4,
        "eolica": 3,
        "eolico": 3,
        "aerogenerador": 4,
        "hidrogeno verde": 4,
        "hidrogeno": 3,
        "biocombustibles": 4,
        "biocombustible": 4,
        "biodiesel": 4,
        "bioetanol": 4,
        "biogas": 4,
        "biomasa": 4,
        "transicion energetica": 4,
        "descarbonizacion": 3,
        "genneia": 3,
        "ypf luz": 3,
        "mater": 2,
        "ppa": 3,
        "eficiencia energetica": 3,
        "paneles solares": 3,
    },
    "mineria-y-litio": {
        "litio": 5,
        "salar": 4,
        "salares": 4,
        "carbonato de litio": 5,
        "hidroxido de litio": 5,
        "mineria energetica": 5,
        "mineria": 3,
        "minero": 3,
        "minera": 3,
        "cobre": 3,
        "uranio": 4,
        "minerales criticos": 5,
        "rio tinto": 3,
        "arcadium": 4,
        "posco": 3,
        "ganfeng": 4,
        "exar": 3,
        "allkem": 3,
        "proyecto minero": 3,
        "triangulo del litio": 5,
        "josemaria": 3,
        "vicuna": 2,
    },
    "empresas-y-mercados": {
        "rigi": 3,
        "inversiones": 2,
        "inversion": 2,
        "tarifas": 2,
        "subsidios": 2,
        "licitacion": 2,
        "privatizacion": 2,
        "pampa energia": 3,
        "bono": 1,
        "acciones": 1,
        "balanza energetica": 4,
        "superavit energetico": 4,
        "exportaciones energeticas": 4,
        "energia": 1,
        "secretaria de energia": 3,
    },
}

# Explicit high-precision Argentine energy keywords used for filtering
# general economy feeds (Infobae, Cronista, La Nación, Clarín) and Boletín Oficial.
ENERGY_RELEVANCE_TERMS: tuple[str, ...] = (
    "vaca muerta",
    "petroleo",
    "petrolera",
    "petrolero",
    "petroleras",
    "gas natural",
    "gnl",
    "gasoducto",
    "oleoducto",
    "hidrocarburos",
    "shale",
    "barriles de petroleo",
    "barriles diarios",
    "ypf",
    "oldelval",
    "cammesa",
    "enre",
    "enargas",
    "enrege",
    "edenor",
    "edesur",
    "edelap",
    "transener",
    "metrogas",
    "camuzzi",
    "tgs",
    "tgn",
    "electricidad",
    "energia electrica",
    "tarifa electrica",
    "tarifas de luz",
    "tarifas de gas",
    "tarifa de gas",
    "boleta de luz",
    "boleta de gas",
    "subsidios energeticos",
    "subsidio energetico",
    "secretaria de energia",
    "balanza energetica",
    "superavit energetico",
    "transicion energetica",
    "sector energetico",
    "matriz energetica",
    "energia renovable",
    "energias renovables",
    "parque eolico",
    "parque solar",
    "energia solar",
    "energia eolica",
    "fotovoltaica",
    "fotovoltaico",
    "hidrogeno verde",
    "biocombustibles",
    "biocombustible",
    "biodiesel",
    "bioetanol",
    "central nuclear",
    "energia nuclear",
    "nucleoelectrica",
    "atucha",
    "termoelectrica",
    "hidroelectrica",
    "yacyreta",
    "salto grande",
    "litio",
    "carbonato de litio",
    "minerales criticos",
    "mineria energetica",
    "uranio",
    "nafta",
    "gasoil",
    "combustibles",
    "estaciones de servicio",
    "gnc",
    "refineria",
    "pampa energia",
    "vista energy",
    "pan american energy",
    "tecpetrol",
    "pluspetrol",
    "genneia",
    "ypf luz",
    "central puerto",
    "almagba",
    "corte de luz",
    "apagon",
    "sin luz",
    "capacidad de transporte de energia",
    "sadi",
    "enarsa",
    "precio del barril",
    "brent",
)

# Negative phrases that cause false positives if matched carelessly
NEGATIVE_ENERGY_PATHS: tuple[str, ...] = (
    "/deportes/",
    "/espectaculos/",
    "/sociedad/",
    "/policiales/",
    "/horoscopo/",
    "/economia/campo/",
)

ARGENTINA_TERMS: tuple[str, ...] = (
    "argentina",
    "argentino",
    "argentinos",
    "argentinas",
    "buenos aires",
    "caba",
    "neuquen",
    "vaca muerta",
    "rio negro",
    "chubut",
    "santa cruz",
    "mendoza",
    "san juan",
    "salta",
    "jujuy",
    "catamarca",
    "cordoba",
    "santa fe",
    "tucuman",
    "entre rios",
    "la pampa",
    "tierra del fuego",
    "patagonia",
    "cammesa",
    "enre",
    "enargas",
    "enrege",
    "ypf",
    "enarsa",
    "secretaria de energia",
    "rigi",
    "pampa energia",
    "genneia",
    "edenor",
    "edesur",
    "oldelval",
    "almagba",
)

TAG_PATTERNS: dict[str, str] = {
    "vaca-muerta": "Vaca Muerta",
    "gnl": "GNL",
    "ypf": "YPF",
    "cammesa": "CAMMESA",
    "enre": "ENRE",
    "enargas": "ENARGAS",
    "enrege": "ENReGE",
    "rigi": "RIGI",
    "petroleo": "Petróleo",
    "gas": "Gas",
    "electricidad": "Electricidad",
    "renovables": "Renovables",
    "solar": "Solar",
    "eolica": "Eólica",
    "hidrogeno": "Hidrógeno",
    "biocombustibles": "Biocombustibles",
    "litio": "Litio",
    "mineria": "Minería",
    "nuclear": "Nuclear",
    "tarifas": "Tarifas",
    "subsidios": "Subsidios",
    "gasoducto": "Gasoducto",
    "oleoducto": "Oleoducto",
    "baterias": "Baterías",
    "combustibles": "Combustibles",
    "neuquen": "Neuquén",
    "rio negro": "Río Negro",
    "mendoza": "Mendoza",
    "san juan": "San Juan",
    "salta": "Salta",
    "jujuy": "Jujuy",
    "catamarca": "Catamarca",
    "oldelval": "Oldelval",
    "edenor": "Edenor",
    "edesur": "Edesur",
    "pampa energia": "Pampa Energía",
    "genneia": "Genneia",
    "vista energy": "Vista Energy",
    "tecpetrol": "Tecpetrol",
    "ypf luz": "YPF Luz",
}


def is_energy_relevant(title: str, subtitle: str = "", body: str = "", url: str = "") -> bool:
    """Return True if the article is genuinely about energy."""
    lower_url = (url or "").lower()
    if any(path in lower_url for path in NEGATIVE_ENERGY_PATHS):
        # Still allow if title explicitly screams energy
        folded_title = _fold(title)
        return any(
            re.search(rf"\b{re.escape(term)}\b", folded_title) for term in ENERGY_RELEVANCE_TERMS
        )

    combined = _fold(f"{title} {subtitle} {body[:2000]}")
    if not combined:
        return False
    # Check URL path for /energia/
    if "/energia/" in lower_url:
        return True
    for term in ENERGY_RELEVANCE_TERMS:
        if re.search(rf"\b{re.escape(term)}\b", combined):
            return True
    return False


def is_argentina_relevant(title: str, subtitle: str = "", body: str = "", url: str = "") -> bool:
    """Return True if the article mentions/relates to Argentina (used for regional portals)."""
    combined = _fold(f"{title} {subtitle} {body[:2500]} {url}")
    if not combined:
        return False
    for term in ARGENTINA_TERMS:
        if re.search(rf"\b{re.escape(term)}\b", combined):
            return True
    return False


def classify_category(
    title: str,
    subtitle: str = "",
    body: str = "",
    default_slug: str | None = None,
) -> tuple[str, str]:
    """Classify an article into one of the exact 5 user-confirmed categories.

    Falls back to ``empresas-y-mercados`` when none of the other 4 match.
    """
    folded_title = _fold(title)
    folded_sub = _fold(subtitle)
    folded_body = _fold(body[:3000])

    # Title matches weigh 3x, subtitle 2x, body 1x
    scores: dict[str, int] = {}
    for slug in ("petroleo-y-gas", "electricidad", "renovables", "mineria-y-litio"):
        kw = CATEGORY_KEYWORDS[slug]
        scores[slug] = (
            _keyword_score(folded_title, kw) * 3
            + _keyword_score(folded_sub, kw) * 2
            + _keyword_score(folded_body, kw)
        )

    best_slug = max(scores, key=lambda s: scores[s])
    if scores[best_slug] >= 4:
        return best_slug, CATEGORIES[best_slug]

    # Check if empresas-y-mercados explicitly matches or use fallback
    if default_slug and default_slug in CATEGORIES:
        return default_slug, CATEGORIES[default_slug]

    return DEFAULT_CATEGORY_SLUG, CATEGORIES[DEFAULT_CATEGORY_SLUG]


def extract_tags(title: str, subtitle: str = "", body: str = "", max_tags: int = 8) -> list[str]:
    """Extract clean normalized Spanish tags matched in title/subtitle/body."""
    folded = _fold(f"{title} {subtitle} {body[:2500]}")
    found: list[str] = []
    for key, label in TAG_PATTERNS.items():
        search_key = key.replace("-", " ")
        if re.search(rf"\b{re.escape(search_key)}\b", folded):
            if label not in found:
                found.append(label)
        if len(found) >= max_tags:
            break
    return found


def is_valid_category(slug: str) -> bool:
    return slug in CATEGORIES
