"""End-to-end API against an isolated test database (<database>_test)."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path

import pytest

from .conftest import PARINARI_V4

pytestmark = pytest.mark.db

ADMIN_EMAIL = "admin@geoportal.test"
ADMIN_FIRST_PASSWORD = "first start passphrase"
ADMIN_PASSWORD = "a long admin passphrase"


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
                ("DATABASE_URL", "APP_REPORTS_DIRECTORY", "APP_RATE_LIMIT_ENABLED",
                 "APP_ADMIN_EMAIL", "APP_ADMIN_PASSWORD")}
    os.environ.update({
        "DATABASE_URL": url.rsplit("/", 1)[0] + f"/{name}_test",
        "APP_REPORTS_DIRECTORY": str(data / "reports"),
        "APP_RATE_LIMIT_ENABLED": "false",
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
        assert client.post("/api/v1/auth/session", json={
            "email": ADMIN_EMAIL, "password": ADMIN_FIRST_PASSWORD}).status_code == 200
        assert client.put("/api/v1/auth/me/password", json={
            "currentPassword": ADMIN_FIRST_PASSWORD,
            "newPassword": ADMIN_PASSWORD}).status_code == 200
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


def test_vector_layers(environment):
    c, publisher, _ = environment
    A = "/api/v1/projects"
    pid = c.post(A, json={"name": "Linderos"}).json()["id"]
    other = c.post(A, json={"name": "Otro"}).json()["id"]
    published_before = len(publisher.published)

    # --- upload through the same route as the rasters; the name does not decide -----
    r = c.post(f"{A}/{pid}/uploads", files={"layer": ("linderos.tif", _KML)},
               data={"type": "HEATMAP"}, headers=SPANISH)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["layer"]["kind"] == "VECTOR" and body["layer"]["features"] == 2
    assert body["layer"]["title"] == "linderos" and body["layer"]["slug"].startswith("vector-")
    assert body["notes"][0] == "La capa KML se añadió al proyecto con 2 elemento(s)."
    assert any("NetworkLink" in n for n in body["notes"])
    assert len(publisher.published) == published_before  # GeoServer is not touched
    slug = body["layer"]["slug"]

    layers = c.get(f"{A}/{pid}/vector-layers").json()
    assert [(v["slug"], v["polygonCount"], v["pointCount"]) for v in layers] == [(slug, 1, 1)]
    assert layers[0]["extent"] == {"minLon": -74.5, "minLat": -4.6, "maxLon": -74.4,
                                   "maxLat": -4.5}
    assert c.get(f"{A}/{pid}/layers").json() == []  # the raster list is not mixed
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

    # --- rejections that say what to fix -----------------------------------------------
    r = c.post(f"{A}/{pid}/uploads", files={"layer": (
        "x.kml", b'<kml><Document><GroundOverlay><Icon><href>a.png</href></Icon>'
                 b'</GroundOverlay></Document></kml>')})
    assert r.status_code == 422 and "KMZ" in r.json()["message"]
    r = c.post(f"{A}/{pid}/uploads", files={"layer": (
        "x.kml", b'<?xml version="1.0"?><!DOCTYPE kml [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
                 b'<kml>&x;</kml>')})
    assert r.status_code == 422 and "DOCTYPE" in r.json()["message"]
    r = c.post(f"{A}/{pid}/uploads", files={"layer": ("x.kml", b"<gpx/>")})
    assert r.status_code == 422 and "KML (.kml)" in r.json()["message"]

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
    assert c.patch("/api/v1/projects/1").status_code == 405
    assert c.get("/api/v1/layers/upload-x/pixel", params={"lon": "abc", "lat": 0}).json()["details"]


def _sign_in(c, email, password):
    return c.post("/api/v1/auth/session", json={"email": email, "password": password})


def test_publishers_and_visibility(environment):
    from fastapi.testclient import TestClient

    from geoportal.main import create_app

    c, _, _ = environment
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
    c, _, _ = environment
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
