"""Casos de uso de reportes: vista previa, confirmación, subida, consultas y borrado.

FLUJO DEL PDF (nuevo respecto del sistema Java)
--------------------------------------------------------------------------
  1. PREVISUALIZAR: el PDF se guarda en un área de espera y se lee entero, sin
     tocar la base de datos. El usuario ve sus páginas y lo que se extrajo
     (vuelo, cifras, advertencias) ANTES de que nada quede registrado.
  2. CONFIRMAR: solo entonces se crea (o reutiliza) el vuelo, se archiva el
     reporte anterior, el PDF pasa a su sitio definitivo y empieza en segundo
     plano la extracción y, tras ella, la indexación semántica.
  3. Cuando el reporte está extraído e indexado, el chat sobre el PDF se activa.
Descartar la vista previa borra el archivo sin dejar rastro.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, BinaryIO
from uuid import UUID, uuid4

from geoportal.compartido.domain.vo import Extension
from geoportal.contextos.cargas.application.cargar_ortofoto import ArchivoSubido, CargarOrtofoto
from geoportal.contextos.cargas.domain.vo import TipoDato, TipoProducto
from geoportal.contextos.proyectos.application.casos_de_uso import ExigirProyecto
from geoportal.contextos.proyectos.domain.modelo import ProyectoNoEncontrado, ProyectoRepositorio
from geoportal.contextos.reportes.application.puertos import (
    AlmacenDeReportes,
    AlTerminarExtraccion,
    ExtractorDeReportes,
    Inspeccion,
    Previa,
    RastersDelProyecto,
    TareasEnSegundoPlano,
    VuelosDelProyecto,
)
from geoportal.contextos.reportes.domain.modelo import (
    ChatNoDisponible,
    PreviaNoEncontrada,
    ReporteRechazado,
    VueloBasico,
    VueloNoEncontrado,
    cotejar,
    motivo_chat_no_disponible,
    nombre_de_archivo_saneado,
)

log = logging.getLogger(__name__)


def _mensaje_de_rechazo(inspeccion: Inspeccion) -> str:
    if inspeccion.error_code == "PLANTILLA_DESCONOCIDA":
        return ("El PDF no tiene la plantilla del reporte de resultados. No se extrajo ningún dato "
                "y el archivo no se conservó.")
    return "No se pudo leer el reporte: " + (inspeccion.error_message or "formato no reconocido")


class ContextoDeVuelo:
    """Comprueba en la base de datos que el vuelo pertenece al proyecto.

    Sin esto, pedir el vuelo 7 con el proyecto 42 devolvería datos del proyecto
    3. Con ello, devuelve 404: un vuelo ajeno y uno inexistente son
    indistinguibles desde fuera.
    """

    def __init__(self, proyectos: ExigirProyecto, vuelos: VuelosDelProyecto) -> None:
        self._proyectos = proyectos
        self._vuelos = vuelos

    def exigir(self, proyecto_id: int, vuelo_id: int) -> VueloBasico:
        self._proyectos.ejecutar(proyecto_id)
        vuelo = self._vuelos.por_id(proyecto_id, vuelo_id)
        if vuelo is None:
            raise VueloNoEncontrado(f"El vuelo {vuelo_id} no existe en el proyecto {proyecto_id}.")
        return vuelo


# ---------------------------------------------------------------------------
#  Vista previa y confirmación
# ---------------------------------------------------------------------------
class GestionDeReportes:
    def __init__(self, proyectos: ExigirProyecto, almacen: AlmacenDeReportes,
                 extractor: ExtractorDeReportes, vuelos: VuelosDelProyecto,
                 tareas: TareasEnSegundoPlano, al_terminar: AlTerminarExtraccion,
                 tamano_maximo: int, minutos_de_previa: int) -> None:
        self._proyectos = proyectos
        self._almacen = almacen
        self._extractor = extractor
        self._vuelos = vuelos
        self._tareas = tareas
        self._al_terminar = al_terminar
        self._tamano_maximo = tamano_maximo
        self._minutos = minutos_de_previa

    # --- 1. vista previa --------------------------------------------------------
    def previsualizar(self, proyecto_id: int, contenido: BinaryIO, nombre: str | None
                      ) -> dict[str, Any]:
        self._proyectos.ejecutar(proyecto_id)
        purgadas = self._almacen.purgar_previas(self._minutos)
        if purgadas:
            log.info("Se descartaron %d vistas previas caducadas", purgadas)

        previa = self._almacen.guardar_previa(proyecto_id, contenido,
                                              nombre_de_archivo_saneado(nombre), self._tamano_maximo)
        inspeccion = self._extractor.inspeccionar(previa.ruta)
        if not inspeccion.ok or not inspeccion.flight_code:
            self._almacen.descartar_previa(proyecto_id, previa.token)
            raise ReporteRechazado(_mensaje_de_rechazo(inspeccion))

        previa = Previa(**{**previa.__dict__, "inspeccion": _inspeccion_dto(inspeccion)})
        self._almacen.anotar_previa(previa)
        return self._previa_dto(previa)

    def consultar_previa(self, proyecto_id: int, token: UUID) -> dict[str, Any]:
        return self._previa_dto(self._exigir_previa(proyecto_id, token))

    def ruta_de_previa(self, proyecto_id: int, token: UUID):
        return self._exigir_previa(proyecto_id, token).ruta

    def descartar(self, proyecto_id: int, token: UUID) -> None:
        self._proyectos.ejecutar(proyecto_id)
        if not self._almacen.descartar_previa(proyecto_id, token):
            raise PreviaNoEncontrada()

    def _exigir_previa(self, proyecto_id: int, token: UUID) -> Previa:
        self._proyectos.ejecutar(proyecto_id)
        previa = self._almacen.previa(proyecto_id, token)
        if previa is None or not previa.inspeccion:
            raise PreviaNoEncontrada()
        if datetime.now(previa.creada_en.tzinfo) - previa.creada_en > timedelta(minutes=self._minutos):
            self._almacen.descartar_previa(proyecto_id, token)
            raise PreviaNoEncontrada()
        return previa

    def _previa_dto(self, previa: Previa) -> dict[str, Any]:
        i = previa.inspeccion
        vuelo = self._vuelos.por_codigo(previa.proyecto_id, i["vuelo"]["codigo"])
        estado_previo = self._extractor.estado(vuelo.id) if vuelo else None
        avisos = []
        if vuelo is None:
            avisos.append(f"Al confirmar se registrará el vuelo «{i['vuelo']['codigo']}» en este "
                          "proyecto.")
        elif estado_previo and estado_previo.get("status"):
            avisos.append(f"El vuelo «{vuelo.codigo}» ya tiene un reporte: al confirmar, el anterior "
                          "se archivará y este lo sustituirá.")
        return {
            "token": str(previa.token),
            "nombreArchivo": previa.nombre_original,
            "tamanoBytes": previa.tamano_bytes,
            "sha256": previa.sha256,
            "creadaEn": previa.creada_en,
            "expiraEn": previa.creada_en + timedelta(minutes=self._minutos),
            **i,
            "vuelo": {**i["vuelo"], "existe": vuelo is not None,
                      "vueloId": vuelo.id if vuelo else None,
                      "tieneReporte": bool(estado_previo and estado_previo.get("status"))},
            "avisos": avisos,
        }

    # --- 2. confirmación ----------------------------------------------------------
    def confirmar(self, proyecto_id: int, token: UUID,
                  vuelo_destino: VueloBasico | None = None) -> dict[str, Any]:
        previa = self._exigir_previa(proyecto_id, token)
        i = previa.inspeccion
        avisos: list[str] = []
        creado = False
        if vuelo_destino is None:
            v = i["vuelo"]
            vuelo_destino, creado = self._vuelos.encontrar_o_crear(
                proyecto_id, v["codigo"], v["zona"], v["version"],
                _fecha(v["fechaCaptura"]), v["carpetaOrigen"])
            if creado:
                avisos.append(f"Se registró el vuelo «{vuelo_destino.codigo}» a partir del reporte.")

        archivado = None
        anterior = self._extractor.eliminar_reporte(vuelo_destino.id)
        if anterior is not None:
            ruta = self._almacen.archivar(proyecto_id, anterior[0])
            archivado = ruta.name if ruta else None
            avisos.append(f"Se archivó el reporte anterior de {vuelo_destino.codigo}.")

        reporte_id = uuid4()
        almacenado = self._almacen.promover_previa(previa, reporte_id)
        try:
            interno = self._extractor.registrar_pendiente(
                external_id=reporte_id, flight_id=vuelo_destino.id, project_id=proyecto_id,
                ruta=almacenado.ruta, filename=previa.nombre_original)
        except Exception:
            self._almacen.eliminar(proyecto_id, reporte_id)
            raise
        self._tareas.lanzar(self._procesar, interno, vuelo_destino.id, proyecto_id, almacenado.ruta)
        log.info("Reporte %s confirmado en el proyecto %s (vuelo %s, %s imágenes)", reporte_id,
                 proyecto_id, vuelo_destino.codigo, i["imagenes"]["total"])
        return {
            "vueloId": vuelo_destino.id,
            "codigoVuelo": vuelo_destino.codigo,
            "vueloCreado": creado,
            "reporte": {"reporteId": str(reporte_id), "estado": "PENDING",
                        "tamanoBytes": almacenado.tamano_bytes,
                        "imagenes": i["imagenes"]["total"],
                        "archivoAnteriorArchivado": archivado},
            "ortofoto": None,
            "avisos": avisos,
        }

    def _procesar(self, report_id: int, flight_id: int, project_id: int, ruta) -> None:
        if self._extractor.procesar(report_id, flight_id, project_id, ruta):
            self._al_terminar(report_id, flight_id, project_id)

    # --- reemplazo directo sobre un vuelo existente --------------------------------
    def subir_a_vuelo(self, proyecto_id: int, vuelo: VueloBasico, codigo_vuelo: str,
                      contenido: BinaryIO, nombre: str | None) -> dict[str, Any]:
        if codigo_vuelo != vuelo.codigo:
            raise ReporteRechazado(f"El código de vuelo «{codigo_vuelo}» no corresponde al vuelo "
                                   f"{vuelo.id} («{vuelo.codigo}»).")
        previa = self.previsualizar(proyecto_id, contenido, nombre)
        resultado = self.confirmar(proyecto_id, UUID(previa["token"]), vuelo)
        if previa["vuelo"]["codigo"] != vuelo.codigo:
            resultado["avisos"].append(
                f"El PDF dice ser del vuelo «{previa['vuelo']['codigo']}» y se subió al vuelo "
                f"«{vuelo.codigo}»: queda registrado como advertencia del reporte.")
        return {"reporteId": resultado["reporte"]["reporteId"], "estado": "PENDING",
                "sha256": previa["sha256"], "tamanoBytes": previa["tamanoBytes"],
                "archivoAnteriorArchivado": resultado["reporte"]["archivoAnteriorArchivado"],
                "avisos": resultado["avisos"],
                "mensaje": "El reporte se está procesando. Consulte el estado para conocer el "
                           "resultado."}


def _fecha(valor):
    from datetime import date
    if valor is None or isinstance(valor, date):
        return valor
    return date.fromisoformat(str(valor))


def _inspeccion_dto(i: Inspeccion) -> dict[str, Any]:
    return {
        "vuelo": {"codigo": i.flight_code, "zona": i.zone, "version": i.version,
                  "fechaCaptura": i.capture_date.isoformat() if i.capture_date else None,
                  "carpetaOrigen": i.source_folder},
        "plantilla": i.template_version,
        "generadoEn": i.generated_at.isoformat() if i.generated_at else None,
        "paginas": i.page_count,
        "imagenes": {"total": i.image_count, "ok": i.images_ok, "fallo": i.images_failed,
                     "pendientes": i.images_pending},
        "hechos": i.facts,
        "archivos": i.assets,
        "advertencias": i.warnings,
    }


# ---------------------------------------------------------------------------
#  Subida combinada (PDF y/o capa en una sola petición)
# ---------------------------------------------------------------------------
class CargarEnProyecto:
    """Compatibilidad con la API del sistema Java: PDF y/o capa en un solo gesto.

    El PDF que llega por aquí se confirma sin vista previa (quien usa esta ruta
    ya decidió). La interfaz nueva usa la vista previa para el PDF y esta ruta
    solo para la capa.
    """

    def __init__(self, proyectos: ExigirProyecto, gestion: GestionDeReportes,
                 cargar_ortofoto: CargarOrtofoto, vuelos: VuelosDelProyecto,
                 rasters: RastersDelProyecto) -> None:
        self._proyectos = proyectos
        self._gestion = gestion
        self._cargar_ortofoto = cargar_ortofoto
        self._vuelos = vuelos
        self._rasters = rasters

    def ejecutar(self, proyecto_id: int, reporte: tuple[BinaryIO, str | None] | None,
                 ortofoto: tuple[BinaryIO, str | None, int] | None, tipo: TipoProducto,
                 ip_origen: str | None) -> dict[str, Any]:
        self._proyectos.ejecutar(proyecto_id)
        if reporte is None and ortofoto is None:
            raise ReporteRechazado("No se recibió ningún archivo. Adjunte el reporte PDF, la "
                                   "ortofoto, o ambos.")

        publicada = None
        if ortofoto is not None:
            contenido, nombre, tamano = ortofoto
            publicada = self._cargar_ortofoto.ejecutar(ArchivoSubido(
                nombre, tamano, contenido, ip_origen, tipo, proyecto_id))

        resultado: dict[str, Any] = {"vueloId": None, "codigoVuelo": None, "vueloCreado": False,
                                     "reporte": None, "ortofoto": None, "avisos": []}
        if reporte is not None:
            previa = self._gestion.previsualizar(proyecto_id, reporte[0], reporte[1])
            resultado = self._gestion.confirmar(proyecto_id, UUID(previa["token"]))

        if publicada is not None:
            slug = publicada.capa["slug"]
            avisos = resultado["avisos"]
            vuelo = (self._vuelos.por_id(proyecto_id, resultado["vueloId"])
                     if resultado["vueloId"] else self._vuelo_para_capa_sola(proyecto_id, avisos))
            if vuelo is not None:
                if self._rasters.asociar(slug, vuelo.id, proyecto_id):
                    resultado["vueloId"], resultado["codigoVuelo"] = vuelo.id, vuelo.codigo
                else:
                    avisos.append(f"No se pudo vincular la capa al vuelo {vuelo.codigo}.")
            resultado["ortofoto"] = {"slug": slug, "titulo": publicada.capa["titulo"],
                                     "avisos": publicada.avisos}
            avisos.extend(publicada.avisos)
        return resultado

    def _vuelo_para_capa_sola(self, proyecto_id: int, avisos: list[str]) -> VueloBasico | None:
        cuantos = self._vuelos.cuantos(proyecto_id)
        if cuantos == 0:
            avisos.append("La capa se añadió al proyecto. Todavía no hay ningún reporte, así que no "
                          "quedó vinculada a un vuelo y el chat no está disponible: se activa al "
                          "subir, revisar y confirmar el reporte PDF.")
            return None
        if cuantos > 1:
            avisos.append(f"La capa se añadió al proyecto, pero el proyecto tiene {cuantos} vuelos y "
                          "no se vinculó a ninguno. Vincúlela desde el vuelo que corresponda.")
            return None
        return self._vuelos.unico(proyecto_id)


# ---------------------------------------------------------------------------
#  Consultas por vuelo
# ---------------------------------------------------------------------------
class ConsultasDeVuelos:
    def __init__(self, proyectos: ExigirProyecto, contexto: ContextoDeVuelo,
                 extractor: ExtractorDeReportes, rasters: RastersDelProyecto) -> None:
        self._proyectos = proyectos
        self._contexto = contexto
        self._extractor = extractor
        self._rasters = rasters

    def vuelos(self, proyecto_id: int) -> list[dict[str, Any]]:
        self._proyectos.ejecutar(proyecto_id)
        return self._extractor.vuelos(proyecto_id)

    def estado(self, proyecto_id: int, vuelo_id: int) -> dict[str, Any]:
        vuelo = self._contexto.exigir(proyecto_id, vuelo_id)
        fila = self._extractor.estado(vuelo.id)
        base = {"flightId": vuelo.id, "flightCode": vuelo.codigo}
        if fila is None:
            # Un vuelo sin reporte es un estado legítimo («sin reporte»), no un error.
            return {**base, "status": None, "indexStatus": None, "chatDisponible": False,
                    "motivoChat": motivo_chat_no_disponible(None, None)}
        motivo = motivo_chat_no_disponible(fila.get("status"), fila.get("indexStatus"))
        return {**base, **fila, "chatDisponible": motivo is None, "motivoChat": motivo}

    def geojson(self, proyecto_id: int, vuelo_id: int) -> dict[str, Any]:
        vuelo = self._contexto.exigir(proyecto_id, vuelo_id)
        return self._extractor.geojson(vuelo.id)

    def resumen(self, proyecto_id: int, vuelo_id: int) -> dict[str, Any]:
        vuelo = self._contexto.exigir(proyecto_id, vuelo_id)
        hechos = self._extractor.hechos(vuelo.id)
        if not hechos:
            raise VueloNoEncontrado(f"El vuelo «{vuelo.codigo}» no tiene un reporte procesado.")
        return {"flightId": vuelo.id, "flightCode": vuelo.codigo, "facts": hechos,
                "assets": [{"assetType": k, "filename": v}
                           for k, v in self._extractor.assets(vuelo.id).items()],
                "bbox": self._extractor.recuadro(vuelo.id)}

    def validacion(self, proyecto_id: int, vuelo_id: int) -> dict[str, Any]:
        vuelo = self._contexto.exigir(proyecto_id, vuelo_id)
        publicados = self._rasters.rasters_de(vuelo.id)
        declarados: dict[str, str] = {}
        recuadro = None
        if self._extractor.hechos(vuelo.id):
            declarados = self._extractor.assets(vuelo.id)
            r = self._extractor.recuadro(vuelo.id)
            if r:
                recuadro = Extension.en_wgs84(r["minLon"], r["minLat"], r["maxLon"], r["maxLat"])
        hallazgos = cotejar(declarados, publicados, recuadro)
        return {"vueloId": vuelo.id, "codigoVuelo": vuelo.codigo, "declarados": declarados,
                "publicadas": [{"slug": p.slug, "titulo": p.titulo} for p in publicados],
                "hallazgos": [{"codigo": h.codigo, "gravedad": h.gravedad.value,
                               "mensaje": h.mensaje} for h in hallazgos]}

    def asociar_ortofoto(self, proyecto_id: int, vuelo_id: int, slug: str) -> None:
        vuelo = self._contexto.exigir(proyecto_id, vuelo_id)
        if not self._rasters.asociar(slug, vuelo.id, proyecto_id):
            raise VueloNoEncontrado("No existe una capa con ese identificador en este proyecto.")
        log.info("Ortofoto %s asociada al vuelo %s", slug, vuelo.id)

    def exigir_chat_disponible(self, proyecto_id: int, vuelo_id: int) -> dict[str, Any]:
        estado = self.estado(proyecto_id, vuelo_id)
        if not estado["chatDisponible"]:
            raise ChatNoDisponible(estado["motivoChat"])
        return estado

    def ortofotos(self, proyecto_id: int) -> list[dict[str, Any]]:
        self._proyectos.ejecutar(proyecto_id)
        resultado = []
        for o in self._rasters.ortofotos_del_proyecto(proyecto_id):
            tipo = TipoProducto.desde(o.tipo_producto)
            dato = TipoDato.desde(o.tipo_dato)
            resultado.append({
                "slug": o.slug, "titulo": o.titulo, "wmsLayer": o.wms_layer,
                "sridNativo": o.srid_nativo,
                "extension": {"minLon": o.min_lon, "minLat": o.min_lat,
                              "maxLon": o.max_lon, "maxLat": o.max_lat},
                "gsdCm": o.gsd_cm, "fechaCaptura": o.fecha_captura, "vueloId": o.vuelo_id,
                "codigoVuelo": o.codigo_vuelo, "tipoProducto": tipo.name,
                "etiquetaTipo": tipo.etiqueta,
                "representacion": tipo.representacion(o.bandas, dato).value,
                "bandas": o.bandas, "tipoDato": dato.name,
            })
        return resultado


# ---------------------------------------------------------------------------
#  Eliminar un proyecto
# ---------------------------------------------------------------------------
class EliminarProyecto:
    """Elimina un proyecto y TODO lo que le pertenece, sin dejar huérfanos.

    Orden, y por qué:
      1. Capas: se retiran de GeoServer —publicación y archivos— y se borra su
         fila. Si GeoServer no responde, el borrado se DETIENE y el proyecto se
         conserva: borrarlo igualmente dejaría capas publicadas sin dueño y sin
         forma de retirarlas desde la aplicación.
      2. Base de datos: al borrar el proyecto se eliminan en cascada sus vuelos,
         reportes, cifras, resultados por imagen, fragmentos con sus vectores
         (pgvector) y conversaciones del chat.
      3. Archivos PDF: la carpeta del proyecto (reportes vigentes y sustituidos)
         y sus vistas previas pendientes. Va después de la base de datos para
         que un fallo de esta no deje filas apuntando a archivos ya borrados.
    """

    def __init__(self, proyectos: ProyectoRepositorio, rasters: RastersDelProyecto,
                 retirar_capa: Callable[[str, str], bool], almacen: AlmacenDeReportes) -> None:
        self._proyectos = proyectos
        self._rasters = rasters
        self._retirar_capa = retirar_capa
        self._almacen = almacen

    def ejecutar(self, proyecto_id: int) -> dict[str, Any]:
        if self._proyectos.buscar_por_id(proyecto_id) is None:
            raise ProyectoNoEncontrado(proyecto_id)
        contenido = self._proyectos.contenido(proyecto_id)

        retiradas = sum(1 for o in self._rasters.ortofotos_del_proyecto(proyecto_id)
                        if self._retirar_capa(o.slug, o.wms_layer))

        if not self._proyectos.eliminar(proyecto_id):
            raise ProyectoNoEncontrado(proyecto_id)

        try:
            pdf = self._almacen.eliminar_del_proyecto(proyecto_id)
        except OSError:
            log.exception("No se pudieron borrar los PDF del proyecto %s", proyecto_id)
            pdf = 0

        log.info("Proyecto %s eliminado: %d capa(s), %d vuelo(s), %d reporte(s), %d PDF, "
                 "%d fragmento(s), %d mensaje(s)", proyecto_id, retiradas, contenido["vuelos"],
                 contenido["reportes"], pdf, contenido["fragmentos"], contenido["mensajes"])
        partes = [f"{retiradas} capa(s) retirada(s) de GeoServer"] if retiradas else []
        if contenido["reportes"] or pdf:
            partes.append(f"{contenido['reportes']} reporte(s) y {pdf} archivo(s) PDF")
        if contenido["fragmentos"]:
            partes.append(f"{contenido['fragmentos']} fragmento(s) del índice semántico")
        return {
            "eliminado": True,
            "ortofotosRetiradas": retiradas,
            "vuelos": contenido["vuelos"],
            "reportes": contenido["reportes"],
            "pdfBorrados": pdf,
            "fragmentos": contenido["fragmentos"],
            "mensajesDeChat": contenido["mensajes"],
            "mensaje": "Proyecto eliminado." if not partes
            else "Proyecto eliminado junto con " + ", ".join(partes) + ".",
        }
