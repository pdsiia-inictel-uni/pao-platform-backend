"""API de punta a punta contra una base de datos de prueba aislada (`<base>_test`).

Se usa PostgreSQL de verdad —PostGIS y pgvector incluidos—, y dobles solo para
lo que está fuera del proceso: GeoServer (publicar) y Ollama (embeddings y
redacción). Si la base no está disponible, se omite.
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


class _Publicador:
    def __init__(self):
        self.publicadas, self.retiradas = [], []
        self.caido = False

    def publicar(self, nombre, archivo, formato):
        self.publicadas.append(nombre.cualificado)

    def despublicar(self, nombre):
        if self.caido:
            from geoportal.compartido.application.excepciones import ServidorMapasNoDisponible
            raise ServidorMapasNoDisponible("GeoServer no responde")
        self.retiradas.append(nombre.cualificado)


class _Embeddings:
    """Bolsa de palabras con hash: determinista y suficiente para que la
    pregunta encuentre el fragmento que comparte sus palabras."""

    @staticmethod
    def _vector(texto: str) -> list[float]:
        v = [0.0] * 768
        for palabra in texto.lower().split():
            v[int(hashlib.md5(palabra.encode()).hexdigest(), 16) % 768] += 1.0
        norma = sum(x * x for x in v) ** 0.5 or 1.0
        return [x / norma for x in v]

    def de_documentos(self, fragmentos):
        return [self._vector(f"{f.titulo} {f.texto}") for f in fragmentos]

    def de_consulta(self, pregunta):
        return self._vector(pregunta)


class _Redactor:
    def en_streaming(self, sistema, usuario):
        yield "Según el reporte "
        yield "[F1]."


class _Sincrono:
    def lanzar(self, funcion, *argumentos):
        funcion(*argumentos)


@pytest.fixture(scope="module")
def entorno(tmp_path_factory):
    psycopg = pytest.importorskip("psycopg")
    import geoportal  # noqa: F401 — libpq en Windows
    from geoportal.compartido.infrastructure import db
    from geoportal.compartido.infrastructure.config import Ajustes, ajustes

    try:
        base = Ajustes()  # type: ignore[call-arg]
        url = base.database_url
        nombre = url.rsplit("/", 1)[1].split("?")[0]
        mantenimiento = url.rsplit("/", 1)[0] + "/postgres"
        with psycopg.connect(mantenimiento, autocommit=True, connect_timeout=3) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{nombre}_test" WITH (FORCE)')
            conn.execute(f'CREATE DATABASE "{nombre}_test"')
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL no disponible: {exc}")

    datos = tmp_path_factory.mktemp("datos")
    anteriores = {k: os.environ.get(k) for k in
                  ("DATABASE_URL", "APP_REPORTES_DIRECTORIO",
                   "APP_RATE_LIMIT_HABILITADO")}
    os.environ.update({
        "DATABASE_URL": url.rsplit("/", 1)[0] + f"/{nombre}_test",
        "APP_REPORTES_DIRECTORIO": str(datos / "reports"),
        "APP_RATE_LIMIT_HABILITADO": "false",
    })
    ajustes.cache_clear()
    db.cerrar_pool()

    from alembic import command
    from alembic.config import Config
    raiz = Path(__file__).resolve().parents[1]
    configuracion = Config(str(raiz / "alembic.ini"))
    configuracion.set_main_option("script_location", str(raiz / "migraciones"))
    command.upgrade(configuracion, "head")

    from fastapi.testclient import TestClient

    from geoportal import contenedor
    from geoportal.main import crear_app

    contenedor.servicios.cache_clear()
    s = contenedor.servicios()
    publicador = _Publicador()
    s.cargar_en_proyecto._cargar_ortofoto._publicador = publicador
    from geoportal.compartido.domain.vo import NombreCapa, SlugCapa

    def retirar(slug, wms):
        publicador.despublicar(NombreCapa.desde_cualificado(wms, "cargas"))
        return s.cargar_en_proyecto._cargar_ortofoto._repositorio.eliminar(SlugCapa(slug))

    s.eliminar_proyecto._retirar_capa = retirar
    s.gestion_de_reportes._tareas = _Sincrono()
    s.indexar._embeddings = _Embeddings()
    s.conversar._embeddings = _Embeddings()
    s.conversar._redactor = _Redactor()
    s.conversar._distancia_maxima = 1.0

    with TestClient(crear_app()) as cliente:
        yield cliente, publicador, datos / "reports"

    db.cerrar_pool()
    contenedor.servicios.cache_clear()
    for clave, valor in anteriores.items():
        if valor is None:
            os.environ.pop(clave, None)
        else:
            os.environ[clave] = valor
    ajustes.cache_clear()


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


def _eventos(respuesta) -> list[tuple[str, dict]]:
    eventos = []
    for bloque in respuesta.text.strip().split("\n\n"):
        lineas = dict(l.split(": ", 1) for l in bloque.splitlines())
        eventos.append((lineas["event"], json.loads(lineas["data"])))
    return eventos


def test_flujo_completo(entorno):
    c, publicador, reportes = entorno
    A = "/api/v1/proyectos"

    # --- proyectos ---------------------------------------------------------------
    r = c.post(A, json={"nombre": "  "})
    assert r.status_code == 400 and r.json()["message"] == "El proyecto necesita un nombre."
    assert r.headers["content-security-policy"].startswith("default-src 'none'")
    p = c.post(A, json={"nombre": "Aguajales de Parinari"}).json()
    assert p["slug"] == "aguajales-de-parinari"
    assert c.post(A, json={"nombre": "Aguajales de Parinari"}).json()["slug"] == "aguajales-de-parinari-2"
    otro = c.post(A, json={"nombre": "Otro proyecto"}).json()["id"]
    pid = p["id"]

    # --- vista previa ------------------------------------------------------------
    r = c.post(f"{A}/{pid}/reportes/previsualizacion", files={"reporte": ("x.pdf", b"no soy un pdf")})
    assert r.status_code == 400 and "no es un PDF" in r.json()["message"]
    pdf = PARINARI_V4.read_bytes()
    previa = c.post(f"{A}/{pid}/reportes/previsualizacion",
                    files={"reporte": ("reporte.pdf", pdf, "application/pdf")}).json()
    assert previa["vuelo"]["codigo"] == "parinari-z1-v4" and previa["paginas"] == 6
    assert previa["imagenes"] == {"total": 200, "ok": 154, "fallo": 46, "pendientes": 0}
    assert any(not h["legible"] for h in previa["hechos"])
    token = previa["token"]
    png = c.get(f"{A}/{pid}/reportes/previsualizacion/{token}/paginas/2")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert c.get(f"{A}/{otro}/reportes/previsualizacion/{token}").status_code == 404
    assert c.get(f"{A}/{pid}/vuelos").json() == []  # la vista previa no registra nada

    # --- confirmación, extracción e indexación (síncronas en la prueba) -----------------
    conf = c.post(f"{A}/{pid}/reportes/previsualizacion/{token}/confirmar")
    assert conf.status_code == 201 and conf.json()["vueloCreado"]
    vid = conf.json()["vueloId"]
    estado = c.get(f"{A}/{pid}/vuelos/{vid}/reporte/estado").json()
    assert estado["status"] == "READY" and estado["indexStatus"] == "READY"
    assert estado["chatDisponible"] and estado["fragmentCount"] > 200
    assert c.post(f"{A}/{pid}/reportes/previsualizacion/{token}/confirmar").status_code == 404
    assert c.get(f"{A}/{otro}/vuelos/{vid}/reporte/estado").status_code == 404
    assert len(c.get(f"{A}/{pid}/vuelos/{vid}/resultados-imagen.geojson").json()["features"]) == 200
    assert c.get(f"{A}/{pid}/vuelos/{vid}/reporte/paginas/1").status_code == 200

    # --- chat ----------------------------------------------------------------------
    r = c.post(f"{A}/{pid}/vuelos/{vid}/chat", json={"pregunta": "árboles de aguaje estimados"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    eventos = _eventos(r)
    assert [n for n, _ in eventos] == ["session", "sources", "token", "token", "result", "done"]
    resultado = eventos[-2][1]
    assert resultado["verified"] and resultado["sources"][0]["ref"] == "F1"
    assert c.post(f"{A}/{otro}/vuelos/{vid}/chat", json={"pregunta": "hola"}).status_code == 404

    # --- sustituir el reporte archiva el anterior -------------------------------------
    t2 = c.post(f"{A}/{pid}/reportes/previsualizacion",
                files={"reporte": ("reporte.pdf", pdf, "application/pdf")}).json()
    assert t2["vuelo"]["tieneReporte"] and t2["avisos"]
    conf2 = c.post(f"{A}/{pid}/reportes/previsualizacion/{t2['token']}/confirmar").json()
    assert conf2["reporte"]["archivoAnteriorArchivado"]
    t3 = c.post(f"{A}/{pid}/reportes/previsualizacion",
                files={"reporte": ("r.pdf", pdf, "application/pdf")}).json()["token"]
    assert c.delete(f"{A}/{pid}/reportes/previsualizacion/{t3}").status_code == 204
    assert c.get(f"{A}/{pid}/reportes/previsualizacion/{t3}").status_code == 404

    # --- capa: se publica, se asocia al único vuelo y se retira con el proyecto ----------
    r = c.post(f"{A}/{pid}/carga", files={"ortofoto": ("heatmap_cobertura_pct.tif", _geotiff())},
               data={"tipo": "ORTOMOSAICO"})
    assert r.status_code == 201, r.text
    assert r.json()["vueloId"] == vid and publicador.publicadas
    capas = c.get(f"{A}/{pid}/ortofotos").json()
    assert capas[0]["codigoVuelo"] == "parinari-z1-v4" and capas[0]["bandas"] == 4
    assert c.post(f"{A}/{pid}/carga", data={"tipo": "LIDAR"},
                  files={"ortofoto": ("a.tif", _geotiff())}).status_code == 422
    resumen = c.get(f"{A}/{pid}/resumen").json()
    assert resumen["capas"] == 1 and resumen["chat"]["disponible"]

    # --- eliminar: con GeoServer caído no se borra nada ----------------------------
    assert (reportes / str(pid)).is_dir()
    publicador.caido = True
    r = c.delete(f"{A}/{pid}")
    assert r.status_code == 503
    assert c.get(f"{A}/{pid}/ortofotos").json()  # el proyecto y su capa siguen intactos
    publicador.caido = False

    # --- eliminar: TODO lo del proyecto desaparece --------------------------------------
    borrado = c.delete(f"{A}/{pid}").json()
    assert borrado["ortofotosRetiradas"] == 1 and publicador.retiradas
    assert borrado["reportes"] == 1 and borrado["fragmentos"] > 200 and borrado["mensajesDeChat"] >= 2
    assert borrado["pdfBorrados"] >= 2  # el vigente y el sustituido
    assert not (reportes / str(pid)).exists()
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        for tabla, columna in (("rag.fragmento", "project_id"), ("rag.report", "project_id"),
                               ("rag.image_result", "project_id"), ("rag.summary_fact", "project_id"),
                               ("rag.chat_session", "project_id"), ("vuelo", "proyecto_id"),
                               ("carga", "proyecto_id")):
            n = conn.execute(f"SELECT count(*) FROM {tabla} WHERE {columna} = %s", (pid,)).fetchone()[0]
            assert n == 0, f"{tabla} conserva {n} fila(s) del proyecto"
    assert c.delete(f"{A}/{pid}").status_code == 404


def test_cuerpo_demasiado_grande_y_errores(entorno):
    c, _, _ = entorno
    r = c.post("/api/v1/proyectos/1/reportes/previsualizacion", content=b"x" * 10,
               headers={"Content-Length": str(500 * 1024 * 1024),
                        "Content-Type": "multipart/form-data; boundary=x"})
    assert r.status_code == 413 and "tamaño máximo" in r.json()["message"]
    assert c.get("/api/v1/capas/NO-VALIDO").status_code == 400
    assert c.get("/api/v1/capas/no-existe").json()["status"] == 404
    assert c.put("/api/v1/proyectos/1").status_code == 405
    assert c.get("/api/v1/capas/carga-x/pixel", params={"lon": "abc", "lat": 0}).json()["details"]
