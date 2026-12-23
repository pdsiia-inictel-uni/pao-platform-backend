"""Upload limits: what spends the quota and how large each body may be."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from geoportal.shared.interfaces.rest.middleware import ClientQuota, UploadLimit

PREVIEW, UPLOAD = "/api/v1/projects/1/reports/previews", "/api/v1/projects/1/uploads"


@pytest.fixture
def client():
    app = FastAPI()

    @app.post("/{path:path}")
    async def receive(request: Request):
        return len(await request.body())

    app.add_middleware(UploadLimit, enabled=True, quota=ClientQuota(2, 600, 10), concurrent=1,
                       max_size=lambda path: 100 if path.endswith("/uploads") else 10,
                       general_max_size=5)
    return TestClient(app)


def test_previews_do_not_spend_the_upload_quota(client):
    assert [client.post(PREVIEW, content=b"x").status_code for _ in range(5)] == [200] * 5
    assert [client.post(UPLOAD, content=b"x").status_code for _ in range(3)] == [200, 200, 429]


@pytest.mark.parametrize("path,limit", [(UPLOAD, 100), (PREVIEW, 10), ("/api/v1/projects", 5)])
def test_each_route_has_its_body_limit(client, path, limit):
    assert client.post(path, content=b"x" * limit).status_code == 200
    assert client.post(path, content=b"x" * (limit + 1)).status_code == 413


def test_a_body_without_declared_length_is_also_cut(client):
    for path in (PREVIEW, "/api/v1/auth/session"):
        assert client.post(path, content=(b"x" * 6 for _ in range(3))).status_code == 413
