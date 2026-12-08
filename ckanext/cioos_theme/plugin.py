
import json
import logging
import re
import string
from copy import deepcopy

import ckan.lib.base as base
import ckan.lib.navl.dictization_functions as df
import ckan.model as model
import ckan.plugins as plugins
import ckan.plugins.toolkit as toolkit
import lxml.etree as ET
from ckan.lib.plugins import DefaultTranslation
from ckan.logic import NotFound
from ckan.views.dataset import GroupView
from ckantoolkit import _, g
from flask import Blueprint, make_response
from pyld import jsonld
from shapely.geometry import shape
from six.moves.urllib.parse import urlparse

import ckanext.cioos_theme.cli as cli
import ckanext.cioos_theme.helpers as cioos_helpers
import ckanext.cioos_theme.search_text as search_text
from ckanext.dcat.utils import url_to_rdflib_format
from ckanext.cioos_theme.util.collections import extract_collections
from ckanext.scheming.helpers import scheming_language_text
from ckanext.scheming.validation import scheming_validator

Invalid = df.Invalid

# import debugpy

StopOnError = df.StopOnError
missing = df.missing
log = logging.getLogger(__name__)

# Solr StrField terms are capped at 32766 bytes; stay safely under it.
SOLR_STR_FIELD_LIMIT = 32000
log_auth = logging.getLogger(__name__ + ".auth")

# debugpy.listen(('0.0.0.0', 5678))
# log.debug("Waiting for debugger attach")
# debugpy.wait_for_client()


# Config is read at call time, never at import: ckanext-envvars applies the
# CKAN__* / CKAN___* environment variables after plugin modules are imported.

DEFAULT_ORGANIZATIONS_INFO_TEXT = {
    "en": "CKAN Organizations are used to create, manage and publish collections of datasets. Users can have different roles within an Organization, depending on their level of authorisation to create, edit and publish.",
    "fr": "Les Organisations CKAN sont utilisées pour créer, gérer et publier des collections de jeux de données. Les utilisateurs peuvent avoir différents rôles au sein d'une Organisation, en fonction de leur niveau d'autorisation pour créer, éditer et publier.",
}

DEFAULT_GROUP_INFO_TEXT = {
    "resorg": {
        "en": "You can use CKAN Responsible Organizations to create and manage collections of datasets. In this case, a dataset is assigned to each organization that has been identified as contributing to, retains ownership of, or responsible for the data in the dataset.",
        "fr": "Vous pouvez utiliser les organisations responsables de CKAN pour créer et gérer des collections d'ensembles de données. Dans ce cas, un ensemble de données est attribué à chaque organisation qui a été identifiée comme contribuant, conservant la propriété ou responsable des données de l'ensemble de données.",
    },
    "group": {
        "en": "You can use CKAN Groups to create and manage collections of datasets. This could be to catalogue datasets for a particular project or team, or on a particular theme, or as a very simple way to help people find and search your own published datasets.",
        "fr": "Vous pouvez utiliser les groupes CKAN pour créer et gérer des collections d'ensembles de données. Il peut s'agir de cataloguer des ensembles de données pour un projet ou une équipe particulière, ou sur un thème particulier, ou encore d'un moyen très simple d'aider les gens à trouver et à rechercher vos propres ensembles de données publiés.",
    },
}


def config_json(key, default):
    """A JSON config value as a Python object, or `default` when unset or empty."""
    return cioos_helpers.load_json(toolkit.config.get(key) or "{}") or default


def lang_dict(value):
    """Decode a fluent {lang: value} field, or {} when it is missing or not a dict.

    Records harvested from other CKANs may carry these fields as empty or
    plain strings.
    """
    decoded = cioos_helpers.load_json(value) if value else {}
    return decoded if isinstance(decoded, dict) else {}


def xml_text(element):
    """The text of an XML element and its descendants, whitespace collapsed."""
    return " ".join(" ".join(element.itertext()).split())


def geojson_to_bbox(o):
    return shape(o).bounds


def populate_select(key, data, errors, langs, select_field, keyword_list):
    candidate_dict = {}
    # create dictionary from select choice list
    for x in toolkit.h.scheming_field_choices(select_field):
        candidate_dict[x["value"].lower()] = x["value"]
        for id in x.get("alternative_ids", []):
            candidate_dict[id.lower()] = x["value"]
        for lang in langs:
            if x["label"].get(lang):
                candidate_dict[x["label"][lang].lower()] = x["value"]
                # if clean_tags is true during harvesting then spaces will be
                # replaced by dash's by mung_tags
                candidate_dict[x["label"][lang].replace(" ", "-").lower()] = x["value"]

    d = json.loads(data.get(key, "[]"))
    # search for matching keywords in select choices dictionary
    for x in keyword_list:
        if isinstance(x, str):
            val = candidate_dict.get(x.lower(), "")
        elif isinstance(x, dict):
            val = candidate_dict.get(x["name"].lower(), "")
        else:
            val = candidate_dict.get(x, "")
        if val and val not in d:
            d.append(val)

    # why do we run this twice? double errors in list?
    if len(d) and "Select at least one" in errors[key]:
        errors[key].remove("Select at least one")
    if len(d) and "Select at least one" in errors[key]:
        errors[key].remove("Select at least one")

    data[key] = json.dumps(d)
    return data


# IValidators


# this validator tries to populate eov from keywords. It looks for any english
# keywords that match either the value or label in the choice list for the eov
# field and add's them to the eov field.
@scheming_validator
def clean_and_populate_eovs(field, schema):

    def validator(key, data, errors, context):
        if errors[key] and (
            "Select at least one" not in errors[key]
            or "Select at least one" not in errors[key]
        ):
            return

        select_field = toolkit.h.scheming_field_by_name(schema["dataset_fields"], "eov")
        langs = toolkit.h.fluent_form_languages(select_field, None, None, schema)

        keywords_main = data.get(("keywords",), {})
        if keywords_main:
            keyword_list = keywords_main.get("en", []) + keywords_main.get("fr", [])
        else:
            extras = data.get(("__extras",), {})
            keyword_list = extras.get("keywords-en", "").split(",") + extras.get(
                "keywords-fr", ""
            ).split(",")

        return populate_select(key, data, errors, langs, select_field, keyword_list)

    return validator


# this validator tries to populate ecv from keywords. It looks for any english
# or french keywords that match either the value or label in the choice list for the ecv
# field and add's them to the eov field.
@scheming_validator
def clean_and_populate_ecvs(field, schema):

    def validator(key, data, errors, context):

        if errors[key]:
            return

        select_field = toolkit.h.scheming_field_by_name(schema["dataset_fields"], "ecv")
        langs = toolkit.h.fluent_form_languages(select_field, None, None, schema)

        keywords_main = data.get(("keywords",), {})
        if keywords_main:
            keyword_list = keywords_main.get("en", []) + keywords_main.get("fr", [])
        else:
            extras = data.get(("__extras",), {})
            keyword_list = extras.get("keywords-en", "").split(",") + extras.get(
                "keywords-fr", ""
            ).split(",")

        return populate_select(key, data, errors, langs, select_field, keyword_list)

    return validator


@scheming_validator
def fluent_field_default(field, schema):

    def validator(key, data, errors, context):
        if not data[key]:
            # field is blank, populate with default value
            data[key] = {}
            lang_list = toolkit.h.fluent_form_languages()
            for lang in lang_list:
                data[key][lang] = ""

        elif not data[key].startswith("{"):
            # its a string, need to format as a json object
            new_dict = {}
            lang_list = toolkit.h.fluent_form_languages()
            for lang in lang_list:
                new_dict[lang] = data[key]
            data[key] = new_dict
        # we should now have a json object so nothing left to do.
        return data

    return validator


def url_validator_with_port(key, data, errors, context):
    """Checks that the provided value (if it is present) is a valid URL, accepts port numbers in URL"""

    url = data.get(key, None)
    if not url:
        return

    try:
        pieces = urlparse(url)
        if (
            all([pieces.scheme, pieces.netloc])
            and set(pieces.netloc) <= set(string.ascii_letters + string.digits + "-.:")
            and pieces.scheme in ["http", "https"]
        ):
            return
    except ValueError:
        # url is invalid
        pass
    errors[key].append(_("Please provide a valid URL"))


@scheming_validator
def cioos_tag_name_validator(field, schema):

    def validator(value, context):
        tagname_match = re.compile(
            r"[\w\u00c0-\u018f\u0300-\u0315 .'’,;\\/\(\)-]*$", re.UNICODE
        )
        if not tagname_match.match(value):
            raise Invalid(
                _('Tag "%s" must be alphanumeric characters or symbols: -_.,;\'()')
                % (value)
            )
        return value

    return validator


@scheming_validator
def cioos_name_validator(field, schema):

    CIOOS_PACKAGE_NAME_MAX_LENGTH = 255
    name_match = re.compile(r"[a-z0-9_-]*$")

    def validator(value, context):
        """Return the given value if it's a valid name, otherwise raise Invalid.

        If it's a valid name, the given value will be returned unmodified.

        This function applies general validation rules for names of packages,
        groups, users, etc.

        Most schemas also have their own custom name validator function to apply
        custom validation rules after this function, for example a
        ``package_name_validator()`` to check that no package with the given name
        already exists.

        :raises ckan.lib.navl.dictization_functions.Invalid: if ``value`` is not
            a valid name

        """
        if not isinstance(value, str):
            raise Invalid(_("Names must be strings"))

        # check basic textual rules
        if value in ["new", "edit", "search"]:
            raise Invalid(_("That name cannot be used"))

        if len(value) < 2:
            raise Invalid(_("Must be at least %s characters long") % 2)
        if len(value) > CIOOS_PACKAGE_NAME_MAX_LENGTH:
            raise Invalid(
                _("Name must be a maximum of %i characters long")
                % CIOOS_PACKAGE_NAME_MAX_LENGTH
            )
        if not name_match.match(value):
            raise Invalid(
                _(
                    "Must be purely lowercase alphanumeric "
                    "(ascii) characters and these symbols: -_"
                )
            )
        return value

    return validator


@scheming_validator
def cioos_is_valid_range(field, schema):

    def validator(value, context):
        range = cioos_helpers.load_json(value)
        if (not range.get("begin") and range.get("end")) or (
            range.get("end") and range["end"] < range["begin"]
        ):
            raise Invalid(
                _('Invalid value "%r". Valid ranges must contain begin <= end values')
                % (value)
            )
        return value

    return validator


def render_eov_icon(filename):
    """A bundled EOV icon in the configured icon color."""
    if filename not in cioos_helpers.bundled_eov_icons():
        toolkit.abort(404)
    color = cioos_helpers.eov_icon_color()
    if not color:
        return toolkit.redirect_to(
            toolkit.h.url_for_static(cioos_helpers.EOV_ICON_STATIC_PATH + filename)
        )
    response = make_response(cioos_helpers.recolored_eov_icon(filename, color))
    response.mimetype = "image/svg+xml"
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


def render_schemamap():
    return toolkit.render("schemamap.html")


def render_datacite_xml(id):
    context = {
        "model": model,
        "session": model.Session,
        "user": g.user,
        "for_view": True,
        "auth_user_obj": g.userobj,
    }
    data_dict = {"id": id}

    try:
        toolkit.check_access("package_update", context, data_dict)
    except toolkit.ObjectNotFound:
        toolkit.abort(404, _("Dataset not found"))
    except toolkit.NotAuthorized:
        toolkit.abort(
            403, _("User %r not authorized to view datacite xml for %s") % (g.user, id)
        )

    pkg = toolkit.get_action("package_show")(data_dict={"id": id})
    return toolkit.render("package/datacite.html", extra_vars={"pkg_dict": pkg})


def render_basic_package_view(id):
    pkg = toolkit.get_action("package_show")(data_dict={"id": id})
    return toolkit.render("package/basic.html", extra_vars={"pkg_dict": pkg})


def cioos_home_index():
    if g.userobj and not g.userobj.email:
        url = toolkit.h.url_for(controller="user", action="edit")
        msg = _(
            'Please <a href="%s">update your profile</a> and add your email address. '
        ) % url + _(
            "%s uses your email address if you need to reset your password."
        ) % toolkit.config.get("ckan.site_title")
        toolkit.h.flash_notice(msg, allow_html=True)
    return toolkit.render("home/index.html", extra_vars={})


@toolkit.chained_action
@toolkit.side_effect_free
def dcat_dataset_show(up_func, context, data_dict):

    _frame = toolkit.request.args.get("frame")
    if _frame == "schemaorg":
        # Re-serialize with Schema.org profiles instead of framing DCAT output
        toolkit.check_access("dcat_dataset_show", context, data_dict)
        dataset_dict = toolkit.get_action("package_show")(context, data_dict)
        output = cioos_helpers.dataset_jsonld(dataset_dict)
        frametext = {"@context": {"@vocab": "http://schema.org/"}, "@type": "Dataset"}
        framed_output = jsonld.frame(json.loads(output), frametext)
        return json.dumps(framed_output, separators=(",", ":"))
    if url_to_rdflib_format(data_dict.get("format")) == "json-ld":
        toolkit.check_access("dcat_dataset_show", context, data_dict)
        dataset_dict = toolkit.get_action("package_show")(context, data_dict)
        return cioos_helpers.dataset_jsonld(dataset_dict, data_dict.get("profiles"))
    return up_func(context, data_dict)


class Cioos_ThemePlugin(plugins.SingletonPlugin, DefaultTranslation):
    plugins.implements(plugins.ITranslation)
    plugins.implements(plugins.IConfigurer)
    plugins.implements(plugins.IConfigDeclaration)
    plugins.implements(plugins.ITemplateHelpers)
    plugins.implements(plugins.IFacets)
    plugins.implements(plugins.IPackageController, inherit=True)
    plugins.implements(plugins.IValidators)
    plugins.implements(plugins.IAuthenticator)
    plugins.implements(plugins.IClick)
    plugins.implements(plugins.IBlueprint)
    plugins.implements(plugins.IActions)

    all_groups_dict_by_name = None

    # IActions

    def get_actions(self):
        return {"dcat_dataset_show": dcat_dataset_show}

    # IConfigDeclaration

    def declare_config_options(self, declaration, key):
        # CIOOS theme custom config options
        declaration.declare(key.ckan.site_heading, "")
        declaration.declare(key.ckan.site_logo_translated, "")
        declaration.declare(key.ckan.site_home_url, "")
        # the catch-all "Other" category is hidden from the home page eov list
        # by default; set it to "" to show it
        declaration.declare(key.ckan.exclude_eov_category, "['Other']")
        # deprecated eov's stay valid on existing datasets but are hidden from
        # the home page eov list by default
        declaration.declare(
            key.ckan.exclude_eov,
            "['marineTurtlesBirdsMammalsAbundanceAndDistribution']",
        )
        # hide home page eov's that no dataset uses instead of greying them out
        declaration.declare(key.ckan.hide_unavailable_eovs, "false")
        declaration.declare(key.ckan.header_file_name, "")
        declaration.declare(key.ckan.footer_file_name, "")
        declaration.declare(key.ckan.site_about_markdown_file, "")
        # raw HTML appended to <head> / <body>; CKAN 2.12 dropped these keys
        declaration.declare(key.ckan.template_head_end, "")
        declaration.declare(key.ckan.template_footer_end, "")
        declaration.declare(key.ckan.show_social_in_dataset_sidebar, "false")
        declaration.declare(key.ckan.hide_organization_in_breadcrumb, "false")
        declaration.declare(key.ckan.hide_organization_in_dataset_sidebar, "false")
        declaration.declare(key.ckan.show_harvested_from_in_dataset_sidebar, "true")
        declaration.declare(key.ckan.show_language_picker_in_top_bar, "true")
        declaration.declare(key.ckan.show_language_picker_in_menu, "true")

        # CIOOS specific config options (cioos.* namespace)
        declaration.declare(key.cioos.show_responsible_organizations_facet, "True")
        declaration.declare(key.cioos.contact_email, "info@cioos.ca")
        declaration.declare(key.cioos.organizations_info_text, "{}")
        declaration.declare(key.cioos.group_info_text, "{}")

        # CKAN CIOOS config options (ckan.cioos.* namespace)
        declaration.declare(key.ckan.cioos.ra_css_path, "")
        declaration.declare(key.ckan.cioos.primary_color, "")
        declaration.declare(key.ckan.cioos.primary_dark_color, "")
        declaration.declare(key.ckan.cioos.accent_color, "")
        declaration.declare(key.ckan.cioos.footer_color, "")
        # bundled EOV icon color; empty follows ckan.cioos.primary_color
        declaration.declare(key.ckan.cioos.eov_icon_color, "")
        declaration.declare(key.ckan.cioos.exclude_facets, "[]")
        declaration.declare(key.ckan.cioos.doi_authority_url, "https://doi.org/")
        declaration.declare(key.ckan.cioos.doi_prefix, "")
        declaration.declare(key.ckan.cioos.datacite_org, "")
        declaration.declare(key.ckan.cioos.datacite_test_mode, "True")
        declaration.declare(key.ckan.cioos.ra_json_file, "null")

        # Lang option used in templates
        declaration.declare(key.lang, "")

    # IClick
    def get_commands(self):
        return cli.get_commands()

    def dataset_custom_GroupView(self, package_type, id):
        if toolkit.request.method == "POST":
            GroupView().post(package_type, id)
            return toolkit.h.redirect_to(
                "cioos.resorg", package_type=package_type, id=id
            )

        context, pkg_dict = GroupView()._prepare(id)
        dataset_type = pkg_dict["type"] or package_type
        context["is_member"] = True
        users_groups = toolkit.get_action("group_list_authz")(context, {"id": id})

        pkg_group_ids = set(group["id"] for group in pkg_dict.get("groups", []))

        user_group_ids = set(group["id"] for group in users_groups)
        filtered_groups = toolkit.get_action("group_list")(
            context, data_dict={"type": "resorg"}
        )

        # filter groups by type
        pkg_dict["groups"] = [
            g for g in pkg_dict.get("groups", []) if g["name"] in filtered_groups
        ]
        group_dropdown = [
            [group["id"], group["display_name"]]
            for group in users_groups
            if group["id"] not in pkg_group_ids and group["name"] in filtered_groups
        ]

        for group in pkg_dict.get("groups", []):
            group["user_member"] = group["id"] in user_group_ids

        # TODO: remove
        # g.pkg_dict = pkg_dict
        # g.group_dropdown = group_dropdown

        return base.render(
            "package/group_list.html",
            {
                "dataset_type": dataset_type,
                "pkg_dict": pkg_dict,
                "group_dropdown": group_dropdown,
            },
        )

    def dataset_custom_LineageView(self, package_type, id):
        context = {
            "model": model,
            "session": model.Session,
            "user": g.user,
            "for_view": True,
            "auth_user_obj": g.userobj,
        }
        data_dict = {"id": id, "include_tracking": False}

        # check if package exists
        try:
            pkg_dict = toolkit.get_action("package_show")(context, data_dict)
        except (toolkit.NotFound, toolkit.NotAuthorized):
            return base.abort(404, _("Dataset not found"))

        return base.render(
            "package/lineage.html",
            {"dataset_type": package_type, "pkg_dict": pkg_dict, "id": id},
        )

    # IBlueprint
    def get_blueprint(self):
        blueprint = Blueprint("cioos", self.__module__)
        rules = [
            ("/schemamap", "schemamap", render_schemamap),
            ("/eov-icon/<filename>", "eov_icon", render_eov_icon),
            ("/dataset/<id>.dcxml", "datacite_xml", render_datacite_xml),
            ("/dataset/<id>.basic", "package_basic", render_basic_package_view),
            ("/", "home", cioos_home_index),
        ]
        for rule in rules:
            blueprint.add_url_rule(*rule)

        blueprint.add_url_rule(
            "/<package_type>/resorg/<id>",
            "resorg",
            view_func=self.dataset_custom_GroupView,
            methods=["GET", "POST"],
        )
        blueprint.add_url_rule(
            "/<package_type>/lineage/<id>",
            "lineage",
            view_func=self.dataset_custom_LineageView,
            methods=["GET", "POST"],
        )
        return blueprint

    # IAuthenticator

    def authenticate(self, identity):
        """Authenticate a user identity.

        Required by IAuthenticator in CKAN 2.10+.
        Returns None to allow other authenticators to handle authentication.
        """
        return None

    def identify(self):
        try:
            remote_addr = toolkit.request.headers["X-Forwarded-For"]
        except KeyError:
            remote_addr = toolkit.request.remote_addr

        log_auth.info(
            "Request by %s for %s from %s",
            toolkit.request.remote_user,
            toolkit.request.url,
            remote_addr,
        )
        # Note: Do not reset g.user/g.userobj here - let CKAN's default authenticator handle it
        return

    def identify_user(self, user_id=None):
        """Allow CKAN core auth middleware to continue with default auth flow.

        CKAN 2.12 calls ``identify_user`` on IAuthenticator plugins during
        request preprocessing. Returning None indicates this plugin does not
        authenticate the current request.
        """
        return None

    def login(self, error=None):
        try:
            remote_addr = toolkit.request.headers["X-Forwarded-For"]
        except KeyError:
            remote_addr = toolkit.request.remote_addr
        log_auth.info("Login attempt from %s", remote_addr)
        return

    def logout(self):
        try:
            remote_addr = toolkit.request.headers["X-Forwarded-For"]
        except KeyError:
            remote_addr = toolkit.request.remote_addr
        log_auth.info("Logout by %s from %s", toolkit.request.remote_user, remote_addr)
        return

    def abort(self, status_code, detail, headers, comment):
        """Handle an abort."""
        try:
            remote_addr = toolkit.request.headers["X-Forwarded-For"]
        except KeyError:
            remote_addr = toolkit.request.remote_addr
        log_auth.info(
            'Blocked request to %s with status %s becouse "%s" from %s',
            toolkit.request.url,
            status_code,
            detail,
            remote_addr,
        )
        return (status_code, detail, headers, comment)

    # IConfigurer

    def update_config(self, config_):
        toolkit.add_template_directory(config_, "templates")
        toolkit.add_public_directory(config_, "public")
        toolkit.add_resource("public", "ckanext-cioos_theme")

    def update_config_schema(self, schema):

        ignore_missing = toolkit.get_validator("ignore_missing")
        fluent_text = toolkit.get_validator("fluent_text")
        boolean_validator = toolkit.get_validator("boolean_validator")

        schema.update(
            {
                "ckan.site_title": [
                    ignore_missing,
                    fluent_field_default(None, None),
                    fluent_text(None, None),
                ],
                "ckan.site_heading": [
                    ignore_missing,
                    fluent_field_default(None, None),
                    fluent_text(None, None),
                ],
                "ckan.site_description": [
                    ignore_missing,
                    fluent_field_default(None, None),
                    fluent_text(None, None),
                ],
                "ckan.site_about": [
                    ignore_missing,
                    fluent_field_default(None, None),
                    fluent_text(None, None),
                ],
                "ckan.site_about_markdown_file": [ignore_missing],
                "ckan.site_intro_text": [
                    ignore_missing,
                    fluent_field_default(None, None),
                    fluent_text(None, None),
                ],
                "ckan.site_logo_translated": [
                    ignore_missing,
                    fluent_field_default(None, None),
                    fluent_text(None, None),
                ],
                "ckan.site_home_url": [ignore_missing, url_validator_with_port],
                "ckan.exclude_eov_category": [ignore_missing],
                "ckan.exclude_eov": [ignore_missing],
                "ckan.hide_unavailable_eovs": [ignore_missing, boolean_validator],
                "ckan.header_file_name": [ignore_missing],
                "ckan.footer_file_name": [ignore_missing],
                "ckan.show_social_in_dataset_sidebar": [
                    ignore_missing,
                    boolean_validator,
                ],
                "ckan.hide_organization_in_breadcrumb": [
                    ignore_missing,
                    boolean_validator,
                ],
                "ckan.hide_organization_in_dataset_sidebar": [
                    ignore_missing,
                    boolean_validator,
                ],
                "ckan.show_harvested_from_in_dataset_sidebar": [
                    ignore_missing,
                    boolean_validator,
                ],
                "ckan.show_language_picker_in_top_bar": [
                    ignore_missing,
                    boolean_validator,
                ],
                "ckan.show_language_picker_in_menu": [
                    ignore_missing,
                    boolean_validator,
                ],
            }
        )
        return schema

    def get_additional_css_path(self):
        return toolkit.config.get("ckan.cioos.ra_css_path")

    def get_helpers(self):
        return {
            "cioos_organizations_info_text": lambda: config_json(
                "cioos.organizations_info_text", DEFAULT_ORGANIZATIONS_INFO_TEXT
            ),
            "cioos_contact_email": lambda: toolkit.config.get("cioos.contact_email"),
            "cioos_group_info_text": lambda: config_json(
                "cioos.group_info_text", DEFAULT_GROUP_INFO_TEXT
            ),
            "cioos_template_head_end": lambda: toolkit.config.get(
                "ckan.template_head_end"
            ),
            "cioos_template_footer_end": lambda: toolkit.config.get(
                "ckan.template_footer_end"
            ),
            "cioos_load_json": cioos_helpers.load_json,
            "cioos_geojson_to_bbox": geojson_to_bbox,
            "cioos_get_facets": cioos_helpers.cioos_get_facets,
            "cioos_get_package_relationships": cioos_helpers.get_package_relationships,
            "cioos_datasets": cioos_helpers.cioos_datasets,
            "cioos_count_datasets": cioos_helpers.cioos_count_datasets,
            "cioos_get_eovs": cioos_helpers.cioos_get_eovs,
            "cioos_eov_categories": cioos_helpers.cioos_eov_categories,
            "cioos_get_locale_url": self.get_locale_url,
            "cioos_schema_field_map": cioos_helpers.cioos_schema_field_map,
            "cioos_get_additional_css_path": self.get_additional_css_path,
            "cioos_theme_color_overrides": cioos_helpers.theme_color_overrides,
            "cioos_eov_icon_url": cioos_helpers.eov_icon_url,
            "cioos_get_homepage_path": lambda: toolkit.config.get(
                "ckan.homepage_template", "home/default_home.html"
            ),
            "cioos_get_cfg": lambda key, default=None: toolkit.config.get(key, default),
            "cioos_get_cfg_bool": lambda key, default=False: toolkit.asbool(
                toolkit.config.get(key, default)
            ),
            "cioos_get_doi_authority_url": cioos_helpers.get_doi_authority_url,
            "cioos_get_doi_prefix": cioos_helpers.get_doi_prefix,
            "cioos_get_datacite_org": cioos_helpers.get_datacite_org,
            "cioos_get_datacite_test_mode": cioos_helpers.get_datacite_test_mode,
            "cioos_helper_available": cioos_helpers.helper_available,
            "cioos_spatial_default_extent": cioos_helpers.spatial_default_extent,
            "cioos_group_contacts": self.group_by_ind_or_org,
            "cioos_get_fully_qualified_package_uri": cioos_helpers.get_fully_qualified_package_uri,
            "cioos_version": cioos_helpers.cioos_version,
            "cioos_get_license_def": cioos_helpers.get_license_def,
            "cioos_merge_dict": cioos_helpers.merge_dict,
            "cioos_get_dataset_extents_url": cioos_helpers.get_dataset_extents_url,
            "cioos_get_ra_extents_url": cioos_helpers.get_ra_extents_url,
            "cioos_get_extra_value": self._get_extra_value,
            "structured_data": cioos_helpers.structured_data,
            # Config access helpers
            "cioos_get_header_file_name": lambda: toolkit.config.get(
                "ckan.header_file_name", ""
            ),
            "cioos_get_footer_file_name": lambda: toolkit.config.get(
                "ckan.footer_file_name", ""
            ),
            "cioos_get_exclude_eov": lambda: toolkit.config.get("ckan.exclude_eov"),
            "cioos_get_exclude_eov_category": lambda: toolkit.config.get(
                "ckan.exclude_eov_category"
            ),
            "cioos_show_social_in_dataset_sidebar": lambda: toolkit.asbool(
                toolkit.config.get("ckan.show_social_in_dataset_sidebar", False)
            ),
            "cioos_hide_organization_in_breadcrumb": lambda: toolkit.asbool(
                toolkit.config.get("ckan.hide_organization_in_breadcrumb", False)
            ),
            "cioos_hide_organization_in_dataset_sidebar": lambda: toolkit.asbool(
                toolkit.config.get("ckan.hide_organization_in_dataset_sidebar", False)
            ),
            "cioos_show_harvested_from_in_dataset_sidebar": lambda: toolkit.asbool(
                toolkit.config.get("ckan.show_harvested_from_in_dataset_sidebar", True)
            ),
            "cioos_show_language_picker_in_top_bar": lambda: toolkit.asbool(
                toolkit.config.get("ckan.show_language_picker_in_top_bar", True)
            ),
            "cioos_show_language_picker_in_menu": lambda: toolkit.asbool(
                toolkit.config.get("ckan.show_language_picker_in_menu", True)
            ),
            "cioos_load_about_markdown": cioos_helpers.load_about_markdown,
            "composite_separator": cioos_helpers.composite_separator,
            "scheming_composite_separator": cioos_helpers.composite_separator,
        }

    def get_validators(self):
        return {
            "cioos_clean_and_populate_eovs": clean_and_populate_eovs,
            "cioos_clean_and_populate_ecvs": clean_and_populate_ecvs,
            "cioos_fluent_field_default": fluent_field_default,
            "cioos_url_validator_with_port": url_validator_with_port,
            "cioos_tag_name_validator": cioos_tag_name_validator,
            "cioos_name_validator": cioos_name_validator,
            "cioos_is_valid_range": cioos_is_valid_range,
        }

    # IFacets

    def dataset_facets(self, facets_dict, package_type):
        """Modify and return the facets_dict for the dataset search page.

        :param facets_dict: the search facets as currently specified
        :type facets_dict: OrderedDict

        :param package_type: the package type that these facets apply to
        :type package_type: string

        :returns: the updated facets_dict
        :rtype: OrderedDict

        """
        self._update_facets(facets_dict, package_type, None)
        return facets_dict

    def group_facets(self, facets_dict, group_type, package_type):
        """Modify and return the facets_dict for a group's page.

        :param facets_dict: the search facets as currently specified
        :type facets_dict: OrderedDict

        :param group_type: the group type that these facets apply to
        :type group_type: string

        :param package_type: the package type that these facets apply to
        :type package_type: string

        :returns: the updated facets_dict
        :rtype: OrderedDict

        """
        self._update_facets(facets_dict, package_type, group_type)
        return facets_dict

    def organization_facets(self, facets_dict, organization_type, package_type):
        """Modify and return the facets_dict for an organization's page.

        :param facets_dict: the search facets as currently specified
        :type facets_dict: OrderedDict

        :param organization_type: the organization type that these facets apply
        :type organization_type: string

        :param package_type: the package type that these facets apply to
        :type package_type: string

        :returns: the updated facets_dict
        :rtype: OrderedDict
        """
        self._update_facets(facets_dict, package_type, organization_type)
        return facets_dict

    def _update_facets(self, facets_dict, package_type, group_type):
        """
            Add facet themes
        :param facets_dict:
        :return:
        """

        # populate search_extras global if any were used
        search_extras = {}
        for param, value in toolkit.request.args.items():
            if (
                param not in ["q", "page", "sort"]
                and len(value)
                and param.startswith("ext_")
            ):
                search_extras[param] = value
        toolkit.c.search_extras = search_extras

        if (
            "themes" not in facets_dict
            or "eov" not in facets_dict
            or "ecv" not in facets_dict
            or "responsible_organizations" not in facets_dict
            or "projects" not in facets_dict
            or "resource-type" not in facets_dict
            or "resorg_groups" not in facets_dict
            or "collections_" + self.lang() not in facets_dict
        ):
            ordered_dict = facets_dict.copy()
            facets_dict.clear()

            facets_dict["eov"] = toolkit._("Ocean Variables")
            facets_dict["ecv"] = toolkit._("Climate Variables")
            if toolkit.asbool(
                toolkit.config.get("cioos.show_responsible_organizations_facet")
            ):
                facets_dict["resorg_groups" + "_" + self.lang()] = toolkit._(
                    "Responsible Organization"
                )
            if not toolkit.asbool(
                toolkit.config.get("ckan.hide_organization_in_dataset_sidebar")
            ):
                facets_dict["organization" + "_" + self.lang()] = toolkit._(
                    "Organization"
                )
            facets_dict["harvest_source_title"] = toolkit._("Metadata Harvested From")
            facets_dict["tags" + "_" + self.lang()] = toolkit._("Tags")
            facets_dict["projects"] = toolkit._("Projects")
            facets_dict["collections" + "_" + self.lang()] = toolkit._("Collections")
            facets_dict["resource-type"] = toolkit._("Resource Type")

            # add any facets we may have missed
            for key, value in ordered_dict.items():
                if key not in facets_dict:
                    facets_dict[key] = value

        # remove unneeded facet
        facets_to_hide = cioos_helpers.load_json(
            toolkit.config.get("ckan.cioos.exclude_facets", "[]")
        ) + ["groups", "organization", "tags"]
        log.debug("facets_to_hide: %r", facets_to_hide)
        for f in facets_to_hide:
            if f in facets_dict:
                facets_dict.pop(f)

        return facets_dict

    # IPackageController

    def _get_extra_value(self, key, package_dict):
        for extra in package_dict.get("extras", []):
            if extra["key"] == key:
                return extra["value"]

    # def after_create(self, context, data_dict):
    #     #pr.update_package_relationships(context, data_dict, is_create=True)
    #     pass

    # def after_update(self, context, data_dict):
    #     #pr.update_package_relationships(context, data_dict, is_create=False)
    #     pass

    # modfiey tags, keywords, and eov fields so that they properly index
    def before_dataset_index(self, data_dict):
        try:
            data_type = data_dict.get("type")
            if data_type != "dataset":
                return data_dict

            # Translated fields are JSON strings with escaped accents, which no search
            # term can match: index them with the real characters. The extras_* copies
            # are what the catch-all text field is built from.
            for key in list(data_dict):
                if key in search_text.JSON_TEXT_FIELDS or key.startswith("extras_"):
                    data_dict[key] = search_text.unescape_json(data_dict[key])

            tags_dict = lang_dict(data_dict.get("keywords"))

            # update tag list by language
            data_dict["tags_en"] = cioos_helpers.dedupe_keywords(tags_dict.get("en", []))
            data_dict["tags_fr"] = cioos_helpers.dedupe_keywords(tags_dict.get("fr", []))
            data_dict["tags"] = cioos_helpers.dedupe_keywords(
                data_dict["tags_en"] + data_dict["tags_fr"]
            )

            # update citation by language
            citation_dict = lang_dict(data_dict.get("citation"))
            data_dict["citation_en"] = citation_dict.get("en", [])
            data_dict["citation_fr"] = citation_dict.get("fr", [])

            # update translation method fields by language
            for field in (
                "title_translation_method",
                "notes_translation_method",
                "keywords_translation_method",
            ):
                tm_dict = lang_dict(data_dict.get(field))
                data_dict[field + "_en"] = tm_dict.get("en", [])
                data_dict[field + "_fr"] = tm_dict.get("fr", [])

            # split xml in harvest_document_content into french and englsih fields for indexing
            hdc = data_dict.get("harvest_document_content")
            if hdc:
                try:
                    namespaces = {
                        "lan": "http://standards.iso.org/iso/19115/-3/lan/1.0",
                        "mdb": "http://standards.iso.org/iso/19115/-3/mdb/2.0",
                        "gmd": "http://www.isotc211.org/2005/gmd",
                    }

                    # lxml rejects str input that carries an encoding declaration
                    if isinstance(hdc, str):
                        hdc = hdc.encode("utf-8")
                    root = ET.fromstring(hdc)

                    default_lang = root.xpath(
                        "./mdb:defaultLocale/lan:PT_Locale/lan:language/lan:LanguageCode/@codeListValue|./gmd:language/gmd:LanguageCode/@codeListValue",
                        namespaces=namespaces,
                    )
                    if default_lang:
                        default_lang = default_lang[0]

                    root_fr = ET.Element("fr")
                    root_en = ET.Element("en")
                    if default_lang in ["eng", "en"]:
                        for locale in root.xpath(
                            ".//lan:LocalisedCharacterString[@locale='#fr' or @locale='#FR']|.//gmd:LocalisedCharacterString[@locale='#fr' or @locale='#FR']",
                            namespaces=namespaces,
                        ):
                            root_fr.append(deepcopy(locale))
                            locale.getparent().remove(locale)
                        root_en = deepcopy(root)
                    elif default_lang in ["fra", "fr"]:
                        for locale in root.xpath(
                            ".//lan:LocalisedCharacterString[@locale='#en' or @locale='#EN']|.//gmd:LocalisedCharacterString[@locale='#en' or @locale='#EN']",
                            namespaces=namespaces,
                        ):
                            root_en.append(deepcopy(locale))
                            locale.getparent().remove(locale)
                        root_fr = deepcopy(root)
                    else:
                        log.error(
                            "No default language set in xml document. can not split document into language fields"
                        )

                    data_dict["harvest_document_content_en"] = xml_text(root_en)
                    data_dict["harvest_document_content_fr"] = xml_text(root_fr)
                except ET.XMLSyntaxError as err:
                    log.error(err)

            # update organization list by language
            org_id = data_dict.get("owner_org")
            if org_id:
                org_details = toolkit.get_action("organization_show")(
                    data_dict={
                        "id": org_id,
                        "include_datasets": False,
                        "include_dataset_count": False,
                        "include_extras": True,
                        "include_users": False,
                        "include_groups": False,
                        "include_tags": False,
                        "include_followers": False,
                    }
                )
                org_title = org_details.get("title_translated", {})
                data_dict["organization_en"] = org_title.get("en", "")
                data_dict["organization_fr"] = org_title.get("fr", "")

            try:
                title = cioos_helpers.load_json(data_dict.get("title_translated", "{}"))
                data_dict["title_en"] = title.get("en", [])
                data_dict["title_fr"] = title.get("fr", [])
            except Exception as err:
                log.error(err)

            try:
                title = cioos_helpers.load_json(data_dict.get("notes_translated", "{}"))
                data_dict["notes_en"] = title.get("en", [])
                data_dict["notes_fr"] = title.get("fr", [])
            except Exception as err:
                log.error(err)

            try:
                if not self.all_groups_dict_by_name:
                    self.all_groups_dict_by_name = self.get_all_groups("group", "name")

                for name in data_dict.get("groups", []):
                    if name.startswith("resorg"):
                        data_dict["resorg_groups"] = name
                        group_title = self.all_groups_dict_by_name[name].get(
                            "title_translated", {}
                        )
                        data_dict["resorg_groups_en"] = group_title.get("en", "")
                        data_dict["resorg_groups_fr"] = group_title.get("fr", "")

            except Exception as err:
                log.error(err)

            # Collections this dataset belongs to (from its aggregation-info links):
            # collection UUIDs with prefix (e.g. ca-cioos_<uuid>) and their EN/FR titles.
            # ckanext-dcat (which runs before this plugin) removes "aggregation-info" here;
            # CKAN keeps the same JSON in "extras_aggregation-info", so read that instead.
            try:
                aggregation_info = data_dict.get("aggregation-info") or data_dict.get(
                    "extras_aggregation-info"
                )
                collections = extract_collections(
                    aggregation_info, data_dict.get("name", "")
                )
                if collections:
                    data_dict["collection_ids"] = [cid for cid, _title in collections]
                    data_dict["collections_en"] = [t["en"] for _cid, t in collections]
                    data_dict["collections_fr"] = [t["fr"] for _cid, t in collections]
            except Exception as err:
                log.error(err)

            # create temporal extent index.
            # Composite field path: temporal-extent is a JSON string {"begin": ..., "end": ...}
            # (or the extras_temporal-extent copy that survives ckanext-dcat's before_dataset_index,
            # which pops the plain key: see get_composite_value).
            # Fallback path: harvested datasets may store temporal-extent-begin / temporal-extent-end
            # as separate extras (the harvester flattened the composite before storing).
            temporal_extent = cioos_helpers.get_composite_value(
                data_dict, "temporal-extent"
            )
            temporal_extent_begin = temporal_extent.get("begin") or data_dict.get(
                "temporal-extent-begin"
            )
            temporal_extent_end = temporal_extent.get("end") or data_dict.get(
                "temporal-extent-end"
            )
            if temporal_extent_begin:
                data_dict["temporal-extent-begin"] = temporal_extent_begin
            if temporal_extent_end:
                data_dict["temporal-extent-end"] = temporal_extent_end
            # If end is not set then we will still include these dataset in temporal searches by giving them an end time of 'NOW'
            if temporal_extent_begin:
                data_dict["temporal-extent-range"] = (
                    "["
                    + temporal_extent_begin
                    + " TO "
                    + (temporal_extent_end or "*")
                    + "]"
                )

            # create vertical extent index
            vertical_extent = cioos_helpers.get_composite_value(
                data_dict, "vertical-extent"
            )
            vertical_extent_min = vertical_extent.get("min")
            vertical_extent_max = vertical_extent.get("max")
            if vertical_extent_min:
                data_dict["vertical-extent-min"] = vertical_extent_min
            if vertical_extent_max:
                data_dict["vertical-extent-max"] = vertical_extent_max

            # eov is multi select so it is a json list rather then a python list
            if data_dict.get("eov"):
                data_dict["eov"] = cioos_helpers.load_json(data_dict["eov"])

            # ecv is multi select so it is a json list rather then a python list
            if data_dict.get("ecv"):
                data_dict["ecv"] = cioos_helpers.load_json(data_dict["ecv"])

            for res in data_dict.get("resources", []):
                res_name = cioos_helpers.load_json(res.get("name", "{}"))
                if (
                    res_name
                    and isinstance(res_name, dict)
                    and not res.get("name_translated")
                ):
                    res["name_translated"] = res_name
                resource_description = cioos_helpers.load_json(
                    res.get("description", "{}")
                )
                if (
                    resource_description
                    and isinstance(resource_description, dict)
                    and not res.get("description_translated")
                ):
                    res["description_translated"] = resource_description

            if data_dict.get("projects"):
                data_dict["projects"] = cioos_helpers.load_json(
                    data_dict.get("projects")
                )

            # Solr StrField has a hard 32766-byte limit per term. Some records
            # repeat the same individual across many roles, pushing the contact
            # JSON past that limit and breaking indexing. Only intervene when the
            # limit is exceeded so other records are indexed unchanged.
            for field in ("metadata-point-of-contact", "cited-responsible-party"):
                value = data_dict.get(field)
                if not value:
                    continue
                if isinstance(value, str):
                    serialized = value
                    parsed = cioos_helpers.load_json(value)
                else:
                    parsed = value
                    serialized = json.dumps(value)
                if len(serialized.encode("utf-8")) <= SOLR_STR_FIELD_LIMIT:
                    continue
                try:
                    deduped = json.dumps(self.group_by_ind_or_org(parsed))
                except Exception as err:
                    log.error(
                        "Failed to dedupe oversized %s for %s: %s",
                        field,
                        data_dict.get("id", "NO ID"),
                        err,
                    )
                    data_dict.pop(field, None)
                    continue
                if len(deduped.encode("utf-8")) <= SOLR_STR_FIELD_LIMIT:
                    data_dict[field] = deduped
                else:
                    log.warning(
                        "Dropping %s from Solr doc for %s: %d bytes after dedupe exceeds limit",
                        field,
                        data_dict.get("id", "NO ID"),
                        len(deduped.encode("utf-8")),
                    )
                    data_dict.pop(field, None)
        except Exception as e:
            log.exception(e)
            raise e
        return data_dict

    # group a list of dictionaries based on individual-name or organization-name keys
    def group_by_ind_or_org(self, dict_list):
        from collections import OrderedDict, defaultdict

        out = []
        dict_out = {}

        # create dictionary of grouped dictionaries where the keys are ind. name + org. name
        # and the values are dictionaries. The values ob sub dictionary keys are lists of all
        # the values found when merging the the original list of dictionaries.
        #
        # example output:
        # {'René MANGA_Agence Mamu Innu Kaikusseht (AMIK)': defaultdict( < class 'list' > , {
        #   'contact-info_email': ['enviro2@l-amik.ca', 'enviro2@l-amik.ca'],
        #   'contact-info_online-resource': ['', ''],
        #   'individual-name': ['René MANGA', 'René MANGA'],
        #   'individual-uri_authority': ['', 'orcid.org'],
        #   'individual-uri_code': ['https://orcid.org/0000-0003-4718-4962', 'https://orcid.org//0000-0003-4718-4962'],
        #   'individual-uri_code-space': ['', ''],
        #   'individual-uri_version': ['', ''],
        #   'organisation-name': ['Agence Mamu Innu Kaikusseht (AMIK)', 'Agence Mamu Innu Kaikusseht (AMIK)'],
        #   'role': ['custodian', 'rightsHolder']
        # }),...}
        for d in dict_list:
            group_value = (
                d.get("individual-name", "") + "_" + d.get("organisation-name", "")
            )
            if not dict_out.get(group_value):
                dict_out[group_value] = defaultdict(list)
            for key, value in d.items():
                if isinstance(value, list):
                    dict_out[group_value][key] = dict_out[group_value][key] + value
                else:
                    dict_out[group_value][key].append(value)

        # convert the above dictionary of default dictionary classes into a
        # dictionary of regular dictionaries classes
        # example output
        # {'René MANGA_Agence Mamu Innu Kaikusseht (AMIK)': {...
        for d in dict_list:
            group_value = (
                d.get("individual-name", "") + "_" + d.get("organisation-name", "")
            )
            dict_out[group_value] = dict(dict_out[group_value])

        # remove duplicate entries in value lists and convert to strings if only one value remaining
        for k1, v1 in dict_out.items():
            for k, v in v1.items():
                v1[k] = list(OrderedDict.fromkeys(v))
                if len(v1[k]) == 1:
                    v1[k] = v1[k][0]
                if isinstance(v1[k], list):
                    v1[k] = list(filter(None, v1[k]))  # remove empty strings from list
                    if len(v1[k]) == 1:
                        v1[k] = v1[k][0]
            out.append(v1)
        return out

    # handle custom temporal range search facet
    def before_dataset_search(self, search_params):
        if toolkit.request:
            lang = toolkit.h.lang()
            search_params["qf"] = search_text.query_fields(lang)

        extras = search_params.get("extras", {})
        search_params["fq_list"] = search_params.get("fq_list", [])

        # Temporal extent range filter
        begin = extras.get("ext_year_begin", "*")
        end = extras.get("ext_year_end", "*")
        if begin != "*" or end != "*":
            show_null_range = extras.get("ext_show_empty_range", "false")
            if show_null_range == "true":
                search_params["fq_list"].append(
                    f"+(temporal-extent-range:[{begin} TO {end}] OR (*:* NOT temporal-extent-range:[* TO *]))"
                )
            else:
                search_params["fq_list"].append(
                    f"+temporal-extent-range:[{begin} TO {end}]"
                )

        # Metadata date range filters (ext_created_begin/end, ext_modified_begin/end)
        for field, solr_field in [("created", "metadata_created"), ("modified", "metadata_modified")]:
            b = extras.get(f"ext_{field}_begin", "")
            e = extras.get(f"ext_{field}_end", "")
            if b or e:
                search_params["fq_list"].append(
                    f"+{solr_field}:[{b + 'T00:00:00Z' if b else '*'} TO {e + 'T23:59:59Z' if e else '*'}]"
                )

        return search_params

    def populate_schema_select_display_name(self, search_facets, field_name):
        facet_field = search_facets[field_name]
        items = facet_field.get("items")
        if not items:
            return items or []
        schema = toolkit.h.scheming_get_dataset_schema("dataset")
        fields = schema["dataset_fields"]
        field = toolkit.h.scheming_field_by_name(fields, field_name)
        if not field:
            return None
        choices = toolkit.h.scheming_field_choices(field)
        new_values = []
        for item in items:
            for ch in choices:
                if ch["value"] == item["name"]:
                    item["display_name"] = toolkit.h.scheming_language_text(
                        ch.get("label", item["name"])
                    )
                    cat = ch.get("category", "")
                    if cat:
                        item["category"] = cat
                    subcat = ch.get("subcatagory", "")
                    if subcat:
                        item["subcategory"] = subcat
            new_values.append(item)
        return new_values

    def get_all_groups(self, action_type, key="id", groups=None):
        group_list = []
        limit = 25
        offset = 0
        schema_list = toolkit.get_action("scheming_%s_schema_list" % action_type)()
        schema_types = list(dict.fromkeys(schema_list + [action_type]))
        groups_dict = {}
        if groups:
            groups_dict = {"groups": groups}

        for type in schema_types:
            while True:
                # need to turn off dataset_count here as it causes a recursive loop with package_search
                res = toolkit.get_action("%s_list" % action_type)(
                    data_dict={
                        "type": type,
                        "limit": limit,
                        "offset": offset,
                        "all_fields": True,
                        "include_dataset_count": False,
                        "include_extras": True,
                        "include_users": False,
                        "include_groups": False,
                        "include_tags": False,
                        **groups_dict,
                    }
                )
                if not res:
                    break
                group_list = group_list + res
                offset = offset + limit
        return {x[key]: x for x in group_list}

    def get_group(self, type, id):
        # need to turn off dataset_count, users and groups here as it causes a recursive loop
        try:
            group = toolkit.get_action("%s_show" % type)(
                data_dict={
                    "id": id,
                    "include_datasets": False,
                    "include_dataset_count": False,
                    "include_extras": True,
                    "include_users": False,
                    "include_groups": False,
                    "include_tags": False,
                    "include_followers": False,
                }
            )
        except NotFound:
            log.warning("Group or Organization %s not found", id)
            return None
        return group

    # update eov search facets with keys from choices list in the scheming extension schema
    # format search results for consistant json output
    # add organization extra fields to results
    def after_dataset_search(self, search_results, search_params):
        org_dict = {}
        group_dict = {}
        group_dict_by_name = {}

        # no need to do all this if not returning data anyway
        if search_params.get("rows") == 0:
            return search_results

        try:
            search_results["search_facets"]["eov"]["items"] = (
                self.populate_schema_select_display_name(
                    search_results["search_facets"], "eov"
                )
            )
        except:
            pass

        try:
            search_results["search_facets"]["ecv"]["items"] = (
                self.populate_schema_select_display_name(
                    search_results["search_facets"], "ecv"
                )
            )
        except:
            pass

        try:
            items = search_results["search_facets"]["license_id"]["items"]
            if items:
                new_license_items = []
                for item in items:
                    license = toolkit.h.cioos_get_license_def(item["name"], None, None)
                    if license:
                        item["display_name"] = license["license_title"]
                    new_license_items.append(item)
                search_results["search_facets"]["license_id"]["items"] = (
                    new_license_items
                )
        except:
            pass

        try:
            items = search_results["search_facets"]["resorg_groups"]["items"]
            # move group call here so it is only run if needed
            group_dict = self.get_all_groups("group")
            group_dict_by_name = {v["name"]: v for k, v in group_dict.items()}
            if items:
                new_resorg_items = []
                for item in items:
                    item["display_name"] = group_dict_by_name[item["name"]][
                        "display_name"
                    ]
                    new_resorg_items.append(item)
                search_results["search_facets"]["resorg_groups"]["items"] = (
                    new_resorg_items
                )
        except:
            pass

        groups = search_results["search_facets"].get("groups", {})
        # convert string encoded json to json objects for translated fields
        # package_search with filters uses solr index values which are strings
        # this is inconsistant with package data which is returned as json objects
        # by the package_show and package_search end points whout filters applied
        for i, result in enumerate(search_results.get("results", [])):
            try:
                if (
                    toolkit.request.path == "/dataset/"
                    or toolkit.request.path == "/dataset"
                ) and search_params["fl"] == "id validated_data_dict":
                    fields_to_keep = [
                        "title_translated",
                        "notes_translated",
                        "resources",
                        "state",
                        "dataset_type",
                        "type",
                        "name",
                        "private",
                        "unique-resource-identifier-full",
                    ]
                    result = {k: v for k, v in result.items() if k in fields_to_keep}
                    try:
                        result["notes_translated"]["en"] = result["notes_translated"][
                            "en"
                        ][:200]
                        result["notes_translated"]["fr"] = result["notes_translated"][
                            "fr"
                        ][:200]
                    except:
                        pass
            except:
                pass

            # Update group list
            groups = result.get("groups")
            if groups:
                # if there are groups to update and the group dict has not been populated, fetch it
                if not group_dict:
                    group_dict = self.get_all_groups("group")
                new_group_list = []
                for group in groups:
                    new_group_list.append(group_dict.get(group["id"], group))
                if new_group_list:
                    result["groups"] = new_group_list

            if result.get("cited-responsible-party"):
                result["cited-responsible-party"] = self.group_by_ind_or_org(
                    result.get("cited-responsible-party")
                )
            if result.get("metadata-point-of-contact"):
                result["metadata-point-of-contact"] = self.group_by_ind_or_org(
                    result.get("metadata-point-of-contact")
                )

            # fluent output validators set title and notes to the default language on package_show
            # doing the same here so the output is consistent
            title = result.get("title_translated")
            if title:
                result["title_translated"] = cioos_helpers.load_json(title)
                if isinstance(result["title_translated"], dict):
                    result["title"] = scheming_language_text(
                        result["title_translated"],
                        toolkit.config.get("ckan.locale_default", "en"),
                    )

            notes = result.get("notes_translated")
            if notes:
                result["notes_translated"] = cioos_helpers.load_json(notes)
                if isinstance(result["notes_translated"], dict):
                    result["notes"] = scheming_language_text(
                        result["notes_translated"],
                        toolkit.config.get("ckan.locale_default", "en"),
                    )

            for res in result.get("resources", []):
                res_name = cioos_helpers.load_json(res.get("name_translated", "{}"))
                if res_name and isinstance(res_name, dict):
                    res["name"] = scheming_language_text(
                        res_name, toolkit.config.get("ckan.locale_default", "en")
                    )
                resource_description = cioos_helpers.load_json(
                    res.get("description_translated", "{}")
                )
                if resource_description and isinstance(resource_description, dict):
                    res["description"] = scheming_language_text(
                        resource_description,
                        toolkit.config.get("ckan.locale_default", "en"),
                    )

            # convert the rest of the strings from json
            for field in [
                "keywords",
                "temporal-extent",
                "unique-resource-identifier-full",
                "vertical-extent",
                "dataset-reference-date",
                "metadata-reference-date",
                "metadata-point-of-contact",
                "cited-responsible-party",
                "projects",
            ]:
                tmp = result.get(field)
                if tmp:
                    result[field] = cioos_helpers.load_json(tmp)

            # update organization object while we are at it
            org_id = result.get("owner_org")
            if org_id:
                # if org id and org dict has not been populated, fetch it
                if not org_dict:
                    org_dict = self.get_all_groups("organization")
                org_details = org_dict.get(org_id, {})
                organization = result.get("organization", {})
                if organization or org_details:
                    new_org_dict = {**organization, **org_details}
                    result["organization"] = new_org_dict
                else:
                    log.warn("No org details for owner_org %s", org_id)

            search_results["results"][i] = result
        return search_results

    # add organization extras to organization object in package.
    # this will make the show and search endpoints look the same
    def after_dataset_show(self, context, package_dict):
        # existing records may hold duplicate keywords (e.g. repeated taxa)
        keywords = package_dict.get("keywords")
        if package_dict.get("type") == "dataset" and isinstance(keywords, dict):
            package_dict["keywords"] = {
                lang: cioos_helpers.dedupe_keywords(kws) if isinstance(kws, list) else kws
                for lang, kws in keywords.items()
            }
        if toolkit.request and toolkit.request.path.startswith("/dataset/"):
            try:
                del package_dict["harvest_document_content"]
            except:
                pass
        org_id = package_dict.get("owner_org")
        data_type = package_dict.get("type")

        if org_id and (data_type == "dataset" or data_type == "harvest"):
            org_details = self.get_group("organization", org_id)
            if org_details:
                package_org = package_dict["organization"]
                new_org = {**package_org, **org_details}
                if new_org:
                    package_dict["organization"] = new_org

        if data_type == "harvest":
            return package_dict

        # Update group list
        # TODO since groups are split into there own page do we need this? might still be used during indexing?
        groups = package_dict.get("groups")
        if groups:
            group_dict = self.get_all_groups(
                "group", groups=[x["name"] for x in groups]
            )
            new_group_list = []
            for group in groups:
                new_group_list.append(group_dict.get(group["id"], group))
            if new_group_list:
                package_dict["groups"] = new_group_list

        if package_dict.get("cited-responsible-party"):
            package_dict["cited-responsible-party"] = self.group_by_ind_or_org(
                package_dict.get("cited-responsible-party")
            )
        if package_dict.get("metadata-point-of-contact"):
            package_dict["metadata-point-of-contact"] = self.group_by_ind_or_org(
                package_dict.get("metadata-point-of-contact")
            )

        result = package_dict
        title = result.get("title_translated")
        if title:
            result["title_translated"] = cioos_helpers.load_json(title)
        notes = result.get("notes_translated")
        if notes:
            result["notes_translated"] = cioos_helpers.load_json(notes)

        # convert the rest of the strings from json
        for field in [
            "keywords",
            "temporal-extent",
            "unique-resource-identifier-full",
            "vertical-extent",
            "dataset-reference-date",
            "metadata-reference-date",
            "metadata-point-of-contact",
            "cited-responsible-party",
            "projects",
        ]:
            tmp = result.get(field)
            if tmp:
                result[field] = cioos_helpers.load_json(tmp)
        package_dict = result

        # Update package relationships with package name
        ras = package_dict["relationships_as_subject"]
        for rel in ras:
            if rel.get("__extras"):
                id = rel["__extras"]["object_package_id"]
                result = toolkit.get_action("package_search")(
                    context, data_dict={"q": "id:%s" % id, "fl": "name"}
                )
                if result["results"]:
                    rel["__extras"]["object_package_name"] = result["results"][0][
                        "name"
                    ]
                rel["__extras"]["subject_package_name"] = package_dict["name"]
            else:
                id = rel["object_package_id"]
                result = toolkit.get_action("package_search")(
                    context, data_dict={"q": "id:%s" % id, "fl": "name"}
                )
                if result["results"]:
                    rel["object_package_name"] = result["results"][0]["name"]
                rel["subject_package_name"] = package_dict["name"]

        rao = package_dict["relationships_as_object"]
        for rel in rao:
            if rel.get("__extras"):
                rel["__extras"]["object_package_name"] = package_dict["name"]
                id = rel["__extras"]["subject_package_id"]
                result = toolkit.get_action("package_search")(
                    context, data_dict={"q": "id:%s" % id, "fl": "name"}
                )
                if result["results"]:
                    rel["__extras"]["subject_package_name"] = result["results"][0][
                        "name"
                    ]
            else:
                rel["object_package_name"] = package_dict["name"]
                id = rel["subject_package_id"]
                result = toolkit.get_action("package_search")(
                    context, data_dict={"q": "id:%s" % id, "fl": "name"}
                )
                if result["results"]:
                    rel["subject_package_name"] = result["results"][0]["name"]
        return package_dict

    # Custom section
    def read_template(self):
        return "package/read.html"

    def lang(self):
        return toolkit.h.lang()

    def get_locale_url(self, base_url, locale_urls):
        default_locale = toolkit.config.get(
            "ckan.locale_default", toolkit.config.get("ckan.locales_offered", ["en"])[0]
        )
        lang = toolkit.h.lang() or default_locale
        if base_url.endswith("/"):
            return base_url + locale_urls.get(lang)
        return base_url + "/" + locale_urls.get(lang)
