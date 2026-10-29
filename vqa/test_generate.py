"""Run: python vqa/test_generate.py (or pytest)."""
import tempfile
from pathlib import Path

from derived import derive
from generate import generate, load_meta
from load import load_case
from program import compile_program, k_and, k_nor, k_or, k_xor

ROOT = Path(__file__).resolve().parent.parent
# A report graph for the F002 mask (data/ttl_folder: 31-35 segmented, 18 not): 36-38 absent, so the lower left
# quadrant is charted; a cantilever bridge on 35 replacing 36; a crown on 34; a post and core on 33; an underfilled
# endodontic treatment of 34; a filling on 35.
REPORT = """@prefix : <https://ditto.ing.unimore.it/toothfairy/ontology#> .
@prefix case: <https://ditto.ing.unimore.it/toothfairy/data/F002#> .
case:r1 a :TextReport ; :filename "r1.txt" .
case:a36 a :ToothAbsence ; :aboutStructure case:tooth36 ; :fromSource case:r1 .
case:a37 a :ToothAbsence ; :aboutStructure case:tooth37 ; :fromSource case:r1 .
case:a38 a :ToothAbsence ; :aboutStructure case:tooth38 ; :fromSource case:r1 .
case:b1 a :Bridge ; :supportTooth case:tooth35 ; :replacesTooth case:tooth36 ; :fromSource case:r1 .
case:c34 a :Crown ; :aboutStructure case:tooth34 ; :fromSource case:r1 .
case:p33 a :PostAndCore ; :aboutStructure case:tooth33 ; :fromSource case:r1 .
case:e34 a :EndodonticTreatment ; :aboutStructure case:tooth34 ; :treatmentQuality "underfilled" ; :fromSource case:r1 .
case:f35 a :Filling ; :aboutStructure case:tooth35 ; :fromSource case:r1 .
case:l35 a :PeriapicalLesion ; :aboutStructure case:tooth35 ; :radiodensity "radiolucent" ; :fromSource case:r1 .
case:implant2 :periImplantResorption true ; :fromSource case:r1 .
case:k1 a :MandibularCanalCourse ; :aboutStructure case:alveolarCanalRight ; :canalPosition "lingual" ;
    :canalDepth "apical" ; :canalToothContact "close" ; :relatedTooth case:tooth47 ; :fromSource case:r1 .
"""
# The report finding types the report parser is adding (ontology of 2026-10-27, not yet pushed)
NEW_TYPES = """
:Filling a owl:Class ; rdfs:subClassOf :Restoration ; rdfs:label "filling"@en .
:EndodonticTreatment a owl:Class ; rdfs:subClassOf :Restoration ; rdfs:label "endodontic treatment"@en .
:treatmentQuality a owl:AnnotationProperty ; rdfs:domain :EndodonticTreatment ; rdfs:range xsd:string .
:Caries a owl:Class ; rdfs:subClassOf :Finding ; rdfs:label "caries"@en .
:PeriapicalLesion a owl:Class ; rdfs:subClassOf :Finding ; rdfs:label "periapical lesion"@en .
:SinusPathology a owl:Class ; rdfs:subClassOf :Finding ; rdfs:label "sinus pathology"@en .
"""


def case():
    with tempfile.TemporaryDirectory() as d:
        report = Path(d) / "F002.ttl"
        report.write_text(REPORT)
        ontology = Path(d) / "ontology.ttl"
        text = (ROOT / "ontology/ontology.ttl").read_text()
        ontology.write_text(text + ("" if ":Filling a owl:Class" in text else NEW_TYPES))
        return derive(load_case([ROOT / "data/ttl_folder/F002.ttl", report], ontology, shacl=False))


def ask(records, schema, question):
    found = [r for r in records if r["schema"] == schema and r["question"] == question]
    assert len(found) == 1, (schema, question, [r["question"] for r in records if r["schema"] == schema][:10])
    return found[0]["answer"]


def test_kleene():
    assert (k_and(True, None), k_and(False, None), k_or(True, None), k_or(False, None)) == (None, False, True, None)
    assert (k_xor(True, False), k_xor(True, None), k_nor(False, False), k_nor(None, True)) == (True, None, True, False)


def test_compile():
    sparql = compile_program([("select", ":Bridge"), ("filter", "replaces", 36), ("relate", ":supportTooth"),
                              ("query", "fdi")])
    assert sparql.startswith("SELECT DISTINCT ?x0 ?x1 ?fdi WHERE {") and "?x0 :supportTooth ?x1 ." in sparql


def test_generate():
    meta = load_meta()
    c = case()
    recs, _ = generate(c, meta)
    # F1, three-valued: 18 unknown, 17 present
    assert ask(recs, "S1.1", "Is tooth 36 missing?") == "yes" and ask(recs, "S1.1", "Is tooth 35 missing?") == "no"
    assert not [r for r in recs if r["schema"] == "S1.1" and r["params"]["fdi"] == 18]
    assert ask(recs, "S1.4", "Is at least one of teeth 17 and 18 present?") == "yes"  # True or unknown
    assert not [r for r in recs if r["question"] == "Are both teeth 17 and 18 present?"]  # True and unknown
    assert ask(recs, "S1.2", "Which teeth are missing in the lower left quadrant?") == [36, 37, 38]
    # D2: in the scanned lower jaw, a tooth the mask does not segment is absent (45, 46: implants; 48), level D
    assert ask(recs, "S1.2", "Which teeth are missing in the lower right quadrant?") == [45, 46, 48]
    r = next(r for r in recs if r["question"] == "Is tooth 48 missing?")
    assert r["answer"] == "yes" and r["levels"] == "D"
    # F5, F8 on report findings
    assert ask(recs, "S8.1", "Which teeth support the bridge replacing tooth 36?") == [35]
    assert ask(recs, "S8.2", "How many teeth does the bridge supported by tooth 35 replace?") == 1
    assert ask(recs, "S8.3", "Is the bridge supported by tooth 35 a cantilever bridge?") == "yes"
    assert ask(recs, "S8.4", "Is the crown at tooth 34 supported by an implant or by a natural tooth?") == \
        "by a natural tooth"
    # D3: evidence with sources
    r = next(r for r in recs if r["schema"] == "S8.3")
    assert r["evidence"][0]["node"] == "b1" and r["evidence"][0]["reports"] == ["r1.txt"] and r["levels"] == "C"
    # closed world (D2): mask + reports together, for the classes both annotate, where SHACL warns about nothing
    q = "Is there any implant in the lower left quadrant?"
    assert ask(recs, "S5.1", q) == "no" and ask(recs, "S7.1", "How many implants are in the lower left quadrant?") == 0
    # report-only classes: closed for presence, not for counts or lists
    assert ask(recs, "S5.1", "Is there any post and core in the lower right quadrant?") == "no"
    assert not [r for r in recs if r["schema"] in ("S6.3", "S7.1") and r["params"]["findingClass"] == "post and core"]
    # fixed restorations in a closed-world quadrant (S5.2-S5.4)
    assert ask(recs, "S5.2", "Which fixed restoration is at tooth 34: a crown, a bridge or an implant?") == "crown"
    assert ask(recs, "S5.4", "Is the fixed restoration that is at tooth 34 a crown?") == "yes"
    # F13
    assert ask(recs, "S13.1", "Does tooth 35 have a filling?") == "yes"
    assert ask(recs, "S13.1", "Does tooth 31 have caries?") == "no"
    assert ask(recs, "S13.3", "Are the root canals of tooth 34 filled to the apex, short of it, or beyond it?") == \
        "filled short of the apex"
    assert ask(recs, "S13.4", "Are the root canals of tooth 34 filled to the apex?") == "no"
    assert ask(recs, "S13.6", "Does tooth 34, which has a crown, have an endodontic treatment?") == "yes"
    assert ask(recs, "S13.6", "Does tooth 34, which has an endodontic treatment, have a filling?") == "no"
    # proposed 2026-10-29 (run whatever their status)
    recs, _ = generate(c, {**meta, **{k: {**v, "status": "approved"} for k, v in meta.items()
                                      if v["status"] == "proposed"}})
    assert ask(recs, "S13.7", "Does the periapical lesion of tooth 35 look radiolucent (dark) or radiopaque (bright)?") \
        == "radiolucent (dark)"
    assert ask(recs, "S13.8", "Is there bone loss around the implant replacing tooth 46?") == "yes"
    assert ask(recs, "S14.2", "Does the right mandibular canal run on the buccal side of the mandibular body?") == "no"
    assert ask(recs, "S14.3", "Does the right mandibular canal run close to the alveolar crest, or deep, well below "
               "the root apices?") == "deep, well below the root apices"
    assert ask(recs, "S14.5", "Does the right mandibular canal run close to the roots of tooth 47?") == "yes"
    assert not [r for r in recs if r["schema"] == "S14.4"]  # 'close' does not say whether it touches
    c.issues["https://ditto.ing.unimore.it/toothfairy/data/F002#tooth33Segment"] = [{"severity": "Warning"}]
    recs2, _ = generate(c, meta)
    assert not [r for r in recs2 if r["question"] == q]  # a warning in the quadrant
    assert ask(recs2, "S5.1", "Is there any implant in the upper left quadrant?") == "no"
    del c.issues["https://ditto.ing.unimore.it/toothfairy/data/F002#tooth33Segment"]
    # D4: a flagged finding drops the questions resting on it
    c.issues["https://ditto.ing.unimore.it/toothfairy/data/F002#b1"] = [{"severity": "Warning"}]
    recs3, dropped = generate(c, meta)
    assert not [r for r in recs3 if any(e["node"] == "b1" for e in r["evidence"])]
    assert any("flagged" in k for k in dropped)


if __name__ == "__main__":
    test_kleene()
    test_compile()
    test_generate()
    print("ok")
