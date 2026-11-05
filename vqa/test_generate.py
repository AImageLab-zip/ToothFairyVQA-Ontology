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
case:d47 a :ToothCanalDistance ; :aboutStructure case:tooth47, case:alveolarCanalRight ; :distance 0.42 ; :fromSource case:mask .
case:d44 a :ToothCanalDistance ; :aboutStructure case:tooth44, case:alveolarCanalRight ; :distance 3.20 ; :fromSource case:mask .
case:d43 a :ToothCanalDistance ; :aboutStructure case:tooth43, case:alveolarCanalRight ; :distance 5.04 ; :fromSource case:mask .
case:s37 a :PostExtractionSocket ; :aboutStructure case:tooth37 ; :fromSource case:r1 .
case:rr41 a :RootResidue ; :aboutStructure case:tooth41 ; :fromSource case:r1 .
case:t47 a :ToothDevelopmentPathology ; :aboutStructure case:tooth47 ; :eruptionStatus "impacted" ;
    :toothOrientation "mesioangular" ; :fromSource case:r1 .
case:at1 a :JawAtrophy ; :aboutStructure case:jawboneLower ; :relatedTooth case:tooth36, case:tooth37, case:tooth38 ;
    :severity "moderate" ; :atrophyDimension "vertical" ; :fromSource case:r1 .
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
    assert ask(recs, "S5.2", "Which fixed restoration is at tooth 34?") == "crown"
    assert ask(recs, "S5.4", "Is the fixed restoration that is at tooth 34 a crown?") == "yes"
    # F13
    assert ask(recs, "S13.1", "Does tooth 35 have a filling?") == "yes"
    assert ask(recs, "S13.1", "Does tooth 31 have caries?") == "no"
    assert ask(recs, "S13.3", "How far are the root canals of tooth 34 filled, with respect to the apex?") == \
        "filled short of the apex"
    assert ask(recs, "S13.4", "Are the root canals of tooth 34 filled to the apex?") == "no"
    assert ask(recs, "S13.6", "Does tooth 34, which has a crown, have an endodontic treatment?") == "yes"
    assert ask(recs, "S13.6", "Does tooth 34, which has an endodontic treatment, have a filling?") == "no"
    # proposed 2026-10-29 (run whatever their status)
    recs, _ = generate(c, {**meta, **{k: {**v, "status": "approved"} for k, v in meta.items()
                                      if v["status"] == "proposed"}})
    assert ask(recs, "S13.7", "What is the radiodensity of the periapical lesion of tooth 35?") == "radiolucent"
    assert ask(recs, "S13.8", "Is there bone loss around the implant replacing tooth 46?") == "yes"
    assert ask(recs, "S14.2", "Does the right mandibular canal run on the buccal side of the mandibular body?") == "no"
    assert ask(recs, "S14.3", "How deep in the mandibular body does the right mandibular canal run?") == \
        "deep, below the root apices"
    assert ask(recs, "S14.1", "Across the mandibular body, from the tongue side to the cheek side, where does the right "
               "mandibular canal run?") == "lingual"

    # proposed 2026-10-30
    assert ask(recs, "S10.3", "Are the roots of tooth 47 in close relationship with the right "
               "mandibular canal?") == "yes"
    assert ask(recs, "S10.3", "Are the roots of tooth 44 in close relationship with the right "
               "mandibular canal?") == "no"
    assert [r["answer"] for r in recs if r["schema"] == "S14.7"] == ["tooth 44"]
    assert ask(recs, "S14.8", "What is the shortest distance between tooth 44 and the right mandibular canal, in mm?") \
        == 3.2
    assert ask(recs, "S13.11", "Is there a root residue in the slot of tooth 41?") == "yes"
    assert ask(recs, "S13.11", "Is there a root residue in the slot of tooth 42?") == "no"
    assert ask(recs, "S13.12", "Is there a post-extraction socket in the slot of tooth 37?") == "yes"
    assert ask(recs, "S13.12", "Is there a post-extraction socket in the slot of tooth 38?") == "no"
    assert ask(recs, "S15.1", "Is tooth 47 impacted?") == "yes"
    assert ask(recs, "S15.3", "How is tooth 47 oriented along the arch?") == "tilted mesially"
    assert ask(recs, "S16.1", "How severe is the bone atrophy of the alveolar ridge in the region of teeth 36–38?") \
        == "moderate"
    assert ask(recs, "S16.6", "In the region of which teeth is the bone atrophy of the lower jaw?") == [36, 37, 38]
    # S10.3 from the mask (47: 0.42 mm) and, for a tooth the mask does not measure, from the report
    r = next(r for r in recs if r["schema"] == "S10.3" and r["params"]["fdi"] == 47)
    assert r["answer"] == "yes" and r["params"]["source"] == "mask"
    # 2026-11-03: answer types (D16) and free text (D17)
    s112 = [r for r in recs if r["schema"] == "S11.2"]
    assert s112 and all(r["answer_type"] == "fdi" and r["answer"] in range(11, 49) and r["box"] for r in s112)
    r = next(r for r in recs if r["schema"] == "S4.2")
    assert r["answer_type"] == "choice" and r["answer"] in r["options"] and len(r["options"]) == 9
    r = next(r for r in recs if r["schema"] == "S14.1")
    assert r["answer_type"] == "choice" and r["ordered"] and r["options"][0] == "lingual"
    desc = {(r["schema"], r["question"]): r for r in recs if r["answer_type"] == "free_text"}
    say = lambda sid, q: [x["statement"] for x in desc[(sid, q)]["findings"]]
    assert say("S12.2", "Describe tooth 34.") == ["Tooth 34 is present.", "Tooth 34 has a crown.",
        "Tooth 34 has had root canal treatment.", "The root canals of tooth 34 are filled short of the apex."]
    assert "A bridge supported by tooth 35 replaces tooth 36." in say("S12.2", "Describe tooth 36.")
    assert say("S12.7", "Describe the impacted teeth in the lower jaw.") == ["Tooth 47 is impacted.",
        "Tooth 47 is tilted mesially (mesioangular).",
        "The roots of tooth 47 are in close relationship with the right mandibular canal (0.4 mm)."]
    up = desc[("S12.5", "Describe the fillings and root canal treatments in the upper jaw.")]
    assert up["empty"] and say("S12.5", "Describe the fillings and root canal treatments in the upper jaw.") == [
        "No fillings or root canal treatments are present in the upper jaw."]
    x = desc[("S12.2", "Describe tooth 34.")]["findings"][3]
    assert (x["class"], x["attributes"], x["subject"]) == ("EndodonticTreatment", {"treatmentQuality": "underfilled"},
                                                          "tooth 34")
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
    # 2026-11-04: composite list items (D18)
    lists = [r for r in recs if r["answer_type"] == "fdi_set"]
    types = {r["schema"]: r["answer_type"] for r in recs}
    assert types.get("S9.2", "fdi_span_set") == "fdi_span_set" and types.get("S8.6", "fdi_choice_set") == "fdi_choice_set"
    assert all("answer_element" not in r for r in recs)


def test_free_selection():
    """balance.select_free (2026-11-04): every description with a finding, at most MAX_SAME alike, 5% empties."""
    from balance import MAX_SAME, select_free
    f = lambda cls, st: {"class": cls, "statement": st, "attributes": {}}
    recs = [{"id": f"X{i:03d}-S12.2-0001", "schema": "S12.2", "question": "Describe tooth 46.", "empty": False,
             "params": {"fdi": 46}, "findings": [f("Tooth", "Tooth 46 is present."), f("Filling", "Tooth 46 has a filling.")]}
            for i in range(30)]
    recs += [{"id": f"Y{i:03d}-S12.2-0001", "schema": "S12.2", "question": "Describe tooth 36.", "empty": False,
              "params": {"fdi": 36}, "findings": [f("ToothAbsence", "Tooth 36 is missing.")]} for i in range(10)]
    recs += [{"id": f"Z{i:03d}-S12.2-0001", "schema": "S12.2", "question": f"Describe tooth {i + 11}.", "empty": True,
              "params": {"fdi": i + 11}, "findings": [f("Tooth", "x")]} for i in range(8)]
    out = select_free(recs, 0)
    assert sum(r["id"][0] == "X" for r in out) == MAX_SAME  # repeats capped
    assert not any(r["id"][0] == "Y" for r in out)  # only missing: no finding
    assert sum(r["empty"] for r in out) == 1  # 5% of 21
    assert select_free(recs, 0) == out


def test_evaluate_composite():
    import evaluate as E
    q = {"schema": "S9.2", "answer_type": "fdi_span_set", "answer": [[12, 22], [24, 28]],
         "question": "Where are the edentulous spans in the upper jaw?"}
    assert E.score(q, E.parse(q, "from 12 to 22 and from 24 to 28"))["correct"] == 1
    s = E.score(q, E.parse(q, "24-26 and 12-22"))
    assert s["correct"] == 0 and s["f1"] == 0.5 and s["f1_teeth"] == 0.875  # 12 11 21 22 + 24 25 26 of 9 teeth
    q = {"schema": "S8.6", "answer_type": "fdi_choice_set", "options": ["crown", "bridge", "implant"],
         "answer": [[36, ["crown", "implant"]]], "question": "Which missing teeth in the lower left quadrant have been replaced?"}
    assert E.score(q, E.parse(q, "Tooth 36, by an implant with a crown."))["correct"] == 1
    s = E.score(q, E.parse(q, "Tooth 36 by a bridge."))
    assert s["correct"] == 0 and s["f1_teeth"] == 1.0
    old = dict(q, answer_type="fdi_set")  # files of before 2026-11-05
    assert E.answer_type(old) == "fdi_choice_set" and E.score(old, E.parse(old, "Tooth 36 by a bridge."))["f1_teeth"] == 1.0


if __name__ == "__main__":
    test_kleene()
    test_compile()
    test_generate()
    test_free_selection()
    test_evaluate_composite()
    print("ok")
