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
docker compose -f docker-compose.dev.yml up -d --build
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn geoportal.main:app --port 8000 --app-dir src
```

Antes, crear `.env` con estos valores; el resto usa los de `configuration.py`:

```
POSTGRES_PASSWORD=<contraseña>
DATABASE_URL=postgresql://pao:<contraseña>@localhost:5435/pao
APP_ADMIN_EMAIL=<correo>
APP_ADMIN_PASSWORD=<contraseña inicial>
```

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest             # pruebas
.\.venv\Scripts\python.exe -m pytest -m ollama   # calidad del chat con los modelos reales
.\.venv\Scripts\lint-imports                     # reglas de arquitectura
```

## Producción

Todo corre en Docker; solo el frontend queda expuesto.

```bash
cp .env.production.example .env   # completar las contraseñas y el dominio
docker compose up -d --build
docker compose ps
```

El compose crea la base de datos, aplica las migraciones y descarga los modelos (unos 8 GB la
primera vez). Después se levanta el frontend, desde su repositorio.

- Hace falta un proxy HTTPS delante del frontend: sin HTTPS no se puede iniciar sesión.
- Tras el primer ingreso, cambiar la contraseña y quitar `APP_ADMIN_EMAIL` y
  `APP_ADMIN_PASSWORD` del `.env`.
- `POSTGRES_PASSWORD` se fija al crear la base: cambiarla después en el `.env` no la modifica.
- Respaldo: `docker compose exec -T db sh -c 'pg_dump -U $POSTGRES_USER -Fc $POSTGRES_DB' > respaldo.dump`.
  `docker compose down -v` borra la base de datos.
- Toda la configuración está en el `.env`; tras cambiarla, `docker compose up -d`.
- Sin este compose, definir además `DATABASE_URL=postgresql://usuario:contraseña@servidor:5432/base`.
- Dependencias: tras editar `pyproject.toml`, regenerar `requirements.lock` con
  `uv pip compile pyproject.toml --python-platform x86_64-manylinux_2_28 --python-version 3.11 --generate-hashes --no-header -o requirements.lock`.
- Estado del servicio: `GET /health` (503 si la base de datos no responde).
- Tras cambiar el modelo de embeddings o los fragmentos, o si un reporte queda a medio
  indexar: `docker compose exec backend python scripts/reindex.py`.
- Windows: si se bloquea `libpq.dll`, indicar su carpeta en la variable de Windows
  `APP_LIBPQ_DIR` (no se lee del `.env`).

---

Desarrollado por el equipo de **INICTEL-UNI**.
