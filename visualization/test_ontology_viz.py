"""Run: python visualization/test_ontology_viz.py (or pytest)."""
import json
import tempfile
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from ontology_viz import Handler, ontology_json

ONTOLOGY = """
@prefix : <http://example.org/tf#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

<http://example.org/tf> a owl:Ontology .
:Tooth a owl:Class ; rdfs:label "Tooth"@en ; rdfs:comment "A tooth." .
:Molar a owl:Class ; rdfs:subClassOf :Tooth .
:Finding a owl:Class .
:hasFinding a owl:ObjectProperty ; rdfs:domain :Tooth ; rdfs:range :Finding .
:fdi a owl:DatatypeProperty ; rdfs:domain :Tooth ; rdfs:range xsd:integer .
:t36 a :Molar .
:Crown rdfs:subClassOf :Typo .
"""
SHAPES = """
@prefix : <http://example.org/tf#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:ToothShape a sh:NodeShape ; sh:targetClass :Tooth ;
    sh:property [ sh:path :fdi ; sh:minCount 1 ; sh:maxCount 1 ; sh:datatype xsd:integer ; sh:in (11 12) ] ;
    sh:property [ sh:path ( :hasFinding :fdi ) ; sh:qualifiedValueShape [ sh:in ( :Tooth ) ] ;
                  sh:qualifiedMinCount 1 ; sh:qualifiedMaxCount 1 ] ;
    sh:sparql [ sh:prefixes <http://example.org/tf> ; sh:select "SELECT $this WHERE { }" ] .
<http://example.org/tf> sh:declare [ sh:prefix "" ; sh:namespace "http://example.org/tf#"^^xsd:anyURI ] .
"""


def write(d):
    o, s = Path(d, "ontology.ttl"), Path(d, "shapes.ttl")
    o.write_text(ONTOLOGY)
    s.write_text(SHAPES)
    return [o, s]


def test_ontology_json():
    with tempfile.TemporaryDirectory() as d:
        data = ontology_json(write(d))
    by = {n["name"]: n for n in data["nodes"]}
    assert {k: n["kind"] for k, n in by.items()} == {
        "Tooth": "Class", "Molar": "Class", "Finding": "Class", "hasFinding": "Object property",
        "fdi": "Datatype property", "t36": "Individual", "Crown": "Class", "Typo": "Undeclared",
        "ToothShape": "Node shape", "fdi [1..1]": "Property shape", "SPARQL constraint": "SPARQL constraint",
        "hasFinding/fdi [1..1]": "Property shape", "in (1)": "Other",
    }  # no owl:Ontology header, no sh:declare entry, no XSD / OWL vocabulary nodes
    ids = {n["id"]: n["name"] for n in data["nodes"]}
    assert {(ids[l["source"]], l["pred"], ids[l["target"]]) for l in data["links"]} == {
        ("Molar", "rdfs:subClassOf", "Tooth"), ("Crown", "rdfs:subClassOf", "Typo"),
        ("hasFinding", "rdfs:domain", "Tooth"), ("hasFinding", "rdfs:range", "Finding"),
        ("fdi", "rdfs:domain", "Tooth"), ("t36", "rdf:type", "Molar"),
        ("ToothShape", "sh:targetClass", "Tooth"), ("ToothShape", "sh:property", "fdi [1..1]"),
        ("fdi [1..1]", "sh:path", "fdi"), ("ToothShape", "sh:sparql", "SPARQL constraint"),
        ("ToothShape", "sh:property", "hasFinding/fdi [1..1]"), ("hasFinding/fdi [1..1]", "sh:path", "hasFinding"),
        ("hasFinding/fdi [1..1]", "sh:path", "fdi"), ("hasFinding/fdi [1..1]", "sh:qualifiedValueShape", "in (1)"),
        ("in (1)", "sh:in", "Tooth"),
    }
    assert {k: n["branch"] for k, n in by.items()} == {
        "Tooth": "Tooth", "Molar": "Tooth", "Finding": "Finding", "hasFinding": "Tooth", "fdi": "Tooth",
        "t36": "Tooth", "Crown": "Typo", "Typo": "Typo", "ToothShape": "Tooth", "fdi [1..1]": "Tooth",
        "SPARQL constraint": "Tooth", "hasFinding/fdi [1..1]": "Tooth", "in (1)": "(none)",
    }
    assert by["fdi"]["attrs"]["rdfs:range"] == ["xsd:integer"]
    assert by["fdi [1..1]"]["attrs"]["sh:in"] == ["(11 12)"]  # literal lists stay attributes
    assert by["Tooth"]["rlabel"] == "Tooth" and by["Tooth"]["comment"] == "A tooth." and by["Tooth"]["qname"] == ":Tooth"
    assert by["Tooth"]["files"] == ["ontology.ttl"] and by["ToothShape"]["files"] == ["shapes.ttl"] and by["Typo"]["files"] == []


def serve(ttl):
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, ttl=ttl))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/"


def test_server():
    with tempfile.TemporaryDirectory() as d:
        ttl = write(d)
        server, base = serve(ttl)
        try:
            assert b"vendor.js" in urlopen(base).read()  # static page from web/
            assert len(json.load(urlopen(base + "api/ontology"))["nodes"]) == 13
            before = urlopen(base + "api/version").read()
            ttl[0].write_text(":broken")
            assert urlopen(base + "api/version").read() != before  # the page notices the edit
            try:
                urlopen(base + "api/ontology")
                raise AssertionError("expected HTTP 500")
            except HTTPError as e:
                assert e.code == 500 and "error" in json.load(e)  # Turtle errors reach the page
        finally:
            server.shutdown()


if __name__ == "__main__":
    test_ontology_json()
    test_server()
    print("ok")
