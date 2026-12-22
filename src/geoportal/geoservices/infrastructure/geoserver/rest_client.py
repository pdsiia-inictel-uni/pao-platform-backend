"""GeoServer REST client: read only, and its health."""

from __future__ import annotations

import httpx


def read_client(base_url: str, user: str, password: str,
                connect_timeout: float, read_timeout: float) -> httpx.Client:
    return httpx.Client(
        base_url=base_url,
        auth=(user, password),
        timeout=httpx.Timeout(read_timeout, connect=connect_timeout),
        follow_redirects=False,
    )


def geoserver_reachable(client: httpx.Client) -> bool:
    try:
        return client.get("/rest/about/version.json").status_code == 200
    except httpx.HTTPError:
        return False
