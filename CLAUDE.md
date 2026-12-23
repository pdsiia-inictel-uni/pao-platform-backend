# Backend — Geoportal de Aguajales (INICTEL-UNI)

Documentación oficial del backend. Para la interfaz web, ver `../frontend/CLAUDE.md`.

## 1. Propósito

API REST del geoportal. Publica los resultados de los vuelos de dron sobre los
aguajales y los pone a disposición del público:

- capas vectoriales KML guardadas en PostGIS, como el inventario de palmeras de Telepalma;
- reporte de cada vuelo (`datos_vuelo.json` de Telepalma), con vista previa antes de registrarlo;
- chat sobre el reporte con búsqueda semántica (RAG) y respuestas verificadas;
- cuentas de administrador y publicadores.

La lectura es pública; publicar requiere cuenta.

## 2. Tecnología

| Área | Herramientas |
|---|---|
| Lenguaje y API | Python 3.11, FastAPI, Uvicorn, Pydantic Settings |
| Base de datos | PostgreSQL 16 + PostGIS 3 + pgvector, psycopg 3, Alembic |
| Geoespacial | PostGIS, shapely |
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
| `projects` | Proyectos: crear, editar, publicar, eliminar con todo su contenido, visibilidad por usuario |
| `vectors` | Lectura segura de KML, almacenamiento en PostGIS, GeoJSON |
| `reports` | Lectura y validación del reporte de Telepalma, vuelos, resumen del proyecto |
| `knowledge` | Fragmentos, embeddings, recuperación y chat por SSE |
| `territory` | Departamento y provincia a partir de límites empaquetados (sin internet) |

`container.py` es la raíz de composición: el único lugar que decide qué adaptador
implementa cada puerto. `main.py` arma la aplicación FastAPI: middlewares, manejo de
errores, rutas y salud. `scripts/reindex.py` reconstruye el índice semántico.

Dónde cambiar lo más habitual:

| Para… | Modificar |
|---|---|
| Asociar una excepción nueva a un código HTTP | `_STATUS_OF` en `shared/interfaces/rest/error_handlers.py` |
| Cambiar cuotas, tamaños y cabeceras | `shared/interfaces/rest/middleware.py` (los valores, en `.env`) |
| Leer otra geometría del KML | `vectors/infrastructure/kml/reader.py`, método `_parts` |
| Agregar una especie | `PALM_SPECIES` en `reports/domain/model/value_objects.py` y sus mensajes `fact.palms_<clave>`; también en el frontend y en Telepalma |

### Capas de un contexto

| Carpeta | Contenido |
|---|---|
| `domain/model/` | `aggregates.py`, `entities.py`, `value_objects.py` |
| `domain/` | `exceptions.py`, `repositories.py` (puertos), `services.py` |
| `application/` | `command_services.py`, `query_services.py`, `outbound_services.py` (puertos) |
| `infrastructure/` | `persistence/` y una carpeta por tecnología (`kml/`, `geojson/`, `llm/`…) |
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
- **Comentarios:** breves, solo cuando explican el porqué. Sin separadores decorativos ni
  docstrings que repitan el nombre de la clase o la función.
- **Errores:** siempre con el contrato `{timestamp, status, error, message, details[]}`;
  los 5xx no exponen detalles internos.

## 5. Datos y almacenamiento

El backend no guarda archivos: los que recibe se leen en memoria y se descartan. Todo queda
en la base de datos, que es lo único que hay que respaldar.

| Dato | Dónde |
|---|---|
| Capas KML | `vector_layers`, `vector_features` |
| Reporte del vuelo | `rag.reports` (`raw_text` guarda el JSON recibido), `rag.summary_facts`, `rag.image_results` |
| Índice semántico y chat | `rag.fragments`, `rag.chat_sessions`, `rag.chat_messages` |

Cada elemento de un KML es una fila de `vector_features`: `geom` es
`geometry(Geometry, 4326)` en 2D (la altitud se descarta), `attributes` es `jsonb` con los
valores como texto, y `name` y `description` son texto plano. Los estilos y colores del KML
no se guardan: el color de cada especie lo pone el frontend.

| Al eliminar… | Se borra | Se conserva |
|---|---|---|
| El reporte | Vuelo, cifras, fotos, fragmentos, vectores y chat | La capa KML |
| La capa KML | Sus elementos | El reporte y su chat |
| El proyecto | Todo lo suyo | — |

Migraciones en `migrations/versions/` (las ya aplicadas no se editan):

| Versión | Cambio |
|---|---|
| `0001_initial_schema` | Esquema inicial |
| `0002_vector_layers` | Capas KML en PostGIS |
| `0003_users` | Usuarios y sesiones |
| `0004_one_kml_one_report` | Una capa KML y un reporte por proyecto |
| `0005_drop_raster_uploads` | Retira la subida de imágenes |
| `0006_reports_from_json` | El reporte pasa a ser `datos_vuelo.json` |
| `0007_drop_raster_catalog` | Retira el catálogo de imágenes |
| `0008_report_data_model` | Las tablas del reporte siguen el JSON de Telepalma |

Las tablas `rag.*` solo admiten reportes `telepalma-2`. La `0008` se detiene, sin cambiar nada,
si queda alguno de un formato anterior. Después de aplicarla hay que ejecutar
`scripts/reindex.py`.

## 6. Flujos principales

Solo se suben dos archivos de Telepalma: `palmeras.kml` (mapa) y `datos_vuelo.json` (chat).
Cada proyecto admite **una sola capa KML y un solo reporte**; un segundo archivo responde
409, y dos índices únicos lo garantizan en la base. Única excepción: un reporte que no se
pudo procesar o indexar cede su lugar a otro. Para corregir un archivo equivocado se
elimina y se sube el correcto. Ningún otro formato se acepta.

### Reporte del vuelo (JSON)

```
Elegir datos_vuelo.json ──► POST /reports/previews   (valida y devuelve cifras; no guarda nada)
                                │
                       ┌────────┴────────┐
                  Descartar          Confirmar ──► POST /uploads  (el mismo archivo)
                (sin petición)           │  una transacción: vuelo, cifras y fotos
                                         ▼
                             indexación semántica, en segundo plano
                                         ▼
                             chat disponible ──► POST /flights/{f}/chat (SSE)
```

El contrato (`schema: telepalma-flight-report`, `version: 2`) lo escribe
`telepalma/modules/export/flight_data.py` y lo lee `reports/infrastructure/telepalma_report.py`.
Un cambio incompatible sube la versión en los dos lados. Se valida completo (tipos, rangos,
versión, sumas por especie, número de fotos): si algo falla no se registra nada, tampoco el
KML enviado a la vez, y el mensaje dice qué.

Si el proyecto tiene el reporte y el KML, se comparan las palmeras por especie y se avisa
cuando no coinciden, porque pueden ser de vuelos distintos. Las palmeras por foto nunca se
suman: las fotos se solapan.

El chat responde 409 hasta que el reporte esté indexado. Mientras tanto, `GET /flights` y
`/report/status` devuelven `indexProgress` (0 a 99, o `null` si no hay una indexación en
marcha). El avance vive en la memoria del proceso: si el backend se reinicia a mitad, el
reporte queda en `INDEXING` y hay que ejecutar `scripts/reindex.py` o eliminarlo y subirlo otra vez.

### Capas vectoriales (KML)

`POST /projects/{p}/uploads` con el campo `layer`. Solo se acepta KML: un GeoTIFF, un KMZ
o cualquier otro archivo responde 422 y dice qué subir. El servidor reconoce el KML por su
elemento raíz `<kml>`, no por el nombre del archivo.

| Se lee | Se ignora (con aviso) | Se rechaza |
|---|---|---|
| `Point`, `LineString`, `LinearRing`, `Polygon`, `MultiGeometry`, `gx:Track`; `name`, `description`, `ExtendedData` | `NetworkLink`, overlays, `Model`, placemarks sin geometría | DTD/entidades, XML inválido, raíz distinta de `<kml>`, coordenadas fuera de rango, más de `APP_VECTOR_MAX_*` |

Las coordenadas son WGS84; los anillos abiertos se cierran y los polígonos inválidos se
reparan, con aviso. `name` y `description` se guardan como texto plano.

El `palmeras.kml` de Telepalma (atributos `especie`, `nombre_cientifico`, `confianza`,
`diametro_copa_m`…) no necesita nada especial en el servidor: el frontend lo reconoce
por sus atributos.

### Chat sobre el reporte (RAG)

1. **Fragmentos:** siguen los bloques del JSON. `FLIGHT` (ficha, fecha, dron, altura, área),
   `PHOTOS` (procesadas y con más palmeras), `INVENTORY` (por especie, total, densidad),
   `METHOD` (modelo y parámetros) e `IMAGE` (una por foto).
2. **Recuperación:** primero lo que la pregunta nombra (una foto por número o archivo, el
   conteo por especie) y después lo más parecido: pgvector, HNSW, distancia coseno, siempre
   dentro del vuelo. Sin nada bajo `APP_RAG_MAX_DISTANCE`, responde que el dato no está.
3. **Redacción:** `gemma4:e2b` escribe solo con los fragmentos y los cita (`[F1]`…).
4. **Comprobación exacta** (`knowledge/domain/verification.py`): cada cifra debe estar en los
   fragmentos y corresponder a su especie, su foto o el total. Las cifras que escribe el
   usuario no cuentan como prueba.
5. **Juez:** una segunda consulta al modelo decide si todo lo afirmado está en los fragmentos.
   Es un modelo pequeño y puede equivocarse: complementa al paso 4, no lo reemplaza.

Si algo falla, incluido que el juez no responda, se entregan los pasajes literales. Nada sin
comprobar llega a la pantalla: el SSE envía `session`, `sources`, `result` y `done`. Las
instrucciones de los modelos están en `knowledge/application/prompts.py`.

Al cambiar de modelo, de instrucciones o de fragmentos, medir la calidad con los modelos reales
(cerca de un minuto; no usa la base de datos):
`.\.venv\Scripts\python.exe -m pytest -m ollama`. Las preguntas y respuestas de control están
en `tests/fixtures/chat_questions.json` y `judge_cases.json`.

Tras cambiar los fragmentos o el modelo de embeddings:
`.\.venv\Scripts\python.exe scripts\reindex.py`.

## 7. Usuarios y permisos

| Rol | Puede |
|---|---|
| Visitante | Ver los proyectos publicados: mapa, capas, palmeras, reporte y chat |
| Publicador | Crear proyectos y subir KML y reporte a los suyos; editarlos, publicarlos y eliminarlos |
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
| POST · DELETE | `/auth/session` | Ingresar · salir |
| GET · PUT | `/auth/me` | Usuario actual · editar nombre y correo |
| PUT | `/auth/me/password` | Cambiar la contraseña propia |
| GET · POST | `/users` | Administrador: listar · crear publicador |
| POST | `/users/{id}/password-reset` | Administrador: nueva contraseña temporal |
| DELETE | `/users/{id}` | Administrador: eliminar publicador y sus proyectos |
| GET · POST | `/projects` | Listar · crear (como borrador) |
| PUT · DELETE | `/projects/{p}` | Editar · eliminar con todo su contenido |
| PUT · DELETE | `/projects/{p}/publication` | Publicar · volver a borrador |
| POST | `/projects/{p}/reports/previews` | Leer y validar un reporte sin registrarlo |
| POST | `/projects/{p}/uploads` | Subir la capa KML y/o el reporte |
| GET | `/projects/{p}/summary` | Ficha del proyecto |
| GET | `/projects/{p}/vector-layers` | Capas KML del proyecto |
| GET | `/projects/{p}/vector-layers/{slug}/features.geojson` | Elementos del KML |
| DELETE | `/projects/{p}/vector-layers/{slug}` | Eliminar una capa KML |
| GET | `/projects/{p}/flights` | Vuelos y estado de su reporte |
| GET | `/projects/{p}/flights/{f}/report/status` | Estado del reporte y del índice |
| DELETE | `/projects/{p}/flights/{f}/report` | Eliminar el reporte con su vuelo, resultados y chat |
| GET | `/projects/{p}/flights/{f}/image-results.geojson` | Resultados por imagen |
| POST | `/projects/{p}/flights/{f}/chat` | Chat por SSE |

Toda ruta que modifica un proyecto exige la sesión de su dueño o del administrador
(401 sin sesión, 403 si el proyecto es de otro publicador).

Salud del servicio: `/health` (base de datos y Ollama), `/actuator/health/liveness` y
`/actuator/health/readiness`.
Documentación interactiva: `/docs` (solo si `APP_DOCS_ENABLED=true`).

## 9. Configuración

Todas las variables se leen del archivo `.env` (ver `shared/infrastructure/configuration.py`).
Hay dos plantillas completas:

- `.env.example`: desarrollo local.
- `.env.production`: producción.

| Variable | Local | Producción |
|---|---|---|
| `DATABASE_URL` | `localhost:5435` | host `db` de la red interna |
| `DATABASE_POOL_MAX` | `10` | `20` |
| `APP_OLLAMA_URL` | `localhost` | `ollama` |
| `APP_CORS_ALLOWED_ORIGINS` | `http://localhost:4200` | URL pública `https://` |
| `APP_SESSION_COOKIE_SECURE` | `false` | `true` (obligatorio) |
| `APP_DOCS_ENABLED` | `true` | `false` |

Las credenciales no tienen valor por defecto: sin ellas el servicio no arranca. Con un
origen `https://` el backend no arranca si `APP_SESSION_COOKIE_SECURE=false`.

El resto tiene el mismo valor en los dos entornos:

| Variables | Valor | Uso |
|---|---|---|
| `APP_VECTOR_MAX_SIZE_MB` · `_FEATURES` · `_VERTICES` | 25 · 20 000 · 1 000 000 | Límites de un KML |
| `APP_REPORTS_MAX_SIZE_MB` | 5 | Límite de `datos_vuelo.json` |
| `APP_UPLOAD_MAX_PER_SOURCE` · `APP_UPLOAD_MAX_CONCURRENT` | 50 · 2 | Capas KML por IP · subidas procesadas a la vez |
| `APP_OLLAMA_MODEL` · `APP_OLLAMA_EMBEDDING_MODEL` | `gemma4:e2b` · `embeddinggemma` | Respuestas · vectores |
| `APP_OLLAMA_CHAT_TIMEOUT` | 180 s | Espera máxima de una respuesta |
| `APP_RAG_DIMENSION` | 768 | Tamaño del vector: depende del modelo y de la columna de la base |
| `APP_RAG_RETRIEVED_FRAGMENTS` · `APP_RAG_MAX_DISTANCE` | 6 · 0,65 | Fragmentos por pregunta · distancia máxima aceptada |
| `APP_ADMIN_EMAIL` · `_PASSWORD` · `_FIRST_NAMES` · `_LAST_NAMES` | — | Administrador del primer arranque |
| `APP_SESSION_HOURS` | 12 | Duración de la sesión |
| `APP_LOGIN_MAX_FAILURES` · `APP_LOGIN_LOCKOUT_MINUTES` | 5 · 15 | Freno de intentos de ingreso |
| `APP_RATE_LIMIT_ENABLED` | `true` | Activa las cuotas por IP |
| `APP_RATE_LIMIT_CAPACITY` · `_PERIOD` | 120 · 60 s | Cuota general por IP |
| `APP_RATE_LIMIT_UPLOAD_CAPACITY` · `_PERIOD` | 3 · 600 s | Cuota de subidas por IP |
| `APP_RATE_LIMIT_MAX_CLIENTS` | 10 000 | IP recordadas a la vez |

`docker-compose.dev.yml` usa además `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` y
`DB_PORT_HOST`.

## 10. Desarrollo local

Orden de arranque: base de datos y Ollama → backend → frontend.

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
- Ollama: `docker exec ollama ollama pull gemma4:e2b` y `... pull embeddinggemma`.
- Windows con control de aplicaciones (Smart App Control): si bloquea `libpq.dll`,
  desinstalar `psycopg-binary`. El backend busca la de PostgreSQL en `C:\Program Files`; si
  está en otra carpeta, indicarla en la variable **de Windows** `APP_LIBPQ_DIR` (no se lee del `.env`).

## 11. Producción

1. Copiar `.env.production` a `.env` en el servidor y reemplazar cada
   `CHANGE_ME` con contraseñas largas y aleatorias. Nunca subirlo al repositorio.
2. Programar el respaldo de la base de datos: ahí está todo.
3. Ejecutar las migraciones y levantar Uvicorn detrás del Nginx del frontend. Solo
   Nginx se expone; backend, base de datos y Ollama quedan en la red interna.
4. Ingresar como administrador, cambiar la contraseña y quitar `APP_ADMIN_EMAIL` y
   `APP_ADMIN_PASSWORD` del `.env`.
5. Los límites de subida de Nginx (`GEOPORTAL_UPLOAD_MAX_BODY`,
   `GEOPORTAL_REPORT_MAX_BODY`) deben quedar un poco por encima de
   `APP_VECTOR_MAX_SIZE_MB` + `APP_REPORTS_MAX_SIZE_MB` y de `APP_REPORTS_MAX_SIZE_MB`.

## 12. Seguridad

- Cabeceras de seguridad en cada respuesta, CORS con lista explícita (sin comodines).
- Cuotas por IP: general y de subidas (la vista previa no gasta la segunda). Además, un
  máximo de subidas procesadas a la vez entre todos.
- Límite de tamaño de cuerpo, por la longitud declarada y por lo que realmente llega, con
  respuesta 413 legible.
- Archivos reconocidos por sus bytes, no por su nombre.
- KML leído como flujo, sin DTD, sin seguir contenido remoto y con límites de
  profundidad, elementos y vértices.
- Sin SSRF (clientes sin redirecciones).
- Aislamiento entre proyectos: un recurso ajeno responde 404.
- Dependencias auditadas con `pip-audit` antes de cada versión.

## 13. Pruebas y calidad

```powershell
.\.venv\Scripts\python.exe -m pytest     # pruebas
.\.venv\Scripts\lint-imports             # contratos de arquitectura
```

| Archivo | Cubre |
|---|---|
| `test_limits.py` | Cuota de subidas y tamaño máximo por ruta |
| `test_domain.py` | Value objects, cifras, archivos aceptados, estado del reporte, división política, contraseñas |
| `test_i18n.py` | Negociación de idioma y paridad de los catálogos de mensajes |
| `test_telepalma.py` | Reporte de Telepalma (vuelo real en `tests/fixtures`): validaciones, cruce con el KML y fragmentos |
| `test_kml.py` | Lectura de KML, geometrías, XXE, límites |
| `test_knowledge.py` | Chat con modelos simulados, comprobación de cifras y avance de la indexación |
| `test_chat_quality.py` | Calidad de las respuestas y del juez con los modelos reales (solo con `-m ollama`) |
| `test_api.py` | Extremo a extremo sobre la base aislada `pao_test` (se omite si no hay PostgreSQL) |

## 14. Antes de entregar un cambio

1. Pasan `pytest` y `lint-imports`.
2. Todo texto nuevo está en `messages.properties` y `messages_es.properties`.
3. Las variables nuevas están en `configuration.py` y en las dos plantillas `.env`.
4. Los endpoints nuevos o eliminados están reflejados en la sección 8 y en el
   frontend.
5. Ningún secreto en el código ni en el repositorio.
