"""Tests for plugin.py: the temporal (year) filter, indexing and search sides."""

import json

import pytest

import ckan.plugins as p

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
