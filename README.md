# Backend — Aguajal Geoportal (Python)

REST API of the geoportal: curated catalog, projects, flights, KMZ/GeoTIFF layers
published in GeoServer, PDF plant-count report with a **preview before
confirming** and a **chat with semantic search (RAG) over the PDF**.

A **modular monolith** with domain-driven design. Messages are internationalized:
English by default and Spanish, chosen with the `Accept-Language` header.

## Technology

Python 3.11 · FastAPI · psycopg 3 · PostgreSQL 16 + PostGIS 3 + **pgvector** ·
Alembic · pdfplumber/pypdfium2 · pyproj · Pillow · shapely · defusedxml ·
Ollama (`gemma4:e2b` writes, `embeddinggemma` vectorizes) · pytest · import-linter.

## Structure

Bounded contexts at the package root, next to `shared`, each one split in
`domain → application → infrastructure → interfaces`:

```
src/geoportal/
├── shared/          value objects, exceptions, messages (i18n), figures, configuration,
│                    database, Ollama, middlewares, error handlers
├── catalog/         curated raster layers and their plots
├── analysis/        pixel query (GetFeatureInfo) and UTM conversion
├── uploads/         validation, KMZ → WorldImage, GeoTIFF inspection, publication
├── geoservices/     GeoServer REST client
├── territory/       department/province with packaged boundaries (no internet)
├── projects/        list, create
├── reports/         preview, confirmation, PDF extraction, flights, consistency,
│                    summary and narrative, project deletion
├── knowledge/       RAG: fragments, embeddings (pgvector), retrieval and SSE chat
├── container.py     composition root (which adapter implements each port)
└── main.py          FastAPI application
```

Inside a context:

| Layer | Contents |
|---|---|
| `domain/model/` | `aggregates.py`, `entities.py`, `value_objects.py` |
| `domain/` | `exceptions.py`, `repositories.py` (ports), `services.py` |
| `application/` | `command_services.py`, `query_services.py`, `outbound_services.py` (ports) |
| `infrastructure/` | `persistence/repositories.py` and one folder per technology (`geoserver/`, `kmz/`, `llm/`…) |
| `interfaces/rest/` | `<resource>_controller.py`, `resources.py` (requests), `transform.py` (assemblers) |

Naming: modules and functions in `snake_case`, classes in `PascalCase`, constants
in `UPPER_CASE`; tables in plural `snake_case` (`projects`, `flights`,
`uploads`, `rag.reports`…); JSON in `camelCase`.

**The layering rule is checked**, it is not a convention:

```powershell
.\.venv\Scripts\lint-imports      # 3 contracts: domain and application without frameworks; ordered layers
```

## Internationalization

- The domain never writes sentences: it raises exceptions and returns warnings as
  a `Message` (a code and its parameters).
- `shared/infrastructure/i18n/messages.properties` (English) and
  `messages_es.properties` (Spanish) hold the texts, as a Spring `MessageSource`.
- `LanguageMiddleware` reads `Accept-Language` and answers `Content-Language`;
  the controllers write every `Message` in that language.
- The chat answers in the language of the request. The index fragments are
  written in the language of the reports (Spanish), like the PDF itself.

## File storage

The backend **keeps no files of its own**:

| File | Where it is stored |
|---|---|
| PDF report | Folder `APP_REPORTS_DIRECTORY`, outside the backend (in development, `C:\Users\nvelarde\Downloads\reports`), as `{project}/{uuid}.pdf`. `rag.reports.file_path` stores the path **relative** to that folder, so it can be moved |
| KMZ / TIFF / GeoTIFF layers | **Only in GeoServer** (workspace `uploads`). The backend uses a temporary copy in `%TEMP%` while it validates, converts and publishes, and deletes it at the end, with or without success |
| Extracted data, metadata and vectors | Database `pao-db` |

Deleting a project removes everything that belongs to it: its layers in GeoServer
(publication and files), its rows (flights, reports, fragments, chat) and its PDFs.

## PDF flow

```
Choose PDF ──► POST /reports/previews        (waiting area; registers NOTHING)
                 │  the server reads the whole PDF: flight, figures, warnings, pages
                 ▼
Preview ─────► GET  .../previews/{token}/pages/{n}   (PNG of every page)
                 │
       ┌─────────┴──────────┐
   Discard               Confirm ──► POST .../previews/{token}/confirm
  (deleted)                 │   creates the flight if needed, archives the previous report
                            ▼
                  deterministic extraction (rag.*) ──► semantic indexing (rag.fragments)
                            ▼
                  chatAvailable = true  ──► POST /flights/{f}/chat (SSE)
```

A PDF without the report template is rejected in the preview and not kept. An
unconfirmed preview expires (`APP_REPORTS_PREVIEW_MINUTES`). The chat answers
**409** until the PDF is extracted **and** indexed.

## Semantic search (RAG)

- **Fragments** (`knowledge/domain/services.py`): besides the text of every page
  (without the table rows, which confuse the search), structured fragments are
  written from the deterministic parser: flight card, every summary figure with
  its label and unit, one row per image, the declared files and statistics of the
  table **labelled as computed by the system**. A corrupted value of the PDF is
  indexed as unreadable, with its original text, and never rebuilt.
- **Retrieval**: pgvector with an HNSW index and cosine distance, **always
  filtered by flight**. If no fragment passes the threshold
  (`APP_RAG_MAX_DISTANCE`), the answer is that the information is not in the
  report, without calling the model.
- **Generation**: `gemma4:e2b` writes only with the fragments and cites them
  (`[F1]`, `[F2]`…), token by token over SSE.
- **Verification**: every figure of the answer must be in the retrieved
  fragments (in Spanish or English notation). If the model invents one (or gets
  vague, or does not answer), the answer is discarded and the literal passages of
  the PDF are delivered. The `result` event says so (`verified`, `fallbackReason`).

After changing the fragments or the embedding model:
`.\.venv\Scripts\python.exe scripts\reindex.py`.

## Getting started

### 1. Database (Docker)

```powershell
cd C:\PROJECTS\pao\backend
copy .env.example .env          # fill in the passwords
docker compose -f docker-compose.dev.yml up -d --build
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Container `pao-db` (PostgreSQL 16 + pgvector + PostGIS), port **5435**.

> **`name: pao` in the compose file is mandatory.** Without it, Compose takes the
> folder name (`backend`), the same as the Java project's, and bringing it up
> **would recreate the `aguajales-db-dev` container**.

### 2. Python dependencies

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

**Machines with Windows Application Control (WDAC / Smart App Control).** It
blocks DLLs without reputation of some packages:

| Package | Problem | Solution |
|---|---|---|
| `rasterio` (GDAL) | blocked DLL | Not used: `uploads/infrastructure/geotiff/header_inspector.py` reads the TIFF header/GeoKeys in pure Python and reprojects with pyproj |
| `psycopg-binary` | blocked DLL | Uninstall it; psycopg uses its pure implementation with the `libpq.dll` of the installed PostgreSQL (signed). `geoportal/__init__.py` finds it; or set `APP_LIBPQ_DIR` |
| `sqlalchemy` (Alembic only) | blocked Cython extension | `set DISABLE_SQLALCHEMY_CEXT=1` and `pip install --no-binary sqlalchemy --force-reinstall sqlalchemy` |
| `charset-normalizer` 3.5.2 | blocked DLL | Pin `charset-normalizer==3.5.1` |

None of this applies on Linux/Docker.

### 3. GeoServer

Workspaces `inictel` (curated catalog) and `uploads`, and the least privilege
user `uploads_publisher` (role `UPLOADS`):

```bash
set -a; . ./.env; set +a
GEOSERVER_PASSWORD="$APP_GEOSERVER_PASSWORD" UPLOADS_PASSWORD="$APP_UPLOAD_GEOSERVER_PASSWORD" \
  ./scripts/geoserver-init.sh
```

In the `docker.osgeo.org/geoserver` image the administration role is
`ROLE_ADMINISTRATOR`, and `security/rest.properties` (in `/opt/geoserver_data`)
**is only read at startup** (`docker restart geoserver` after editing it):

```properties
/rest/workspaces/uploads/coveragestores/**;GET,POST,PUT,DELETE=UPLOADS,ROLE_ADMINISTRATOR
/**;GET,HEAD,OPTIONS=ROLE_ADMINISTRATOR
/**;POST,DELETE,PUT=ROLE_ADMINISTRATOR
```

### 4. Ollama

```powershell
docker exec ollama ollama pull gemma4:e2b
docker exec ollama ollama pull embeddinggemma
```

### 5. Run

```powershell
.\.venv\Scripts\python.exe -m uvicorn geoportal.main:app --port 8000 --app-dir src
```

| Resource | URL |
|---|---|
| API | `http://localhost:8000/api/v1/projects` |
| OpenAPI | `http://localhost:8000/docs` |
| Health | `/health` · `/actuator/health/liveness` · `/actuator/health/readiness` |

Frontend: `cd C:\PROJECTS\pao\frontend` · `npm start` → `http://localhost:4200`
(the proxy forwards `/api` to 8000 and `/geoserver` to 8080).

Order: database, GeoServer and Ollama → backend → frontend.

## API (`/api/v1`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/layers` · `/layers/{slug}` | Curated catalog and card |
| GET | `/layers/{slug}/pixel?lon=&lat=` | Band values (catalog and `upload-…` layers) |
| GET · POST | `/projects` | List · create |
| DELETE | `/projects/{p}` | Delete it and everything in it |
| POST | `/projects/{p}/reports/previews` | **PDF preview** (multipart `report`) |
| GET · DELETE | `/projects/{p}/reports/previews/{token}` | Query · discard |
| GET | `/projects/{p}/reports/previews/{token}/pages/{n}` | Page as PNG |
| POST | `/projects/{p}/reports/previews/{token}/confirm` | **Confirm** |
| POST | `/projects/{p}/uploads` | Layer (and/or PDF without preview): `layer`, `report`, `type` |
| GET | `/projects/{p}/layers` · `/summary` · `/summary/narrative` | Layers, card and verified prose |
| GET | `/projects/{p}/flights` | Flights, report and index status, `chatAvailable` |
| POST | `/projects/{p}/flights/{f}/report` | Replace the PDF of a flight (`flightCode`, `file`) |
| GET | `/projects/{p}/flights/{f}/report/status` | Status, warnings, index and reason if there is no chat |
| GET | `/projects/{p}/flights/{f}/report/pages/{n}` | Page of the confirmed PDF (chat citations) |
| GET | `/projects/{p}/flights/{f}/image-results.geojson` · `/summary` · `/validation` | Points, figures, consistency |
| PUT | `/projects/{p}/flights/{f}/layers/{slug}` | Link a layer to the flight |
| POST | `/projects/{p}/flights/{f}/chat` | SSE chat: `session`, `sources`, `token`, `result`, `done`, `error` |

Error contract: `{timestamp, status, error, message, details[]}`, with `message`
in the language of the request.

## Security

Headers and CSP on every response · CORS with an explicit list · per-IP quota
(120/min) and upload quota and slots · body cap with a readable 413 · file
signature by bytes, not by name · KMZ against Zip Slip, decompression bombs and
XXE · GeoTIFF read only by its header (a declared bomb is not decompressed) · no
SSRF (clients without redirects, remote `<href>` rejected) · isolation between
projects (a foreign flight = 404) · least privilege GeoServer credential · 5xx
errors without internal detail.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest      # 199 tests
.\.venv\Scripts\lint-imports              # architecture rules
```

| File | What it covers |
|---|---|
| `test_numbers`, `test_parser_fixture`, `test_template`, `test_rows`, `test_consistency`, `test_generalization` | The parser, against the real PDF and synthetic PDFs |
| `test_domain.py` | Value objects, figures, upload policy, UTM against PROJ, consistency, chat availability, political division |
| `test_i18n.py` | Language negotiation, catalog parity, translation, Spanish conjunctions, number formats |
| `test_geospatial_files.py` | Built GeoTIFFs (UTM, no CRS, index, user CRS, declared bomb) and KMZs (mosaic, Zip Slip, XXE, remote href, bomb, rotation) |
| `test_knowledge.py` | Cutting of the real PDF and chat with doubles: no context, verified, invented figure, model down, English answer |
| `test_api.py` | End to end over an isolated `pao_test` database (real PostGIS + pgvector; GeoServer and Ollama doubled), in both languages |

`test_api.py` is skipped if PostgreSQL is not available.
