"""Tests for filter_cap.py: the search-filter cap on HTML dataset listings."""

from types import SimpleNamespace

import pytest
from werkzeug.datastructures import MultiDict

import ckanext.cioos_theme.filter_cap as filter_cap

FOUR = "tags=a&tags=b&eov=c&projects=d"
FIVE = FOUR + "&ecv=e"
REFUSED = "Too many search filters"


@pytest.mark.parametrize(
    "query, over",
    [
        ("", False),
        (FOUR, False),
        (FIVE, True),
        # not filters: q, page, sort, ext_* and the _<facet>_limit args
        (FOUR + "&q=x&page=2&sort=name+asc&ext_bbox=1,2,3,4&_tags_limit=5", False),
        # show every facet value: over the cap as soon as a filter is set
        ("_tags_limit=0", False),
        ("_tags_limit=0&tags=a", True),
    ],
)
def test_too_many_filters(query, over):
    args = MultiDict(p.split("=", 1) for p in query.split("&") if p)
    assert filter_cap.too_many_filters(args, 4) is over


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize(
    "path",
    [
        "/dataset/",
        "/fr/dataset/",
        "/en/organization/some-org",
        "/group/some-group",
        "/resorg/some-resorg",
    ],
)
def test_listing_over_the_cap_is_refused(app, path):
    body = app.get(f"{path}?{FIVE}", status=400).body
    assert REFUSED in body
    assert "Trop de filtres de recherche" in body


@pytest.mark.usefixtures("with_plugins")
def test_listing_with_show_all_and_a_filter_is_refused(app):
    assert REFUSED in app.get("/dataset/?_tags_limit=0&tags=a", status=400).body


@pytest.mark.usefixtures("with_plugins")
def test_listing_under_the_cap_is_served(app):
    app.get(f"/dataset/?{FOUR}&q=ocean&ext_bbox=-140,40,-50,80", status=200)


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.ckan_config("ckan.cioos.max_search_filters", "2")
def test_cap_is_configurable(app):
    app.get("/dataset/?tags=a&tags=b", status=200)
    app.get("/dataset/?tags=a&tags=b&tags=c", status=400)


@pytest.mark.usefixtures("with_plugins")
def test_api_and_dataset_pages_are_untouched(app):
    app.get(f"/api/3/action/status_show?{FIVE}", status=200)
    # the dataset view runs (and 404s) instead of the cap answering 400
    app.get(f"/dataset/no-such-dataset?{FIVE}", status=404)


@pytest.mark.usefixtures("with_plugins")
@pytest.mark.parametrize("sysadmin, refused", [(True, False), (False, True)])
def test_sysadmins_bypass_the_cap(app, monkeypatch, sysadmin, refused):
    user = SimpleNamespace(sysadmin=sysadmin)
    monkeypatch.setattr(filter_cap.toolkit, "current_user", user)
    with app.flask_app.test_request_context(f"/dataset/?{FIVE}"):
        response = filter_cap.refuse_too_many_filters()
    assert (response is not None) is refused
