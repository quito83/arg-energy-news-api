# Argentina Energy News API (`arg-energy-news-api`)

API REST construida con **Python + FastAPI** para scrapear, limpiar, deduplicar, clasificar y servir noticias de **texto completo abierto** sobre energía en Argentina, lista para desplegar en **Vercel** con **PostgreSQL** (Neon / Vercel Postgres / Supabase) y **SQLite** en desarrollo local.

---

## Características principales

- **16 fuentes directas iniciales** (gestionables dinámicamente desde la API de administración — activar/desactivar o agregar nuevos feeds):
  - **Portales especializados (6):** EconoJournal, Más Energía (LM Neuquén), Mejor Energía, Energía Estratégica (con filtro Argentina), Revista Petroquímica, Surtidores.
  - **Diarios nacionales (5):** Infobae, Ámbito (energía), El Cronista, La Nación, Clarín.
  - **Fuentes oficiales y organismos (5):** Secretaría de Energía, Boletín Oficial (Primera Sección filtrada por energía), ENRE, ENARGAS / ENReGE, CAMMESA.
  - *Excluidos explícitamente:* Runrún Energético y Google News RSS.
- **Extracción de texto completo y metadatos limpios:** título, bajada, `content_text`, `content_html` sanitizado, autor, fecha de publicación, fecha de scraping, URL original y canónica, imagen destacada y lista de imágenes originales, categoría, tags, cantidad de palabras y tiempo estimado de lectura.
- **Filtro estricto de paywall:** descarta automáticamente toda nota cerrada por muro de pago (`isAccessibleForFree: false` en JSON-LD, selectores/textos de suscripción o cuerpo insuficiente). Solo guarda notas de texto completo abierto y accesible.
- **Respeto anti-bot / CAPTCHA:** nunca intenta saltear ni resolver CAPTCHAs. Si una fuente presenta un desafío anti-bot, se aborta limpiamente y se registra con estado `blocked_by_captcha` sin frenar el resto de las fuentes.
- **Deduplicación doble:** URL canónica normalizada (`SHA-256` único en DB) + similitud de título normalizado (`>= 0.88` contra los últimos 7 días).
- **5 categorías fijas:**
  - `petroleo-y-gas` — Petróleo y Gas / Vaca Muerta / GNL
  - `electricidad` — Electricidad (Generación, Transporte, Distribución, CAMMESA)
  - `renovables` — Energías Renovables y Transición (Solar, Eólica, Hidrógeno, Biocombustibles)
  - `mineria-y-litio` — Minería Energética y Litio
  - `empresas-y-mercados` — Empresas, Inversiones y Mercados *(también categoría por defecto para notas energéticas generales)*
- **Publicación automática + moderación:** las notas se publican automáticamente al scrapearse (`is_published=true`, `is_hidden=false`). Desde `/api/v1/admin/*` podés editar cualquier campo, ocultar/mostrar o borrar notas. Las ediciones manuales marcan `is_edited=true` y nunca son sobrescritas por futuros scrapings.
- **Seguridad con API Keys separadas:**
  - Lectura (`/api/v1/articles`, `/categories`, `/sources`, `/stats`): requiere `READ_API_KEY` (o `ADMIN_API_KEY`).
  - Administración (`/api/v1/admin/*`): requiere `ADMIN_API_KEY`.
  - Cron (`/api/v1/cron/scrape`): requiere `Authorization: Bearer <CRON_SECRET>` (estándar de Vercel Cron) o `ADMIN_API_KEY`.
- **Lista para Vercel Hobby:** `vercel.json` configura el Cron diario a las **`10:00 UTC` (`07:00 AM` hora Argentina)** y el motor ejecuta las fuentes en paralelo con timeouts acotados y un presupuesto global de `50s` para entrar siempre en el límite de `60s`.

---

## Variables de entorno

Copiá `.env.example` a `.env` para desarrollo local, o definí estas variables en **Vercel → Project Settings → Environment Variables**:

| Variable | Descripción |
| :--- | :--- |
| `DATABASE_URL` | Connection string de PostgreSQL (ej: Neon / Vercel Postgres / Supabase: `postgresql://user:pass@host/db?sslmode=require`). Si queda vacía en local usa SQLite (`arg_energy_news.db`). |
| `READ_API_KEY` | Clave secreta para consumir los endpoints de lectura desde tu sitio de noticias (SSR/backend). |
| `ADMIN_API_KEY` | Clave secreta para edición, moderación, gestión de fuentes y scraping manual. |
| `CRON_SECRET` | Secret que envía Vercel Cron automáticamente en `Authorization: Bearer <CRON_SECRET>`. |
| `CORS_ORIGINS` | Orígenes permitidos separados por coma (ej: `https://tusitio.com,http://localhost:3000`). |
| `SCRAPE_TIME_BUDGET_SECONDS` | Presupuesto máximo de una corrida de scraping (default `50`). |
| `SCRAPE_HTTP_TIMEOUT_SECONDS` | Timeout HTTP por petición (default `8`). |
| `SCRAPE_MAX_CONCURRENCY` | Cantidad máxima de fuentes scrapeadas en paralelo (default `6`). |
| `SCRAPE_MAX_ARTICLES_PER_SOURCE` | Tope de notas nuevas por fuente en cada corrida (default `5`). |

> **Nota sobre PostgreSQL en Vercel:** `app/database.py` normaliza automáticamente `postgres://` / `postgresql://` a `postgresql+asyncpg://`, remueve parámetros incompatibles con `asyncpg` (`sslmode`, `channel_binding`, `pgbouncer`) mapeando SSL a `connect_args["ssl"] = "require"`, desactiva caché de prepared statements (compatible con Transaction Pooler de Supabase/Neon) y usa `NullPool` en serverless.

---

## Endpoints principales

Documentación interactiva disponible en `/docs` (Swagger UI).

### Sistema (sin autenticación)
- `GET /` — Información básica del servicio y cantidad de fuentes activas.
- `GET /api/v1/health` — Estado de la API y conexión a la base de datos.

### Lectura (`X-API-Key: <READ_API_KEY>` o `Authorization: Bearer <READ_API_KEY>`)
- `GET /api/v1/articles` — Listado paginado de noticias publicadas y visibles.
  - Filtros: `page`, `page_size` (máx. 100), `category`, `source`, `source_type`, `tag`, `q`, `date_from`, `date_to`, `include_content` (`true`/`false` para listados livianos de portada).
- `GET /api/v1/articles/{id_or_slug}` — Detalle completo de una noticia por ID o `slug`.
- `GET /api/v1/categories` — Las 5 categorías con conteo de noticias publicadas.
- `GET /api/v1/sources` — Fuentes activas con conteo de noticias y última fecha de scraping.
- `GET /api/v1/stats` — Resumen general de noticias, categorías y fuentes.

### Administración (`X-API-Key: <ADMIN_API_KEY>` o `Authorization: Bearer <ADMIN_API_KEY>`)
- `GET /api/v1/admin/articles` — Listado incluyendo notas ocultas, despublicadas y editadas.
- `GET /api/v1/admin/articles/{article_id}` — Detalle completo sin filtro de visibilidad.
- `PATCH /api/v1/admin/articles/{article_id}` — Editar campos (marca `is_edited=true`).
- `POST /api/v1/admin/articles/{article_id}/hide` — Ocultar una noticia del sitio público.
- `POST /api/v1/admin/articles/{article_id}/unhide` — Volver a mostrar una noticia.
- `DELETE /api/v1/admin/articles/{article_id}` — Eliminar definitivamente.
- `GET /api/v1/admin/sources` — Listar todas las fuentes (activas e inactivas) con estado y último error.
- `POST /api/v1/admin/sources` — Agregar una nueva fuente/feed (valida URL pública HTTP/HTTPS y bloquea IPs privadas).
- `PATCH /api/v1/admin/sources/{source_id}` — Activar/desactivar (`is_active`) o actualizar feed/filtros.
- `DELETE /api/v1/admin/sources/{source_id}` — Borrar una fuente sin notas asociadas.
- `POST /api/v1/admin/scrape` — Disparar scraping manual (opcional: `?source_slug=econojournal&max_per_source=5`).
- `GET /api/v1/admin/scrape-runs` — Historial de ejecuciones de scraping y métricas por fuente.

### Cron (`Authorization: Bearer <CRON_SECRET>` o `ADMIN_API_KEY`)
- `GET /api/v1/cron/scrape` — Ejecutado automáticamente todos los días a las `07:00 AM ART` (`0 10 * * *` UTC) por Vercel Cron.

---

## Ejemplos de uso (`curl`)

```bash
# 1. Listar últimas noticias de Vaca Muerta / Petróleo y Gas (sin cuerpo para cards de portada)
curl -H "X-API-Key: $READ_API_KEY" \
  "https://tu-api.vercel.app/api/v1/articles?category=petroleo-y-gas&include_content=false&page_size=10"

# 2. Buscar noticias por texto
curl -H "X-API-Key: $READ_API_KEY" \
  "https://tu-api.vercel.app/api/v1/articles?q=RIGI"

# 3. Disparar scraping manual de una sola fuente
curl -X POST -H "X-API-Key: $ADMIN_API_KEY" \
  "https://tu-api.vercel.app/api/v1/admin/scrape?source_slug=econojournal&max_per_source=5"

# 4. Ocultar una noticia
curl -X POST -H "X-API-Key: $ADMIN_API_KEY" \
  "https://tu-api.vercel.app/api/v1/admin/articles/12/hide"

# 5. Desactivar una fuente
curl -X PATCH -H "X-API-Key: $ADMIN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"is_active": false}' \
  "https://tu-api.vercel.app/api/v1/admin/sources/3"
```

---

## Ejecutar localmente

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pytest pytest-asyncio
cp .env.example .env
uvicorn app.main:app --reload
```

Correr los tests:

```bash
pytest -v
```

---

## Despliegue en Vercel

1. Importá el repositorio `quito83/arg-energy-news-api` en [Vercel](https://vercel.com/new).
2. Conectá una base PostgreSQL gratuita desde **Storage** (Neon / Supabase) o pegá tu `DATABASE_URL`.
3. Configurá `READ_API_KEY`, `ADMIN_API_KEY`, `CRON_SECRET` y `CORS_ORIGINS`.
4. Desplegá. Las tablas y las 16 fuentes iniciales se crean y seedean automáticamente en el primer request, y el Cron nativo de Vercel ejecutará `/api/v1/cron/scrape` todos los días a las **07:00 AM (Argentina)**.
