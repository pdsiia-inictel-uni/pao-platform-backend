"""Caso de uso: validar, publicar y registrar una capa subida.

Orden de las cosas y por qué:
  1. Cuota de ocupación por IP y tamaño declarado, antes de leer un byte.
  2. Guardar en disco verificando firma y tamaño REAL.
  3. Leer el encabezado (o convertir el KMZ) y aplicar la política.
  4. Publicar en GeoServer.
  5. Registrar la fila.
  6. Borrar la copia temporal: la capa queda ÚNICAMENTE en GeoServer.
Si algo falla después del paso 2 se COMPENSA: se retira de GeoServer lo que se
hubiera publicado. Sin eso quedarían capas publicadas sin fila —servidas a quien
adivine su nombre y sin forma de retirarlas desde la API—.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, BinaryIO

from geoportal.compartido.domain.vo import NombreCapa, SistemaReferencia
from geoportal.contextos.cargas.application.puertos import (
    AlmacenDeCargas,
    ConversorKmz,
    InspectorGeoTiff,
)
from geoportal.contextos.cargas.domain.modelo import (
    Carga,
    CargaRepositorio,
    PoliticaDeCarga,
    nuevo_slug_de_carga,
)
from geoportal.contextos.cargas.domain.vo import (
    FormatoDeCarga,
    TipoProducto,
    titulo_desde_nombre_de_archivo,
)
from geoportal.contextos.catalogo.application.casos_de_uso import resumen_dto
from geoportal.contextos.geoservicios.application.puertos import (
    FormatoDePublicacion,
    PublicadorDeCapas,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ArchivoSubido:
    nombre_original: str | None
    tamano_declarado: int
    contenido: BinaryIO
    ip_origen: str | None
    tipo_producto: TipoProducto = TipoProducto.ORTOMOSAICO
    proyecto_id: int | None = None


@dataclass(frozen=True)
class CargaAceptada:
    capa: dict[str, Any]
    avisos: list[str]


class CargarOrtofoto:
    def __init__(self, repositorio: CargaRepositorio, almacen: AlmacenDeCargas,
                 inspector: InspectorGeoTiff, conversor_kmz: ConversorKmz,
                 publicador: PublicadorDeCapas, politica: PoliticaDeCarga, workspace: str,
                 reloj: Callable[[], datetime]) -> None:
        self._repositorio = repositorio
        self._almacen = almacen
        self._inspector = inspector
        self._conversor = conversor_kmz
        self._publicador = publicador
        self._politica = politica
        self._workspace = workspace
        self._reloj = reloj

    def ejecutar(self, archivo: ArchivoSubido) -> CargaAceptada:
        ahora = self._reloj()
        limites = self._politica.limites
        self._politica.exigir_cuota(self._repositorio.contar_de_origen(archivo.ip_origen))
        if archivo.tamano_declarado:
            self._politica.exigir_tamano_admisible(archivo.tamano_declarado)

        slug = nuevo_slug_de_carga()
        nombre = NombreCapa(self._workspace, slug.valor)
        publicado = False
        try:
            almacenado = self._almacen.guardar(slug, archivo.contenido, limites.tamano_maximo_bytes)
            self._politica.exigir_tamano_admisible(almacenado.tamano_bytes)
            tipo = archivo.tipo_producto

            if almacenado.formato is FormatoDeCarga.KMZ:
                convertido = self._conversor.convertir(almacenado.ruta, slug)
                try:
                    metadatos = convertido.metadatos
                    avisos = list(convertido.avisos) + self._politica.validar(metadatos, tipo)
                    self._publicador.publicar(nombre, convertido.archivo, FormatoDePublicacion.WORLDIMAGE)
                    publicado = True
                finally:
                    convertido.cerrar()
            else:
                metadatos = self._inspector.inspeccionar(almacenado.ruta)
                avisos = self._politica.validar(metadatos, tipo)
                self._publicador.publicar(nombre, almacenado.ruta, FormatoDePublicacion.GEOTIFF)
                publicado = True

            carga = self._repositorio.guardar(Carga(
                id=None, slug=slug, nombre_capa=nombre,
                titulo=titulo_desde_nombre_de_archivo(archivo.nombre_original),
                srid_nativo=SistemaReferencia(metadatos.codigo_epsg),
                extension=metadatos.extension_wgs84,
                gsd_cm=metadatos.gsd_cm, bandas=metadatos.nombres_bandas,
                archivo_sha256=almacenado.sha256, tamano_bytes=almacenado.tamano_bytes,
                ip_origen=archivo.ip_origen, creado_en=ahora, tipo_producto=tipo,
                tipo_dato=metadatos.tipo_dato, proyecto_id=archivo.proyecto_id,
            ))
            log.info("Carga aceptada: slug=%s formato=%s tipo=%s epsg=%s bandas=%d dato=%s "
                     "bytes=%d sha256=%s origen=%s", slug.valor, almacenado.formato.name, tipo.name,
                     metadatos.codigo_epsg, metadatos.numero_de_bandas, metadatos.tipo_dato.name,
                     almacenado.tamano_bytes, almacenado.sha256, archivo.ip_origen)
            return CargaAceptada(resumen_dto(carga.como_capa_consultable()), avisos)
        except Exception as exc:
            self._compensar(slug, nombre, publicado, exc)
            raise
        finally:
            # Con éxito o sin él, el backend no conserva la capa.
            try:
                self._almacen.eliminar(slug)
            except Exception:  # noqa: BLE001
                log.exception("No se pudo borrar la copia temporal de la carga %s", slug.valor)

    def _compensar(self, slug, nombre: NombreCapa, publicado: bool, causa: Exception) -> None:
        log.warning("Carga %s fallida (%r); revirtiendo", slug.valor, causa)
        if publicado:
            try:
                self._publicador.despublicar(nombre)
            except Exception:  # noqa: BLE001
                log.exception("No se pudo retirar de GeoServer la capa %s tras un fallo de carga",
                              nombre.cualificado)
