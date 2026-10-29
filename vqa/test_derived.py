"""Run: python vqa/test_derived.py (or pytest)."""
import tempfile
from pathlib import Path

from rdflib import Literal, Namespace

from derived import VQA, derive
from load import load_case

ROOT = Path(__file__).resolve().parent.parent
C = Namespace("https://ditto.ing.unimore.it/toothfairy/data/F002#")
# A report graph for F002, as the report parser would write it. The F002 mask segments 11-14, 16, 17, 21-26, 31-35,
# 41-44, 47, and has implants replacing 45 and 46.
REPORT = """@prefix : <https://ditto.ing.unimore.it/toothfairy/ontology#> .
@prefix case: <https://ditto.ing.unimore.it/toothfairy/data/F002#> .
case:r1 a :TextReport ; :filename "r1.txt" .
case:a45 a :ToothAbsence ; :aboutStructure case:tooth45 ; :fromSource case:r1 .
case:a46 a :ToothAbsence ; :aboutStructure case:tooth46 ; :fromSource case:r1 .
case:a48 a :ToothAbsence ; :aboutStructure case:tooth48 ; :fromSource case:r1 .
case:a11 a :ToothAbsence ; :aboutStructure case:tooth11 ; :fromSource case:r1 .
case:a15 a :ToothAbsence ; :aboutStructure case:tooth15 ; :fromSource case:r1 ; :probable true .
case:c38 a :Crown ; :aboutStructure case:tooth38 ; :fromSource case:r1 .
case:b1 a :Bridge ; :supportTooth case:tooth44 ; :replacesTooth case:tooth45, case:tooth46 ; :fromSource case:r1 .
case:b2 a :Bridge ; :supportTooth case:tooth44, case:tooth47 ; :replacesTooth case:tooth45, case:tooth46 ;
    :fromSource case:r1 .
"""


def case():
    with tempfile.TemporaryDirectory() as d:
        report = Path(d) / "F002.ttl"
        report.write_text(REPORT)
        return derive(load_case([ROOT / "data/ttl_folder/F002.ttl", report], shacl=False))


def test_derived():
    c = case()
    g, v = c.graph, lambda s, p: g.value(C[s], VQA[p])
    # DF4: segment -> present, absence -> absent, both -> unknown (conflict), probable only -> unknown, neither ->
    # unknown, except in the scanned lower jaw: absent (36), unless a finding is on the tooth (the crown on 38)
    assert [str(v(t, "status")) for t in ("tooth21", "tooth46", "tooth11", "tooth15", "tooth18", "tooth36",
                                          "tooth38")] == \
        ["present", "absent", "unknown", "unknown", "unknown", "absent", "unknown"]
    assert str(v("tooth11", "statusNote")) == "conflict" and str(v("tooth15", "statusNote")) == "probable absence"
    assert str(v("tooth36", "statusNote")) == "not segmented"
    assert v("tooth21", "statusNote") is None
    # DF1-DF3
    assert (str(v("tooth46", "toothType")), v("tooth48", "thirdMolar"), v("tooth46", "quadrant")) == \
        ("molar", Literal(True), Literal(4))
    # DF5: mesial is towards the midline; 11 and 21 are each other's mesial neighbour, and nothing is distal across it
    assert (v("tooth46", "mesial"), v("tooth45", "distal"), v("tooth11", "mesial"), v("tooth21", "mesial")) == \
        (C.tooth45, C.tooth46, C.tooth21, C.tooth11)
    assert (C.tooth11, VQA.distal, C.tooth21) not in g and (C.tooth21, VQA.distal, C.tooth11) not in g
    assert v("tooth18", "distal") is None
    # DF6, DF7
    assert (v("tooth46", "antagonist"), v("tooth26", "antagonist"), v("tooth46", "contralateral")) == \
        (C.tooth16, C.tooth36, C.tooth36)
    # DF8: quadrant 4 is fully known (41-44, 47 segmented; 45, 46, 48 absent); quadrant 3 is not (38 unknown)
    assert v("quadrant4", "charted") == Literal(True) and v("quadrant3", "charted") == Literal(False)
    assert v("jawLower", "charted") == Literal(False) and (C.tooth46, VQA.inRegion, C.jawLower) in g
    # DF9: arch order 48 47 46 45 44: 48 alone at the end (free end), 46-45 between 47 and 44
    spans = {s.split("#")[1]: (int(g.value(s, VQA.size)), g.value(s, VQA.freeEnd).toPython())
             for s in g.subjects(VQA.size, None)}
    assert spans["span48_48"] == (1, True) and spans["span46_45"] == (2, False)
    # DF10: pontics 45, 46 on one side of the single abutment 44: cantilever; between 44 and 47: not
    assert v("b1", "cantilever") == Literal(True) and v("b2", "cantilever") == Literal(False)
    # DF11: F002 is LAS with 0.3 mm voxels: x (right) = -i * 0.3; tooth11Segment's centroid i is 193.2
    assert str(v("tooth11Segment", "centroidRAS")).split()[0] == "-58.0"
    # DF12
    assert 0 < v("tooth21", "pulpToothRatio").toPython() < 1
    # every derived triple is in the graph and has a rule; none is a stated triple
    assert set(c.derived) == set(c.derived_by) and all(t in g for t in c.derived)


if __name__ == "__main__":
    test_derived()
    print("ok")
