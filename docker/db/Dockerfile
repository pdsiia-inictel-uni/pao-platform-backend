# =============================================================================
#  PostgreSQL 16 + pgvector + PostGIS 3
#
#  La imagen oficial de PostGIS no trae pgvector, y la de pgvector no trae
#  PostGIS. El esquema necesita las dos: geometrías (capas, puntos de cada
#  imagen) y vectores (fragmentos del reporte para la búsqueda semántica).
#
#  Se parte de pgvector (Debian bookworm, con el repositorio PGDG ya
#  configurado) y se añade PostGIS. Al revés no sirve: postgis/postgis:16-3.4
#  está sobre bullseye, cuyo repositorio PGDG pasó a apt-archive y ya no
#  publica paquetes.
# =============================================================================
FROM pgvector/pgvector:pg16

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-16-postgis-3 \
    && rm -rf /var/lib/apt/lists/*
