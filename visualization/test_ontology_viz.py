"""Run: python visualization/test_ontology_viz.py (or pytest)."""
import json
import os
import tempfile
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from ontology_viz import Handler, arch_positions, case_json, ontology_json, update_flags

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


CASE = """
@prefix : <http://example.org/tf#> .
@prefix c: <http://example.org/case#> .
c:metadata a :Metadata ; :spacing "0.5 0.5 0.5" ; :orientationName "LPS" .
c:mask a :SegmentationMask .
c:p11 a :ToothPosition ; :fdiNumber 11 .
c:p12 a :ToothPosition ; :fdiNumber 12 .
c:p13 a :ToothPosition ; :fdiNumber 13 .
c:t11 a :Tooth ; :hasPosition c:p11 ; :fdi 11 .
c:t12 a :Tooth ; :hasPosition c:p12 ; :fdi 12 .
c:t13 a :Tooth ; :hasPosition c:p13 ; :fdi 99 .
c:s11 a :SegmentedStructure ; :aboutStructure c:t11 ; :fromSource c:mask ; :centroid "10 0 0" ; :boundingBox "8 0 0 12 0 0" ; :volume 100.0 .
c:s13 a :SegmentedStructure ; :aboutStructure c:t13 ; :fromSource c:mask ; :centroid "30 0 0" ; :boundingBox "28 0 0 32 0 0" ; :volume 80.0 .
c:crown1 a :Crown ; :aboutStructure c:t12 ; :fromSource c:mask .
"""


def test_arch_positions():
    pos = arch_positions({13: [2.0, 0, 0], 11: [0.0, 0, 0]})
    assert pos[12] == [1.0, 0, 0] and pos[14] == [3.0, 0, 0] and pos[21] == [-1.0, 0, 0], pos
    assert 31 not in pos  # a jaw with no known tooth gets no positions
    assert arch_positions({33: [0.0, 0, 0]}) == {33: [0.0, 0, 0]}  # nor one with a single tooth: no spacing to go by


def serve(ttl, cases=None):  # cases: one folder, or {name: folder}
    sets = cases if isinstance(cases, dict) else {"cases": cases} if cases else {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, ttl=ttl, sets=sets))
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


def test_cases():
    with tempfile.TemporaryDirectory() as d:
        ttl, cases = write(d), Path(d, "cases")
        cases.mkdir()
        (cases / "case_A.ttl").write_text(CASE)
        server, base = serve(ttl, cases)
        try:
            assert json.load(urlopen(base + "api/cases")) == ["case_A"]
            data = json.load(urlopen(base + "api/case?case=case_A"))
            by = {n["id"]: n for n in data["nodes"]}
            assert data["case"] == "case_A" and "Tooth" not in by  # classes are kinds, not nodes
            assert {(l["source"], l["pred"], l["target"]) for l in data["links"] if l["source"] == "crown1"} == {
                ("crown1", "aboutStructure", "t12"), ("crown1", "fromSource", "mask")}
            t11, t12, t13 = by["t11"], by["t12"], by["t13"]
            assert t11["kind"] == "Tooth" and t11["fdi"] == [11] and t11["vol"] == 100.0 and t11["quad"] == ["Q1"]
            # mm = voxels x 0.5, centred on the mean centroid (10 mm), x 2 view units per mm
            assert t11["xyz"] == [-10.0, 0.0, 0.0] and t13["xyz"] == [10.0, 0.0, 0.0] and t11["box"] == [-12.5, -0.5, -0.5, -7.5, 0.5, 0.5]
            assert t12["xyz"] == [0.0, 0.0, 0.0] and t12["est"] and "vol" not in t12  # not in the mask: between its neighbours
            assert by["crown1"]["name"] == "Crown 12" and by["crown1"]["finding"] and by["s11"]["name"] == "segment 11" and t11["name"] == "11"
            # image origin and 30 mm axis tips in view units; one quadrant, one jaw, no molars: the anatomy cannot tell
            assert data["frame"] == {"orientation": "LPS", "anatomy": "???", "origin": [-20.0, 0.0, 0.0], "axes": [
                {"name": "i", "end": [40.0, 0.0, 0.0]}, {"name": "j", "end": [-20.0, 0.0, 60.0]}, {"name": "k", "end": [-20.0, 60.0, 0.0]}]}
            left = cases / "left.ttl"  # 21 at lower i than 11 and 13: increasing i points to the patient's right, not L
            left.write_text(CASE + 'c:t21 a :Tooth ; :hasPosition c:p21 . c:p21 a :ToothPosition ; :fdiNumber 21 .\n'
                                   'c:s21 a :SegmentedStructure ; :aboutStructure c:t21 ; :fromSource c:mask ; :centroid "0 0 0" ; :boundingBox "0 0 0 0 0 0" ; :volume 1.0 .')
            f = case_json(left)["frame"]
            assert f["anatomy"] == "R??" and f["axes"][0]["end"][0] < f["origin"][0]  # the i arrow follows the anatomy
            left.unlink()
            issues = json.load(urlopen(base + "api/shacl?case=case_A"))
            fdi = lambda n: [i for i in issues.get(by[n]["iri"], []) if i["path"] == ":fdi"]
            assert fdi("t13") and not fdi("t11")  # 99 is not in (11 12)
            before = urlopen(base + "api/version?case=case_A").read()
            (cases / "case_A.ttl").write_text(CASE + "c:t14 a :Tooth .")
            assert urlopen(base + "api/version?case=case_A").read() != before  # re-parsed cases reload
            for bad in ("api/case?case=nope", "api/case?case=../shapes", "api/shacl?case=nope", "api/case"):  # only files in the cases folder
                try:
                    urlopen(base + bad)
                    raise AssertionError("expected HTTP 404")
                except HTTPError as e:
                    assert e.code == 404
        finally:
            server.shutdown()


def test_sets():
    """Several cases folders: ?set= picks one, the first without it."""
    with tempfile.TemporaryDirectory() as d:
        ttl, a, b = write(d), Path(d, "a"), Path(d, "b")
        for folder, extra in ((a, ""), (b, "c:t14 a :Tooth .")):
            folder.mkdir()
            (folder / "case_A.ttl").write_text(CASE + extra)
        (b / "case_B.ttl").write_text(CASE)
        server, base = serve(ttl, {"sonnet": a, "opus": b})
        try:
            assert json.load(urlopen(base + "api/sets")) == ["sonnet", "opus"]
            assert json.load(urlopen(base + "api/cases")) == ["case_A"] and json.load(urlopen(base + "api/cases?set=opus")) == ["case_A", "case_B"]
            ids = lambda q: {n["id"] for n in json.load(urlopen(base + "api/case?case=case_A" + q))["nodes"]}
            assert "t14" in ids("&set=opus") and "t14" not in ids("") and ids("") == ids("&set=sonnet")
            assert json.load(urlopen(base + "api/flags?set=opus")) == {}
            for bad in ("api/cases?set=nope", "api/case?case=case_B&set=sonnet", "api/case?case=case_A&set=nope"):
                try:
                    urlopen(base + bad)
                    raise AssertionError("expected HTTP 404")
                except HTTPError as e:
                    assert e.code == 404
        finally:
            server.shutdown()


def test_flags():
    with tempfile.TemporaryDirectory() as d:
        ttl, cases = tuple(write(d)), Path(d, "cases")
        cases.mkdir()
        (cases / "case_A.ttl").write_text(CASE)  # the toy shapes flag every tooth
        (cases / "case_B.ttl").write_text("@prefix : <http://example.org/tf#> . :c a :Crown .")
        (cases / "case_C.ttl").write_text("not turtle")
        flags, done, ran = {}, {}, []
        imap = lambda f, ps: map(f, [ran.append(p.stem) or p for p in ps])
        update_flags(ttl, cases, flags, done, imap)
        assert flags == {"case_A": "Violation", "case_B": "ok", "case_C": "Error"} and len(ran) == 3
        update_flags(ttl, cases, flags, done, imap)
        assert len(ran) == 3  # nothing changed, nothing redone
        (cases / "case_C.ttl").write_text(CASE)
        os.utime(cases / "case_C.ttl", ns=(0, 1))  # a new mtime even within the clock's resolution
        (cases / "case_B.ttl").unlink()
        update_flags(ttl, cases, flags, done, imap)
        assert flags == {"case_A": "Violation", "case_C": "Violation"} and ran[3:] == ["case_C"]


if __name__ == "__main__":
    test_ontology_json()
    test_arch_positions()
    test_server()
    test_cases()
    test_sets()
    test_flags()
    print("ok")
