"""Refuse HTML dataset listings that combine too many search filters.

Crawlers enumerate facet combinations on the listing pages (/dataset,
/group/<id>, /organization/<id>, /resorg/<id>): every combination is a fresh
Solr facet query plus a full page render, and the supply of URLs is endless.
Over ``ckan.cioos.max_search_filters`` filters the request is answered with a
short 400 page before CKAN's view runs, so Solr is never queried.
"""

import ckan.plugins.toolkit as toolkit
from flask import current_app, make_response, request
from markupsafe import escape

# (module, name) of the views: dataset.search serves every dataset type's
# /<type>/ listing, group.read every group type's /<type>/<id> page (group,
# organization, resorg). Matched by name because CKAN reloads its view modules,
# so the registered functions are not the importable ones. The locale prefix
# (/en, /fr) is stripped before routing.
LISTING_VIEWS = {("ckan.views.dataset", "search"), ("ckan.views.group", "read")}

# query args that are not filters
NOT_FILTERS = ("q", "page", "sort")

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="robots" content="noindex, nofollow">
<title>Too many search filters / Trop de filtres de recherche</title>
</head>
<body>
<h1>Too many search filters</h1>
<p>This search combines more than {cap} filters. Remove some filters and try
again, or <a href="{path}">start a new search</a>.</p>
<h1 lang="fr">Trop de filtres de recherche</h1>
<p lang="fr">Cette recherche combine plus de {cap} filtres. Retirez des
filtres et réessayez, ou <a href="{path}">lancez une nouvelle recherche</a>.</p>
</body>
</html>
"""


def max_filters():
    return toolkit.asint(toolkit.config.get("ckan.cioos.max_search_filters"))


def too_many_filters(args, cap):
    """Whether the query ``args`` (a MultiDict) exceed ``cap`` filters.

    Repeated keys count once per value. ``_<facet>_limit=0`` (show every value
    of a facet: an unbounded Solr facet) counts as over the cap as soon as any
    filter is set.
    """
    filters = 0
    show_all = False
    for key, value in args.items(multi=True):
        if key.startswith("_") and key.endswith("_limit"):
            show_all = show_all or value == "0"
        elif key not in NOT_FILTERS and not key.startswith("ext_"):
            filters += 1
    return filters > cap or (show_all and filters > 0)


def refuse_too_many_filters():
    """Flask before_request hook: a 400 page when a listing has too many filters."""
    view = current_app.view_functions.get(request.endpoint)
    name = (getattr(view, "__module__", None), getattr(view, "__name__", None))
    if name not in LISTING_VIEWS:
        return None
    cap = max_filters()
    if not too_many_filters(request.args, cap):
        return None
    if getattr(toolkit.current_user, "sysadmin", False):
        return None
    response = make_response(PAGE.format(cap=cap, path=escape(request.path)), 400)
    response.headers["Content-Type"] = "text/html; charset=utf-8"
    return response
