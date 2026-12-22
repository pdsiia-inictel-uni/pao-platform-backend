# Geoportal de Aguajales — Backend

API REST del geoportal de aguajales: proyectos con capas raster y KML, reportes PDF
de vuelos de dron y un chat con búsqueda semántica sobre cada reporte.

## Tecnología

- Python 3.11 · FastAPI · Uvicorn
- PostgreSQL 16 · PostGIS 3 · pgvector · Alembic
- GeoServer · pyproj · shapely · Pillow
- pdfplumber · pypdfium2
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

La documentación completa está en [CLAUDE.md](CLAUDE.md).

---

Desarrollado por el equipo de **INICTEL-UNI**.
