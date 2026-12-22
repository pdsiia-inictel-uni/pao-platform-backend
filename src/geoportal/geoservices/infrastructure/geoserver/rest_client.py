"""GeoServer REST client: publish, withdraw and check health."""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import quote

import httpx

from geoportal.geoservices.application.outbound_services import PublishFormat
from geoportal.shared.application.exceptions import MapServerUnavailable
from geoportal.shared.domain.value_objects import LayerName

log = logging.getLogger(__name__)


def read_client(base_url: str, user: str, password: str,
                connect_timeout: float, read_timeout: float) -> httpx.Client:
    return httpx.Client(
        base_url=base_url,
        auth=(user, password),
        timeout=httpx.Timeout(read_timeout, connect=connect_timeout),
        follow_redirects=False,
    )


class GeoServerRestPublisher:
    """Implements `LayerPublisher` over the GeoServer REST API."""

    def __init__(self, base_url: str, user: str, password: str,
                 connect_timeout: float, publish_timeout: float,
                 admin_credential: tuple[str, str] | None = None) -> None:
        self._url = base_url.rstrip("/")
        self._client = httpx.Client(
            auth=(user, password),
            timeout=httpx.Timeout(publish_timeout, connect=connect_timeout),
            follow_redirects=False,
        )
        self._admin = httpx.Client(
            auth=admin_credential,
            timeout=httpx.Timeout(publish_timeout, connect=connect_timeout),
            follow_redirects=False,
        ) if admin_credential else None

    def _path(self, *segments: str) -> str:
        return self._url + "/rest/" + "/".join(quote(s, safe="") for s in segments)

    def publish(self, name: LayerName, file: Path, format: PublishFormat) -> None:
        url = self._path("workspaces", name.workspace, "coveragestores", name.layer,
                         format.rest_segment)
        try:
            with file.open("rb") as content:
                response = self._client.put(
                    url,
                    params={"configure": "first", "coverageName": name.layer},
                    headers={"Content-Type": format.content_type},
                    content=content,
                )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            log.error("Publishing layer %s in GeoServer failed: %s", name.qualified, exc)
            raise MapServerUnavailable("The map server could not publish the orthophoto") from exc

        self._require_published_in(name)
        log.info("Layer %s published in GeoServer as %s", name.qualified, format.name)

    def _require_published_in(self, name: LayerName) -> None:
        url = self._path("workspaces", name.workspace, "coveragestores", name.layer + ".json")
        try:
            self._client.get(url).raise_for_status()
            return
        except httpx.HTTPError as exc:
            log.error("GeoServer accepted the publication of %s but the coveragestore is not in "
                      "that workspace. It usually means workspace '%s' does not exist: run "
                      "scripts/geoserver-init.sh. (%s)", name.qualified, name.workspace, exc)
        try:
            self.unpublish(name)
        except MapServerUnavailable:
            log.error("%s could not be withdrawn either after the failed check", name.qualified)
        raise MapServerUnavailable("The map server accepted the orthophoto but did not publish it "
                                   "where expected; the upload was not registered")

    def unpublish(self, name: LayerName) -> None:
        url = self._path("workspaces", name.workspace, "coveragestores", name.layer)
        try:
            response = self._client.delete(url, params={"recurse": "true", "purge": "all"})
        except httpx.HTTPError as exc:
            log.error("Withdrawing layer %s from GeoServer failed: %s", name.qualified, exc)
            raise MapServerUnavailable("The map server could not withdraw the orthophoto") from exc
        if response.status_code >= 500:
            raise MapServerUnavailable(
                f"GeoServer answered {response.status_code} when withdrawing {name.qualified}")
        if 400 <= response.status_code < 500:
            log.debug("GeoServer answered %s when withdrawing %s: it is considered gone",
                      response.status_code, name.qualified)
        else:
            log.info("Layer %s withdrawn from GeoServer", name.qualified)
        self._delete_files(name)

    def _delete_files(self, name: LayerName) -> None:
        """Deletes the layer folder in the GeoServer data directory."""
        if self._admin is None:
            return
        url = self._url + "/rest/resource/" + "/".join(
            quote(s, safe="") for s in ("data", name.workspace, name.layer))
        try:
            response = self._admin.delete(url)
        except httpx.HTTPError as exc:
            raise MapServerUnavailable(f"The files of {name.qualified} could not be deleted: {exc}"
                                       ) from exc
        if response.status_code >= 500:
            raise MapServerUnavailable(
                f"GeoServer answered {response.status_code} when deleting the files of "
                f"{name.qualified}")
        if response.status_code < 400:
            log.info("Files of layer %s deleted from GeoServer", name.qualified)


def geoserver_reachable(client: httpx.Client) -> bool:
    try:
        return client.get("/rest/about/version.json").status_code == 200
    except httpx.HTTPError:
        return False
