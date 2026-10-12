"""Cliente REST de GeoServer: publicar, retirar y comprobar la salud.

Dos credenciales distintas, a propósito:
  · la de LECTURA (catálogo y GetFeatureInfo), con timeouts cortos;
  · la de PUBLICACIÓN, de mínimo privilegio (solo escribe en el workspace de
    cargas), con el timeout largo que exige ingerir cientos de megabytes.

Ningún cliente sigue redirecciones (anti-SSRF): una respuesta 3xx de GeoServer
no puede convertir esta aplicación en un proxy hacia otra URL.
"""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import quote

import httpx

from geoportal.compartido.application.excepciones import ServidorMapasNoDisponible
from geoportal.compartido.domain.vo import NombreCapa
from geoportal.contextos.geoservicios.application.puertos import FormatoDePublicacion

log = logging.getLogger(__name__)


def cliente_lectura(url_base: str, usuario: str, password: str,
                    timeout_conexion: float, timeout_lectura: float) -> httpx.Client:
    return httpx.Client(
        base_url=url_base,
        auth=(usuario, password),
        timeout=httpx.Timeout(timeout_lectura, connect=timeout_conexion),
        follow_redirects=False,
    )


class GeoServerRest:
    """Implementa `PublicadorDeCapas` sobre la API REST de GeoServer."""

    def __init__(self, url_base: str, usuario: str, password: str,
                 timeout_conexion: float, timeout_publicacion: float,
                 credencial_admin: tuple[str, str] | None = None) -> None:
        self._url = url_base.rstrip("/")
        self._cliente = httpx.Client(
            auth=(usuario, password),
            timeout=httpx.Timeout(timeout_publicacion, connect=timeout_conexion),
            follow_redirects=False,
        )
        # Solo para borrar los ARCHIVOS de una capa ya retirada: la API de
        # recursos del directorio de datos exige administración, y la cuenta de
        # publicación, de mínimo privilegio, no la tiene.
        self._admin = httpx.Client(
            auth=credencial_admin,
            timeout=httpx.Timeout(timeout_publicacion, connect=timeout_conexion),
            follow_redirects=False,
        ) if credencial_admin else None

    def _ruta(self, *segmentos: str) -> str:
        return self._url + "/rest/" + "/".join(quote(s, safe="") for s in segmentos)

    def publicar(self, nombre: NombreCapa, archivo: Path, formato: FormatoDePublicacion) -> None:
        url = self._ruta("workspaces", nombre.workspace, "coveragestores", nombre.capa,
                         formato.segmento_rest)
        try:
            with archivo.open("rb") as contenido:
                respuesta = self._cliente.put(
                    url,
                    params={"configure": "first", "coverageName": nombre.capa},
                    headers={"Content-Type": formato.tipo_contenido},
                    content=contenido,
                )
            respuesta.raise_for_status()
        except httpx.HTTPError as exc:
            log.error("Fallo publicando la capa %s en GeoServer: %s", nombre.cualificado, exc)
            raise ServidorMapasNoDisponible("El servidor de mapas no pudo publicar la ortofoto") from exc

        self._exigir_publicada_en(nombre)
        log.info("Capa %s publicada en GeoServer como %s", nombre.cualificado, formato.name)

    def _exigir_publicada_en(self, nombre: NombreCapa) -> None:
        """El PUT de archivo NO valida el workspace de la URL: si no existe,
        GeoServer publica en el de por defecto y responde 2xx. Por eso se
        comprueba después y, si la capa no está donde se pidió, se retira."""
        url = self._ruta("workspaces", nombre.workspace, "coveragestores", nombre.capa + ".json")
        try:
            self._cliente.get(url).raise_for_status()
            return
        except httpx.HTTPError as exc:
            log.error("GeoServer aceptó la publicación de %s pero el coveragestore no está en ese "
                      "workspace. Suele significar que el workspace '%s' no existe: ejecute "
                      "scripts/geoserver-init.sh. (%s)", nombre.cualificado, nombre.workspace, exc)
        try:
            self.despublicar(nombre)
        except ServidorMapasNoDisponible:
            log.error("Tampoco se pudo retirar %s tras la comprobación fallida", nombre.cualificado)
        raise ServidorMapasNoDisponible(
            "El servidor de mapas aceptó la ortofoto pero no la publicó donde debía; "
            "no se ha registrado la carga")

    def despublicar(self, nombre: NombreCapa) -> None:
        url = self._ruta("workspaces", nombre.workspace, "coveragestores", nombre.capa)
        try:
            respuesta = self._cliente.delete(url, params={"recurse": "true", "purge": "all"})
        except httpx.HTTPError as exc:
            log.error("Fallo retirando la capa %s de GeoServer: %s", nombre.cualificado, exc)
            raise ServidorMapasNoDisponible("El servidor de mapas no pudo retirar la ortofoto") from exc
        if respuesta.status_code >= 500:
            raise ServidorMapasNoDisponible(
                f"GeoServer respondió {respuesta.status_code} al retirar {nombre.cualificado}")
        if 400 <= respuesta.status_code < 500:
            log.debug("GeoServer respondió %s al retirar %s: se considera ya inexistente",
                      respuesta.status_code, nombre.cualificado)
        else:
            log.info("Capa %s retirada de GeoServer", nombre.cualificado)
        self._borrar_archivos(nombre)

    def _borrar_archivos(self, nombre: NombreCapa) -> None:
        """Borra la carpeta de la capa en el directorio de datos de GeoServer.

        `purge=all` no siempre la elimina —con las capas WorldImage, convertidas
        desde un KMZ, quedan la imagen y su world file—, y una capa retirada no
        debe dejar archivos huérfanos. Que ya no exista no es un error.
        """
        if self._admin is None:
            return
        url = self._url + "/rest/resource/" + "/".join(
            quote(s, safe="") for s in ("data", nombre.workspace, nombre.capa))
        try:
            respuesta = self._admin.delete(url)
        except httpx.HTTPError as exc:
            raise ServidorMapasNoDisponible(
                f"No se pudieron borrar los archivos de {nombre.cualificado}: {exc}") from exc
        if respuesta.status_code >= 500:
            raise ServidorMapasNoDisponible(
                f"GeoServer respondió {respuesta.status_code} al borrar los archivos de "
                f"{nombre.cualificado}")
        if respuesta.status_code < 400:
            log.info("Archivos de la capa %s borrados de GeoServer", nombre.cualificado)


def geoserver_alcanzable(cliente: httpx.Client) -> bool:
    try:
        return cliente.get("/rest/about/version.json").status_code == 200
    except httpx.HTTPError:
        return False
