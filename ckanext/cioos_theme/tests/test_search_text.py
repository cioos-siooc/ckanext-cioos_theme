"""Tests for search_text.py: the search fields and the decoding of translated JSON."""

import json

import pytest

from ckanext.cioos_theme.search_text import (
    JSON_TEXT_FIELDS,
    SEARCH_LANGUAGES,
    query_fields,
    unescape_json,
)

TRANSLATED = {"fr": "Mosaïques de photos aériennes", "en": "Aerial Photo Mosaics"}
# what CKAN stores: JSON dumped with ensure_ascii, so the accents are escaped
ESCAPED = json.dumps(TRANSLATED)


# -- query_fields: both languages are searched --------------------------------


def _boosts(qf):
    fields = {}
    for item in qf.split():
        name, _, boost = item.partition("^")
        fields[name] = float(boost) if boost else 1.0
    return fields


@pytest.mark.parametrize("lang, other", [("fr", "en"), ("en", "fr")])
def test_query_fields_search_both_languages(lang, other):
    fields = _boosts(query_fields(lang))
    for name in ("title", "text"):
        assert f"{name}_{lang}" in fields
        assert f"{name}_{other}" in fields
    assert f"tags_{lang}" in fields
    assert f"tags_{other}" in fields


@pytest.mark.parametrize("lang, other", [("fr", "en"), ("en", "fr")])
def test_query_fields_favour_the_interface_language(lang, other):
    fields = _boosts(query_fields(lang))
    assert fields[f"title_{lang}"] > fields[f"title_{other}"]
    assert fields[f"tags_{lang}"] > fields[f"tags_{other}"]
    assert fields["name"] == 4.0
    assert fields[f"title_{lang}"] == 4.0


@pytest.mark.parametrize("lang", SEARCH_LANGUAGES)
def test_query_fields_include_the_prefix_fields_and_the_catch_all(lang):
    fields = _boosts(query_fields(lang))
    assert fields["text"] == 1.0
    assert fields["title_edge_ngram"] == 2.0
    assert fields["text_edge_ngram"] == 0.3


@pytest.mark.parametrize("lang", [None, "", "es", "pt_BR"])
def test_query_fields_fall_back_to_the_first_language(lang):
    assert query_fields(lang) == query_fields(SEARCH_LANGUAGES[0])


@pytest.mark.parametrize("lang", SEARCH_LANGUAGES)
def test_query_fields_have_no_duplicates(lang):
    names = [item.partition("^")[0] for item in query_fields(lang).split()]
    assert len(names) == len(set(names))


# -- unescape_json: the accents of translated fields become searchable ---------


def test_the_stored_form_has_escaped_accents():
    """The premise: this is why the fix is needed."""
    assert "\\u00ef" in ESCAPED
    assert "Mosaïques" not in ESCAPED


def test_unescape_json_keeps_the_real_characters():
    result = unescape_json(ESCAPED)
    assert "Mosaïques de photos aériennes" in result
    assert "\\u" not in result


def test_unescape_json_keeps_the_structure():
    assert json.loads(unescape_json(ESCAPED)) == TRANSLATED


def test_unescape_json_handles_lists_item_by_item():
    other = json.dumps({"fr": "Côte-Nord"})
    result = unescape_json([ESCAPED, other])
    assert [json.loads(item) for item in result] == [TRANSLATED, {"fr": "Côte-Nord"}]
    assert all("\\u" not in item for item in result)


def test_unescape_json_handles_json_lists():
    value = json.dumps(["Mosaïques", "Côtes"])
    assert unescape_json(value) == '["Mosaïques", "Côtes"]'


def test_unescape_json_handles_surrogate_pairs():
    value = json.dumps({"fr": "vague 🌊"})
    assert json.loads(unescape_json(value)) == {"fr": "vague 🌊"}


@pytest.mark.parametrize(
    "value",
    [
        None,
        12,
        {"fr": "Mosaïques"},
        "",
        "Mosaïques",  # plain text with real characters
        "no escape here",
        '{"fr": "already decoded é"}',  # JSON without escapes
        "C:\\users\\public",  # a backslash that is not an escape
        "\\u00ef alone, not JSON",
        '{"fr": "broken \\u00ef"',  # invalid JSON
        '"\\ud83d"',  # not an object or a list
        '{"fr": "\\ud83d"}',  # a lone surrogate cannot be sent to Solr
    ],
)
def test_unescape_json_returns_everything_else_unchanged(value):
    assert unescape_json(value) == value


def test_json_text_fields_cover_the_translated_search_fields():
    for name in ("title", "notes", "keywords", "res_name", "res_description"):
        assert name in JSON_TEXT_FIELDS
