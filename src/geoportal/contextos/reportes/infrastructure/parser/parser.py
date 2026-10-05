"""
Extractor determinista del «Reporte de resultados — Aguajales».

No hay búsqueda semántica, ni modelo de layout, ni heurística de tabla: la
plantilla es fija, así que se lee por líneas y se contrasta contra una
definición explícita (`plantilla.py`). Lo que no encaja no se adivina.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pdfplumber

from . import plantilla
from .modelos import (
    Advertencia,
    Asset,
    CodigoAdvertencia,
    CodigoError,
    HechoResumen,
    Reporte,
    ResultadoImagen,
    Vuelo,
)
from .numeros import normalizar_decimal, normalizar_entero, normalizar_gps

log = logging.getLogger(__name__)

# El PDF marca «no se pudo medir» con un guion. Se aceptan las tres variantes de
# raya que un compositor puede emitir para que un cambio tipográfico no se lea
# como un valor.
GUIONES = {"-", "–", "—"}

ESTADOS = {"ok": "OK", "fallo": "FALLO", "pendiente": "PENDIENTE"}

# ID | Archivo | Usar | Estado | (resto: Cobertura Área Árboles GPS)
_FILA = re.compile(
    r"^(?P<idx>\d+)\s+"
    r"(?P<archivo>\S+\.(?:JPG|JPEG|PNG|TIF|TIFF))\s+"
    r"(?P<usar>Sí|Si|No)\s+"
    r"(?P<estado>OK|Fallo|Pendiente)\s+"
    r"(?P<resto>.*)$",
    re.IGNORECASE,
)

# El resto de la fila, ya sea con medidas o con guiones. Las unidades («%», «m²»)
# forman parte del patrón: si el emisor cambiara de unidad, la fila dejaría de
# encajar y se registraría como no reconocida en lugar de guardarse mal.
_MEDIDAS = re.compile(
    r"^(?P<cobertura>\S+)\s*%\s+"
    r"(?P<area>.+?)\s*m²\s+"
    r"(?P<arboles>\S+)\s+"
    r"(?P<gps>.*)$"
)
_SIN_MEDIDAS = re.compile(
    r"^(?P<cobertura>[-–—])\s+"
    r"(?P<area>[-–—])\s+"
    r"(?P<arboles>[-–—])\s+"
    r"(?P<gps>.*)$"
)

_GENERADO = re.compile(r"^Generado:\s*(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})")

# DJI_202512180846_012_parinari-z1-v4
_CARPETA = re.compile(
    r"^DJI_(?P<anio>\d{4})(?P<mes>\d{2})(?P<dia>\d{2})(?P<hhmm>\d{4})"
    r"_(?P<seq>\d+)_(?P<codigo>.+)$"
)
_CODIGO = re.compile(r"^(?P<base>.+)-(?P<zona>z\d+)-(?P<version>v\d+)$", re.IGNORECASE)

# DJI_20251218091628_0001_V.JPG -> 20251218
_FECHA_EN_ARCHIVO = re.compile(r"^DJI_(?P<fecha>\d{8})\d{6}_")


class _Acumulador:
    def __init__(self) -> None:
        self.warnings: list[Advertencia] = []

    def advertir(self, codigo: str, mensaje: str, **detalle) -> None:
        self.warnings.append(Advertencia(codigo, mensaje, detalle))
        log.warning("%s: %s %s", codigo, mensaje, detalle or "")


def parsear(ruta: str | Path) -> Reporte:
    """Extrae un reporte completo. No lanza por contenido: devuelve el fallo."""
    ruta = Path(ruta)

    try:
        with pdfplumber.open(ruta) as pdf:
            paginas = [(p.extract_text() or "") for p in pdf.pages]
    except Exception as exc:  # noqa: BLE001 — cualquier fallo de lectura es el mismo caso
        return Reporte(
            status="FAILED",
            template_version=None,
            generated_at=None,
            page_count=0,
            error_code=CodigoError.PDF_ILEGIBLE,
            error_message=f"{type(exc).__name__}: {exc}",
        )

    raw_text = "\n".join(paginas)
    lineas = [l.strip() for l in raw_text.split("\n") if l.strip()]

    veredicto = plantilla.detectar(lineas)
    if not veredicto.reconocida:
        # §7: nunca extraer parcialmente de una plantilla desconocida.
        return Reporte(
            status="FAILED",
            template_version=None,
            generated_at=_generado_en(lineas),
            page_count=len(paginas),
            raw_text=raw_text,
            error_code=CodigoError.PLANTILLA_DESCONOCIDA,
            error_message="; ".join(veredicto.motivos),
        )

    acc = _Acumulador()
    vuelo = _extraer_vuelo(lineas, acc)
    hechos = _extraer_hechos(lineas, acc)
    imagenes = _extraer_imagenes(lineas, acc)
    assets = _extraer_assets(lineas, acc)

    _validar_consistencia(hechos, imagenes, vuelo, acc)

    return Reporte(
        status="READY",
        template_version=veredicto.template_version,
        generated_at=_generado_en(lineas),
        page_count=len(paginas),
        vuelo=vuelo,
        summary_facts=hechos,
        image_results=imagenes,
        assets=assets,
        warnings=acc.warnings,
        raw_text=raw_text,
    )


# --------------------------------------------------------------------------
#  Encabezado y sección 1
# --------------------------------------------------------------------------
def _generado_en(lineas: list[str]) -> datetime | None:
    for l in lineas:
        m = _GENERADO.match(l)
        if m:
            return datetime.fromisoformat(m.group("ts").replace(" ", "T"))
    return None


def _extraer_vuelo(lineas: list[str], acc: _Acumulador) -> Vuelo:
    crudo = _valor_tras(lineas, plantilla.ETIQUETA_CARPETA_IMAGENES)
    if not crudo:
        acc.advertir(
            CodigoAdvertencia.HECHO_AUSENTE,
            "no se encontró la carpeta de imágenes; el vuelo queda sin identificar",
        )
        return Vuelo(None, None, None, None, None)

    # La ruta viene con separadores mezclados (/ y \) según el campo. Solo
    # interesa el último segmento; el resto es una ruta de la máquina del emisor
    # que aquí no significa nada.
    carpeta = re.split(r"[\\/]", crudo.strip())[-1]

    m = _CARPETA.match(carpeta)
    if not m:
        acc.advertir(
            CodigoAdvertencia.CAMPO_ILEGIBLE,
            "la carpeta de imágenes no sigue el patrón DJI_<fecha>_<seq>_<codigo>",
            source_folder=carpeta,
        )
        return Vuelo(None, None, None, None, carpeta)

    try:
        captura = date(int(m.group("anio")), int(m.group("mes")), int(m.group("dia")))
    except ValueError:
        acc.advertir(
            CodigoAdvertencia.CAMPO_ILEGIBLE,
            "la fecha embebida en la carpeta no es una fecha válida",
            source_folder=carpeta,
        )
        captura = None

    codigo = m.group("codigo")
    zona = version = None
    if (mc := _CODIGO.match(codigo)) is not None:
        zona, version = mc.group("zona"), mc.group("version")
    else:
        # No es fatal: el código de vuelo sigue siendo utilizable como identidad.
        acc.advertir(
            CodigoAdvertencia.CAMPO_ILEGIBLE,
            "el código de vuelo no sigue el patrón <base>-<zona>-<versión>",
            flight_code=codigo,
        )

    return Vuelo(codigo, zona, version, captura, carpeta)


def _valor_tras(lineas: list[str], etiqueta: str) -> str | None:
    """Devuelve lo que sigue a una etiqueta en su misma línea."""
    for l in lineas:
        if l.startswith(etiqueta):
            return l[len(etiqueta):].strip()
    return None


# --------------------------------------------------------------------------
#  Secciones 2, 3 y 4
# --------------------------------------------------------------------------
def _extraer_hechos(lineas: list[str], acc: _Acumulador) -> list[HechoResumen]:
    # De mayor a menor longitud: «Área acumulada de aguajal» debe ganarle a una
    # etiqueta más corta que fuera prefijo suya.
    campos = sorted(plantilla.CAMPOS, key=lambda c: len(c.etiqueta), reverse=True)
    crudos: dict[str, str] = {}
    for l in lineas:
        for campo in campos:
            if campo.clave not in crudos and l.startswith(campo.etiqueta):
                crudos[campo.clave] = l[len(campo.etiqueta):].strip()
                break

    hechos: list[HechoResumen] = []
    for campo in plantilla.CAMPOS:
        crudo = crudos.get(campo.clave)
        if crudo is None:
            # La detección de plantilla ya garantiza que la etiqueta existe, así
            # que llegar aquí significa etiqueta presente y valor vacío.
            acc.advertir(
                CodigoAdvertencia.HECHO_AUSENTE,
                f"la etiqueta «{campo.etiqueta}» no trae valor",
                fact_key=campo.clave,
            )
            hechos.append(HechoResumen(campo.clave, None, None, campo.unidad, 0.0, None))
            continue
        hechos.append(_hecho(campo, crudo, acc))
    return hechos


def _hecho(campo: plantilla.Campo, crudo: str, acc: _Acumulador) -> HechoResumen:
    if campo.tipo == plantilla.TEXTO:
        return HechoResumen(campo.clave, crudo, None, campo.unidad, 1.0, crudo)

    cuerpo = _sin_unidad(crudo, campo.unidad)
    valor = (
        normalizar_entero(cuerpo)
        if campo.tipo == plantilla.ENTERO
        else normalizar_decimal(cuerpo)
    )

    if valor is None:
        # Caso confirmado en el fixture: «pro2c3e,s5a5d %as» en cobertura media.
        #
        # Aquí se acaba el trabajo del parser. Se PODRÍA intentar desentrelazar
        # la cadena —las letras deletrean «procesadas» y los dígitos «23,55%»—,
        # pero eso es reconstruir un número por conjetura: nada garantiza que
        # los dígitos no vinieran también alterados, y un valor inventado que
        # parece correcto es el peor resultado posible (§2). Se guarda NULL con
        # confianza 0 y se conserva el texto original para poder reprocesarlo si
        # algún día se entiende la corrupción.
        acc.advertir(
            CodigoAdvertencia.CAMPO_ILEGIBLE,
            f"«{campo.etiqueta}» no contiene un número legible; se guarda NULL",
            fact_key=campo.clave,
            raw_source_text=crudo,
        )
        return HechoResumen(campo.clave, None, None, campo.unidad, 0.0, crudo)

    return HechoResumen(
        fact_key=campo.clave,
        fact_value=str(valor),
        numeric_value=Decimal(valor) if isinstance(valor, int) else valor,
        unit=campo.unidad,
        confidence=1.0,
        raw_source_text=crudo,
    )


def _sin_unidad(crudo: str, unidad: str | None) -> str:
    if unidad and crudo.endswith(unidad):
        return crudo[: -len(unidad)].strip()
    return crudo


# --------------------------------------------------------------------------
#  Sección 5 — tabla de detalle
# --------------------------------------------------------------------------
def _extraer_imagenes(lineas: list[str], acc: _Acumulador) -> list[ResultadoImagen]:
    filas: list[ResultadoImagen] = []
    vistos: set[int] = set()

    for l in lineas:
        # El encabezado se repite en cada página (§2, trampa 1). Se descarta por
        # igualdad exacta, no por «parece un encabezado».
        if l == plantilla.ENCABEZADO_TABLA:
            continue

        m = _FILA.match(l)
        if not m:
            continue

        idx = int(m.group("idx"))
        if idx in vistos:
            acc.advertir(
                CodigoAdvertencia.FILA_NO_RECONOCIDA,
                "índice de imagen repetido; se conserva la primera aparición",
                image_index=idx,
            )
            continue

        fila = _fila(m, l, acc)
        if fila is not None:
            vistos.add(idx)
            filas.append(fila)

    filas.sort(key=lambda f: f.image_index)
    return filas


def _fila(m: re.Match[str], linea: str, acc: _Acumulador) -> ResultadoImagen | None:
    idx = int(m.group("idx"))
    estado = ESTADOS[m.group("estado").lower()]
    resto = m.group("resto").strip()

    cobertura = area = None
    arboles = None

    if (mm := _MEDIDAS.match(resto)) is not None:
        cobertura = normalizar_decimal(mm.group("cobertura"))
        area = normalizar_decimal(mm.group("area"))
        arboles = normalizar_entero(mm.group("arboles"))
        gps_crudo = mm.group("gps").strip()
        for nombre, valor, texto in (
            ("cobertura_pct", cobertura, mm.group("cobertura")),
            ("area_m2", area, mm.group("area")),
            ("arboles_count", arboles, mm.group("arboles")),
        ):
            if valor is None:
                acc.advertir(
                    CodigoAdvertencia.CAMPO_ILEGIBLE,
                    f"«{nombre}» ilegible en la fila {idx}; se guarda NULL",
                    image_index=idx,
                    raw_source_text=texto,
                )
    elif (ms := _SIN_MEDIDAS.match(resto)) is not None:
        # Fila sin medidas. Los tres campos quedan en None —NUNCA en 0—: el PDF
        # dice «no se pudo medir», y un 0 corrompería toda suma de área y todo
        # conteo de árboles sin que nada pareciera fallar (§2, trampa 2).
        gps_crudo = ms.group("gps").strip()
    else:
        acc.advertir(
            CodigoAdvertencia.FILA_NO_RECONOCIDA,
            "la fila de detalle no encaja con el formato de la plantilla",
            image_index=idx,
            linea=linea,
        )
        return None

    lat = lon = None
    if gps_crudo and gps_crudo not in GUIONES:
        coords = normalizar_gps(gps_crudo)
        if coords is None:
            acc.advertir(
                CodigoAdvertencia.GPS_ILEGIBLE,
                f"coordenada ilegible en la fila {idx}; se guarda sin geometría",
                image_index=idx,
                raw_source_text=gps_crudo,
            )
        else:
            lat, lon = coords

    return ResultadoImagen(
        image_index=idx,
        filename=m.group("archivo"),
        usar=m.group("usar").lower() in ("sí", "si"),
        estado=estado,
        cobertura_pct=cobertura,
        area_m2=area,
        arboles_count=arboles,
        lat=lat,
        lon=lon,
    )


# --------------------------------------------------------------------------
#  Sección 6
# --------------------------------------------------------------------------
def _extraer_assets(lineas: list[str], acc: _Acumulador) -> list[Asset]:
    try:
        desde = lineas.index(plantilla.TITULOS_SECCION[5])
    except ValueError:  # pragma: no cover — la detección de plantilla lo impide
        return []

    cola = lineas[desde + 1:]
    assets: list[Asset] = []
    for etiqueta, tipo in plantilla.ASSETS:
        # «KML» es prefijo de nada, pero «Heatmap visual» sí podría chocar con
        # una etiqueta futura; se busca solo en la cola de la sección 6.
        nombre = _valor_tras(cola, etiqueta)
        if not nombre:
            acc.advertir(
                CodigoAdvertencia.HECHO_AUSENTE,
                f"la sección 6 no declara «{etiqueta}»",
                asset_type=tipo,
            )
            continue
        assets.append(Asset(tipo, nombre))
    return assets


# --------------------------------------------------------------------------
#  Validaciones cruzadas (§6)
# --------------------------------------------------------------------------
def _validar_consistencia(
    hechos: list[HechoResumen],
    imagenes: list[ResultadoImagen],
    vuelo: Vuelo,
    acc: _Acumulador,
) -> None:
    """El resumen y la tabla de detalle deben contar lo mismo.

    Si no coinciden, una de las dos fuentes está mal leída. No se corrige
    ninguna: se registra la discrepancia y se conservan ambas, porque elegir en
    silencio a cuál creer es justo lo que hace indetectable el error.
    """
    por_clave = {h.fact_key: h for h in hechos}

    def declarado(clave: str) -> int | None:
        h = por_clave.get(clave)
        return int(h.numeric_value) if h and h.numeric_value is not None else None

    conteos = (
        ("total_imagenes", len(imagenes), "filas en la tabla de detalle"),
        (
            "imagenes_procesadas_ok",
            sum(1 for i in imagenes if i.estado == "OK"),
            "filas con estado OK",
        ),
        (
            "imagenes_con_fallo",
            sum(1 for i in imagenes if i.estado == "FALLO"),
            "filas con estado FALLO",
        ),
    )
    for clave, contado, descripcion in conteos:
        esperado = declarado(clave)
        if esperado is not None and esperado != contado:
            acc.advertir(
                CodigoAdvertencia.INCONSISTENCIA_CONTEO,
                f"el resumen declara {clave}={esperado} pero hay {contado} {descripcion}",
                fact_key=clave,
                declarado=esperado,
                contado=contado,
            )

    # La fecha de la carpeta debe coincidir con la de los nombres de archivo.
    if vuelo.capture_date is not None:
        esperada = vuelo.capture_date.strftime("%Y%m%d")
        discrepantes = sorted(
            {
                m.group("fecha")
                for i in imagenes
                if (m := _FECHA_EN_ARCHIVO.match(i.filename)) and m.group("fecha") != esperada
            }
        )
        if discrepantes:
            acc.advertir(
                CodigoAdvertencia.FECHA_DISCREPANTE,
                "hay imágenes cuya fecha no coincide con la de la carpeta del vuelo",
                capture_date=esperada,
                encontradas=discrepantes,
            )
