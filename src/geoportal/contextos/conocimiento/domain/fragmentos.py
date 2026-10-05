"""Troceado del reporte en fragmentos recuperables por búsqueda semántica.

QUÉ FRAGMENTOS Y POR QUÉ
--------------------------------------------------------------------------
Trocear solo el texto de las páginas daría fragmentos con la tabla de detalle
partida por la mitad y cifras sin su etiqueta. Por eso, además de las páginas,
se escriben fragmentos ESTRUCTURADOS a partir de lo que ya extrajo el parser
determinista, cada uno con su contexto completo dentro:

  · VUELO     — de qué vuelo es el reporte, cuándo y de dónde salen las imágenes.
  · RESUMEN   — una por sección (procesamiento, resultados, parámetros) y una
                por cada dato, con su etiqueta y su unidad. Un dato ilegible se
                dice ilegible: el fragmento lo afirma y conserva el texto original.
  · RESUMEN   — estadísticas de la tabla de detalle calculadas por el sistema y
                rotuladas como tales, una por pregunta (qué imágenes fallaron,
                cuáles tienen más árboles…): una búsqueda semántica no puede
                ordenar 200 filas, pero sí encontrar el fragmento que ya las ordenó.
  · IMAGEN    — una por fila de la tabla: «¿cuántos árboles hay en la imagen 15?».
  · ARCHIVOS  — los archivos geoespaciales que declara la sección 6.
  · PAGINA    — el texto literal de cada página, en trozos con solape y SIN las
                filas de la tabla (ya están en IMAGEN): cubre cualquier cosa que
                la extracción estructurada no recoja.

Es dominio puro: recibe datos ya leídos y devuelve texto. No sabe de PDF, de
base de datos ni de modelos.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from geoportal.compartido.domain.cifras import formato_es

TAMANO_TROZO = 1100
SOLAPE = 180


@dataclass(frozen=True)
class Hecho:
    clave: str
    etiqueta: str
    seccion: str
    valor: str | None
    numero: Decimal | None
    unidad: str | None
    legible: bool
    texto_original: str | None


@dataclass(frozen=True)
class FilaImagen:
    indice: int
    archivo: str
    usar: bool | None
    estado: str
    cobertura_pct: Decimal | None
    area_m2: Decimal | None
    arboles: int | None
    lat: float | None
    lon: float | None


@dataclass(frozen=True)
class ReporteParaIndexar:
    codigo_vuelo: str
    zona: str | None
    version: str | None
    fecha_captura: date | None
    carpeta_origen: str | None
    generado_en: datetime | None
    nombre_archivo: str
    paginas: list[str]
    hechos: list[Hecho] = field(default_factory=list)
    imagenes: list[FilaImagen] = field(default_factory=list)
    archivos: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Fragmento:
    tipo: str          # VUELO | RESUMEN | IMAGEN | ARCHIVOS | PAGINA
    orden: int
    titulo: str
    texto: str
    pagina: int | None = None
    image_index: int | None = None
    metadatos: dict[str, Any] = field(default_factory=dict)


_ESTADOS = {"OK": "procesada correctamente", "FALLO": "con fallo (no se pudo procesar)",
            "PENDIENTE": "pendiente de procesar"}
_ARCHIVOS = {"heatmap_visual": "Heatmap visual", "raster_cobertura": "Ráster de cobertura",
             "kml": "KML", "kmz": "KMZ"}


def _fecha(d: date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else "no indicada"


def _valor(h: Hecho) -> str:
    if not h.legible:
        original = f" (el texto original es «{h.texto_original}»)" if h.texto_original else ""
        return ("dato ILEGIBLE: venía corrupto en el reporte y no se pudo leer" + original
                + ". No debe estimarse ni reconstruirse")
    if h.numero is not None:
        texto = formato_es(h.numero)
        return f"{texto} {h.unidad}" if h.unidad else texto
    return h.valor if h.valor is not None else "no indicado"


def _imagen(f: FilaImagen, codigo: str) -> str:
    partes = [f"Imagen con ID {f.indice} del vuelo {codigo}, archivo {f.archivo}.",
              f"Estado: {f.estado}, {_ESTADOS.get(f.estado, f.estado.lower())}."]
    if f.usar is not None:
        partes.append(f"Seleccionada para usar: {'sí' if f.usar else 'no'}.")
    if f.estado == "OK":
        partes.append(
            "Cobertura de aguajal: "
            + (f"{formato_es(f.cobertura_pct)} %" if f.cobertura_pct is not None else "sin dato")
            + ". Área de aguajal: "
            + (f"{formato_es(f.area_m2)} m²" if f.area_m2 is not None else "sin dato")
            + ". Árboles de aguaje contados: "
            + (formato_es(f.arboles) if f.arboles is not None else "sin dato") + ".")
    else:
        partes.append("No tiene medidas de cobertura, área ni árboles porque no se procesó; "
                      "eso NO significa cero.")
    if f.lat is not None and f.lon is not None:
        partes.append(f"Coordenada GPS: latitud {formato_es(Decimal(str(f.lat)))}, "
                      f"longitud {formato_es(Decimal(str(f.lon)))}.")
    return " ".join(partes)


_CALCULADO = ("Dato CALCULADO POR EL SISTEMA a partir de la tabla de detalle por imagen del "
              "vuelo {codigo} (no es una cifra escrita en el resumen del PDF). ")


def _estadisticas(imagenes: list[FilaImagen], codigo: str) -> list[tuple[str, str]]:
    """Una pregunta por fragmento: un fragmento que responde a muchas preguntas
    queda a media distancia de todas y no gana ninguna búsqueda."""
    if not imagenes:
        return []
    pre = _CALCULADO.format(codigo=codigo)
    ok = [i for i in imagenes if i.estado == "OK"]
    fallo = [i for i in imagenes if i.estado == "FALLO"]
    pendientes = [i for i in imagenes if i.estado == "PENDIENTE"]
    salida = [("Imágenes por estado",
               f"{pre}Filas en la tabla de detalle: {len(imagenes)}. Imágenes con estado OK "
               f"(procesadas correctamente): {len(ok)}. Imágenes con FALLO: {len(fallo)}. "
               f"Imágenes PENDIENTES: {len(pendientes)}.")]
    if fallo:
        salida.append(("Qué imágenes fallaron",
                       f"{pre}Imágenes que fallaron (estado FALLO, sin medidas), por ID: "
                       + ", ".join(str(i.indice) for i in fallo) + "."))
    con_arboles = [i for i in ok if i.arboles is not None]
    if con_arboles:
        top = sorted(con_arboles, key=lambda i: (-i.arboles, i.indice))[:5]
        salida.append(("Imágenes con más árboles de aguaje",
                       f"{pre}Las imágenes con MÁS árboles de aguaje contados son: " + "; ".join(
                           f"ID {i.indice} ({i.archivo}) con {formato_es(i.arboles)} árboles"
                           for i in top) + "."))
        salida.append(("Suma de árboles contados por imagen",
                       f"{pre}Sumando los árboles contados imagen por imagen en las "
                       f"{len(con_arboles)} imágenes OK se obtienen {formato_es(sum(i.arboles for i in con_arboles))} "
                       "árboles. Es distinto de los «árboles de aguaje estimados» del resumen "
                       "del reporte, que salen del heatmap."))
    con_area = [i for i in ok if i.area_m2 is not None]
    if con_area:
        salida.append(("Suma del área de aguajal por imagen",
                       f"{pre}Sumando el área de aguajal imagen por imagen en las {len(con_area)} "
                       f"imágenes OK se obtienen {formato_es(sum(i.area_m2 for i in con_area))} m²."))
    con_cob = [i for i in ok if i.cobertura_pct is not None]
    if con_cob:
        mayor = sorted(con_cob, key=lambda i: (-i.cobertura_pct, i.indice))[:5]
        menor = sorted(con_cob, key=lambda i: (i.cobertura_pct, i.indice))[:5]
        salida.append(("Imágenes con mayor cobertura de aguajal",
                       f"{pre}Las imágenes con MAYOR cobertura de aguajal son: " + "; ".join(
                           f"ID {i.indice} con {formato_es(i.cobertura_pct)} %" for i in mayor) + "."))
        salida.append(("Imágenes con menor cobertura de aguajal",
                       f"{pre}Entre las procesadas, las imágenes con MENOR cobertura de aguajal "
                       "son: " + "; ".join(f"ID {i.indice} con {formato_es(i.cobertura_pct)} %"
                                           for i in menor) + "."))
    return salida


def _sin_filas_de_tabla(texto: str, archivos: set[str]) -> str:
    """Quita del texto de la página las filas de la tabla de detalle.

    Cada fila ya tiene su fragmento IMAGEN, con sus cifras rotuladas. Dejarlas
    también en el texto de la página produce trozos de 15 filas de números sin
    etiquetas que se parecen a cualquier pregunta numérica, ganan la búsqueda y
    confunden al modelo.
    """
    if not archivos:
        return texto
    return "\n".join(l for l in texto.splitlines()
                     if not any(palabra in archivos for palabra in l.split()))


def trocear(texto: str, tamano: int = TAMANO_TROZO, solape: int = SOLAPE) -> list[str]:
    """Trozos por líneas completas, con solape para no partir una idea en dos."""
    lineas = [l.rstrip() for l in (texto or "").splitlines() if l.strip()]
    trozos: list[str] = []
    actual: list[str] = []
    largo = 0
    for linea in lineas:
        if largo + len(linea) > tamano and actual:
            trozos.append("\n".join(actual))
            # Arrastra las últimas líneas como solape.
            arrastre: list[str] = []
            total = 0
            for previa in reversed(actual):
                if total + len(previa) > solape:
                    break
                arrastre.insert(0, previa)
                total += len(previa)
            actual, largo = arrastre, total
        actual.append(linea)
        largo += len(linea)
    if actual:
        trozos.append("\n".join(actual))
    return trozos


def fragmentar(r: ReporteParaIndexar) -> list[Fragmento]:
    fragmentos: list[Fragmento] = []

    def anadir(tipo: str, titulo: str, texto: str, **extra: Any) -> None:
        if texto and texto.strip():
            fragmentos.append(Fragmento(tipo, len(fragmentos), titulo, texto.strip(), **extra))

    anadir("VUELO", f"Vuelo {r.codigo_vuelo}",
           f"Reporte de resultados de aguajales del vuelo {r.codigo_vuelo} (zona {r.zona or '—'}, "
           f"versión {r.version or '—'}). Fecha de captura del vuelo: {_fecha(r.fecha_captura)}. "
           f"Carpeta de imágenes: {r.carpeta_origen or 'no indicada'}. Reporte generado el "
           f"{r.generado_en.strftime('%d/%m/%Y %H:%M') if r.generado_en else 'sin fecha'}. "
           f"Archivo: {r.nombre_archivo}, {len(r.paginas)} páginas.")

    secciones: dict[str, list[Hecho]] = {}
    for h in r.hechos:
        secciones.setdefault(h.seccion, []).append(h)
    for seccion, hechos in secciones.items():
        # La sección completa, para las preguntas de conjunto («resume los resultados»)…
        anadir("RESUMEN", seccion,
               f"{seccion} del vuelo {r.codigo_vuelo} (cifras escritas en el reporte):\n"
               + "\n".join(f"- {h.etiqueta}: {_valor(h)}." for h in hechos),
               metadatos={"seccion": seccion, "claves": [h.clave for h in hechos]})
        # …y cada dato por separado, para la pregunta concreta.
        for h in hechos:
            anadir("RESUMEN", h.etiqueta,
                   f"{h.etiqueta} del vuelo {r.codigo_vuelo}, según la sección «{seccion}» del "
                   f"reporte: {_valor(h)}.",
                   metadatos={"seccion": seccion, "clave": h.clave, "legible": h.legible})

    for titulo, texto in _estadisticas(r.imagenes, r.codigo_vuelo):
        anadir("RESUMEN", titulo, texto, metadatos={"seccion": "estadisticas", "calculado": True})

    if r.archivos:
        anadir("ARCHIVOS", "Archivos geoespaciales generados",
               f"Archivos geoespaciales generados por el procesamiento del vuelo {r.codigo_vuelo} "
               "(sección 6 del reporte): "
               + "; ".join(f"{_ARCHIVOS.get(k, k)}: {v}" for k, v in r.archivos.items()) + ".")

    for f in r.imagenes:
        metadatos = {"estado": f.estado}
        if f.lat is not None and f.lon is not None:
            metadatos.update({"lat": f.lat, "lon": f.lon})
        anadir("IMAGEN", f"Imagen {f.indice}", _imagen(f, r.codigo_vuelo),
               image_index=f.indice, metadatos=metadatos)

    archivos_de_imagen = {f.archivo for f in r.imagenes}
    for numero, texto in enumerate(r.paginas, start=1):
        for parte, trozo in enumerate(trocear(_sin_filas_de_tabla(texto, archivos_de_imagen))):
            anadir("PAGINA", f"Página {numero}", trozo, pagina=numero,
                   metadatos={"parte": parte})
    return fragmentos
