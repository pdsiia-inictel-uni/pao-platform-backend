"""Production refuses unsafe settings."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from geoportal.shared.infrastructure.configuration import Settings

PRODUCTION = {
    "database_url": "postgresql://pao:secret@db/pao",
    "app_admin_email": "admin@example.org",
    "app_admin_password": "a long passphrase",
    "app_cors_allowed_origins": "https://geoportal.example.pe",
    "app_session_cookie_secure": True,
}


def build(**changes) -> Settings:
    return Settings(_env_file=None, **{**PRODUCTION, **changes})


def test_complete_production_settings_are_accepted():
    assert build().served_over_https


@pytest.mark.parametrize("changes", [
    {"database_url": "postgresql://pao:CHANGE_ME@db/pao"},
    {"app_admin_password": "CHANGE_ME_LONG_RANDOM"},
    {"app_session_cookie_secure": False},
    {"app_cors_allowed_origins": "*"},
])
def test_unsafe_production_settings_are_refused(changes):
    with pytest.raises(ValidationError):
        build(**changes)


def test_placeholders_are_allowed_locally():
    assert build(app_admin_password="CHANGE_ME", app_cors_allowed_origins="http://localhost:4200")
