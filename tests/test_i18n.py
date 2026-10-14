"""Internationalization: language negotiation, catalogs and localized resources."""

from __future__ import annotations

import re

from geoportal.shared.domain.messages import Message
from geoportal.shared.infrastructure.i18n import (
    RequestTranslator,
    _catalog,
    join_items,
    resolve_language,
    restore_language,
    translate,
    use_language,
)
from geoportal.shared.interfaces.rest.localization import localize


def test_language_comes_from_accept_language():
    assert resolve_language(None) == "en"
    assert resolve_language("es-PE,es;q=0.9,en;q=0.8") == "es"
    assert resolve_language("fr-FR, en;q=0.5") == "en"
    assert resolve_language("en;q=0.2, es;q=0.9") == "es"
    assert resolve_language("de") == "en"


def test_both_catalogs_have_the_same_keys_and_placeholders():
    english, spanish = _catalog("en"), _catalog("es")
    assert set(english) == set(spanish)
    placeholders = lambda s: sorted(set(re.findall(r"\{(\w+)\}", s)))  # noqa: E731
    assert [k for k in english if placeholders(english[k]) != placeholders(spanish[k])] == []


def test_translation_with_parameters_and_fallback():
    assert translate("project.not-found", "en", project_id=7) == "Project 7 does not exist."
    assert translate("project.not-found", "es", project_id=7) == "No existe el proyecto 7."
    assert translate("does.not-exist", "es") == "does.not-exist"
    assert translate("summary.over", "en", location="Loreto") == " over Loreto"


def test_spanish_conjunction_before_an_i_sound():
    assert join_items(["Loreto", "Ica"], "es") == "Loreto e Ica"
    assert join_items(["Loreto", "Hierro"], "es") == "Loreto y Hierro"
    assert join_items(["Loreto", "Ica"], "en") == "Loreto and Ica"


def test_numbers_follow_the_language():
    assert RequestTranslator("es").number(77288.57) == "77 288,57"
    assert RequestTranslator("en").number(77288.57) == "77,288.57"


def test_nested_messages_are_localized_in_the_current_language():
    message = Message.of("upload.single-band-not-color", bands=1, minimum=3,
                         product=Message.of("product-type.HEATMAP.one"))
    token = use_language("es")
    try:
        text = localize({"notes": [message]})["notes"][0]
    finally:
        restore_language(token)
    assert "mapa de calor" in text and "1 banda(s)" in text


def test_stored_messages_round_trip():
    message = Message.of("kmz.warning.mosaic", tiles=4, width=10, height=20)
    assert Message.from_dict(message.as_dict()) == message
