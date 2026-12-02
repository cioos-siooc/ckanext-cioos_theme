"""Tests for the indexing side of the search: before_dataset_index and the escaped accents."""

import json

import pytest

import ckan.plugins as p

TRANSLATED = {"fr": "Mosaïques de photos aériennes", "en": "Aerial Photo Mosaics"}
# what CKAN stores: JSON dumped with ensure_ascii, so the accents are escaped
ESCAPED = json.dumps(TRANSLATED)


def _theme():
    return p.get_plugin("cioos_theme")


def _dataset(**fields):
    return {"id": "d1", "name": "d1", "type": "dataset", **fields}


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize(
    "key",
    [
        "title",
        "title_translated",
        "notes",
        "notes_translated",
        "keywords",
        "extras_title_translated",  # the extras_* copies feed the catch-all text field
        "extras_notes_translated",
        "extras_anything_else",
    ],
)
def test_translated_json_is_indexed_with_the_real_characters(key):
    data = _theme().before_dataset_index(_dataset(**{key: ESCAPED}))
    assert "\\u" not in data[key]
    assert "Mosaïques de photos aériennes" in data[key]
    assert json.loads(data[key]) == TRANSLATED


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize("key", ["res_name", "res_description"])
def test_resource_fields_are_decoded_item_by_item(key):
    data = _theme().before_dataset_index(_dataset(**{key: [ESCAPED, ESCAPED]}))
    assert len(data[key]) == 2
    for item in data[key]:
        assert "\\u" not in item
        assert json.loads(item) == TRANSLATED


@pytest.mark.usefixtures("with_plugins")
def test_other_fields_are_left_alone():
    xml = "<doc>Mosaïques \\u00ef</doc>"
    data = _theme().before_dataset_index(
        _dataset(
            extras_harvest_document_content=xml,
            license_id="CC-BY-4.0",
            owner_org_text="Université Laval",
        )
    )
    assert data["extras_harvest_document_content"] == xml
    assert data["license_id"] == "CC-BY-4.0"
    assert data["owner_org_text"] == "Université Laval"


@pytest.mark.usefixtures("with_plugins")
def test_datasets_without_translations_are_untouched():
    data = _theme().before_dataset_index(_dataset(title="Plain title"))
    assert data["title"] == "Plain title"


@pytest.mark.usefixtures("with_plugins")
def test_only_datasets_are_processed():
    original = {"id": "g1", "name": "g1", "type": "group", "title": ESCAPED}
    data = _theme().before_dataset_index(dict(original))
    assert data["title"] == ESCAPED
