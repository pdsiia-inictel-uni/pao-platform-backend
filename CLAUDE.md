# Backend — Geoportal de Aguajales (INICTEL-UNI)

Documentación oficial del backend. Para la interfaz web, ver `../frontend/CLAUDE.md`.

## 1. Propósito

API REST del geoportal. Publica los resultados de los vuelos de dron sobre los
aguajales y los pone a disposición del público:

- capas vectoriales KML guardadas en PostGIS, como el inventario de palmeras de Telepalma;
- reporte PDF de cada vuelo, con vista previa antes de registrarlo;
- chat sobre el PDF con búsqueda semántica (RAG) y respuestas verificadas;
- cuentas de administrador y publicadores.

La lectura es pública; publicar requiere cuenta.

## 2. Tecnología

| Área | Herramientas |
|---|---|
| Lenguaje y API | Python 3.11, FastAPI, Uvicorn, Pydantic Settings |
| Base de datos | PostgreSQL 16 + PostGIS 3 + pgvector, psycopg 3, Alembic |
| Geoespacial | GeoServer (WMS, solo lectura), shapely, Pillow |
| PDF | pdfplumber, pypdfium2 |
| Lenguaje natural | Ollama: `gemma4:e2b` (respuestas) y `embeddinggemma` (vectores) |
| Seguridad | argon2-cffi, defusedxml |
| Calidad | pytest, import-linter |

## 3. Arquitectura

Monolito modular con diseño guiado por el dominio. Cada contexto vive en
`src/geoportal/<contexto>/` y se divide en cuatro capas:

```
domain → application → infrastructure → interfaces
```

| Contexto | Responsabilidad |
|---|---|
| `shared` | Value objects, excepciones, mensajes i18n, configuración, base de datos, Ollama, middlewares, manejo de errores |
| `identity` | Usuarios, sesiones, contraseñas, freno de intentos de ingreso |
| `projects` | Proyectos: crear, editar, publicar, eliminar, visibilidad por usuario |
| `catalog` | Capas raster curadas del catálogo institucional |
| `vectors` | Lectura segura de KML, almacenamiento en PostGIS, GeoJSON |
| `reports` | Vista previa, confirmación y extracción del PDF, vuelos, resumen del proyecto |
| `knowledge` | Fragmentos, embeddings, recuperación y chat por SSE |
| `analysis` | Consulta de píxel (GetFeatureInfo) y coordenadas UTM |
| `geoservices` | Cliente de lectura de GeoServer y su estado |
| `territory` | Departamento y provincia a partir de límites empaquetados (sin internet) |

`container.py` es la raíz de composición: el único lugar que decide qué adaptador
implementa cada puerto. `main.py` arma la aplicación FastAPI.

### Capas de un contexto

| Carpeta | Contenido |
|---|---|
| `domain/model/` | `aggregates.py`, `entities.py`, `value_objects.py` |
| `domain/` | `exceptions.py`, `repositories.py` (puertos), `services.py` |
| `application/` | `command_services.py`, `query_services.py`, `outbound_services.py` (puertos) |
| `infrastructure/` | `persistence/` y una carpeta por tecnología (`geoserver/`, `kmz/`, `llm/`…) |
| `interfaces/rest/` | `<recurso>_controller.py`, `resources.py` (peticiones), `transform.py` (respuestas) |

### Reglas verificadas

`lint-imports` hace cumplir tres contratos (configurados en `pyproject.toml`):

1. `domain` no importa frameworks ni librerías de infraestructura.
2. `application` tampoco.
3. Las capas solo dependen hacia adentro.

Un cambio que rompe un contrato no se acepta.

## 4. Convenciones

- **Nombres:** módulos y funciones en `snake_case`, clases en `PascalCase`, constantes
  en `UPPER_CASE`; tablas en plural `snake_case`; JSON en `camelCase`.
- **Textos:** el dominio nunca escribe frases. Lanza excepciones y devuelve avisos como
  `Message` (código y parámetros). Los textos están en
  `shared/infrastructure/i18n/messages.properties` (inglés) y `messages_es.properties`
  (español), con las mismas claves.
- **Idioma:** `LanguageMiddleware` lee `Accept-Language` (inglés por defecto, español
  disponible) y responde con `Content-Language`.
- **Comentarios:** breves, una línea, solo cuando explican el porqué.
- **Errores:** siempre con el contrato `{timestamp, status, error, message, details[]}`;
  los 5xx no exponen detalles internos.

## 5. Datos y almacenamiento

El backend no guarda archivos propios dentro del proyecto.

| Dato | Dónde |
|---|---|
| PDF del reporte | Carpeta `APP_REPORTS_DIRECTORY`, como `{proyecto}/{uuid}.pdf`. Uno que no se pudo procesar se borra al confirmar su reemplazo; las vistas previas sin confirmar esperan en `_previews/` y vencen solas. La base guarda la ruta **relativa**, así la carpeta se puede mover |
| Capas KML | Solo en PostGIS (`vector_layers`, `vector_features`) |
| Datos extraídos, vectores y chat | Base de datos (esquemas `public` y `rag`) |

Migraciones en `migrations/versions/`: `0001_initial_schema`, `0002_vector_layers`,
`0003_users`, `0004_one_kml_one_report`, `0005_drop_raster_uploads`. Eliminar un proyecto borra todo lo suyo: capa KML, filas,
fragmentos, chat y PDF.

## 6. Flujos principales

Cada proyecto admite **una sola capa KML y un solo reporte PDF**; un segundo archivo
responde 409, y dos índices únicos lo garantizan en la base. Única excepción: un PDF que
no se pudo procesar o indexar cede su lugar a otro. Para
corregir un archivo equivocado se elimina y se sube el correcto. GeoTIFF y KMZ no se
aceptan.

### Reporte PDF

```
Elegir PDF ──► POST /reports/previews            (no registra nada)
                 │  el servidor lee el PDF: vuelo, cifras, avisos, páginas
                 ▼
Vista previa ──► GET .../previews/{token}/pages/{n}
                 │
        ┌────────┴────────┐
   Descartar          Confirmar ──► POST .../previews/{token}/confirm
                          │  crea el vuelo si hace falta; 409 si ya hay un reporte válido
                          ▼
              extracción determinista ──► indexación semántica
                          ▼
              chat disponible ──► POST /flights/{f}/chat (SSE)
```

Se aceptan dos tipos de PDF; cualquier otro se rechaza en la vista previa:

| Reporte | Cómo se lee | `template_version` |
|---|---|---|
| Telepalma 0.8 o posterior (`informe_vuelo.pdf`) | El JSON adjunto `telepalma.json` (`parser/telepalma.py`); el texto de las páginas no se interpreta ni se indexa | `telepalma-1` |
| «Reporte de resultados — Aguajales» | El texto de las páginas, con la plantilla fija (`parser/template.py`) | `tpl-…` |

El JSON de Telepalma se valida completo (tipos, rangos, versión, sumas por especie, número
de fotos, páginas citadas): si algo falla no se registra nada y el mensaje dice qué. Si el
proyecto tiene también el `palmeras.kml`, se comparan las palmeras por especie y se avisa
cuando no coinciden, porque pueden ser de vuelos distintos. Las palmeras por foto nunca se
suman: las fotos se solapan.

El chat responde 409 hasta que el PDF esté extraído e indexado.

### Capas vectoriales (KML)

`POST /projects/{p}/uploads` con el campo `layer`. Solo se acepta KML: un GeoTIFF, un KMZ
o cualquier otro archivo responde 422 y dice qué subir. El servidor reconoce el KML por su elemento raíz `<kml>`, no por el
nombre del archivo.

| Se lee | Se ignora (con aviso) | Se rechaza |
|---|---|---|
| `Point`, `LineString`, `LinearRing`, `Polygon`, `MultiGeometry`, `gx:Track`; `name`, `description`, `ExtendedData` | `NetworkLink`, overlays, `Model`, placemarks sin geometría | DTD/entidades, XML inválido, raíz distinta de `<kml>`, coordenadas fuera de rango, más de `APP_VECTOR_MAX_*` |

Las coordenadas son WGS84; los anillos abiertos se cierran y los polígonos inválidos se
reparan, con aviso. `name` y `description` se guardan como texto plano.

El `palmeras.kml` de Telepalma (atributos `especie`, `nombre_cientifico`, `confianza`,
`diametro_copa_m`…) no necesita nada especial en el servidor: el frontend lo reconoce
por sus atributos.

### Chat sobre el reporte (RAG)

- **Fragmentos:** los estructurados que salen del parser (ficha del vuelo, cada cifra con
  su unidad, una fila por imagen) y, solo en el reporte de aguajales, el texto de cada página.
- **Recuperación:** pgvector con índice HNSW y distancia coseno, siempre filtrado por
  vuelo. Si nada supera `APP_RAG_MAX_DISTANCE`, responde que el dato no está en el
  reporte, sin llamar al modelo.
- **Generación:** `gemma4:e2b` escribe solo con los fragmentos y los cita (`[F1]`…).
- **Verificación:** cada cifra de la respuesta debe estar en los fragmentos. Si el
  modelo inventa una, se descarta la respuesta y se entregan los pasajes literales.

Tras cambiar los fragmentos o el modelo de embeddings:
`.\.venv\Scripts\python.exe scripts\reindex.py`.

## 7. Usuarios y permisos

| Rol | Puede |
|---|---|
| Visitante | Ver los proyectos publicados: mapa, capas, palmeras, reporte y chat |
| Publicador | Crear proyectos y subir KML y PDF a los suyos; editarlos, publicarlos y eliminarlos |
| Administrador (uno solo) | Todo, en todos los proyectos; crear publicadores, restablecer sus contraseñas, eliminarlos |

- Los proyectos nacen como borrador (`DRAFT`), visibles solo para su dueño y el
  administrador. Un borrador ajeno responde 404.
- Las cuentas las crea el administrador. La contraseña temporal tiene 8 caracteres
  (minúsculas y números, sin caracteres que se confunden) y se cambia al primer ingreso.
- El administrador se crea en el primer arranque con `APP_ADMIN_*`. La base impide que
  haya un segundo administrador o que se elimine el único.
- Eliminar un publicador elimina por completo todos sus proyectos.
- Contraseñas con Argon2id, mínimo 6 caracteres. Sesión en cookie `HttpOnly`,
  `SameSite=Lax`, limitada a `/api`; solo se guarda su SHA-256.
- Un cambio (POST/PUT/DELETE) desde un origen fuera de `APP_CORS_ALLOWED_ORIGINS` se
  trata como anónimo (protección CSRF). Cinco fallos de ingreso por correo e IP la
  bloquean 15 minutos.

## 8. API (`/api/v1`)

| Método | Ruta | Uso |
|---|---|---|
| GET | `/layers` · `/layers/{slug}` | Catálogo curado y ficha de capa |
| GET | `/layers/{slug}/pixel?lon=&lat=` | Valores de las bandas en un punto |
| POST · DELETE | `/auth/session` | Ingresar · salir |
| GET · PUT | `/auth/me` | Usuario actual · editar nombre y correo |
| PUT | `/auth/me/password` | Cambiar la contraseña propia |
| GET · POST | `/users` | Administrador: listar · crear publicador |
| POST | `/users/{id}/password-reset` | Administrador: nueva contraseña temporal |
| DELETE | `/users/{id}` | Administrador: eliminar publicador y sus proyectos |
| GET · POST | `/projects` | Listar · crear (como borrador) |
| PUT · DELETE | `/projects/{p}` | Editar · eliminar con todo su contenido |
| PUT · DELETE | `/projects/{p}/publication` | Publicar · volver a borrador |
| POST | `/projects/{p}/reports/previews` | Vista previa del PDF |
| GET · DELETE | `/projects/{p}/reports/previews/{token}` | Consultar · descartar |
| GET | `/projects/{p}/reports/previews/{token}/pages/{n}` | Página como PNG |
| POST | `/projects/{p}/reports/previews/{token}/confirm` | Confirmar el PDF |
| POST | `/projects/{p}/uploads` | Subir la capa KML y/o el PDF |
| GET | `/projects/{p}/summary` | Ficha del proyecto |
| GET | `/projects/{p}/vector-layers` | Capas KML del proyecto |
| GET | `/projects/{p}/vector-layers/{slug}/features.geojson` | Elementos del KML |
| DELETE | `/projects/{p}/vector-layers/{slug}` | Eliminar una capa KML |
| GET | `/projects/{p}/flights` | Vuelos y estado de su reporte |
| GET | `/projects/{p}/flights/{f}/report/status` | Estado del reporte y del índice |
| DELETE | `/projects/{p}/flights/{f}/report` | Eliminar el PDF con su vuelo, resultados y chat |
| GET | `/projects/{p}/flights/{f}/report/pages/{n}` | Página del PDF confirmado |
| GET | `/projects/{p}/flights/{f}/image-results.geojson` | Resultados por imagen |
| POST | `/projects/{p}/flights/{f}/chat` | Chat por SSE |

Toda ruta que modifica un proyecto exige la sesión de su dueño o del administrador
(401 sin sesión, 403 si el proyecto es de otro publicador).

Salud del servicio: `/health`, `/actuator/health/liveness`, `/actuator/health/readiness`.
Documentación interactiva: `/docs` (solo si `APP_DOCS_ENABLED=true`).

## 9. Configuración

Todas las variables se leen del archivo `.env` (ver `shared/infrastructure/configuration.py`).
Hay dos plantillas completas:

- `.env.example`: desarrollo local.
- `.env.production`: producción.

| Variable | Local | Producción |
|---|---|---|
| `DATABASE_URL` | `localhost:5435` | host `db` de la red interna |
| `APP_GEOSERVER_URL` / `APP_OLLAMA_URL` | `localhost` | `geoserver` / `ollama` |
| `APP_REPORTS_DIRECTORY` | carpeta local (fuera de Descargas) | volumen persistente con respaldo |
| `APP_CORS_ALLOWED_ORIGINS` | `http://localhost:4200` | URL pública `https://` |
| `APP_SESSION_COOKIE_SECURE` | `false` | `true` (obligatorio) |
| `APP_DOCS_ENABLED` | `true` | `false` |

Las credenciales no tienen valor por defecto: sin ellas el servicio no arranca. Con un
origen `https://` el backend no arranca si `APP_SESSION_COOKIE_SECURE=false`.

## 10. Desarrollo local

Orden de arranque: base de datos, GeoServer y Ollama → backend → frontend.

```powershell
cd C:\PROJECTS\pao\backend
copy .env.example .env                                   # reemplazar cada CHANGE_ME
docker compose -f docker-compose.dev.yml up -d --build   # pao-db en el puerto 5435
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn geoportal.main:app --port 8000 --app-dir src
```

- `name: pao` en el compose es obligatorio: evita que Compose reutilice el nombre de
  proyecto `backend` de otro sistema y recree su base de datos.
- GeoServer: `scripts/geoserver-init.sh` crea el workspace `inictel` del catálogo.
- Ollama: `docker exec ollama ollama pull gemma4:e2b` y `... pull embeddinggemma`.
- Windows con control de aplicaciones (Smart App Control): si bloquea `libpq.dll`,
  desinstalar `psycopg-binary` y apuntar `APP_LIBPQ_DIR` a la carpeta `bin` de PostgreSQL.

## 11. Producción

1. Copiar `.env.production` a `.env` en el servidor y reemplazar cada
   `CHANGE_ME` con contraseñas largas y aleatorias. Nunca subirlo al repositorio.
2. Montar `APP_REPORTS_DIRECTORY` en un volumen persistente con respaldo.
3. Ejecutar las migraciones y levantar Uvicorn detrás del Nginx del frontend. Solo
   Nginx se expone; backend, GeoServer, base de datos y Ollama quedan en la red interna.
4. Ingresar como administrador, cambiar la contraseña y quitar `APP_ADMIN_EMAIL` y
   `APP_ADMIN_PASSWORD` del `.env`.
5. Los límites de subida de Nginx (`GEOPORTAL_UPLOAD_MAX_BODY`,
   `GEOPORTAL_REPORT_MAX_BODY`) deben quedar un poco por encima de
   `APP_VECTOR_MAX_SIZE_MB` + `APP_REPORTS_MAX_SIZE_MB` y de `APP_REPORTS_MAX_SIZE_MB`.

## 12. Seguridad

- Cabeceras de seguridad en cada respuesta, CORS con lista explícita (sin comodines).
- Cuotas por IP: general, de subidas y de espacios de procesamiento simultáneos.
- Límite de tamaño de cuerpo con respuesta 413 legible.
- Archivos reconocidos por sus bytes, no por su nombre.
- KML leído como flujo,
  sin DTD, sin seguir contenido remoto y con límites de profundidad, elementos y vértices.
- Sin SSRF (clientes sin redirecciones).
- Aislamiento entre proyectos: un recurso ajeno responde 404.
- Dependencias auditadas con `pip-audit` antes de cada versión.

## 13. Pruebas y calidad

```powershell
.\.venv\Scripts\python.exe -m pytest     # 207 pruebas
.\.venv\Scripts\lint-imports             # contratos de arquitectura
```

| Archivo | Cubre |
|---|---|
| `test_numbers`, `test_parser_fixture`, `test_template`, `test_rows`, `test_consistency`, `test_generalization` | El parser del PDF, con el reporte real (`tests/fixtures`) y PDF sintéticos |
| `test_domain.py` | Value objects, cifras, política de subida, UTM, contraseñas temporales |
| `test_i18n.py` | Negociación de idioma y paridad de los catálogos de mensajes |
| `test_telepalma.py` | Informe de Telepalma: lectura del adjunto, validaciones, cruce con el KML y fragmentos |
| `test_kml.py` | Lectura de KML, geometrías, XXE, límites |
| `test_knowledge.py` | Fragmentación y chat con modelos simulados |
| `test_api.py` | Extremo a extremo sobre la base aislada `pao_test` (se omite si no hay PostgreSQL) |

## 14. Antes de entregar un cambio

1. Pasan `pytest` y `lint-imports`.
2. Todo texto nuevo está en `messages.properties` y `messages_es.properties`.
3. Las variables nuevas están en `configuration.py` y en las dos plantillas `.env`.
4. Los endpoints nuevos o eliminados están reflejados en la sección 8 y en el
   frontend.
5. Ningún secreto en el código ni en el repositorio.
