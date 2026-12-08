"""
OGSL custom template helper function.

Consists of functions typically used within templates, but also
available to Controllers. This module is available to templates as 'h'.

"""

import copy
import functools
import io
import json
import logging
import os
import re
from collections import OrderedDict
from importlib import metadata
from urllib.parse import urlparse

# from ckantoolkit import h
import ckan.logic as logic
import ckan.model as model
import ckan.plugins as p
import ckan.plugins.toolkit as toolkit
import jsonpickle
import lxml.etree as ET
from ckantoolkit import _, c, config
from rdflib.namespace import RDF

from ckanext.dcat.processors import RDFSerializer

log = logging.getLogger(__name__)

try:
    # CKAN >= 2.6
    from ckan.exceptions import HelperError
except ImportError:
    # CKAN < 2.6
    class HelperError(Exception):
        pass


get_action = logic.get_action


def composite_separator():
    """Return the composite field separator used by ckanext-scheming.

    ckanext-scheming uses a separator character to construct flat field names
    from composite (nested) fields. The default is '-' (hyphen), matching
    the hardcoded value in scheming's expand_form_composite().

    This can be overridden via the 'scheming.composite.separator' config setting.
    """
    return config.get("scheming.composite.separator", "-")


def load_json(j):
    try:
        new_val = json.loads(j)
    except Exception:
        new_val = j
    return new_val


def load_about_markdown():
    """
    Load about page content from markdown files.

    Supports multilingual markdown files via ckan.site_about_markdown_file config.

    Config format (JSON string):
    {"en": "/path/to/about_en.md", "fr": "/path/to/about_fr.md"}

    Returns:
        dict: Dictionary with language keys and markdown content, or None if not configured
    """
    markdown_file_config = config.get("ckan.site_about_markdown_file")

    if not markdown_file_config:
        return None

    try:
        # Parse the JSON config
        file_paths = load_json(markdown_file_config)

        if not isinstance(file_paths, dict):
            log.warning(
                "ckan.site_about_markdown_file must be a JSON object with language keys"
            )
            return None

        markdown_content = {}

        # Load markdown files for each language
        for lang, file_path in file_paths.items():
            if not file_path:
                continue

            try:
                with open(file_path, encoding="utf-8") as f:
                    markdown_content[lang] = f.read()
            except FileNotFoundError:
                log.error(f"About markdown file not found: {file_path}")
            except OSError as e:
                log.error(f"Error reading about markdown file {file_path}: {e}")

        return markdown_content if markdown_content else None

    except Exception as e:
        log.error(f"Error loading about markdown files: {e}")
        return None


# def get_organization_list(data_dict):
#     '''Returns a list of organizations.
#
#     :param id: the id or name of the organization
#     '''
#     # If a context of None is passed to the action function then the default context dict will be created
#     # All other parameters are optional and are set to their default value
#     # cf. http://docs.ckan.org/en/latest/extensions/plugins-toolkit.html#ckan.plugins.toolkit.ckan.plugins.toolkit.get_action
#     return toolkit.get_action('organization_list')(None, data_dict = data_dict)
#
# def get_organization_dict(id):
#     '''Returns the details of an organization.
#
#     :param id: the id or name of the organization
#     '''
#     # If a context of None is passed to the action function then the default context dict will be created
#     # All other parameters are optional and are set to their default value
#     # cf. http://docs.ckan.org/en/latest/api/index.html#ckan.logic.action.get.organization_show
#     return toolkit.get_action('organization_show')(None, data_dict = {'id': id})
#
# def get_organization_dict_extra(organization_dict, key, default=None):
#     '''Returns the value for the organization extra with the provided key.
#
#     If the key is not found, it returns a default value, which is None by
#     default.
#
#     :param organization_dict: dictized organization
#     :key: extra key to lookup
#     :default: default value returned if not found
#     '''
#     extras = organization_dict['extras'] if 'extras' in organization_dict else []
#
#     for extra in extras:
#         if extra['key'] == key:
#             return extra['value']
#
#     return default


# copied from dcat extension
def helper_available(helper_name):
    """
    Checks if a given helper name is available on `h`
    """
    try:
        getattr(toolkit.h, helper_name)
    except (AttributeError, HelperError):
        return False
    return True


def spatial_default_extent():
    """Initial extent of the search maps, as Leaflet bounds [[lat, lon], [lat, lon]].

    Read from ``ckanext.spatial.default_extent`` (``CKANEXT__SPATIAL__DEFAULT_EXTENT``);
    defaults to the whole world.
    """
    return toolkit.config.get(
        "ckanext.spatial.default_extent", "[[-90, -180], [90, 180]]"
    )


THEME_COLOR_TOKENS = {
    "ckan.cioos.primary_color": "--cioos-primary",
    "ckan.cioos.primary_dark_color": "--cioos-primary-dark",
    "ckan.cioos.accent_color": "--cioos-accent",
    "ckan.cioos.footer_color": "--cioos-footer-bg",
}
HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


def theme_color_overrides():
    """
    Return {css_token: color} for the brand colors set in config.

    Values are emitted into an inline <style>, so anything that is not a hex
    color is dropped (with a warning) rather than rendered.
    """
    overrides = {}
    for key, token in THEME_COLOR_TOKENS.items():
        value = (toolkit.config.get(key) or "").strip()
        if not value:
            continue
        if HEX_COLOR_RE.match(value):
            overrides[token] = value
        else:
            log.warning("Ignoring %s=%r: expected a hex color like #52a79b", key, value)
    return overrides


EOV_ICON_STATIC_PATH = "/base/images/eov-icons-svg/"
EOV_ICON_DIR = os.path.join(
    os.path.dirname(__file__), "public", "base", "images", "eov-icons-svg"
)
# The single teal the bundled icons are drawn in (cioos-commons/eovs/logos,
# synced here); their glyphs are white and stay white.
EOV_ICON_TEAL_RE = re.compile(r"#51a79a", re.IGNORECASE)


def eov_icon_color():
    """
    Color to draw the bundled EOV icons in: ckan.cioos.eov_icon_color, else
    the primary color, else None (serve the icons as drawn).
    """
    for key in ("ckan.cioos.eov_icon_color", "ckan.cioos.primary_color"):
        value = (toolkit.config.get(key) or "").strip()
        if HEX_COLOR_RE.match(value):
            return value
        if value:
            log.warning("Ignoring %s=%r: expected a hex color like #52a79b", key, value)
    return None


@functools.cache
def bundled_eov_icons():
    return frozenset(f for f in os.listdir(EOV_ICON_DIR) if f.endswith(".svg"))


@functools.lru_cache(maxsize=256)
def recolored_eov_icon(filename, color):
    """The bundled icon `filename` (must be in bundled_eov_icons) in `color`."""
    with open(os.path.join(EOV_ICON_DIR, filename), encoding="utf-8") as f:
        return EOV_ICON_TEAL_RE.sub(color, f.read())


def eov_icon_url(item):
    """
    URL of an EOV's home page icon. A custom image_display_url wins; the
    bundled icons are recolored when an icon color is set.
    """
    if item.get("image_display_url"):
        return item["image_display_url"]
    icon = item.get("icon") or ""
    color = eov_icon_color()
    if color and icon in bundled_eov_icons():
        # The color is in the URL only to bust caches when it changes.
        return toolkit.url_for("cioos.eov_icon", filename=icon, c=color.lstrip("#"))
    return toolkit.h.url_for_static(EOV_ICON_STATIC_PATH + icon)


def get_doi_authority_url():
    return toolkit.config.get("ckan.cioos.doi_authority_url", "https://doi.org/")


def get_doi_prefix():
    return toolkit.config.get("ckan.cioos.doi_prefix")


def get_datacite_org():
    return toolkit.config.get("ckan.cioos.datacite_org")


def get_datacite_test_mode():
    return toolkit.config.get("ckan.cioos.datacite_test_mode", "True")


def get_ra_extents_url():
    # './ckanext-cioos_theme/ckanext/cioos_theme/public/base/layers/pacific_RA.json'
    ra_file_url = toolkit.config.get("ckan.cioos.ra_json_file", "null")
    return ra_file_url


def get_dataset_extents_url(q, fields, bbox_values, output=None):
    search_params = {
        "q": q,
        "fl": "spatial",
        "fq_list": [],
        "facet": "false",
        "rows": 1000,
    }

    clean_fields = [(i, '("%s")' % j) for i, j in fields]
    search_params["fq_list"] = search_params["fq_list"] + [
        "+%s" % ":".join(x) for x in clean_fields
    ]
    search_params["fq"] = "".join(search_params["fq_list"])
    del search_params["fq_list"]

    # search_params['output'] = 'geojson'
    if bbox_values:
        # ids = toolkit.get_action('spatial_query_geo')(data_dict={'bbox':bbox_values})
        search_params["bbox"] = bbox_values

    # Try known spatial API endpoints across ckanext-spatial versions
    endpoints = [
        "spatial_api.geo_package_search",
        "spatial_api.package_search",
        "spatial_api.geojson_package_search",
    ]
    for ep in endpoints:
        try:
            return toolkit.h.url_for(ep, register="dataset", **search_params)
        except Exception:
            continue
    # Fallback: return empty string to avoid BuildError at render time
    return ""


def merge_dict(d1, d2):
    return {**d1, **d2}


def get_license_def(id, url="", title=""):
    licenses = toolkit.get_action("license_list")()

    locales_offered = toolkit.config.get("ckan.locales_offered", [])
    if isinstance(locales_offered, str):
        locales_offered = locales_offered.split() if locales_offered.strip() else []
    default_locale = toolkit.config.get("ckan.locale_default") or (
        locales_offered[0] if locales_offered else "en"
    )
    lang = toolkit.h.lang() or default_locale

    # check for id first
    for license in licenses:
        if id.lower() == license["id"].lower() or id.lower() in [
            x.lower() for x in license.get("legacy_ids", [])
        ]:
            return {
                "license_id": license["id"],
                "license_url": license.get("url_" + lang, license["url"]),
                "license_title": license.get("title_" + lang, license["title"]),
            }

    # if that fails match on url or title next
    if url or title:
        for license in licenses:
            if url == license.get("url_" + lang, license["url"]):
                return {
                    "license_id": license["id"],
                    "license_url": license.get("url_" + lang, license["url"]),
                    "license_title": license.get("title_" + lang, license["title"]),
                }
            if title.lower() == license.get("title_" + lang, license["title"]).lower():
                return {
                    "license_id": license["id"],
                    "license_url": license.get("url_" + lang, license["url"]),
                    "license_title": license.get("title_" + lang, license["title"]),
                }
    return None


def get_fully_qualified_package_uri(pkg, uri_field, default_code_space=None):
    fqURI = []
    uris = pkg.get(uri_field)

    if not uris:
        # try to build out of flat fields
        uris = (
            [
                {
                    "authority": pkg.get(uri_field + "authority"),
                    "code-space": pkg.get(uri_field + "code-space"),
                    "code": pkg.get(uri_field + "code"),
                    "version": pkg.get(uri_field + "version"),
                }
            ]
            if pkg.get(uri_field + "code")
            else None
        )

    if not uris:
        return fqURI

    if isinstance(uris, dict):
        uris = [uris]

    for uri in uris:
        uri = toolkit.h.cioos_load_json(uri)
        if not uri:
            continue
        code_space = uri.get("code-space") or default_code_space
        code = uri.get("code")
        if isinstance(code, list):
            code = code[0]
        if not code:
            continue
        if toolkit.h.is_url(code):
            fqURI.append(code)
            continue
        out_code = code
        if code_space not in out_code:
            out_code = code_space + "/" + out_code
        if not toolkit.h.is_url(out_code):
            out_code = "https://" + out_code

        fqURI.append(out_code)
    return fqURI


def get_package_relationships(pkg):
    """Related works from the schema's aggregation-info field, for display.

    Each item carries the linked title and URL, its host (shown under the
    title) and a translated label for the ISO association type.
    """
    labels = {
        "largerWorkCitation": _("Parent"),
        "isComposedOf": _("Child"),
        "crossReference": _("Cross reference"),
        "series": _("Series"),
        "dependency": _("Depends on"),
        "revisionOf": _("Revision of"),
    }
    rels = []
    for rel in pkg.get("aggregation-info", []):
        rel_uri = rel.get("aggregate-dataset-identifier_code")
        rel_name = rel.get("aggregate-dataset-name")
        if not (rel_uri and rel_name):
            continue
        host = urlparse(rel_uri).hostname or ""
        rels.append(
            {
                "subject": pkg["name"],
                "type": labels.get(rel.get("association-type"), _("Related")),
                "object": {
                    "title": rel_name,
                    "url": rel_uri,
                    "host": host.removeprefix("www."),
                },
            }
        )
    return rels


# the following functions have been depricated. use above function instead
# def get_package_relationships(pkg):
#     '''Returns the relationships of a package.

#     :param id: the id or name of the package
#     '''
#     rel = pkg.get('relationships_as_subject') + pkg.get('relationships_as_object')
#     b = []
#     for x in rel:
#         if x not in b:
#             b.append(x)
#     return b


# def print_package_relationship_type(type):
#     out = 'depends on'
#     if 'child' in type:
#         out = 'parent'
#     elif 'parent' in type:
#         out = 'child'
#     elif 'link' in type:
#         out = 'cross link'
#     return out


# def get_package_relationship_reverse_type(type):
#     return PackageRelationship.reverse_type(type)


# def get_package_title(id):
#     '''Returns the title of a package.

#     :param id: the id or name of the package
#     '''
#     try:
#         pkg = toolkit.get_action('package_show')(None, data_dict={'id': id})
#     except Exception as e:
#         return None
#     return toolkit.h.get_translated(pkg, 'title')


def _merge_lists(key, list1, list2):
    merged = {}
    for item in list1 + list2:
        if item[key] in merged:
            merged[item[key]].update(item)
        else:
            merged[item[key]] = item
    return [v for (k, v) in merged.items()]


def cioos_get_eovs(show_all=False):
    """Return a list of eov's in a similar format to the facet list
    If show_all is true then the complete list of eov's is returned. The name
    and display_name fields are updated from the eoc choices list as found in
    ckanext-scheming. If show_all is false only the eov's returned as part of
    the active facet list are returned.

    param show_all: display all eov fields or only the ones that are currently
                    active.
    """
    schema = toolkit.h.scheming_get_dataset_schema("dataset")
    choices = []
    # needed to make get_facet_items_dict work
    toolkit.h.cioos_get_facets(package_type="dataset", facet_list=["eov"])
    search_facets = getattr(toolkit.c, "search_facets", {}) or {}
    eov = search_facets.get("eov", {}).get("items", [])
    if not eov:
        eov = toolkit.h.get_facet_items_dict(
            "eov", search_facets, limit=None, exclude_active=False
        )

    try:
        # retreave a copy of the choices list for the eov field
        choices = copy.deepcopy(
            toolkit.h.scheming_field_choices(
                toolkit.h.scheming_field_by_name(schema["dataset_fields"], "eov")
            )
        )
        # make choices list more facet like
        for x in choices:
            x["name"] = x["value"]
            x["display_name"] = x["label"]
    except:
        pass

    if show_all:
        # TODO: could this be improved?
        output = _merge_lists("name", eov, choices)
    else:
        lookup = {x["name"]: x for x in eov}
        for x in choices:
            if x["name"] in lookup:
                lookup[x["name"]].update(x)
        output = list(lookup.values())

    for x in output:
        # set count to zero for eov's not in facet list
        if "count" not in x:
            x["count"] = 0
        # generate icon file name if not set
        if "icon" not in x:
            x["icon"] = "icon-" + x["name"].lower() + ".png"
    return output


# Display order of EOV categories on the home page; any other category
# follows alphabetically.
EOV_CATEGORY_ORDER = (
    "Physical",
    "Biology and Ecosystems",
    "Biogeochemical",
    "Cross-disciplinary",
    "Other",
)


def eov_categories(eovs, exclude_eov="", exclude_category=""):
    """Group EOVs by category for the home page.

    Returns ``[{"category": name, "eovs": [eov, ...]}, ...]`` in
    EOV_CATEGORY_ORDER. EOVs in a category are sorted by dataset count,
    largest first; a missing count becomes 0.

    ``exclude_eov`` / ``exclude_category`` are the raw config strings; an EOV
    is skipped when its name / category appears in them.
    """
    eovs = [
        x for x in eovs
        if x.get("category")
        and x["category"] not in (exclude_category or "")
        and x["name"] not in (exclude_eov or "")
    ]
    groups = {}
    for x in eovs:
        groups.setdefault(x["category"], []).append(dict(x, count=x.get("count") or 0))
    rank = {name: i for i, name in enumerate(EOV_CATEGORY_ORDER)}
    return [
        {"category": category, "eovs": sorted(items, key=lambda x: (-x["count"], x["name"]))}
        for category, items in sorted(
            groups.items(), key=lambda kv: (rank.get(kv[0], len(rank)), kv[0])
        )
    ]


def cioos_eov_categories():
    """eov_categories() for the home page, with site exclusions.

    Lists every EOV in the schema, or only those with datasets when
    ckan.hide_unavailable_eovs is set.
    """
    hide_unavailable = toolkit.asbool(toolkit.config.get("ckan.hide_unavailable_eovs", False))
    return eov_categories(
        cioos_get_eovs(show_all=not hide_unavailable),
        toolkit.config.get("ckan.exclude_eov"),
        toolkit.config.get("ckan.exclude_eov_category"),
    )


def cioos_count_datasets():
    """Return a count of datasets"""
    user = logic.get_action("get_site_user")({"model": model, "ignore_auth": True}, {})
    context = {"model": model, "session": model.Session, "user": user["name"]}
    # Get a list of all the site's datasets from CKAN, no need to return actual data
    datasets = logic.get_action("package_search")(context, {"fl": "id", "rows": "0"})
    return datasets["count"]


def cioos_datasets():
    """Return a list of the datasets"""

    user = logic.get_action("get_site_user")({"model": model, "ignore_auth": True}, {})
    context = {"model": model, "session": model.Session, "user": user["name"]}
    # Get a list of all the site's datasets from CKAN
    datasets = logic.get_action("package_search")(context, {"fl": "id"})
    return datasets


def cioos_schema_field_map():
    import inspect

    import jinja2

    import ckanext.spatial.model as spatial_model

    # map spatial key to schema field_name {'spatial': 'schema'}
    map = {
        "title": "title_translated",
        "abstract": "notes_translated",
        "guid": "name",
        "keywords": ["keywords", "eov"],
        "bbox": [
            "bbox-north-lat",
            "bbox-south-lat",
            "bbox-east-long",
            "bbox-west-long",
        ],
        "license_id": "use-constraints",
    }

    schema = toolkit.h.scheming_get_dataset_schema("dataset")
    doc = spatial_model.ISODocument("<xml></xml>")

    # load classes, we have to pre load class defenitions and later update them
    # vecouse pickle dosn't do it properly. Might be becouse our isodocument
    # class is so large
    classes = inspect.getmembers(spatial_model, inspect.isclass)
    classes_pickled = json.loads(jsonpickle.encode(classes, unpicklable=False))
    class_dict = {}
    for x in classes_pickled:
        class_dict[x[0]] = x[1]
        class_ = getattr(spatial_model, x[0])
        try:
            instanse = class_(None)
        except Exception:
            try:
                instanse = class_()
            except Exception:
                instanse = class_("<xml></xml>")

        class_dict[x[0]]["class"] = jsonpickle.encode(instanse)

    # Dataset
    fields = schema["dataset_fields"]
    j = jsonpickle.encode(doc.elements)
    isodoc_dict = json.loads(j)
    output = cioos_schema_field_map_parent(
        fields, isodoc_dict, class_dict, map, "Dataset Fields"
    )

    # Resources
    resource_fields_schema = [
        {
            "field_name": "resource_fields",
            "repeating_subfields": schema["resource_fields"],
        }
    ]
    j = jsonpickle.encode(
        [x for x in doc.elements if isinstance(x, spatial_model.ISOResourceLocator)],
        unpicklable=False,
    )
    isodoc_dict = json.loads(j)
    resource_locator = [x for x in isodoc_dict if x["name"] == "resource-locator"]

    map = {"resource-locator": "resource_fields"}

    output = output + cioos_schema_field_map_parent(
        resource_fields_schema, resource_locator, class_dict, map, "Resource Fields"
    )
    return jinja2.Markup(output)


# process any first level fields in the isodocument
def cioos_schema_field_map_parent(fields, isodoc_dict, class_dict, mapkey, caption):
    output = (
        """<table class="table table-bordered table-condensed">
        <caption>"""
        + caption
        + """</caption>
        <thead>
            <tr>
                <th style="width:40px;">Req</th>
                <th style="width:200px;">Schema Name</th>
                <th style="width:200px;">Harvest Name</th>
                <th style="width:40px;">N</th>
                <th style="width:100px;">Description</th>
                <th>XML Path</th>

            </tr>
        </thead><tbody>"""
    )
    matched_schema_fields = []

    # loop through spatial harvester isodocument fields
    for item in isodoc_dict:
        # get class name of entry in spatial harvester class
        (objpath, delimiter, objtype) = item.get("py/object", "").rpartition(".")
        # update class with pre determined definition if appropreit
        if (
            objtype != "ISOElement"
            and item.get("elements")
            and objtype.startswith("ISO")
        ):
            class_json_def = json.loads(class_dict.get(objtype, {}).get("class", "{}"))
            elem = class_json_def.get("elements", [])
            item["elements"] = elem

        # get the search paths for the current item
        sp = item["search_paths"]
        if isinstance(item["search_paths"], list):
            sp = "<br/>".join(item["search_paths"])

        # map item name to a new name if it is entered in the mapkey dictinary
        search_item = mapkey.get(item["name"], item["name"])

        # get ckan schema field with the same name, if it exists
        field = toolkit.h.scheming_field_by_name(fields, search_item)
        # the mapkey fields could be a list as sometimes more then one ckan
        # schema field maps to a spatial harvest field
        if isinstance(search_item, list):
            fn = []
            fl = []
            for x in search_item:
                field = toolkit.h.scheming_field_by_name(fields, x)
                fn.append(field["field_name"])
                fl.append(toolkit.h.scheming_language_text(field.get("label", "")))
                matched_schema_fields.append(field["field_name"])
            field = {}
            field["field_name"] = ",<br/>".join(fn)
            field["label"] = ",<br/>".join(fl)

        schema_name = ""
        schema_label = ""
        schema_help = ""
        subfields = None
        required = ""

        if field:
            schema_name = field["field_name"]
            schema_label = (
                " (" + toolkit.h.scheming_language_text(field.get("label", "")) + ")"
            )
            schema_help = field.get("help_text", "")
            subfields = field.get("repeating_subfields")
            if field.get("required"):
                required = '<span class="required">*</span>'
            matched_schema_fields.append(schema_name)

        output = (
            output
            + "<tr><td>"
            + required
            + "</td><td>"
            + schema_name
            + schema_label
            + "</td><td>"
            + item["name"]
            + "</td><td>"
            + item["multiplicity"]
            + "</td><td>"
            + schema_help
            + "</td><td>"
            + sp
            + "</td></tr>"
        )
        (output_new, matched_schema_fields) = cioos_schema_field_map_child(
            subfields, None, item.get("elements"), "", 1, matched_schema_fields
        )
        output = output + output_new

    # add any fields in schema that have not found a match in spatial harvest
    for field in fields:
        if field["field_name"] not in matched_schema_fields:
            schema_name = field["field_name"]
            schema_label = (
                " (" + toolkit.h.scheming_language_text(field.get("label", "")) + ")"
            )
            matched_schema_fields.append(schema_name)
            required = ""
            if field.get("required"):
                required = '<span class="required">*</span>'
            output = (
                output
                + "<tr><td>"
                + required
                + "</td><td>"
                + schema_name
                + schema_label
                + "</td><td></td><td></td><td></td><td></td></tr>"
            )
    return output + "</tbody></table>"


# process any child elements of first level or lower isodocument fields.
def cioos_schema_field_map_child(
    schema_subfields,
    schema_parentfields,
    harvest_elements,
    path,
    indent,
    matched_schema_fields,
):
    output = ""
    if not harvest_elements:
        return output, matched_schema_fields
    if not isinstance(harvest_elements, list):
        return output, matched_schema_fields

    for item in harvest_elements:
        if not item or not item.get("name"):
            continue
        sp = item["search_paths"]
        if isinstance(item["search_paths"], list):
            sp = "<br/>".join(item["search_paths"])

        field = None
        if schema_subfields:
            field = toolkit.h.scheming_field_by_name(
                schema_subfields, item["name"]
            ) or toolkit.h.scheming_field_by_name(schema_subfields, path + item["name"])
        if not field and schema_parentfields:
            field = toolkit.h.scheming_field_by_name(
                schema_parentfields, item["name"]
            ) or toolkit.h.scheming_field_by_name(
                schema_parentfields, path + item["name"]
            )

        schema_name = ""
        schema_label = ""
        schema_help = ""
        subfields = None
        parentfields = schema_subfields
        required = ""

        if field:
            schema_name = field["field_name"]
            schema_label = (
                " (" + toolkit.h.scheming_language_text(field.get("label", "")) + ")"
            )
            schema_help = field.get("help_text", "")
            subfields = field.get("repeating_subfields")
            matched_schema_fields.append(schema_name)
            schema_name = '<i class="fa fa-angle-right"></i>' + schema_name
            if field.get("required"):
                required = '<span class="required">*</span>'

        harvest_name = ""
        if item["name"]:
            harvest_name = '<i class="fa fa-angle-right"></i>' + item["name"]

        output = (
            output
            + '<tr class="child'
            + str(indent)
            + '"><td>'
            + required
            + "</td><td>"
            + schema_name
            + schema_label
            + "</td><td>"
            + harvest_name
            + "</td><td>"
            + item["multiplicity"]
            + "</td><td>"
            + schema_help
            + "</td><td>"
            + sp
            + "</td></tr>"
        )
        (output_new, matched_schema_fields) = cioos_schema_field_map_child(
            subfields,
            parentfields,
            item.get("elements"),
            path + item["name"] + "_",
            indent + 1,
            matched_schema_fields,
        )
        output = output + output_new

    # outout any schema fields at this sublevel which do not have a match.
    if schema_subfields:
        for field in schema_subfields:
            if field["field_name"] not in matched_schema_fields:
                schema_name = field["field_name"]
                schema_label = (
                    " ("
                    + toolkit.h.scheming_language_text(field.get("label", ""))
                    + ")"
                )
                matched_schema_fields.append(schema_name)
                required = ""
                if field.get("required"):
                    required = '<span class="required">*</span>'
                output = (
                    output
                    + "<tr><td>"
                    + required
                    + "</td><td>"
                    + schema_name
                    + schema_label
                    + "</td><td></td><td></td><td></td><td></td></tr>"
                )
    return output, matched_schema_fields


def cioos_get_facets(package_type="dataset", facet_list=["ALL"]):
    """get all dataset for the given package type, including private ones.
    This function works similarly to code found in ckan/ckan/controllers/package.py
    in that it does a search of all datasets and populates the following
    globals for later use:
        c.facet_titles
        c.search_facets
    """
    facets = OrderedDict()

    default_facet_titles = {
        "organization": _("Organizations"),
        "groups": _("Groups"),
        "tags": _("Tags"),
        "res_format": _("Formats"),
        "license_id": _("Licenses"),
    }

    for facet in toolkit.h.facets():
        if facet in default_facet_titles:
            facets[facet] = default_facet_titles[facet]
        else:
            facets[facet] = facet

    # Facet titles
    for plugin in p.PluginImplementations(p.IFacets):
        facets = plugin.dataset_facets(facets, package_type)

    # filter facets if needed
    facets = {k: v for k, v in facets.items() if "ALL" in facet_list or k in facet_list}

    c.facet_titles = facets

    data_dict = {
        "facet.field": list(facets.keys()),
        "facet.limit": -1,
        "rows": 0,
        "include_private": toolkit.asbool(
            config.get("ckan.search.default_include_private", True)
        ),
    }

    context = {
        "model": model,
        "session": model.Session,
        "user": c.user,
        "for_view": True,
        "auth_user_obj": c.userobj,
    }

    query = get_action("package_search")(context, data_dict)
    c.search_facets = query["search_facets"]
    # return {
    #     'search': c.search_facets,
    #     'titles': c.facet_titles,
    # }


def cioos_version():
    """Return the CIOOS version baked into the image by ckan/Dockerfile (the CI
    image tag, or local-<commit>[-dirty] for local builds), else the
    CIOOS_CKAN_TAG env var, else the package version"""
    try:
        with open("/srv/app/cioos_ckan_version") as f:
            version = f.read().strip()
    except OSError:
        version = ""
    return (
        version
        or os.environ.get("CIOOS_CKAN_TAG")
        or metadata.version("ckanext.cioos_theme")
    )


def dedupe_keywords(keywords):
    """Drop blank keywords and duplicates differing only in case or surrounding
    whitespace, keeping the first spelling seen."""
    seen = set()
    out = []
    for kw in keywords:
        key = str(kw).strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(kw)
    return out


def dataset_jsonld(dataset_dict, profiles=None):
    """Serialize a dataset as JSON-LD with schema.org as the default vocabulary.

    The graph binds schema.org to the ``schema`` prefix so Turtle, N3 and
    RDF/XML stay valid; JSON-LD gets it as ``@vocab`` instead so its keys stay
    bare (``name``, not ``schema:name``). Prefixes named like a schema.org term
    in the graph are left out, or a key like ``geo`` would expand to the
    GeoSPARQL namespace instead of ``schema:geo``.
    """
    serializer = RDFSerializer(profiles=profiles or ["schemaorg", "cioos_dcat"])
    serializer.graph_from_dataset(dataset_dict)
    graph = serializer.g
    schema = str(dict(graph.namespaces())["schema"])
    used_terms = {str(p) for p in graph.predicates()} | {
        str(o) for o in graph.objects(None, RDF.type)
    }
    context = {
        prefix: str(namespace)
        for prefix, namespace in graph.namespaces()
        if prefix not in ("", "rdf", "schema") and schema + prefix not in used_terms
    }
    context["@vocab"] = schema
    return serializer.g.serialize(format="json-ld", context=context)


@toolkit.chained_helper
def structured_data(next_helper, dataset_dict, profiles=None):
    """Embed the same JSON-LD in the dataset page as its .jsonld export.

    Replaces ckanext-dcat's helper, which its 'structured_data' plugin renders
    in the dataset page template.
    """
    return dataset_jsonld(dataset_dict, profiles)


# Root element namespace -> label of the metadata standard a harvested record uses.
HARVEST_DOCUMENT_STANDARDS = {
    "http://standards.iso.org/iso/19115/-3/mdb/": "ISO 19115-3",
    "http://www.isotc211.org/2005/gmi": "ISO 19115-2",
    "http://www.isotc211.org/2005/gmd": "ISO 19139",
}


def harvest_document(pkg_id):
    """The XML record the dataset was harvested from, or None.

    Harvesters keep it in the ``harvest_document_content`` extra (harvest
    objects are purged periodically, so it is the only durable copy).
    """
    pkg = model.Package.get(pkg_id)
    content = (pkg.extras or {}).get("harvest_document_content") if pkg else None
    return content if content and content.lstrip().startswith("<") else None


def harvest_document_label(pkg_id):
    """Format label for the dataset's harvested XML record, or None if it has none."""
    content = harvest_document(pkg_id)
    if not content:
        return None
    try:
        _event, root = next(
            ET.iterparse(io.BytesIO(content.encode("utf-8")), events=("start",))
        )
        namespace = ET.QName(root).namespace or ""
    except (ET.XMLSyntaxError, StopIteration):
        namespace = ""
    for prefix, standard in HARVEST_DOCUMENT_STANDARDS.items():
        if namespace.startswith(prefix):
            return standard + " XML"
    return _("Source XML")
