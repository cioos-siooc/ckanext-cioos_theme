"""Tests for the cioos_dcat RDF profile on catalogue pages.

A catalogue page (``/catalog.ttl``, ``dcat_catalog_search``) serializes all its
datasets into one graph, so the profile must only ever touch the dataset it is
building.
"""

import json

import pytest
from rdflib import Literal, URIRef
from rdflib.namespace import RDF, Namespace

from ckanext.cioos_theme.dcat.profiles import dataset_uri
from ckanext.dcat.processors import RDFSerializer

SCHEMA = Namespace("http://schema.org/")


def _dataset(name, title, notes, publisher, catalogue):
    return {
        "id": name,
        "name": name,
        "title": title,
        "notes": notes,
        "title_translated": {"en": title, "fr": title + " (fr)"},
        "notes_translated": {"en": notes, "fr": notes + " (fr)"},
        "metadata_created": "2024-01-01T00:00:00",
        "metadata_modified": "2024-01-02T00:00:00",
        "cited-responsible-party": json.dumps(
            [{"role": ["publisher"], "organisation-name": publisher}]
        ),
        "metadata-point-of-contact": json.dumps(
            [{"role": ["pointOfContact"], "organisation-name": publisher}]
        ),
        "included_in_data_catalogue": [
            {"name": catalogue, "url": "https://" + catalogue + ".example.org"}
        ],
        "resources": [
            {
                "id": name + "-csv",
                "package_id": name,
                "name": title + " data",
                "url": "https://example.org/" + name + ".csv",
            }
        ],
    }


def _catalogue_graph(*datasets):
    serializer = RDFSerializer(profiles=["schemaorg", "cioos_dcat"])
    serializer.serialize_catalog({}, list(datasets), _format="ttl")
    return serializer.g


def _node(dataset):
    return URIRef(dataset_uri(dataset) + ".jsonld")


def _texts(graph, subject, predicate):
    return {str(o) for o in graph.objects(subject, predicate)}


@pytest.mark.usefixtures("with_request_context")
def test_catalogue_datasets_keep_their_own_fields():
    first = _dataset("glider", "Glider", "Glider notes", "DFO", "cat-a")
    second = _dataset("ferry", "Ferry CTD", "Ferry notes", "BC Ferries", "cat-b")
    graph = _catalogue_graph(first, second)

    for dataset in (first, second):
        node = _node(dataset)
        assert (node, RDF.type, SCHEMA.Dataset) in graph
        title, notes = dataset["title"], dataset["notes"]
        assert _texts(graph, node, SCHEMA.name) == {title, title + " (fr)"}
        assert _texts(graph, node, SCHEMA.description) == {notes, notes + " (fr)"}

        publisher = json.loads(dataset["cited-responsible-party"])[0]
        [publisher_ref] = graph.objects(node, SCHEMA.publisher)
        assert _texts(graph, publisher_ref, SCHEMA.name) == {
            publisher["organisation-name"]
        }

        catalogue = dataset["included_in_data_catalogue"][0]
        [catalogue_ref] = graph.objects(node, SCHEMA.includedInDataCatalog)
        assert (catalogue_ref, RDF.type, SCHEMA.DataCatalog) in graph
        assert _texts(graph, catalogue_ref, SCHEMA.name) == {catalogue["name"]}

        [distribution] = graph.objects(node, SCHEMA.distribution)
        assert (distribution, RDF.type, SCHEMA.DataDownload) in graph
        url = dataset["resources"][0]["url"]
        assert _texts(graph, distribution, SCHEMA.contentUrl) == {url}


@pytest.mark.usefixtures("with_request_context")
def test_plain_notes_become_the_description():
    dataset = _dataset("plain", "Plain", "Plain notes", "DFO", "cat-a")
    del dataset["title_translated"], dataset["notes_translated"]
    graph = _catalogue_graph(dataset)

    node = _node(dataset)
    assert set(graph.objects(node, SCHEMA.name)) == {Literal("Plain", lang="en")}
    assert set(graph.objects(node, SCHEMA.description)) == {
        Literal("Plain notes", lang="en")
    }


@pytest.mark.usefixtures("with_request_context")
def test_schemaorg_output_at_the_original_id_is_removed():
    dataset = _dataset("glider", "Glider", "Notes", "DFO", "cat-a")
    graph = _catalogue_graph(dataset)

    original = URIRef(dataset_uri(dataset))
    assert (original, None, None) not in graph
    # schemaorg's catalogue, contact point and distribution nodes go with it
    assert len(list(graph.subjects(RDF.type, SCHEMA.DataCatalog))) == 1
    assert len(list(graph.subjects(RDF.type, SCHEMA.DataDownload))) == 1
