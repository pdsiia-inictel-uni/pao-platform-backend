"""Persistence of the uploaded layers."""

from __future__ import annotations

from geoportal.shared.domain.value_objects import Extent, LayerName, LayerSlug, ReferenceSystem
from geoportal.shared.infrastructure.database import Connections
from geoportal.uploads.domain.model.aggregates import Upload
from geoportal.uploads.domain.model.value_objects import DataType, ProductType

_SELECT = """
SELECT u.id, u.slug, u.workspace, u.layer_name, u.title, u.native_srid,
       ST_XMin(u.extent_4326) AS min_x, ST_YMin(u.extent_4326) AS min_y,
       ST_XMax(u.extent_4326) AS max_x, ST_YMax(u.extent_4326) AS max_y,
       u.gsd_cm, u.file_sha256, u.size_bytes, u.source_ip, u.created_at,
       u.product_type, u.data_type, u.project_id, u.flight_id,
       COALESCE((SELECT array_agg(b.name ORDER BY b.band_index)
                   FROM upload_bands b WHERE b.upload_id = u.id), '{}') AS bands
  FROM uploads u
"""


class SqlUploadRepository:
    def __init__(self, connection: Connections) -> None:
        self._connection = connection

    def save(self, upload: Upload) -> Upload:
        e = upload.extent
        with self._connection() as conn:
            row = conn.execute(
                """
                INSERT INTO uploads (slug, workspace, layer_name, title, native_srid, extent_4326,
                                     gsd_cm, file_sha256, size_bytes, source_ip, created_at,
                                     product_type, data_type, project_id, flight_id)
                VALUES (%s, %s, %s, %s, %s, ST_MakeEnvelope(%s, %s, %s, %s, 4326), %s, %s, %s,
                        %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (upload.slug.value, upload.layer_name.workspace, upload.layer_name.layer,
                 upload.title, upload.native_crs.epsg_code, e.min_x, e.min_y, e.max_x, e.max_y,
                 upload.gsd_cm, upload.file_sha256, upload.size_bytes, upload.source_ip,
                 upload.created_at, upload.product_type.name, upload.data_type.name,
                 upload.project_id, upload.flight_id),
            ).fetchone()
            conn.cursor().executemany(
                "INSERT INTO upload_bands (upload_id, name, band_index) VALUES (%s, %s, %s)",
                [(row["id"], name, i) for i, name in enumerate(upload.bands)])
        return self.find_by_slug(upload.slug)

    def find_by_slug(self, slug: LayerSlug) -> Upload | None:
        with self._connection() as conn:
            row = conn.execute(_SELECT + " WHERE u.slug = %s", (slug.value,)).fetchone()
        return _to_domain(row) if row else None

    def delete(self, slug: LayerSlug) -> bool:
        with self._connection() as conn:
            return conn.execute("DELETE FROM uploads WHERE slug = %s", (slug.value,)).rowcount > 0

    def count_by_source(self, source_ip: str | None) -> int:
        if not source_ip or not source_ip.strip():
            return 0
        with self._connection() as conn:
            return conn.execute("SELECT count(*) AS n FROM uploads WHERE source_ip = %s",
                                (source_ip,)).fetchone()["n"]


def _to_domain(r: dict) -> Upload:
    return Upload(
        id=r["id"], slug=LayerSlug(r["slug"]),
        layer_name=LayerName(r["workspace"], r["layer_name"]), title=r["title"],
        native_crs=ReferenceSystem(r["native_srid"]),
        extent=Extent.in_wgs84(r["min_x"], r["min_y"], r["max_x"], r["max_y"]),
        gsd_cm=r["gsd_cm"], bands=tuple(r["bands"]), file_sha256=r["file_sha256"],
        size_bytes=r["size_bytes"], source_ip=r["source_ip"], created_at=r["created_at"],
        product_type=ProductType.parse(r["product_type"]),
        data_type=DataType.parse(r["data_type"]), project_id=r["project_id"],
        flight_id=r["flight_id"],
    )
