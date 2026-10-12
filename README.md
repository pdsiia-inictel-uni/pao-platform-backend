# Backend — Geoportal de Aguajales (Python)

API REST del geoportal: catálogo curado, proyectos, vuelos, capas KMZ/GeoTIFF
publicadas en GeoServer, reporte PDF de conteo de plantas con **vista previa
antes de confirmar** y **chat con búsqueda semántica (RAG) sobre el PDF**.

Sustituye a los dos servicios del sistema anterior
(`C:\PROJECTS\AguajalesProjects\backend`, Java/Spring, y `report-service`,
Python/FastAPI) por **un solo monolito modular** con diseño guiado por el
dominio. La API pública `/api/v1` se conserva, así que el frontend apenas cambia.

## Tecnología

Python 3.11 · FastAPI · psycopg 3 · PostgreSQL 16 + PostGIS 3 + **pgvector** ·
Alembic · pdfplumber/pypdfium2 · pyproj · Pillow · shapely · defusedxml ·
Ollama (`gemma4:e2b` redacta, `embeddinggemma` vectoriza) · pytest · import-linter.

## Organización

```
src/geoportal/
├── compartido/            value objects, excepciones, cifras, config, BD, Ollama, middlewares, errores
├── contextos/
│   ├── catalogo/          capas ráster curadas y sus parcelas
│   ├── analisis/          consulta de píxel (GetFeatureInfo) y conversión UTM
│   ├── cargas/            validación, KMZ → WorldImage, inspección de GeoTIFF, publicación
│   ├── geoservicios/      cliente REST de GeoServer
│   ├── territorio/        departamento/provincia con límites empaquetados (sin internet)
│   ├── proyectos/         listar, crear
│   ├── reportes/          vista previa, confirmación, extracción del PDF, vuelos, coherencia,
│   │                      resumen y narrativa, borrado de proyectos
│   └── conocimiento/      RAG: fragmentos, embeddings (pgvector), recuperación y chat SSE
├── contenedor.py          raíz de composición (qué adaptador implementa cada puerto)
└── main.py                aplicación FastAPI
```

Cada contexto tiene `domain → application → infrastructure → interfaces`, con
las dependencias hacia dentro. **La regla se comprueba**, no es una convención:

```powershell
.\.venv\Scripts\lint-imports      # 3 contratos: dominio y aplicación sin frameworks; capas en orden
```

## Almacenamiento de archivos

El backend **no guarda archivos propios**:

| Archivo | Dónde se almacena |
|---|---|
| Reporte PDF | Carpeta `APP_REPORTES_DIRECTORIO`, fuera del backend (en desarrollo, `C:\Users\nvelarde\Downloads\reports`), con la estructura `{proyecto}/{uuid}.pdf`. `rag.report.file_path` guarda la ruta **relativa** a esa carpeta (migración `0003`), así que puede trasladarse sin perder los reportes registrados |
| Capas KMZ / TIFF / GeoTIFF | **Únicamente en GeoServer** (workspace `cargas`, en su directorio de datos). El backend usa una copia temporal en `%TEMP%` mientras valida, convierte y publica, y la borra al terminar, con éxito o sin él |
| Datos extraídos, metadatos y vectores | Base de datos `pao-db` |

## Flujo del PDF

```
Elegir PDF ──► POST /reportes/previsualizacion   (zona de espera; NO registra nada)
                 │  el servidor lee el PDF entero: vuelo, cifras, advertencias, nº de páginas
                 ▼
Vista previa ──► GET  .../previsualizacion/{token}/paginas/{n}   (PNG de cada página)
                 │
       ┌─────────┴──────────┐
  Descartar              Confirmar ──► POST .../previsualizacion/{token}/confirmar
  (se borra)                │   crea el vuelo si no existe, archiva el reporte anterior
                            ▼
                  extracción determinista (rag.*) ──► indexación semántica (rag.fragmento)
                            ▼
                  chatDisponible = true  ──► POST /vuelos/{v}/chat (SSE)
```

Un PDF sin la plantilla del reporte se rechaza en la vista previa y no se
conserva. Una vista previa no confirmada caduca (`APP_REPORTES_PREVIA_MINUTOS`).
El chat responde **409** mientras el PDF no esté extraído **e** indexado.

## Búsqueda semántica (RAG)

- **Fragmentos** (`conocimiento/domain/fragmentos.py`): además del texto de cada
  página (sin las filas de la tabla, que confunden la búsqueda), se escriben
  fragmentos estructurados a partir del parser determinista: ficha del vuelo,
  cada cifra del resumen con su etiqueta y unidad, una fila por imagen, los
  archivos declarados y estadísticas de la tabla **rotuladas como calculadas por
  el sistema**. Un dato corrupto en el PDF se indexa como «ILEGIBLE», con su
  texto original, y nunca se reconstruye.
- **Recuperación**: pgvector con índice HNSW y distancia coseno, **siempre
  filtrada por vuelo**. Si ningún fragmento supera el umbral
  (`APP_RAG_DISTANCIA_MAXIMA`), se responde «Esa información no está en el
  reporte» sin llamar al modelo.
- **Generación**: `gemma4:e2b` redacta solo con los fragmentos y los cita
  (`[F1]`, `[F2]`…), token a token por SSE.
- **Verificación**: toda cifra de la respuesta tiene que estar en los fragmentos
  recuperados. Si el modelo inventa una (o se pone vago, o no responde), se
  descarta y se entregan los pasajes literales del PDF. El evento `result` lo
  dice (`verified`, `fallbackReason`) y lleva las fuentes con su página.

Tras cambiar el troceado o el modelo de embeddings:
`.\.venv\Scripts\python.exe scripts\reindexar.py`.

## Puesta en marcha

### 1. Base de datos (Docker)

```powershell
cd C:\PROJECTS\pao\backend
copy .env.example .env          # rellenar contraseñas
docker compose -f docker-compose.dev.yml up -d --build
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Contenedor `pao-db` (PostgreSQL 16 + pgvector + PostGIS), puerto **5435**. La
base del sistema Java (`aguajales-db-dev`, 5434) no se toca.

> **`name: pao` en el compose es obligatorio.** Sin él, Compose toma el nombre
> de la carpeta (`backend`), el mismo que el del proyecto Java, y al levantarlo
> **recrearía el contenedor `aguajales-db-dev`**.

### 2. Dependencias de Python

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

**Equipos con Control de aplicaciones de Windows (WDAC / Smart App Control).**
Bloquea DLL sin reputación de algunos paquetes. Lo que se hizo, y por qué:

| Paquete | Problema | Solución |
|---|---|---|
| `rasterio` (GDAL) | DLL bloqueada | No se usa: `cargas/infrastructure/geotiff.py` lee el encabezado TIFF/GeoKeys en Python puro y reproyecta con pyproj |
| `psycopg-binary` | DLL bloqueada | Se desinstala; psycopg usa su implementación pura con la `libpq.dll` de PostgreSQL instalado (firmada). `geoportal/__init__.py` la localiza; o fijarla con `APP_LIBPQ_DIR` |
| `sqlalchemy` (solo Alembic) | extensión Cython bloqueada | `set DISABLE_SQLALCHEMY_CEXT=1` y `pip install --no-binary sqlalchemy --force-reinstall sqlalchemy` |
| `charset-normalizer` 3.5.2 | DLL bloqueada | Fijar `charset-normalizer==3.5.1` |

En Linux/Docker nada de esto aplica.

### 3. GeoServer

Workspace `cargas` y usuario de mínimo privilegio `cargas_publicador`:

```bash
set -a; . ./.env; set +a
GEOSERVER_PASSWORD="$APP_GEOSERVER_PASSWORD" PASSWORD_CARGAS="$APP_CARGA_GEOSERVER_PASSWORD" \
  USUARIO_CARGAS="$APP_CARGA_GEOSERVER_USER" ./scripts/geoserver-init.sh
```

En la imagen `docker.osgeo.org/geoserver` el rol de administración es
`ROLE_ADMINISTRATOR`, y `security/rest.properties` (en `/opt/geoserver_data`)
**solo se lee al arrancar**. El de esta instancia quedó así (copia del original en
`rest.properties.bak-antes-pao`) y requiere `docker restart geoserver`:

```properties
/rest/workspaces/cargas/coveragestores/**;GET,POST,PUT,DELETE=CARGAS,ROLE_ADMINISTRATOR
/**;GET,HEAD,OPTIONS=ROLE_ADMINISTRATOR
/**;POST,DELETE,PUT=ROLE_ADMINISTRATOR
```

### 4. Ollama

```powershell
docker exec ollama ollama pull gemma4:e2b
docker exec ollama ollama pull embeddinggemma
```

### 5. Arranque

```powershell
.\.venv\Scripts\python.exe -m uvicorn geoportal.main:app --port 8000 --app-dir src
```

| Recurso | URL |
|---|---|
| API | `http://localhost:8000/api/v1/proyectos` |
| OpenAPI | `http://localhost:8000/docs` |
| Salud | `/health` · `/actuator/health/liveness` · `/actuator/health/readiness` |

Frontend: `cd C:\PROJECTS\pao\frontend` · `npm start` → `http://localhost:4200`
(el proxy reenvía `/api` a 8000 y `/geoserver` a 8080).

Orden: base de datos, GeoServer y Ollama → backend → frontend.

## API (`/api/v1`)

| Método | Ruta | Función |
|---|---|---|
| GET | `/capas` · `/capas/{slug}` | Catálogo curado y ficha |
| GET | `/capas/{slug}/pixel?lon=&lat=` | Valores de banda (catálogo y capas `carga-…`) |
| GET · POST | `/proyectos` | Listar · crear |
| DELETE | `/proyectos/{p}` | Eliminar (retira sus capas de GeoServer y del disco) |
| POST | `/proyectos/{p}/reportes/previsualizacion` | **Vista previa** del PDF (multipart `reporte`) |
| GET · DELETE | `/proyectos/{p}/reportes/previsualizacion/{token}` | Consultar · descartar |
| GET | `/proyectos/{p}/reportes/previsualizacion/{token}/paginas/{n}` | Página como PNG |
| POST | `/proyectos/{p}/reportes/previsualizacion/{token}/confirmar` | **Confirmar** |
| POST | `/proyectos/{p}/carga` | Capa (y/o PDF sin vista previa, por compatibilidad): `ortofoto`, `reporte`, `tipo` |
| GET | `/proyectos/{p}/ortofotos` · `/resumen` · `/resumen/narrativa` | Capas, ficha y prosa verificada |
| GET | `/proyectos/{p}/vuelos` | Vuelos, estado del reporte, del índice y `chatDisponible` |
| POST | `/proyectos/{p}/vuelos/{v}/reporte` | Reemplazar el PDF de un vuelo (`codigoVuelo`, `archivo`) |
| GET | `/proyectos/{p}/vuelos/{v}/reporte/estado` | Estado, advertencias, índice y motivo si no hay chat |
| GET | `/proyectos/{p}/vuelos/{v}/reporte/paginas/{n}` | Página del PDF confirmado (citas del chat) |
| GET | `/proyectos/{p}/vuelos/{v}/resultados-imagen.geojson` · `/resumen` · `/validacion` | Puntos, cifras, coherencia |
| PUT | `/proyectos/{p}/vuelos/{v}/ortofotos/{slug}` | Vincular una capa al vuelo |
| POST | `/proyectos/{p}/vuelos/{v}/chat` | Chat SSE: `session`, `sources`, `token`, `result`, `done`, `error` |

Errores con el mismo contrato que el sistema Java:
`{timestamp, status, error, message, details[]}`.

## Seguridad (lo que se conserva)

Cabeceras y CSP en todas las respuestas · CORS con lista explícita · cuota por
IP (120/min) y cuota y cupo de subidas · tope de cuerpo con 413 legible ·
firma de archivo por bytes, no por nombre · KMZ contra Zip Slip, bomba de
descompresión y XXE · GeoTIFF leído solo por su encabezado (una bomba declarada
no se descomprime) · sin SSRF (clientes sin redirecciones, `<href>` remoto
rechazado) · aislamiento entre proyectos (vuelo ajeno = 404) · credencial de
GeoServer de mínimo privilegio · errores 5xx sin detalle interno.

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest      # 188 pruebas
.\.venv\Scripts\lint-imports              # reglas de arquitectura
```

| Archivo | Qué cubre |
|---|---|
| `test_numeros`, `test_parser_fixture`, `test_plantilla`, `test_filas`, `test_consistencia`, `test_generalizacion` | El parser, contra el PDF real y PDF sintéticos (traídos del `report-service`) |
| `test_dominio.py` | Value objects, cifras, política de carga, UTM contra PROJ, coherencia, chat disponible, división política |
| `test_archivos_geoespaciales.py` | GeoTIFF fabricados (UTM, sin SRC, índice, CRS de usuario, bomba declarada) y KMZ (mosaico, Zip Slip, XXE, href remoto, bomba, rotación) |
| `test_conocimiento.py` | Troceado del PDF real y chat con dobles: sin contexto, verificado, cifra inventada, modelo caído |
| `test_api.py` | De punta a punta sobre una base `pao_test` aislada (PostGIS + pgvector reales; GeoServer y Ollama simulados) |

`test_api.py` se omite si PostgreSQL no está disponible.
