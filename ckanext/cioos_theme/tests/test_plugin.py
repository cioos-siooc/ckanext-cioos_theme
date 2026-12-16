"""Tests for plugin.py: the temporal (year) filter, indexing and search sides."""

import json

import ckan.plugins as p
import pytest

TEMPORAL = [{"begin": "2016-08-22", "end": "2016-09-01"}]
RANGE_FIELDS = ("temporal-extent-begin", "temporal-extent-end", "temporal-extent-range")


def _theme():
    return p.get_plugin("cioos_theme")


def _index_dict(**overrides):
    """The dict CKAN's index_package hands to the before_dataset_index hooks.

    By then CKAN core has already copied each extra to ``extras_<key>`` and to
    the plain ``<key>`` (as a JSON string for composite fields).
    """
    value = json.dumps(TEMPORAL)
    data = {
        "id": "d1",
        "name": "d1",
        "type": "dataset",
        "temporal-extent": value,
        "extras_temporal-extent": value,
    }
    data.update(overrides)
    return data


def _range_fields(data):
    return {k: data.get(k) for k in RANGE_FIELDS if data.get(k) is not None}


# -- indexing: before_dataset_index must produce temporal-extent-range ----------


@pytest.mark.usefixtures("with_plugins")
def test_temporal_range_is_indexed_after_dcat_has_flattened_the_extent():
    """Regression: ckanext-dcat runs first and pops the plain temporal-extent key.

    Without the extras_temporal-extent fallback no temporal-extent-range was
    indexed, so ext_year_begin / ext_year_end returned nothing.
    """
    data = p.get_plugin("dcat").before_dataset_index(_index_dict())
    data = _theme().before_dataset_index(data)

    assert _range_fields(data) == {
        "temporal-extent-begin": "2016-08-22",
        "temporal-extent-end": "2016-09-01",
        "temporal-extent-range": "[2016-08-22 TO 2016-09-01]",
    }


FLAT_EXTRAS = {
    "temporal-extent-begin": "2018-07-12",
    "temporal-extent-end": "2026-11-01",
}


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize(
    "overrides, expected",
    [
        pytest.param(
            {},
            {
                "temporal-extent-begin": "2016-08-22",
                "temporal-extent-end": "2016-09-01",
                "temporal-extent-range": "[2016-08-22 TO 2016-09-01]",
            },
            id="plain key (json string)",
        ),
        pytest.param(
            {"temporal-extent": TEMPORAL, "extras_temporal-extent": None},
            {
                "temporal-extent-begin": "2016-08-22",
                "temporal-extent-end": "2016-09-01",
                "temporal-extent-range": "[2016-08-22 TO 2016-09-01]",
            },
            id="plain key (list)",
        ),
        pytest.param(
            {"temporal-extent": None},
            {
                "temporal-extent-begin": "2016-08-22",
                "temporal-extent-end": "2016-09-01",
                "temporal-extent-range": "[2016-08-22 TO 2016-09-01]",
            },
            id="only the extras_ copy",
        ),
        pytest.param(
            {
                "temporal-extent": None,
                "extras_temporal-extent": json.dumps([{"begin": "2020-01-01"}]),
            },
            {
                "temporal-extent-begin": "2020-01-01",
                "temporal-extent-range": "[2020-01-01 TO *]",
            },
            id="open-ended (no end date)",
        ),
        pytest.param(
            {"temporal-extent": None, "extras_temporal-extent": None, **FLAT_EXTRAS},
            {**FLAT_EXTRAS, "temporal-extent-range": "[2018-07-12 TO 2026-11-01]"},
            id="flat temporal-extent-begin/-end extras",
        ),
        pytest.param(
            {"temporal-extent": None, "extras_temporal-extent": None},
            {},
            id="no temporal extent at all",
        ),
        pytest.param(
            {"temporal-extent": None, "extras_temporal-extent": "not json"},
            {},
            id="unparsable value is ignored",
        ),
    ],
)
def test_before_dataset_index_temporal_fields(overrides, expected):
    data = _theme().before_dataset_index(_index_dict(**overrides))
    assert _range_fields(data) == expected


@pytest.mark.usefixtures("with_plugins")
def test_before_dataset_index_vertical_extent_from_extras():
    data = _theme().before_dataset_index(
        {
            "id": "d1",
            "name": "d1",
            "type": "dataset",
            "extras_vertical-extent": json.dumps([{"min": "0.0", "max": "1.5"}]),
        }
    )
    assert data["vertical-extent-min"] == "0.0"
    assert data["vertical-extent-max"] == "1.5"


# -- indexing: harvest_document_content is split into per-language text --------

ISO_DOC = """<?xml version="1.0" encoding="UTF-8"?>
<mdb:MD_Metadata xmlns:mdb="http://standards.iso.org/iso/19115/-3/mdb/2.0"
    xmlns:lan="http://standards.iso.org/iso/19115/-3/lan/1.0"
    xmlns:gco="http://standards.iso.org/iso/19115/-3/gco/1.0">
  <mdb:defaultLocale><lan:PT_Locale><lan:language>
    <lan:LanguageCode codeListValue="{lang}"/>
  </lan:language></lan:PT_Locale></mdb:defaultLocale>
  <mdb:title>
    <gco:CharacterString>{default}</gco:CharacterString>
    <lan:PT_FreeText><lan:textGroup>
      <lan:LocalisedCharacterString locale="#{other}">{translated}</lan:LocalisedCharacterString>
    </lan:textGroup></lan:PT_FreeText>
  </mdb:title>
</mdb:MD_Metadata>"""


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize(
    "lang, other, default, translated, expected_en, expected_fr",
    [
        ("eng", "fr", "Sea temperature", "Température de la mer",
         "Sea temperature", "Température de la mer"),
        ("fra", "en", "Température de la mer", "Sea temperature",
         "Sea temperature", "Température de la mer"),
    ],
)
def test_harvest_document_content_is_split_by_language(
    lang, other, default, translated, expected_en, expected_fr
):
    """Regression: the split fields were set to lxml.strip_tags()'s None return."""
    doc = ISO_DOC.format(
        lang=lang, other=other, default=default, translated=translated
    )
    data = _theme().before_dataset_index(
        {"id": "d1", "name": "d1", "type": "dataset", "harvest_document_content": doc}
    )
    assert data["harvest_document_content_en"] == expected_en
    assert data["harvest_document_content_fr"] == expected_fr


# -- search: before_dataset_search builds the year filter ----------------------


def _fq(**extras):
    params = _theme().before_dataset_search({"extras": extras})
    return params["fq_list"]


@pytest.mark.usefixtures("with_plugins")
def test_year_begin_filter():
    assert _fq(ext_year_begin="2020") == ["+temporal-extent-range:[2020 TO *]"]


@pytest.mark.usefixtures("with_plugins")
def test_year_end_filter():
    assert _fq(ext_year_end="2010") == ["+temporal-extent-range:[* TO 2010]"]


@pytest.mark.usefixtures("with_plugins")
def test_year_begin_and_end_filter():
    assert _fq(ext_year_begin="2020", ext_year_end="2024") == [
        "+temporal-extent-range:[2020 TO 2024]"
    ]


@pytest.mark.usefixtures("with_plugins")
def test_show_empty_range_also_matches_datasets_without_a_temporal_extent():
    assert _fq(ext_year_begin="2020", ext_show_empty_range="true") == [
        "+(temporal-extent-range:[2020 TO *] OR (*:* NOT temporal-extent-range:[* TO *]))"
    ]


@pytest.mark.usefixtures("with_plugins")
def test_no_year_filter_without_year_parameters():
    assert _fq() == []
    assert _fq(ext_show_empty_range="true") == []


@pytest.mark.usefixtures("with_plugins")
def test_year_filter_keeps_existing_filters():
    params = _theme().before_dataset_search(
        {"extras": {"ext_year_begin": "2020"}, "fq_list": ["+organization:foo"]}
    )
    assert params["fq_list"] == [
        "+organization:foo",
        "+temporal-extent-range:[2020 TO *]",
    ]


@pytest.mark.usefixtures("with_plugins")
def test_every_query_uses_edismax():
    # Without it CKAN sends a query without a colon to dismax, which ignores
    # wildcards, OR and parentheses.
    assert _theme().before_dataset_search({"q": "temp*"})["defType"] == "edismax"


@pytest.mark.usefixtures("with_plugins")
def test_an_explicit_query_parser_is_kept():
    params = _theme().before_dataset_search({"q": "temp", "defType": "dismax"})
    assert params["defType"] == "dismax"


# -- search results: trimmed for the pages that list them ------------------------

LISTING_FL = {"fl": "id validated_data_dict"}


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize(
    "path",
    ["/dataset/", "/organization/an-org", "/group/a-group", "/resorg/a-resorg"],
)
def test_listing_pages_get_trimmed_results(app, path):
    with app.flask_app.test_request_context(path):
        assert _theme()._renders_package_list(LISTING_FL)


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize(
    "path",
    ["/dataset/a-dataset", "/organization/", "/api/3/action/package_search"],
)
def test_other_searches_get_full_results(app, path):
    with app.flask_app.test_request_context(path):
        assert not _theme()._renders_package_list(LISTING_FL)


@pytest.mark.usefixtures("with_plugins")
def test_searches_with_their_own_fields_get_full_results(app):
    with app.flask_app.test_request_context("/organization/an-org"):
        assert not _theme()._renders_package_list({"fl": "id name"})


@pytest.mark.usefixtures("with_plugins")
def test_searches_outside_a_request_get_full_results():
    assert not _theme()._renders_package_list(LISTING_FL)
