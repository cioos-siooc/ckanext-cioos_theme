"""Tests for helpers.py."""

import pytest

from ckanext.cioos_theme.helpers import get_composite_value, theme_color_overrides


@pytest.mark.ckan_config("ckan.cioos.primary_color", "#1b6ca8")
@pytest.mark.ckan_config("ckan.cioos.accent_color", " #FA7 ")
@pytest.mark.ckan_config("ckan.cioos.footer_color", "#0b1f26")
def test_theme_color_overrides_maps_config_to_tokens():
    assert theme_color_overrides() == {
        "--cioos-primary": "#1b6ca8",
        "--cioos-accent": "#FA7",
        "--cioos-footer-bg": "#0b1f26",
    }


@pytest.mark.ckan_config("ckan.cioos.primary_color", "red;}</style><script>")
@pytest.mark.ckan_config("ckan.cioos.primary_dark_color", "#12345")
def test_theme_color_overrides_drops_non_hex_values():
    assert theme_color_overrides() == {}


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.ckan_config("ckan.cioos.primary_color", "#1b6ca8")
def test_theme_color_overrides_rendered_in_page(app):
    assert ":root { --cioos-primary: #1b6ca8; }" in app.get("/dataset/").body



def _eov(name, category="Physical", count=0):
    return {"name": name, "category": category, "count": count}


def test_eov_categories_orders_categories_and_ranks_by_count():
    from ckanext.cioos_theme.helpers import eov_categories

    groups = eov_categories([
        _eov("oxygen", category="Biogeochemical", count=926),
        _eov("brandNew", category="Aardvark", count=3),
        _eov("seaState", count=29),
        _eov("seaSurfaceTemperature", count=286),
    ])

    # Fixed order first; categories outside it follow alphabetically.
    assert [g["category"] for g in groups] == ["Physical", "Biogeochemical", "Aardvark"]
    assert [x["name"] for x in groups[0]["eovs"]] == ["seaSurfaceTemperature", "seaState"]


def test_eov_categories_applies_exclusions_and_handles_no_counts():
    from ckanext.cioos_theme.helpers import eov_categories

    groups = eov_categories(
        [{"name": "seaState", "category": "Physical"}, _eov("oxygen", category="Biogeochemical"), _eov("seaIce")],
        exclude_eov="['seaIce']",
        exclude_category="Biogeochemical",
    )

    assert groups == [{"category": "Physical", "eovs": [_eov("seaState")]}]


@pytest.mark.ckan_config("ckan.cioos.primary_color", "#1b6ca8")
@pytest.mark.ckan_config("ckan.cioos.eov_icon_color", "")
def test_eov_icon_color_follows_primary_color():
    from ckanext.cioos_theme.helpers import eov_icon_color

    assert eov_icon_color() == "#1b6ca8"


@pytest.mark.ckan_config("ckan.cioos.primary_color", "#1b6ca8")
@pytest.mark.ckan_config("ckan.cioos.eov_icon_color", "#e55162")
def test_eov_icon_color_overrides_primary_color():
    from ckanext.cioos_theme.helpers import eov_icon_color

    assert eov_icon_color() == "#e55162"


def test_recolored_eov_icon_replaces_only_the_teal():
    from ckanext.cioos_theme.helpers import recolored_eov_icon

    svg = recolored_eov_icon("currents.svg", "#e55162")
    assert "#e55162" in svg
    assert "#51A79A" not in svg.upper()
    assert "#FFFFFF" in svg.upper()


def test_bundled_eov_icons_use_only_the_recolorable_teal_and_white():
    # Recoloring replaces only EOV_ICON_TEAL_RE: a new shade synced from
    # cioos-commons would stay teal on every regional deployment.
    import re

    from ckanext.cioos_theme.helpers import bundled_eov_icons, recolored_eov_icon

    for icon in bundled_eov_icons():
        colors = set(re.findall(r"#[0-9a-f]{3,8}\b", recolored_eov_icon(icon, "#000000"), re.I))
        assert colors <= {"#000000", "#fff", "#FFF", "#ffffff", "#FFFFFF"}, icon


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.ckan_config("ckan.cioos.primary_color", "#1b6ca8")
def test_eov_icon_url_and_view_serve_recolored_icon(app, test_request_context):
    from ckanext.cioos_theme.helpers import eov_icon_url

    with test_request_context():
        url = eov_icon_url({"icon": "currents.svg"})
        assert eov_icon_url({"icon": "icon-x.png"}).endswith(
            "/base/images/eov-icons-svg/icon-x.png"
        )
        assert eov_icon_url({"icon": "currents.svg", "image_display_url": "/x.png"}) == "/x.png"
    assert url.startswith("/eov-icon/currents.svg")

    response = app.get(url)
    assert response.headers["Content-Type"].startswith("image/svg+xml")
    assert "#1b6ca8" in response.body
    app.get("/eov-icon/..%2Fplugin.py", status=404)


@pytest.mark.ckan_config("ckanext.spatial.default_extent", "[[40.0, -71.0], [62.0, -42.0]]")
def test_spatial_default_extent_reads_ckanext_spatial_key():
    from ckanext.cioos_theme.helpers import spatial_default_extent

    assert spatial_default_extent() == "[[40.0, -71.0], [62.0, -42.0]]"


def test_spatial_default_extent_defaults_to_leaflet_world_bounds():
    from ckanext.cioos_theme.helpers import spatial_default_extent

    assert spatial_default_extent() == "[[-90, -180], [90, 180]]"


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.ckan_config("ckanext.spatial.default_extent", "[[40.0, -71.0], [62.0, -42.0]]")
def test_spatial_default_extent_rendered_on_search_map(app):
    assert 'data-default_extent="[[40.0, -71.0], [62.0, -42.0]]"' in app.get("/dataset/").body


# -- get_composite_value: the extent indexes must survive ckanext-dcat ----------
# ckanext-dcat pops the plain repeating_subfields key before this plugin's
# before_dataset_index runs; CKAN core keeps the raw value in extras_<field>.

TEMPORAL = '[{"begin": "2016-08-22", "end": "2016-09-01"}]'


def test_get_composite_value_plain_list():
    data = {"temporal-extent": [{"begin": "2016-08-22", "end": "2016-09-01"}]}
    assert get_composite_value(data, "temporal-extent") == {
        "begin": "2016-08-22",
        "end": "2016-09-01",
    }


def test_get_composite_value_plain_json_string():
    assert get_composite_value({"temporal-extent": TEMPORAL}, "temporal-extent") == {
        "begin": "2016-08-22",
        "end": "2016-09-01",
    }


def test_get_composite_value_falls_back_to_extras_copy():
    # what the hook sees after ckanext-dcat has popped the plain key
    data = {
        "extras_temporal-extent": TEMPORAL,
        "extras_temporal-extent__begin": "2016-08-22",
    }
    assert get_composite_value(data, "temporal-extent") == {
        "begin": "2016-08-22",
        "end": "2016-09-01",
    }


def test_get_composite_value_prefers_plain_key():
    data = {
        "temporal-extent": [{"begin": "2020-01-01"}],
        "extras_temporal-extent": TEMPORAL,
    }
    assert get_composite_value(data, "temporal-extent") == {"begin": "2020-01-01"}


def test_get_composite_value_vertical_extent_from_extras():
    data = {"extras_vertical-extent": '[{"min": "0.0", "max": "1.5"}]'}
    assert get_composite_value(data, "vertical-extent") == {"min": "0.0", "max": "1.5"}


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"temporal-extent": ""},
        {"temporal-extent": []},
        {"extras_temporal-extent": "[]"},
        {"extras_temporal-extent": "not json"},
        {"temporal-extent": 5},
    ],
)
def test_get_composite_value_returns_empty_dict_when_unusable(data):
    assert get_composite_value(data, "temporal-extent") == {}
