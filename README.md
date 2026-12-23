# Geoportal de Aguajales — Backend

API REST del geoportal de aguajales: proyectos con capas KML, reportes
de vuelos de dron y un chat con búsqueda semántica sobre cada reporte.

## Tecnología

- Python 3.11 · FastAPI · Uvicorn
- PostgreSQL 16 · PostGIS 3 · pgvector · Alembic
- shapely
- Ollama (`gemma4:e2b`, `embeddinggemma`)
- pytest · import-linter

## Inicio rápido

```powershell
copy .env.example .env
docker compose -f docker-compose.dev.yml up -d --build
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn geoportal.main:app --port 8000 --app-dir src
```

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest             # pruebas
.\.venv\Scripts\python.exe -m pytest -m ollama   # calidad del chat con los modelos reales
.\.venv\Scripts\lint-imports                     # reglas de arquitectura
```

## Producción

1. Copiar `.env.production.example` a `.env` en el servidor y reemplazar cada `CHANGE_ME`. Con
   HTTPS, el backend no arranca si queda alguno.
2. Ejecutar las migraciones y levantar Uvicorn detrás del Nginx del frontend. El backend, la
   base de datos y Ollama nunca se exponen a internet.
3. Ingresar como administrador, cambiar la contraseña y quitar `APP_ADMIN_EMAIL` y
   `APP_ADMIN_PASSWORD` del `.env`.
4. Programar el respaldo de la base de datos: ahí está toda la información.

- Estado del servicio: `GET /health` (503 si la base de datos no responde).
- Tras cambiar el modelo de embeddings o los fragmentos, o si un reporte queda a medio
  indexar: `.\.venv\Scripts\python.exe scripts\reindex.py`.
- Windows: si se bloquea `libpq.dll`, indicar su carpeta en la variable de Windows
  `APP_LIBPQ_DIR` (no se lee del `.env`).

---

Desarrollado por el equipo de **INICTEL-UNI**.
