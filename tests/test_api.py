"""End-to-end API against an isolated test database (`<database>_test`).

Real PostgreSQL is used —PostGIS and pgvector included—, and doubles only for
what lives outside the process: GeoServer (publish) and Ollama (embeddings and
writing). If the database is not available, the module is skipped.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path

import pytest

from .conftest import PARINARI_V4

pytestmark = pytest.mark.db


class _Publisher:
    def __init__(self):
        self.published, self.withdrawn = [], []
        self.down = False

    def publish(self, name, file, format):
        self.published.append(name.qualified)

    def unpublish(self, name):
        if self.down:
            from geoportal.shared.application.exceptions import MapServerUnavailable
            raise MapServerUnavailable("GeoServer does not answer")
        self.withdrawn.append(name.qualified)


class _Embeddings:
    """Hashed bag of words: deterministic and enough for the question to find
    the fragment that shares its words."""

    @staticmethod
    def _vector(text: str) -> list[float]:
        v = [0.0] * 768
        for word in text.lower().split():
            v[int(hashlib.md5(word.encode()).hexdigest(), 16) % 768] += 1.0
        norm = sum(x * x for x in v) ** 0.5 or 1.0
        return [x / norm for x in v]

    def of_documents(self, fragments):
        return [self._vector(f"{f.title} {f.text}") for f in fragments]

    def of_query(self, question):
        return self._vector(question)


class _Writer:
    def stream(self, system, user):
        yield "According to the report "
        yield "[F1]."


class _Synchronous:
    def submit(self, function, *arguments):
        function(*arguments)


@pytest.fixture(scope="module")
def environment(tmp_path_factory):
    psycopg = pytest.importorskip("psycopg")
    import geoportal  # noqa: F401 — libpq on Windows
    from geoportal.shared.infrastructure import database
    from geoportal.shared.infrastructure.configuration import Settings, settings

    try:
        base = Settings()  # type: ignore[call-arg]
        url = base.database_url
        name = url.rsplit("/", 1)[1].split("?")[0]
        maintenance = url.rsplit("/", 1)[0] + "/postgres"
        with psycopg.connect(maintenance, autocommit=True, connect_timeout=3) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}_test" WITH (FORCE)')
            conn.execute(f'CREATE DATABASE "{name}_test"')
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL not available: {exc}")

    data = tmp_path_factory.mktemp("data")
    previous = {k: os.environ.get(k) for k in
                ("DATABASE_URL", "APP_REPORTS_DIRECTORY", "APP_RATE_LIMIT_ENABLED")}
    os.environ.update({
        "DATABASE_URL": url.rsplit("/", 1)[0] + f"/{name}_test",
        "APP_REPORTS_DIRECTORY": str(data / "reports"),
        "APP_RATE_LIMIT_ENABLED": "false",
    })
    settings.cache_clear()
    database.close_pool()

    from alembic import command
    from alembic.config import Config
    root = Path(__file__).resolve().parents[1]
    configuration = Config(str(root / "alembic.ini"))
    configuration.set_main_option("script_location", str(root / "migrations"))
    command.upgrade(configuration, "head")

    from fastapi.testclient import TestClient

    from geoportal import container
    from geoportal.main import create_app
    from geoportal.shared.domain.value_objects import LayerName, LayerSlug

    container.services.cache_clear()
    s = container.services()
    publisher = _Publisher()
    upload_layer = s.project_uploads._upload_layer
    upload_layer._publisher = publisher

    def withdraw(slug, wms):
        publisher.unpublish(LayerName.from_qualified(wms, "uploads"))
        return upload_layer._repository.delete(LayerSlug(slug))

    s.delete_project._withdraw_layer = withdraw
    s.reports._tasks = _Synchronous()
    s.indexer._embeddings = _Embeddings()
    s.chat._embeddings = _Embeddings()
    s.chat._writer = _Writer()
    s.chat._max_distance = 1.0

    with TestClient(create_app()) as client:
        yield client, publisher, data / "reports"

    database.close_pool()
    container.services.cache_clear()
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    settings.cache_clear()


def _geotiff() -> bytes:
    from PIL import Image
    from PIL.TiffImagePlugin import ImageFileDirectory_v2
    ifd = ImageFileDirectory_v2()
    ifd[33550] = (0.5, 0.5, 0.0)
    ifd.tagtype[33550] = 12
    ifd[33922] = (0.0, 0.0, 0.0, 556_000.0, 9_490_500.0, 0.0)
    ifd.tagtype[33922] = 12
    ifd[34735] = (1, 1, 0, 2, 1024, 0, 1, 1, 3072, 0, 1, 32718)
    ifd.tagtype[34735] = 3
    b = io.BytesIO()
    Image.new("RGBA", (100, 100), (1, 2, 3, 255)).save(b, format="TIFF", tiffinfo=ifd)
    return b.getvalue()


def _events(response) -> list[tuple[str, dict]]:
    events = []
    for block in response.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


SPANISH = {"Accept-Language": "es-PE,es;q=0.9"}


def test_complete_flow(environment):
    c, publisher, reports = environment
    A = "/api/v1/projects"

    # --- projects ----------------------------------------------------------------
    r = c.post(A, json={"name": "  "})
    assert r.status_code == 400 and r.json()["message"] == "The project needs a name."
    assert r.headers["content-language"] == "en"
    assert r.headers["content-security-policy"].startswith("default-src 'none'")
    r = c.post(A, json={"name": "  "}, headers=SPANISH)
    assert r.json()["message"] == "El proyecto necesita un nombre."
    assert r.headers["content-language"] == "es"
    p = c.post(A, json={"name": "Aguajales de Parinari"}).json()
    assert p["slug"] == "aguajales-de-parinari"
    assert c.post(A, json={"name": "Aguajales de Parinari"}).json()["slug"] == "aguajales-de-parinari-2"
    other = c.post(A, json={"name": "Another project"}).json()["id"]
    pid = p["id"]

    # --- preview -----------------------------------------------------------------
    r = c.post(f"{A}/{pid}/reports/previews", files={"report": ("x.pdf", b"i am not a pdf")})
    assert r.status_code == 400 and "is not a PDF" in r.json()["message"]
    pdf = PARINARI_V4.read_bytes()
    preview = c.post(f"{A}/{pid}/reports/previews",
                     files={"report": ("report.pdf", pdf, "application/pdf")},
                     headers=SPANISH).json()
    assert preview["flight"]["code"] == "parinari-z1-v4" and preview["pages"] == 6
    assert preview["images"] == {"total": 200, "ok": 154, "failed": 46, "pending": 0}
    assert any(not f["readable"] for f in preview["facts"])
    assert preview["facts"][0]["label"] == "Total de imágenes"
    assert preview["notes"] == ["Al confirmar se registrará el vuelo «parinari-z1-v4» en este proyecto."]
    assert all(isinstance(w["message"], str) for w in preview["warnings"])
    token = preview["token"]
    png = c.get(f"{A}/{pid}/reports/previews/{token}/pages/2")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert c.get(f"{A}/{other}/reports/previews/{token}").status_code == 404
    assert c.get(f"{A}/{pid}/flights").json() == []  # the preview registers nothing

    # --- confirmation, extraction and indexing (synchronous in the test) -------------
    confirmed = c.post(f"{A}/{pid}/reports/previews/{token}/confirm")
    assert confirmed.status_code == 201 and confirmed.json()["flightCreated"]
    fid = confirmed.json()["flightId"]
    status = c.get(f"{A}/{pid}/flights/{fid}/report/status").json()
    assert status["status"] == "READY" and status["indexStatus"] == "READY"
    assert status["chatAvailable"] and status["fragmentCount"] > 200
    assert c.post(f"{A}/{pid}/reports/previews/{token}/confirm").status_code == 404
    assert c.get(f"{A}/{other}/flights/{fid}/report/status").status_code == 404
    assert len(c.get(f"{A}/{pid}/flights/{fid}/image-results.geojson").json()["features"]) == 200
    assert c.get(f"{A}/{pid}/flights/{fid}/report/pages/1").status_code == 200
    summary = c.get(f"{A}/{pid}/flights/{fid}/summary").json()
    assert summary["facts"][0]["label"] == "Total images"

    # --- chat ----------------------------------------------------------------------
    r = c.post(f"{A}/{pid}/flights/{fid}/chat", json={"question": "árboles de aguaje estimados"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _events(r)
    assert [n for n, _ in events] == ["session", "sources", "token", "token", "result", "done"]
    result = events[-2][1]
    assert result["verified"] and result["sources"][0]["ref"] == "F1"
    assert c.post(f"{A}/{other}/flights/{fid}/chat", json={"question": "hello"}).status_code == 404

    # --- replacing the report archives the previous one ------------------------------
    t2 = c.post(f"{A}/{pid}/reports/previews",
                files={"report": ("report.pdf", pdf, "application/pdf")}).json()
    assert t2["flight"]["hasReport"] and t2["notes"]
    confirmed2 = c.post(f"{A}/{pid}/reports/previews/{t2['token']}/confirm").json()
    assert confirmed2["report"]["archivedPreviousFile"]
    t3 = c.post(f"{A}/{pid}/reports/previews",
                files={"report": ("r.pdf", pdf, "application/pdf")}).json()["token"]
    assert c.delete(f"{A}/{pid}/reports/previews/{t3}").status_code == 204
    assert c.get(f"{A}/{pid}/reports/previews/{t3}").status_code == 404

    # --- layer: published, linked to the only flight and withdrawn with the project ----
    r = c.post(f"{A}/{pid}/uploads", files={"layer": ("heatmap_cobertura_pct.tif", _geotiff())},
               data={"type": "ORTHOMOSAIC"})
    assert r.status_code == 201, r.text
    assert r.json()["flightId"] == fid and publisher.published
    assert r.json()["layer"]["slug"].startswith("upload-")
    layers = c.get(f"{A}/{pid}/layers", headers=SPANISH).json()
    assert layers[0]["flightCode"] == "parinari-z1-v4" and layers[0]["bands"] == 4
    assert layers[0]["productLabel"] == "Ortomosaico de dron"
    assert c.post(f"{A}/{pid}/uploads", data={"type": "LIDAR"},
                  files={"layer": ("a.tif", _geotiff())}).status_code == 422
    project_summary = c.get(f"{A}/{pid}/summary").json()
    assert project_summary["layers"] == 1 and project_summary["chat"]["available"]
    assert "brings together 1 layer" in project_summary["text"]
    assert "reúne 1 capa" in c.get(f"{A}/{pid}/summary", headers=SPANISH).json()["text"]

    # --- delete: with GeoServer down nothing is deleted -------------------------------
    assert (reports / str(pid)).is_dir()
    publisher.down = True
    r = c.delete(f"{A}/{pid}")
    assert r.status_code == 503
    assert c.get(f"{A}/{pid}/layers").json()  # the project and its layer remain intact
    publisher.down = False

    # --- delete: EVERYTHING of the project disappears ---------------------------------
    deleted = c.delete(f"{A}/{pid}").json()
    assert deleted["withdrawnLayers"] == 1 and publisher.withdrawn
    assert deleted["reports"] == 1 and deleted["fragments"] > 200 and deleted["chatMessages"] >= 2
    assert deleted["deletedPdfs"] >= 2  # the current one and the replaced one
    assert not (reports / str(pid)).exists()
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        for table, column in (("rag.fragments", "project_id"), ("rag.reports", "project_id"),
                              ("rag.image_results", "project_id"),
                              ("rag.summary_facts", "project_id"),
                              ("rag.chat_sessions", "project_id"), ("flights", "project_id"),
                              ("uploads", "project_id")):
            n = conn.execute(f"SELECT count(*) FROM {table} WHERE {column} = %s", (pid,)).fetchone()[0]
            assert n == 0, f"{table} keeps {n} row(s) of the project"
    assert c.delete(f"{A}/{pid}").status_code == 404


def test_body_too_large_and_errors(environment):
    c, _, _ = environment
    r = c.post("/api/v1/projects/1/reports/previews", content=b"x" * 10,
               headers={"Content-Length": str(500 * 1024 * 1024),
                        "Content-Type": "multipart/form-data; boundary=x"})
    assert r.status_code == 413 and "maximum allowed size" in r.json()["message"]
    r = c.post("/api/v1/projects/1/reports/previews", content=b"x" * 10,
               headers={"Content-Length": str(500 * 1024 * 1024), **SPANISH,
                        "Content-Type": "multipart/form-data; boundary=x"})
    assert "tamaño máximo" in r.json()["message"]
    assert c.get("/api/v1/layers/NOT-VALID").status_code == 400
    assert c.get("/api/v1/layers/does-not-exist").json()["status"] == 404
    assert c.put("/api/v1/projects/1").status_code == 405
    assert c.get("/api/v1/layers/upload-x/pixel", params={"lon": "abc", "lat": 0}).json()["details"]
