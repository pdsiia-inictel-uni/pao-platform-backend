"""Búsqueda semántica: troceado del reporte real y conversación con dobles de prueba."""

from __future__ import annotations

from decimal import Decimal

import pytest

from geoportal.compartido.application.excepciones import ModeloNoDisponible
from geoportal.contextos.conocimiento.application.conversar import NO_ESTA, ConversarSobreReporte
from geoportal.contextos.conocimiento.application.puertos import Acierto
from geoportal.contextos.conocimiento.domain.fragmentos import (
    FilaImagen,
    Hecho,
    ReporteParaIndexar,
    fragmentar,
    trocear,
)
from geoportal.contextos.conocimiento.infrastructure.adaptadores import textos_de_paginas
from geoportal.contextos.reportes.infrastructure.extraccion import ETIQUETAS

from .conftest import PARINARI_V4


@pytest.fixture(scope="module")
def fragmentos(reporte):
    v = reporte.vuelo
    datos = ReporteParaIndexar(
        codigo_vuelo=v.flight_code, zona=v.zone, version=v.version, fecha_captura=v.capture_date,
        carpeta_origen=v.source_folder, generado_en=reporte.generated_at,
        nombre_archivo="reporte.pdf", paginas=textos_de_paginas(PARINARI_V4),
        hechos=[Hecho(h.fact_key, ETIQUETAS[h.fact_key], "Resultados globales", h.fact_value,
                      h.numeric_value, h.unit, h.confidence > 0, h.raw_source_text)
                for h in reporte.summary_facts],
        imagenes=[FilaImagen(i.image_index, i.filename, i.usar, i.estado, i.cobertura_pct,
                             i.area_m2, i.arboles_count,
                             float(i.lat) if i.lat is not None else None,
                             float(i.lon) if i.lon is not None else None)
                  for i in reporte.image_results],
        archivos={a.asset_type: a.filename for a in reporte.assets})
    return fragmentar(datos)


class TestFragmentos:
    def test_una_fila_por_imagen(self, fragmentos):
        imagenes = [f for f in fragmentos if f.tipo == "IMAGEN"]
        assert len(imagenes) == 200
        quince = next(f for f in imagenes if f.image_index == 15)
        assert "3" in quince.texto and "-4,614287" in quince.texto
        assert quince.metadatos["lat"] == pytest.approx(-4.614287)

    def test_el_dato_corrupto_se_declara_ilegible_y_no_se_reconstruye(self, fragmentos):
        cobertura = next(f for f in fragmentos if f.metadatos.get("clave") == "cobertura_media_pct")
        assert "ILEGIBLE" in cobertura.texto and "pro2c3e,s5a5d %as" in cobertura.texto
        assert "23,55" not in cobertura.texto

    def test_una_imagen_fallida_no_tiene_cero(self, fragmentos):
        fallida = next(f for f in fragmentos if f.tipo == "IMAGEN" and f.metadatos["estado"] == "FALLO")
        assert "NO significa cero" in fallida.texto

    def test_las_paginas_no_repiten_la_tabla(self, fragmentos):
        paginas = [f for f in fragmentos if f.tipo == "PAGINA"]
        # La carpeta de origen («DJI_…_parinari-z1-v4») sí puede aparecer; las filas (.JPG), no.
        assert paginas and not any(".JPG" in f.texto for f in paginas)

    def test_estadisticas_rotuladas_como_calculadas(self, fragmentos):
        mas = next(f for f in fragmentos if f.titulo == "Imágenes con más árboles de aguaje")
        assert "CALCULADO POR EL SISTEMA" in mas.texto and "ID 162" in mas.texto

    def test_orden_unico(self, fragmentos):
        assert [f.orden for f in fragmentos] == list(range(len(fragmentos)))

    def test_trocear_con_solape(self):
        trozos = trocear("\n".join(f"línea {i} " + "x" * 50 for i in range(100)), 500, 120)
        assert len(trozos) > 5 and all(len(t) <= 560 for t in trozos)
        assert trozos[0].splitlines()[-1] in trozos[1]


# --- conversación con dobles ---------------------------------------------------------------
class _Embeddings:
    def de_consulta(self, pregunta):
        return [0.0]


class _Indice:
    def __init__(self, aciertos):
        self.aciertos = aciertos

    def buscar(self, flight_id, vector, k):
        return self.aciertos[:k]


class _Redactor:
    def __init__(self, texto=None, falla=False):
        self.texto, self.falla = texto, falla

    def en_streaming(self, sistema, usuario):
        if self.falla:
            raise ModeloNoDisponible("apagado")
        yield from self.texto.split(" ")[:1]
        yield " " + " ".join(self.texto.split(" ")[1:])


class _Conversaciones:
    def __init__(self):
        self.mensajes = []

    def asegurar_sesion(self, p, f, s):
        return 7

    def historial(self, s, n):
        return []

    def registrar(self, s, rol, contenido, **extra):
        self.mensajes.append((rol, contenido, extra.get("source_type")))


ARBOLES = Acierto(1, "RESUMEN", "Árboles de aguaje estimados",
                  "Árboles de aguaje estimados del vuelo parinari-z1-v4: 2 576.", None, None, {}, 0.3)
IMAGEN = Acierto(2, "IMAGEN", "Imagen 15", "Imagen con ID 15 … 3 árboles. Coordenada GPS: latitud "
                 "-4,614287, longitud -74,491552.", None, 15, {"lat": -4.614287, "lon": -74.491552}, 0.4)
LEJANO = Acierto(3, "PAGINA", "Página 1", "texto irrelevante", 1, None, {}, 0.9)


def _conversar(aciertos, redactor):
    conversaciones = _Conversaciones()
    caso = ConversarSobreReporte(_Embeddings(), _Indice(aciertos), redactor, conversaciones,
                                 lambda p, v: {"flightCode": "parinari-z1-v4"}, 6, 0.65)
    eventos = list(caso.conversar(1, "parinari-z1-v4", "¿cuántos árboles?", 7))
    return dict(eventos), [n for n, _ in eventos], conversaciones


def test_sin_fragmentos_cercanos_no_llama_al_modelo():
    eventos, orden, conv = _conversar([LEJANO], _Redactor(falla=True))
    assert eventos["result"]["answer"] == NO_ESTA and eventos["result"]["sourceType"] == "SIN_CONTEXTO"
    assert orden == ["session", "sources", "result", "done"]
    assert conv.mensajes[-1][2] == "SIN_CONTEXTO"


def test_respuesta_verificada_con_cita_y_mapa():
    eventos, orden, _ = _conversar([ARBOLES, IMAGEN],
                                   _Redactor("La imagen 15 tiene 3 árboles [F2]."))
    r = eventos["result"]
    assert r["verified"] and "token" in orden
    assert r["data"] == [{"lat": -4.614287, "lon": -74.491552, "image_index": 15}]
    assert [s["ref"] for s in r["sources"]] == ["F1", "F2"]


def test_cifra_inventada_se_descarta():
    eventos, _, _ = _conversar([ARBOLES], _Redactor("Se estimaron unos 2 600 árboles [F1]."))
    r = eventos["result"]
    assert not r["verified"] and "2600" in r["fallbackReason"]
    assert "2 576" in r["answer"]  # la reserva extractiva muestra el pasaje real


def test_modelo_caido_entrega_los_pasajes():
    eventos, _, _ = _conversar([ARBOLES], _Redactor(falla=True))
    r = eventos["result"]
    assert not r["verified"] and "no está disponible" in r["fallbackReason"]
    assert "2 576" in r["answer"]


def test_numeros_de_las_coordenadas_estan_permitidos():
    from geoportal.contextos.conocimiento.application.conversar import cifras_permitidas
    permitidas = cifras_permitidas("¿dónde está la imagen 15?", [IMAGEN])
    assert {Decimal("-4.614287"), Decimal("-74.491552"), Decimal(15), Decimal(3)} <= permitidas
