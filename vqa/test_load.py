"""Run: python vqa/test_load.py (or pytest)."""
import tempfile
from pathlib import Path

import owlrl
from rdflib import OWL, RDF, RDFS, XSD, Graph, Literal, Namespace

from closure import closure, explain
from load import TF, load_case

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "@prefix : <https://ditto.ing.unimore.it/toothfairy/ontology#> .\n@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"


def test_rules():
    """One small graph per rule: the closure adds exactly the expected triple, with that rule."""
    cases = {
        "rdfs2": (":p rdfs:domain :C . :x :p :y .", (TF.x, RDF.type, TF.C)),
        "rdfs3": (":p rdfs:range :C . :x :p :y .", (TF.y, RDF.type, TF.C)),
        "rdfs5": (":p rdfs:subPropertyOf :q . :q rdfs:subPropertyOf :r .", (TF.p, RDFS.subPropertyOf, TF.r)),
        "rdfs7": (":p rdfs:subPropertyOf :q . :x :p :y .", (TF.x, TF.q, TF.y)),
        "rdfs9": (":C rdfs:subClassOf :D . :x a :C .", (TF.x, RDF.type, TF.D)),
        "rdfs11": (":C rdfs:subClassOf :D . :D rdfs:subClassOf :E .", (TF.C, RDFS.subClassOf, TF.E)),
    }
    for rule, (ttl, expected) in cases.items():
        why = closure(Graph().parse(data=PREFIX + ttl, format="turtle"))
        assert why == {expected: why[expected]} and why[expected][0] == rule, (rule, why)


def test_chain():
    """The README example: a crown that replaces 45 is a Restoration and a Finding, and is about 45. Each
    derivation goes back to stated triples only."""
    g = Graph().parse(data=PREFIX + """
        :Crown rdfs:subClassOf :ProstheticDevice . :ProstheticDevice rdfs:subClassOf :Restoration .
        :Restoration rdfs:subClassOf :Finding . :replacesTooth rdfs:subPropertyOf :aboutStructure .
        :replacesTooth rdfs:range :Tooth .
        :crown1 a :Crown ; :replacesTooth :tooth45 .""", format="turtle")
    stated = set(g)
    why = closure(g)
    for t in [(TF.crown1, RDF.type, c) for c in (TF.ProstheticDevice, TF.Restoration, TF.Finding)] + \
             [(TF.crown1, TF.aboutStructure, TF.tooth45), (TF.tooth45, RDF.type, TF.Tooth)]:
        assert t in g, t
    for t, (_, premises) in why.items():
        assert all(p in stated or p in why for p in premises), t
    assert explain((TF.crown1, RDF.type, TF.Finding), why, g)[-1].endswith("(stated)")


def trivial(t):
    """Triples that owlrl's RDFS semantics adds and closure() leaves out on purpose: rdfs:Resource and other
    vocabulary bookkeeping, reflexive subclass/subproperty links, typing of literals and of RDF/OWL terms."""
    s, p, o = t
    vocab = (str(RDF), str(RDFS), str(OWL), str(XSD))
    return (isinstance(s, Literal) or s == o or str(s).startswith(vocab) or
            (p == RDF.type and str(o).startswith(vocab)) or
            (p != RDF.type and str(p).startswith(vocab) and str(o).startswith(vocab)))


def test_matches_owlrl():
    """On real cases, closure() infers what owlrl's RDFS closure infers, minus its bookkeeping."""
    for case in sorted((ROOT / "data/ttl_folder").glob("*.ttl"))[:3]:
        ours, ref = (Graph().parse(ROOT / "ontology/ontology.ttl").parse(case) for _ in range(2))
        stated = set(ours)
        closure(ours)
        owlrl.DeductiveClosure(owlrl.RDFS_Semantics).expand(ref)
        mine = set(ours) - stated
        theirs = {t for t in set(ref) - stated if not trivial(t)}
        assert mine == theirs, (case.name, mine ^ theirs)


def test_provenance():
    """Rule D3: a finding from the mask is level A, from two reports B, from one report C; probable is read."""
    ttl = PREFIX + """@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
        :mask a :SegmentationMask . :r1 a :TextReport ; :filename "a.txt" . :r2 a :TextReport ; :filename "b.txt" .
        :f1 a :SegmentedStructure ; :fromSource :mask .
        :f2 a :ToothAbsence ; :fromSource :r1, :r2 .
        :f3 a :ToothAbsence ; :fromSource :r2 ; :probable true .
        :f4 a :Crown ; :fromSource :mask, :r1 ."""
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "toy.ttl"
        path.write_text(ttl)
        c = load_case(path, shacl=False)
    p = {f: c.provenance(TF[f]) for f in ("f1", "f2", "f3", "f4")}
    assert [p[f]["level"] for f in ("f1", "f2", "f3", "f4")] == ["A", "B", "C", "A"]
    assert p["f2"]["reports"] == ["a.txt", "b.txt"] and p["f3"]["probable"] and not p["f2"]["probable"]
    assert c.most_specific(TF.f4) == {TF.Crown}  # the closure also typed it Restoration and Finding


def test_shacl_flags():
    """Rule D4 on a real case: F002 has an implant tied to no tooth (jawbone fallback), flagged by SHACL."""
    c = load_case(ROOT / "data/ttl_folder/F002.ttl")
    assert c.flagged(Namespace("https://ditto.ing.unimore.it/toothfairy/data/F002#").implant1)
    assert not c.violations()
    rows = c.query("SELECT ?r WHERE { ?r a :Restoration ; :aboutStructure ?t . ?t :hasPosition/:fdiNumber ?fdi }",
                   fdi=Literal(45))
    assert len(rows) >= 2  # the crown (inferred :aboutStructure from :replacesTooth) and implant3


if __name__ == "__main__":
    test_rules()
    test_chain()
    test_matches_owlrl()
    test_provenance()
    test_shacl_flags()
    print("ok")
