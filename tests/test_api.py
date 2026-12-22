"""End-to-end API against an isolated test database (<database>_test)."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from .conftest import LAYER, REPORT

pytestmark = pytest.mark.db

ADMIN_EMAIL = "admin@geoportal.test"
ADMIN_FIRST_PASSWORD = "first start passphrase"
ADMIN_PASSWORD = "a long admin passphrase"


class _Embeddings:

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
def environment():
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

    previous = {k: os.environ.get(k) for k in
                ("DATABASE_URL", "APP_RATE_LIMIT_ENABLED", "APP_REPORTS_MAX_SIZE_MB",
                 "APP_ADMIN_EMAIL", "APP_ADMIN_PASSWORD")}
    os.environ.update({
        "DATABASE_URL": url.rsplit("/", 1)[0] + f"/{name}_test",
        "APP_RATE_LIMIT_ENABLED": "false",
        "APP_REPORTS_MAX_SIZE_MB": "5",
        "APP_ADMIN_EMAIL": ADMIN_EMAIL,
        "APP_ADMIN_PASSWORD": ADMIN_FIRST_PASSWORD,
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

    container.services.cache_clear()
    s = container.services()
    s.reports._tasks = _Synchronous()
    s.indexer._embeddings = _Embeddings()
    s.chat._embeddings = _Embeddings()
    s.chat._writer = _Writer()
    s.chat._max_distance = 1.0

    with TestClient(create_app()) as client:
        assert client.post("/api/v1/auth/session", json={
            "email": ADMIN_EMAIL, "password": ADMIN_FIRST_PASSWORD}).status_code == 200
        assert client.put("/api/v1/auth/me/password", json={
            "currentPassword": ADMIN_FIRST_PASSWORD,
            "newPassword": ADMIN_PASSWORD}).status_code == 200
        yield client

    database.close_pool()
    container.services.cache_clear()
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    settings.cache_clear()


def _events(response) -> list[tuple[str, dict]]:
    events = []
    for block in response.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


SPANISH = {"Accept-Language": "es-PE,es;q=0.9"}


def test_complete_flow(environment, report):
    c = environment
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

    # --- preview: it registers nothing ----------------------------------------------
    json_, kml = REPORT.read_bytes(), LAYER.read_bytes()
    for content, word in ((b"not json", "JSON válido"),
                          (b"{}", "reporte de vuelo de Telepalma"), (b"", "vacío"),
                          (b" " * (6 * 1024 * 1024), "tamaño máximo")):
        r = c.post(f"{A}/{pid}/reports/previews", files={"report": ("datos_vuelo.json", content)},
                   headers=SPANISH)
        assert r.status_code in (400, 413) and word in r.json()["message"], r.text
    r = c.post(f"{A}/{pid}/reports/previews", files={"report": ("datos_vuelo.json", json_)},
               headers=SPANISH)
    preview = r.json()
    assert r.status_code == 200 and preview["flight"]["code"] == "prueba-z1-v1"
    assert preview["images"] == {"total": 18, "ok": 16, "failed": 2}
    assert preview["facts"][0] == {"key": "total_images", "label": "Total de imágenes",
                                   "value": "18", "unit": None}
    assert preview["notes"] == ["Al confirmar se registrará el vuelo «prueba-z1-v1» en este proyecto."]
    assert preview["warnings"] == []
    assert c.get(f"{A}/{pid}/flights").json() == []

    # --- upload and indexing (synchronous in the test) ---------------------------------
    # A rejected report leaves nothing half done: neither does its KML get in.
    r = c.post(f"{A}/{pid}/uploads", files={"report": ("x.json", b"{}"), "layer": ("a.kml", kml)})
    assert r.status_code == 400 and c.get(f"{A}/{pid}/vector-layers").json() == []
    r = c.post(f"{A}/{pid}/uploads", files={"report": ("datos_vuelo.json", json_)}, headers=SPANISH)
    assert r.status_code == 201 and r.json()["report"]["images"] == 18 and r.json()["layer"] is None
    assert r.json()["notes"] == ["Se registró el vuelo «prueba-z1-v1» a partir del reporte."]
    fid = r.json()["flightId"]
    status = c.get(f"{A}/{pid}/flights/{fid}/report/status").json()
    assert status["reportId"] and status["indexStatus"] == "READY"
    assert status["chatAvailable"] and status["fragmentCount"] > 30
    flight = c.get(f"{A}/{pid}/flights").json()[0]
    assert (flight["palms"], flight["photos"], flight["filename"]) == (90, 16, "datos_vuelo.json")
    assert flight["chatAvailable"] and flight["capturedOn"] == "2025-12-11"
    assert c.get(f"{A}/{other}/flights/{fid}/report/status").status_code == 404
    points = c.get(f"{A}/{pid}/flights/{fid}/image-results.geojson").json()["features"]
    assert len(points) == 16 and set(points[0]["properties"]) == {"image_index", "filename", "palms"}
    for gone in (f"{A}/{pid}/flights/{fid}/report/pages/1", f"{A}/{pid}/reports/previews/x/pages/1"):
        assert c.get(gone).status_code == 404

    # --- chat ----------------------------------------------------------------------
    r = c.post(f"{A}/{pid}/flights/{fid}/chat", json={"question": "cuántas palmeras hay de cada especie"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _events(r)
    assert [n for n, _ in events] == ["session", "sources", "token", "token", "result", "done"]
    result = events[-2][1]
    assert result["verified"] and result["sources"][0]["ref"] == "F1"
    assert any(": 41 palmeras" in s["excerpt"] for s in result["sources"])
    assert c.post(f"{A}/{other}/flights/{fid}/chat", json={"question": "hello"}).status_code == 404

    # --- a single report per project -------------------------------------------------
    def upload(**extra):
        return c.post(f"{A}/{pid}/uploads", headers=SPANISH,
                      files={"report": ("datos_vuelo.json", json_), **extra})

    r = c.post(f"{A}/{pid}/reports/previews", files={"report": ("d.json", json_)}, headers=SPANISH)
    assert r.status_code == 409 and "ya tiene su reporte" in r.json()["message"]
    assert upload(layer=("a.kml", _KML)).status_code == 409
    assert c.get(f"{A}/{pid}/vector-layers").json() == []  # nothing is left half done

    # --- only one that could not be processed gives its place --------------------------
    import psycopg

    from geoportal import container
    from geoportal.reports.domain.exceptions import ReportAlreadyUploaded
    repository = container.services().reports._reports
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute("UPDATE rag.reports SET index_status = 'FAILED' WHERE project_id = %s", (pid,))
    r = c.post(f"{A}/{pid}/reports/previews", files={"report": ("d.json", json_)}, headers=SPANISH)
    assert "no se pudo procesar" in r.json()["notes"][0]
    failed = [f["flightId"] for f in c.get(f"{A}/{pid}/flights").json()]
    assert "Se eliminó el reporte anterior, que no se pudo procesar." in upload().json()["notes"]
    # Two at once: the second does not take the place of a valid one.
    with pytest.raises(ReportAlreadyUploaded):
        repository.register(pid, report, "late.json", failed)
    flights = c.get(f"{A}/{pid}/flights").json()
    assert [(f["indexStatus"], f["indexProgress"]) for f in flights] == [("READY", None)]
    fid = flights[0]["flightId"]
    assert c.post(f"{A}/{pid}/flights/{fid}/chat", json={"question": "aguaje"}).status_code == 200

    # --- only KML layers: images are refused and nothing is registered ------------------
    for name, content, word in (("a.kml", b"II*\x00" + b"\0" * 60, "TIFF"),
                                ("a.kmz", b"PK\x03\x04" + b"\0" * 60, "KMZ")):
        r = c.post(f"{A}/{pid}/uploads", files={"layer": (name, content)}, headers=SPANISH)
        assert r.status_code == 422 and word in r.json()["message"]
    for gone in (f"{A}/{pid}/layers", f"{A}/{pid}/flights/{fid}/validation"):
        assert c.get(gone).status_code == 404

    # --- summary ----------------------------------------------------------------------
    project_summary = c.get(f"{A}/{pid}/summary").json()
    assert project_summary["layers"] == 0 and project_summary["chat"]["available"]
    assert "does not have its KML layer yet; its report places" in project_summary["text"]
    assert c.post(f"{A}/{pid}/uploads", files={"layer": ("a.kml", _KML)}).status_code == 201
    project_summary = c.get(f"{A}/{pid}/summary", headers=SPANISH).json()
    assert project_summary["layers"] == 1 and "tiene su capa KML" in project_summary["text"]

    # --- delete: EVERYTHING of the project disappears ---------------------------------
    deleted = c.delete(f"{A}/{pid}").json()
    assert deleted["vectorLayers"] == 1
    assert deleted["reports"] == 1 and deleted["fragments"] > 30 and deleted["chatMessages"] >= 2
    assert "1 flight report(s)" in deleted["message"]
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        for table, column in (("rag.fragments", "project_id"), ("rag.reports", "project_id"),
                              ("rag.image_results", "project_id"),
                              ("rag.summary_facts", "project_id"),
                              ("rag.chat_sessions", "project_id"), ("flights", "project_id"),
                              ("vector_layers", "project_id")):
            n = conn.execute(f"SELECT count(*) FROM {table} WHERE {column} = %s", (pid,)).fetchone()[0]
            assert n == 0, f"{table} keeps {n} row(s) of the project"
    assert c.delete(f"{A}/{pid}").status_code == 404


_KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document>
  <NetworkLink><Link><href>http://169.254.169.254/latest/</href></Link></NetworkLink>
  <Placemark><name>Parcela 1</name>
    <description><![CDATA[<b>Zona</b> norte<script>alert(1)</script>]]></description>
    <ExtendedData><Data name="area_ha"><value>12.5</value></Data></ExtendedData>
    <Polygon><outerBoundaryIs><LinearRing><coordinates>
      -74.5,-4.6,0 -74.4,-4.6,0 -74.4,-4.5,0 -74.5,-4.5,0 -74.5,-4.6,0
    </coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>
  <Placemark><name>Pozo</name><Point><coordinates>-74.45,-4.55,0</coordinates></Point></Placemark>
</Document></kml>""".encode()


def test_report_and_layer_of_the_same_flight(environment):
    c = environment
    A = "/api/v1/projects"
    json_, kml = REPORT.read_bytes(), LAYER.read_bytes()
    other = kml.replace("<value>Huasaí</value>".encode(), "<value>Aguaje</value>".encode())

    def project(name):
        return c.post(A, json={"name": name}).json()["id"]

    def upload(pid, **files):
        r = c.post(f"{A}/{pid}/uploads", files=files, headers=SPANISH)
        assert r.status_code == 201, r.text
        return r.json()

    # --- in one gesture ---------------------------------------------------------------
    r = upload(project("Inventario"), report=("datos_vuelo.json", json_), layer=("palmeras.kml", kml))
    assert r["flightCode"] == "prueba-z1-v1" and r["layer"]["features"] == 90
    assert not any("no coinciden" in n for n in r["notes"])

    # --- of different flights: it is warned, whichever arrives first ------------------
    r = upload(project("A la vez"), report=("d.json", json_), layer=("palmeras.kml", other))
    assert sum("no coinciden" in n for n in r["notes"]) == 1
    pid = project("Mezcla")
    upload(pid, layer=("palmeras.kml", other))
    preview = c.post(f"{A}/{pid}/reports/previews", headers=SPANISH,
                     files={"report": ("d.json", json_)}).json()
    assert len(preview["warnings"]) == 1 and "Huasaí: 41" in preview["warnings"][0]
    pid = project("Mezcla al revés")
    upload(pid, report=("d.json", json_))
    assert any("no coinciden" in n for n in upload(pid, layer=("palmeras.kml", other))["notes"])


def test_reports_of_earlier_versions_keep_their_chat(environment):
    """The migration drops files, pages and states; figures, index and conversation stay."""
    import psycopg
    from alembic import command
    from alembic.config import Config

    c = environment
    A = "/api/v1/projects"
    pid = c.post(A, json={"name": "Reporte antiguo"}).json()["id"]
    fid = c.post(f"{A}/{pid}/uploads", files={"report": ("r.json", REPORT.read_bytes())}).json()["flightId"]
    root = Path(__file__).resolve().parents[1]
    configuration = Config(str(root / "alembic.ini"))
    configuration.set_main_option("script_location", str(root / "migrations"))
    command.downgrade(configuration, "0005")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute("UPDATE rag.reports SET template_version = 'tpl-0123' "
                     "WHERE project_id = %s", (pid,))
        conn.execute("DELETE FROM rag.summary_facts WHERE project_id = %s AND fact_key LIKE 'palms%%'",
                     (pid,))
        conn.execute("UPDATE rag.fragments SET kind = 'PAGE', page = 1 WHERE project_id = %s "
                     "AND position = 1", (pid,))
        conn.execute("UPDATE rag.image_results SET status = 'FAILED', tree_count = NULL "
                     "WHERE project_id = %s AND image_index = 1", (pid,))
    command.upgrade(configuration, "head")

    flight = c.get(f"{A}/{pid}/flights").json()[0]
    assert flight["chatAvailable"] and flight["palms"] is None and flight["photos"] == 16
    assert len(c.get(f"{A}/{pid}/flights/{fid}/image-results.geojson").json()["features"]) == 16
    r = c.post(f"{A}/{pid}/flights/{fid}/chat", json={"question": "cuántas palmeras de cada especie"})
    assert _events(r)[-2][1]["sourceType"] == "SEMANTIC"
    r = c.post(f"{A}/{pid}/uploads", files={"layer": ("palmeras.kml", LAYER.read_bytes())},
               headers=SPANISH)
    assert r.status_code == 201 and not any("no coinciden" in n for n in r.json()["notes"])


def test_vector_layers(environment):
    c = environment
    A = "/api/v1/projects"
    pid = c.post(A, json={"name": "Linderos"}).json()["id"]
    other = c.post(A, json={"name": "Otro"}).json()["id"]

    # --- the name does not decide, the content does --------------------------------------
    r = c.post(f"{A}/{pid}/uploads", files={"layer": ("linderos.tif", _KML)},
               headers=SPANISH)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["layer"]["features"] == 2
    assert body["layer"]["title"] == "linderos" and body["layer"]["slug"].startswith("vector-")
    assert body["notes"][0] == "La capa KML se añadió al proyecto con 2 elemento(s)."
    assert any("NetworkLink" in n for n in body["notes"])
    slug = body["layer"]["slug"]

    layers = c.get(f"{A}/{pid}/vector-layers").json()
    assert [(v["slug"], v["polygonCount"], v["pointCount"]) for v in layers] == [(slug, 1, 1)]
    assert layers[0]["extent"] == {"minLon": -74.5, "minLat": -4.6, "maxLon": -74.4,
                                   "maxLat": -4.5}
    assert next(p for p in c.get(A).json() if p["id"] == pid)["vectorLayers"] == 1

    r = c.get(f"{A}/{pid}/vector-layers/{slug}/features.geojson")
    assert r.status_code == 200 and r.headers["content-type"] == "application/geo+json"
    collection = r.json()
    assert collection["type"] == "FeatureCollection" and len(collection["features"]) == 2
    plot = collection["features"][0]
    assert plot["geometry"]["type"] == "Polygon"
    assert plot["properties"] == {"name": "Parcela 1", "description": "Zona norte",
                                  "attributes": {"area_ha": "12.5"}}

    # --- isolation between projects ----------------------------------------------------
    assert c.get(f"{A}/{other}/vector-layers/{slug}/features.geojson").status_code == 404
    assert c.delete(f"{A}/{other}/vector-layers/{slug}").status_code == 404
    assert c.get(f"{A}/{other}/vector-layers").json() == []

    # --- a single KML per project; the database also refuses it -------------------------
    r = c.post(f"{A}/{pid}/uploads", files={"layer": ("second.kml", _KML)}, headers=SPANISH)
    assert r.status_code == 409 and "ya tiene su capa KML" in r.json()["message"]
    assert len(c.get(f"{A}/{pid}/vector-layers").json()) == 1
    from geoportal import container
    from geoportal.vectors.domain.exceptions import VectorLayerAlreadyUploaded
    from geoportal.vectors.domain.model.aggregates import new_vector_slug
    repository = container.services().vector_commands._repository
    twin = replace(repository.of_project(pid)[0], id=None, slug=new_vector_slug())
    with pytest.raises(VectorLayerAlreadyUploaded):
        repository.save(twin, [])

    # --- rejections that say what to fix -----------------------------------------------
    r = c.post(f"{A}/{other}/uploads", files={"layer": (
        "x.kml", b'<kml><Document><GroundOverlay><Icon><href>a.png</href></Icon>'
                 b'</GroundOverlay></Document></kml>')})
    assert r.status_code == 422 and "does not accept images" in r.json()["message"]
    r = c.post(f"{A}/{other}/uploads", files={"layer": (
        "x.kml", b'<?xml version="1.0"?><!DOCTYPE kml [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                 b'<kml>&x;</kml>')})
    assert r.status_code == 422 and "DOCTYPE" in r.json()["message"]
    r = c.post(f"{A}/{other}/uploads", files={"layer": ("x.kml", b"<gpx/>")})
    assert r.status_code == 422 and "KML layer (.kml)" in r.json()["message"]

    # --- delete one layer, then the project takes the rest with it ---------------------
    assert c.delete(f"{A}/{pid}/vector-layers/{slug}").status_code == 204
    assert c.get(f"{A}/{pid}/vector-layers").json() == []
    c.post(f"{A}/{pid}/uploads", files={"layer": ("again.kml", _KML)})
    deleted = c.delete(f"{A}/{pid}").json()
    assert deleted["vectorLayers"] == 1 and "1 vector layer(s) (KML)" in deleted["message"]
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        assert conn.execute("SELECT count(*) FROM vector_layers WHERE project_id = %s",
                            (pid,)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM vector_features f WHERE NOT EXISTS "
                            "(SELECT 1 FROM vector_layers v WHERE v.id = f.vector_layer_id)"
                            ).fetchone()[0] == 0


def test_delete_the_report(environment):
    c = environment
    A = "/api/v1/projects"
    pid = c.post(A, json={"name": "Wrong report"}).json()["id"]
    other = c.post(A, json={"name": "Neighbour"}).json()["id"]

    def upload():
        r = c.post(f"{A}/{pid}/uploads", files={"report": ("r.json", REPORT.read_bytes())})
        assert r.status_code == 201, r.text
        return r.json()["flightId"]

    fid = upload()
    assert c.post(f"{A}/{pid}/uploads", files={"layer": ("a.kml", _KML)}).status_code == 201
    assert c.post(f"{A}/{pid}/flights/{fid}/chat", json={"question": "aguaje"}).status_code == 200

    route = f"{A}/{pid}/flights/{fid}/report"
    assert c.delete(f"{A}/{other}/flights/{fid}/report").status_code == 404
    from fastapi.testclient import TestClient
    assert TestClient(c.app).delete(route).status_code in (401, 404)  # a visitor cannot
    assert len(c.get(f"{A}/{pid}/flights").json()) == 1

    assert c.delete(route).status_code == 204
    assert c.get(f"{A}/{pid}/flights").json() == []
    assert len(c.get(f"{A}/{pid}/vector-layers").json()) == 1  # the KML stays
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        for table in ("rag.reports", "rag.fragments", "rag.image_results", "rag.chat_sessions"):
            assert conn.execute(f"SELECT count(*) FROM {table} WHERE project_id = %s",
                                (pid,)).fetchone()[0] == 0, table
    assert c.delete(route).status_code == 404
    assert upload() != fid  # the right one can be uploaded now


def test_body_too_large_and_errors(environment):
    c = environment
    r = c.post("/api/v1/projects/1/reports/previews", content=b"x" * 10,
               headers={"Content-Length": str(500 * 1024 * 1024),
                        "Content-Type": "multipart/form-data; boundary=x"})
    assert r.status_code == 413 and "maximum allowed size" in r.json()["message"]
    r = c.post("/api/v1/projects/1/reports/previews", content=b"x" * 10,
               headers={"Content-Length": str(500 * 1024 * 1024), **SPANISH,
                        "Content-Type": "multipart/form-data; boundary=x"})
    assert "tamaño máximo" in r.json()["message"]
    assert c.get("/api/v1/projects/999999/summary").json()["status"] == 404
    assert c.get("/api/v1/layers").status_code == 404  # the orthophoto catalog is withdrawn
    assert c.patch("/api/v1/projects/1").status_code == 405
    assert c.get("/api/v1/projects/abc/summary").json()["details"]
    assert c.get("/actuator/health/readiness").json() == {"status": "UP", "components": {"db": "UP"}}


def _sign_in(c, email, password):
    return c.post("/api/v1/auth/session", json={"email": email, "password": password})


def test_publishers_and_visibility(environment):
    from fastapi.testclient import TestClient

    from geoportal.main import create_app

    c = environment
    A, U = "/api/v1/projects", "/api/v1/users"

    # --- the administrator ------------------------------------------------------------
    me = c.get("/api/v1/auth/me").json()
    assert me["role"] == "ADMIN" and me["mustChangePassword"] is False
    assert "passwordHash" not in me and "password_hash" not in me
    users = c.get(U).json()
    assert [u["role"] for u in users] == ["ADMIN"]

    # --- creating a publisher: temporary password, returned once -----------------------
    r = c.post(U, json={"firstNames": " Ana  María ", "lastNames": "Ríos Paredes",
                        "email": "Ana.Rios@Inictel.edu.pe"}, headers=SPANISH)
    assert r.status_code == 201, r.text
    ana, temporary = r.json()["user"], r.json()["temporaryPassword"]
    assert ana["firstNames"] == "Ana María" and ana["email"] == "ana.rios@inictel.edu.pe"
    assert ana["mustChangePassword"] is True and len(temporary) == 8
    r = c.post(U, json={"firstNames": "Otra", "lastNames": "Ana", "email": "ana.rios@inictel.edu.pe"},
               headers=SPANISH)
    assert r.status_code == 409 and "ana.rios@inictel.edu.pe" in r.json()["message"]
    assert c.post(U, json={"firstNames": "X", "lastNames": "Y", "email": "no-at-sign"}
                  ).status_code == 400

    # Admin project, then the visitor's view.
    admin_draft = c.post(A, json={"name": "Borrador del administrador"}).json()
    assert admin_draft["status"] == "DRAFT" and admin_draft["canEdit"] is True

    with TestClient(create_app()) as visitor, TestClient(create_app()) as other:
        # --- visitors: published only, read only --------------------------------------
        assert visitor.get("/api/v1/auth/me").status_code == 204
        assert all(p["status"] == "PUBLISHED" and p["canEdit"] is False
                   for p in visitor.get(A).json())
        assert admin_draft["id"] not in [p["id"] for p in visitor.get(A).json()]
        assert visitor.get(f"{A}/{admin_draft['id']}/summary").status_code == 404
        r = visitor.post(A, json={"name": "Intruso"}, headers=SPANISH)
        assert r.status_code == 401 and "Inicie sesión" in r.json()["message"]
        assert visitor.delete(f"{A}/{admin_draft['id']}").status_code == 401

        # --- sign in: same answer for a wrong password and an unknown email ---------
        wrong = _sign_in(visitor, "ana.rios@inictel.edu.pe", "not the password")
        unknown = _sign_in(visitor, "nobody@inictel.edu.pe", "not the password")
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json()["message"] == unknown.json()["message"]

        # --- the publisher: temporary password first ----------------------------------
        r = _sign_in(visitor, "ANA.RIOS@inictel.edu.pe", temporary)
        assert r.status_code == 200 and r.json()["mustChangePassword"] is True
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie and "path=/api" in cookie
        r = visitor.post(A, json={"name": "Antes de cambiar"}, headers=SPANISH)
        assert r.status_code == 403 and "contraseña temporal" in r.json()["message"]
        r = visitor.put("/api/v1/auth/me/password",
                        json={"currentPassword": temporary, "newPassword": "1234567890"})
        assert r.status_code == 400
        r = visitor.put("/api/v1/auth/me/password",
                        json={"currentPassword": temporary, "newPassword": "aguajes del norte 2026"})
        assert r.status_code == 200 and r.json()["mustChangePassword"] is False
        ana_project = visitor.post(A, json={"name": "Aguajal de Ana"}).json()
        pid = ana_project["id"]
        assert ana_project["status"] == "DRAFT" and ana_project["ownerName"] == "Ana María Ríos Paredes"

        # Her own draft: visible and editable for her, invisible for the public.
        assert pid in [p["id"] for p in visitor.get(A).json()]
        assert other.get(f"{A}/{pid}/vector-layers").status_code == 404
        r = visitor.post(f"{A}/{pid}/uploads", files={"layer": ("ana.kml", _KML)})
        assert r.status_code == 201, r.text
        r = visitor.put(f"{A}/{pid}", json={"name": "Aguajal de Ana (2026)",
                                            "description": "Vuelo de diciembre"})
        assert r.json()["name"] == "Aguajal de Ana (2026)" and r.json()["slug"] == "aguajal-de-ana"

        # Another publisher's (the administrator's) project: not hers.
        r = visitor.put(f"{A}/{admin_draft['id']}", json={"name": "Mío"})
        assert r.status_code == 404  # a draft of someone else does not exist for her
        c.put(f"{A}/{admin_draft['id']}/publication")
        r = visitor.delete(f"{A}/{admin_draft['id']}", headers=SPANISH)
        assert r.status_code == 403 and "otro publicador" in r.json()["message"]
        assert visitor.get(U).status_code == 403  # the users are the administrator's

        # --- publication -----------------------------------------------------------------
        r = visitor.put(f"{A}/{pid}/publication")
        assert r.json()["status"] == "PUBLISHED" and r.json()["publishedAt"]
        public = next(p for p in other.get(A).json() if p["id"] == pid)
        assert public["canEdit"] is False and public["vectorLayers"] == 1
        assert other.get(f"{A}/{pid}/vector-layers").status_code == 200
        assert other.delete(f"{A}/{pid}").status_code == 401

        # --- a forged change from another site is anonymous -------------------------------
        r = visitor.put(f"{A}/{pid}", json={"name": "CSRF"},
                        headers={"Origin": "https://evil.example"})
        assert r.status_code == 401

        # --- the administrator resets her password: her sessions end ----------------------
        r = c.post(f"{U}/{ana['id']}/password-reset")
        new_temporary = r.json()["temporaryPassword"]
        assert new_temporary != temporary and r.json()["user"]["mustChangePassword"] is True
        assert visitor.get("/api/v1/auth/me").status_code == 204
        assert c.post(f"{U}/{c.get('/api/v1/auth/me').json()['id']}/password-reset"
                      ).status_code == 403  # the administrator is protected

        # --- the administrator cannot be deleted; a publisher, only with confirmation -----
        admin_id = c.get("/api/v1/auth/me").json()["id"]
        assert c.request("DELETE", f"{U}/{admin_id}",
                         json={"confirmEmail": ADMIN_EMAIL}).status_code == 403
        r = c.request("DELETE", f"{U}/{ana['id']}", json={"confirmEmail": "otra@x.pe"})
        assert r.status_code == 400
        summary = next(u for u in c.get(U).json() if u["id"] == ana["id"])
        assert summary["projects"] == 1 and summary["publishedProjects"] == 1
        r = c.request("DELETE", f"{U}/{ana['id']}",
                      json={"confirmEmail": "ANA.RIOS@inictel.edu.pe"})
        assert r.status_code == 200 and r.json() == {"projects": 1}
        assert pid not in [p["id"] for p in other.get(A).json()]
        assert _sign_in(other, "ana.rios@inictel.edu.pe", new_temporary).status_code == 401

    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        assert conn.execute("SELECT count(*) FROM projects WHERE id = %s", (pid,)).fetchone()[0] == 0
        # The database itself refuses a second administrator or deleting the one there is.
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute("DELETE FROM users WHERE role = 'ADMIN'")
        conn.rollback()
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("INSERT INTO users (first_names, last_names, email, password_hash, role) "
                         "VALUES ('B', 'C', 'b@c.pe', 'x', 'ADMIN')")


def test_own_profile_and_lockout(environment):
    c = environment
    r = c.put("/api/v1/auth/me", json={"firstNames": "Néstor", "lastNames": "Velarde",
                                       "email": "Admin@Geoportal.test"})
    assert r.status_code == 200 and r.json()["email"] == ADMIN_EMAIL
    assert r.json()["firstNames"] == "Néstor"

    from fastapi.testclient import TestClient

    from geoportal.main import create_app
    with TestClient(create_app()) as stranger:
        for _ in range(5):
            assert _sign_in(stranger, ADMIN_EMAIL, "guessing wrong").status_code == 401
        r = _sign_in(stranger, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert r.status_code == 429  # even the right password waits now
        # Only that address from that client: other accounts can still sign in.
        assert _sign_in(stranger, "someone@else.pe", "guessing wrong").status_code == 401
    # The session already open is not affected.
    assert c.get("/api/v1/auth/me").status_code == 200
    with TestClient(create_app()) as leaving:
        leaving.cookies.update(c.cookies)
        assert leaving.delete("/api/v1/auth/session").status_code == 204
    assert c.get("/api/v1/auth/me").status_code == 204  # signing out ends it on the server
