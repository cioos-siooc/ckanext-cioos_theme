"""Tests for plugin.py."""

import ckan.plugins as p
import pytest


def _theme():
    return p.get_plugin("cioos_theme")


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
