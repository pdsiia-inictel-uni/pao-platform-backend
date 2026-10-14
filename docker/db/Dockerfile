# =============================================================================
#  PostgreSQL 16 + pgvector + PostGIS 3
#
#  The official PostGIS image does not bring pgvector, and the pgvector image
#  does not bring PostGIS. The schema needs both: geometries (layers, the point
#  of each image) and vectors (fragments of the report for the semantic search).
#
#  It starts from pgvector (Debian bookworm, with the PGDG repository already
#  configured) and PostGIS is added. The other way round does not work:
#  postgis/postgis:16-3.4 is built on bullseye, whose PGDG repository moved to
#  apt-archive and no longer publishes packages.
# =============================================================================
FROM pgvector/pgvector:pg16

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-16-postgis-3 \
    && rm -rf /var/lib/apt/lists/*
