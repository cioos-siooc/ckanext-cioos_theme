"""Helpers for the dataset search that do not need CKAN (so they are easy to test).

* ``query_fields``: the ``qf`` (fields searched and their boosts) of a search.
* ``unescape_json``: translated fields are indexed as JSON strings; this makes
  their accented characters searchable.
"""

import json

# Languages of the catalogue: title_fr/title_en, text_fr/text_en, tags_fr/tags_en.
SEARCH_LANGUAGES = ("fr", "en")

# Fields that CKAN indexes as JSON strings of translated text, e.g.
# '{"fr": "Mosaïques", "en": "Mosaics"}' (the extras_* copies are handled too).
JSON_TEXT_FIELDS = (
    "title",
    "title_translated",
    "notes",
    "notes_translated",
    "keywords",
    "citation",
    "res_name",
    "res_description",
)


def query_fields(lang):
    """The ``qf`` of a dataset search made in the interface language ``lang``.

    Both languages are searched, the interface language with the higher weight,
    so a French word typed in the English interface (and the other way round)
    still finds the dataset. The edge-ngram fields (prefix search: "benth" finds
    "benthic" and "benthique") are the same in every language and carry low
    weights. They are defined by the CIOOS Solr schema; an older schema without
    them simply never matches on these fields.
    """
    if lang not in SEARCH_LANGUAGES:
        lang = SEARCH_LANGUAGES[0]
    others = [other for other in SEARCH_LANGUAGES if other != lang]
    fields = ["name^4", f"title_{lang}^4"]
    fields += [f"title_{other}^2" for other in others]
    fields += [f"tags_{lang}^2"]
    fields += [f"tags_{other}" for other in others]
    fields += [f"text_{lang}"]
    fields += [f"text_{other}" for other in others]
    fields += ["text", "title_edge_ngram^2", "text_edge_ngram^0.3"]
    return " ".join(fields)


def unescape_json(value):
    """Re-serialize JSON strings without ``\\uXXXX`` escapes.

    CKAN stores translated fields as JSON dumped with ``ensure_ascii``:
    "Mosaïques" becomes ``Mosa\\u00efques``. Solr splits that into "Mosa" and
    "u00efques", so no search term can ever match it. Dumping the same JSON with
    ``ensure_ascii=False`` keeps the structure and makes the text searchable.

    Lists are handled item by item. Anything that is not a JSON string with an
    escape (other types, plain text, invalid JSON) is returned unchanged.
    """
    if isinstance(value, (list, tuple)):
        return [unescape_json(item) for item in value]
    if not isinstance(value, str) or "\\u" not in value:
        return value
    if value.lstrip()[:1] not in ("{", "["):
        return value
    try:
        result = json.dumps(json.loads(value), ensure_ascii=False)
        result.encode("utf-8")  # a lone surrogate cannot be sent to Solr
    except (ValueError, UnicodeEncodeError):
        return value
    return result
