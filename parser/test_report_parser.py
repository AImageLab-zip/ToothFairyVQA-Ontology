"""Run: python parser/test_report_parser.py (or pytest). Offline: the LLM's answer is given, not asked for."""
import json
import os
import tempfile
from pathlib import Path

from pyshacl import validate
from rdflib import RDF, RDFS, Graph, Literal, Namespace

import merge
import report_parser
import split_reports
from mask_parser import DATA, TF
from report_parser import stated, to_graph

ROOT = Path(__file__).resolve().parent.parent
SHAPES = Graph().parse(ROOT / "ontology/shapes.ttl")
ONTOLOGY = Graph().parse(ROOT / "ontology/ontology.ttl")
N = Namespace(f"{DATA}X001#")

REPORTS = [("X001/reports_en/a.txt", "Absence of teeth 36, 37.\nPrevious extraction of 18.  Prosthetic crown on 46.\n"
                                     "Implant in position 47 well osseointegrated, with a prosthetic crown."),
           ("X001/reports_en/b.txt", "Prosthetic crown on tooth 46. Complete removable denture in the upper arch.")]


def finding(type, about=(), supports=(), replaces=(), jaw="", quotes=(), side=(), quality="", attributes=()):
    return {"type": type, "about": list(about), "supports": list(supports), "replaces": list(replaces), "jaw": jaw,
            "side": list(side), "quality": quality, "attributes": list(attributes), "quotes": list(quotes)}


FINDINGS = [
    finding("ToothAbsence", about=[36, 37], quotes=["Absence of teeth 36, 37"]),  # split in two
    finding("ToothAbsence", replaces=[18], quotes=["previous  extraction of 18"]),  # wrong list, case and spaces
    finding("Crown", about=[46], quotes=["Prosthetic crown on 46", "Prosthetic crown on tooth 46."]),  # both reports
    finding("Implant", replaces=[47], quotes=["Implant in position 47 well osseointegrated"]),
    finding("Crown", about=[47], quotes=["with a prosthetic crown"]),  # in the implant's slot: on the implant
    finding("RemovableProsthesis", jaw="upper", quotes=["Complete removable denture in the upper arch"]),
    finding("Bridge", supports=[44, 46], replaces=[45], quotes=["Bridge from 44 to 46"]),  # quoted nowhere: dropped
    finding("PostAndCore", quotes=["Prosthetic crown on 46"]),  # no tooth: dropped
]


def test_report_parser():
    warnings = []
    g = to_graph("X001", REPORTS, FINDINGS, warnings.append)
    of = lambda cls: sorted(g.subjects(RDF.type, cls))
    teeth = lambda node, p=TF.aboutStructure: sorted(str(o).split("#")[1] for o in g.objects(node, p))
    sources = lambda node: sorted(str(o).split("#")[1] for o in g.objects(node, TF.fromSource))

    assert sorted(teeth(a) for a in of(TF.ToothAbsence)) == [["tooth18"], ["tooth36"], ["tooth37"], ["tooth47"]]  # 47: the implant's
    assert all(sources(a) == ["report1"] for a in of(TF.ToothAbsence))
    crown46, crown47 = sorted(of(TF.Crown), key=lambda c: teeth(c) + teeth(c, TF.replacesTooth))
    assert sources(crown46) == ["report1", "report2"] and len(list(g.objects(crown46, RDFS.comment))) == 2
    [implant] = of(TF.Implant)
    assert teeth(crown47) == [] and teeth(crown47, TF.replacesTooth) == ["tooth47"]
    assert list(g.objects(crown47, TF.aboutImplant)) == [implant]
    [denture] = of(TF.RemovableProsthesis)
    assert teeth(denture) == ["jawboneUpper"] and sources(denture) == ["report2"]
    assert of(TF.Bridge) == [] and of(TF.PostAndCore) == []
    assert [w.split(" dropped: ")[1].split(":")[0] for w in warnings] == ["no quote found in the reports"] * 2 + ["no tooth, jaw or side"]  # bridge, its pontic
    assert (N.report2, TF.filename, Literal("X001/reports_en/b.txt")) in g
    assert validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[0]  # no mask: no cross-checks

    # merged with a mask graph segmenting 36 (a report says it is absent), with a crown on 46, an implant at 47 with
    # its crown, and a crown replacing 38 where a report puts one on 38
    mask = Graph()
    for t in [(N.mask, RDF.type, TF.SegmentationMask), (N.mask, TF.filename, Literal("X001/mask/mask.nii.gz")),
              (N.mask, TF.ofModality, N.cbct), (N.tooth36Segment, RDF.type, TF.SegmentedStructure),
              (N.tooth36Segment, TF.aboutStructure, N.tooth36), (N.tooth36Segment, TF.fromSource, N.mask),
              (N.crown1, RDF.type, TF.Crown), (N.crown1, TF.aboutStructure, N.tooth46), (N.crown1, TF.centroid, Literal("1 2 3")),
              (N.implant1, RDF.type, TF.Implant), (N.implant1, TF.replacesTooth, N.tooth47),
              (N.crown2, RDF.type, TF.Crown), (N.crown2, TF.replacesTooth, N.tooth47), (N.crown2, TF.aboutImplant, N.implant1),
              (N.crown3, RDF.type, TF.Crown), (N.crown3, TF.replacesTooth, N.tooth38),
              (N.crown4, RDF.type, TF.Crown), (N.crown4, TF.aboutStructure, N.tooth15)]:
        mask.add(t)
    for f in (N.crown1, N.implant1, N.crown2, N.crown3, N.crown4):
        mask.add((f, TF.fromSource, N.mask))
    for t in [(N.reportCrown9, RDF.type, TF.Crown), (N.reportCrown9, TF.aboutStructure, N.tooth38), (N.reportCrown9, TF.fromSource, N.report1),
              (N.reportBridge8, RDF.type, TF.Bridge), (N.reportBridge8, TF.fromSource, N.report1),  # one bridge, said twice
              (N.reportBridge9, RDF.type, TF.Bridge), (N.reportBridge9, TF.supportTooth, N.tooth43), (N.reportBridge9, TF.fromSource, N.report1)]:
        g.add(t)
    for t in (N.tooth44, N.tooth45, N.tooth46):
        g.add((N.reportBridge8, TF.aboutStructure, t))
    asked, warnings = [], []
    merge.ask = lambda prompt, schema: (asked.append(prompt) or {"groups": [
        ["crown1", "reportCrown1"], ["implant1", "reportImplant1"], ["crown2", "reportCrown2"],
        ["reportToothAbsence1", "crown1"],  # crown1 is in a group already
        ["crown3", "reportCrown9"],         # sits on 38 in one, replaces it in the other: they disagree
        ["reportBridge8", "reportBridge9"],  # one report, one bridge: merged
        ["reportToothAbsence2", "reportToothAbsence3"],  # one report, two teeth
        ["crown3", "crown4"]]}, 0)          # two mask segments
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for d, graph in (("masks", mask), ("reports", g)):
            (tmp / d).mkdir()
            graph.serialize(tmp / d / "X001.ttl", format="turtle")
        mask.serialize(tmp / "masks/Y001.ttl", format="turtle")  # one kind of source: nothing to ask
        bare = lambda cls, name: Graph().add((N[name], RDF.type, cls))
        bare(TF.SegmentationMask, "mask").serialize(tmp / "masks/Z001.ttl", format="turtle")  # a mask and a report
        bare(TF.TextReport, "report1").serialize(tmp / "reports/Z001.ttl", format="turtle")  # with no findings: same
        merge.warn = warnings.append
        merge.main([str(tmp / "merged"), str(tmp / "masks"), str(tmp / "reports"), "--jobs", "1"])
        merged = Graph().parse(tmp / "merged/X001.ttl")
    assert len(asked) == 1 and '"id": "reportCrown1"' in asked[0]
    of = lambda node: sorted(str(o).split("#")[1] for o in merged.objects(node, TF.fromSource))
    assert of(N.crown1) == ["mask", "report1", "report2"] and (N.crown1, TF.centroid, Literal("1 2 3")) in merged
    assert len(list(merged.objects(N.crown1, RDFS.comment))) == 2
    assert of(N.implant1) == ["mask", "report1"] and list(merged.objects(N.crown2, TF.aboutImplant)) == [N.implant1]
    assert not any((n, None, None) in merged for n in (N.reportCrown1, N.reportImplant1, N.reportCrown2))
    assert of(N.crown3) == ["mask"] and of(N.reportCrown9) == ["report1"]  # left apart
    assert (N.reportBridge9, None, None) not in merged and (N.reportBridge8, TF.supportTooth, N.tooth43) in merged
    assert sorted(merged.objects(N.reportBridge8, TF.aboutStructure)) == [N.tooth44, N.tooth45, N.tooth46]  # 43 next to 44
    assert [w.split("(")[1].split(")")[0] for w in warnings] == ["in another group", "tooth roles disagree",
                                                                 "no tooth in common", "two from the mask"]
    report = validate(merged, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[2]
    assert "tooth 36 is absent, but the mask segments it" in report
    assert "reportCrown9, another Crown about tooth 38, comes from another source" in report


def test_parse():
    """Step 1 (split_reports) splits each report into findings and writes them out, once; step 2 (report_parser)
    types each finding: its quote is its sentence, and the same finding in two reports is one."""
    texts = {"a.txt": "Mandible: absence of e.d. 36. Implant in 47 with a crown.\nMaxilla: crown on 26.",
             "b.txt": "Tooth 36 is missing."}
    split = {"a.txt": [("Mandible: absence of e.d. 36.", ["Absence of tooth 36."]),
                       ("Implant in 47 with a crown.", ["Implant in position 47.", "Crown on the implant in 47."]),
                       ("Crown on tooth 26.", ["Crown on tooth 26."])],  # not verbatim: its finding is dropped
             "b.txt": [("Tooth 36 is missing.", ["Absence of tooth 36.", "Absence of tooth 37."])]}  # 37 misread
    typed = {"Absence of tooth 36.": [finding("ToothAbsence", about=[36])],
             "Absence of tooth 37.": [finding("ToothAbsence", about=[37])],
             "Implant in position 47.": [finding("Implant", replaces=[47])],
             "Crown on the implant in 47.": [finding("Crown", replaces=[47])],
             "Crown on tooth 26.": [finding("Crown", about=[26])]}
    asked = []

    def ask(prompt, schema, system=None):
        asked.append(schema)
        if schema is split_reports.SCHEMA:
            [sentences] = [s for name, s in split.items() if prompt.endswith(texts[name])]
            return {"sentences": [{"sentence": s, "findings": f} for s, f in sentences]}, 1
        [findings] = [f for phrase, f in typed.items() if f'"{phrase}"' in prompt]
        return {"findings": findings}, 1

    split_reports.ask = report_parser.ask = ask
    os.environ.setdefault("LLM_API_KEY", "offline")
    warnings = []
    split_reports.warn = warnings.append
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for lang in "en", "it":
            (tmp / f"tf4/X001/reports_{lang}").mkdir(parents=True)
            for name, text in texts.items():
                (tmp / f"tf4/X001/reports_{lang}" / name).write_text(text)
        assert split_reports.main([str(tmp / "tf4"), str(tmp / "findings")]) == 0
        assert split_reports.main([str(tmp / "tf4"), str(tmp / "findings")]) == 0  # split already: nothing asked
        assert asked == [split_reports.SCHEMA] * 2
        found = json.loads((tmp / "findings/X001.json").read_text())
        assert [r["file"] for r in found["reports"]] == ["X001/reports_en/a.txt", "X001/reports_en/b.txt"]
        assert found["reports"][1] == {"file": "X001/reports_en/b.txt", "text": "Tooth 36 is missing.", "sentences": [
            {"sentence": "Tooth 36 is missing.", "findings": ["Absence of tooth 36.", "Absence of tooth 37."]}]}
        assert report_parser.main([str(tmp / "findings"), str(tmp / "ttl")]) == 0
        g = Graph().parse(tmp / "ttl/X001.ttl")
    assert warnings == ["X001/reports_en/a.txt: sentence not in the report: Crown on tooth 26.",
                        "X001/reports_en/a.txt: sentence left out of the split: crown on 26.",
                        "X001/reports_en/b.txt: teeth [37] not in the sentence: Absence of tooth 37."]  # warned, kept
    sources = lambda node: sorted(str(o).split("#")[1] for o in g.objects(node, TF.fromSource))
    absent = {str(g.value(a, TF.aboutStructure)).split("#")[1]: sources(a) for a in g.subjects(RDF.type, TF.ToothAbsence)}
    assert absent == {"tooth36": ["report1", "report2"], "tooth37": ["report2"], "tooth47": ["report1"]}
    [a36] = g.subjects(TF.aboutStructure, N.tooth36)
    assert sorted(map(str, g.objects(a36, RDFS.comment))) == ["Mandible: absence of e.d. 36.", "Tooth 36 is missing."]
    [implant], [crown] = g.subjects(RDF.type, TF.Implant), g.subjects(RDF.type, TF.Crown)  # none on 26
    assert g.value(crown, TF.aboutImplant) == implant


def test_probable():
    """Teeth a quote names, by number or range, are stated; teeth read into a vague statement make the finding
    probable. The merge keeps a probable absence only where the mask does not show the tooth."""
    assert stated(["Absence of e.d. 46-47-48."]) == {46, 47, 48}
    assert stated(["Missing teeth: 45-46-47-48-36-37-38"]) == {45, 46, 47, 48, 36, 37, 38}  # a list, not 48 to 36
    assert stated(["Bridge 43–45 with a crown on 44"]) == {43, 44, 45} and stated(["Teeth 38-48 impacted"]) == {38, 48}
    assert stated(["crowns of the maxillary teeth from 17 to 26"]) == {11, 12, 13, 14, 15, 16, 17, 21, 22, 23, 24, 25, 26}
    assert stated(["bridge between 32 and 42"]) == {31, 32, 41, 42} and stated(["e.d. 3.6"]) == {36}
    assert stated(["bridge from tooth 45 to tooth 47", "Between teeth 22 and 24", "35 through 37"]) == set(range(22, 25)) | set(range(35, 38)) | set(range(45, 48))
    assert stated(["near-total edentulism of the 3rd quadrant", "No. 4 implants"]) == set()

    reports = [("X001/reports_en/a.txt", "Near-total edentulism of the 3rd quadrant. Absence of 46.")]
    g = to_graph("X001", reports, [finding("ToothAbsence", about=[31, 32, 46], quotes=[
        "Near-total edentulism of the 3rd quadrant", "Absence of 46"])], lambda msg: None)
    probable = {str(g.value(a, TF.aboutStructure)).split("#")[1]: g.value(a, TF.probable) for a in g.subjects(RDF.type, TF.ToothAbsence)}
    assert probable == {"tooth31": Literal(True), "tooth32": Literal(True), "tooth46": None}

    for t in [(N.mask, RDF.type, TF.SegmentationMask), (N.seg, RDF.type, TF.SegmentedStructure),
              (N.seg, TF.aboutStructure, N.tooth31), (N.seg, TF.fromSource, N.mask)]:  # the mask shows 31, not 32
        g.add(t)
    dropped = []
    merge.confirm_probable(g, "X001", dropped.append)
    absent = {str(g.value(a, TF.aboutStructure)).split("#")[1]: sorted(str(s).split("#")[1] for s in g.objects(a, TF.fromSource))
              for a in g.subjects(RDF.type, TF.ToothAbsence)}
    assert absent == {"tooth32": ["mask", "report1"], "tooth46": ["report1"]} and len(dropped) == 1
    assert not list(g.subjects(TF.probable, None))

    # without a mask, a probable absence stands unless a report names the tooth; a bridge's span does not
    reports = [("X001/reports_en/a.txt", "Near-total edentulism of the 3rd quadrant. Filling of 32. Bridge from 31 to 33.")]
    g = to_graph("X001", reports, [finding("ToothAbsence", about=[31, 32], quotes=["Near-total edentulism of the 3rd quadrant"]),
                                   finding("Filling", about=[32], quotes=["Filling of 32"]),
                                   finding("Bridge", about=[31, 32, 33], quotes=["Bridge from 31 to 33"])], lambda msg: None)
    merge.confirm_probable(g, "X001", lambda msg: None)
    assert [str(g.value(a, TF.aboutStructure)).split("#")[1] for a in g.subjects(RDF.type, TF.ToothAbsence)] == ["tooth31"]


def test_by_key():
    """Fillings, endodontic treatments, caries, periapical lesions and sinus pathologies are one per tooth or sinus,
    merged on it alone: an unjudged or "inadequate" treatment joins the finer judged one, differently judged ones
    stay apart. One about a tooth neither its quotes nor its phrases name is dropped. The merge leaves them be."""
    reports = [("X001/reports_en/a.txt", "Endodontic treatment of 46 and 36, adequate on 36. Periapical lesions at "
                                         "31-32. Bilateral mucosal thickening of the maxillary sinuses. Caries on 15. Caries on almost all teeth. "
                                         "Caries on the upper right second molar."),
               ("X001/reports_en/b.txt", "Root canal filling of 46 short of the apex. Inadequate endodontic treatment of 36. "
                                         "Endodontic treatment of 47, inadequate, overfilled.")]
    a, b = "Endodontic treatment of 46 and 36, adequate on 36", "Root canal filling of 46 short of the apex"
    g = to_graph("X001", reports, [
        finding("EndodonticTreatment", about=[46], quotes=[a]),
        finding("EndodonticTreatment", about=[36], quality="adequate", quotes=[a]),
        finding("EndodonticTreatment", about=[46], quality="underfilled", quotes=[b]),
        finding("EndodonticTreatment", about=[36], quality="inadequate", quotes=["Inadequate endodontic treatment of 36"]),
        finding("EndodonticTreatment", about=[47], quality="inadequate", quotes=["Endodontic treatment of 47, inadequate"]),
        finding("EndodonticTreatment", about=[47], quality="overfilled", quotes=["Endodontic treatment of 47, inadequate, overfilled"]),
        finding("PeriapicalLesion", about=[31, 32], quotes=["Periapical lesions at 31-32"]),
        finding("SinusPathology", about=[26], side=["left", "right"], quotes=["Bilateral mucosal thickening"]),  # 26: ignored
        finding("Caries", about=[15], side=["left"], quality="overfilled", quotes=["Caries on 15"]),  # side, quality: ignored
        finding("Caries", about=[11, 12], quotes=["Caries on almost all teeth"]),  # teeth not named: dropped
        {**finding("Caries", about=[17], quotes=["Caries on the upper right second molar"]), "phrases": ["Caries on tooth 17."]}])
    about = lambda node: [str(o).split("#")[1] for o in g.objects(node, TF.aboutStructure)]
    sources = lambda node: sorted(str(o).split("#")[1] for o in g.objects(node, TF.fromSource))
    endo = sorted((about(e), str(g.value(e, TF.treatmentQuality)), sources(e)) for e in g.subjects(RDF.type, TF.EndodonticTreatment))
    assert endo == [(["tooth36"], "adequate", ["report1"]), (["tooth36"], "inadequate", ["report2"]),
                    (["tooth46"], "underfilled", ["report1", "report2"]), (["tooth47"], "overfilled", ["report2"])]
    assert sorted(about(f) for f in g.subjects(RDF.type, TF.PeriapicalLesion)) == [["tooth31"], ["tooth32"]]
    assert sorted(about(f) for f in g.subjects(RDF.type, TF.SinusPathology)) == [["maxillarySinusLeft"], ["maxillarySinusRight"]]
    caries = {about(c)[0]: c for c in g.subjects(RDF.type, TF.Caries)}  # 17 named by its phrase alone
    assert caries.keys() == {"tooth15", "tooth17"} and g.value(caries["tooth15"], TF.treatmentQuality) is None
    assert merge.describe(g) == {}
    conforms, _, report = validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs", allow_warnings=True)
    assert conforms and "another endodontic treatment of tooth 36" in report


def test_attributes():
    """Attributes go to their property, on the types they apply to, one value each but for canal variants and condyle
    alterations. A sinus, canal or condyle finding is one per side; a canal's teeth are related teeth, and give its
    side when none is said; a canal with neither is both. Implants judged differently are not merged."""
    text = ("Implant in 36 with peri-implant bone resorption. Healing screw on the implant in 46. Deep caries of 15. "
            "Apical granuloma of 26, radiolucent. Mild mucosal thickening of the left maxillary sinus. Regular course "
            "of the mandibular canals. Left mandibular canal in close relationship with 38. Right mandibular canal "
            "close to 48 and 47. Mandibular canal with a predominantly lingual course. Flattened, remodeled right condyle.")
    g = to_graph("X001", [("X001/reports_en/a.txt", text)], [
        finding("Implant", replaces=[36], quality="inadequate", attributes=["peri-implant resorption", "severe"],  # not an implant's
                quotes=["Implant in 36 with peri-implant bone resorption"]),
        finding("HealingAbutment", replaces=[46], quality="adequate", quotes=["Healing screw on the implant in 46"]),
        finding("Caries", about=[15], attributes=["severe", "mild", "granuloma"], quotes=["Deep caries of 15"]),  # the first severity
        finding("PeriapicalLesion", about=[26], attributes=["granuloma", "regular margins"], quotes=["Apical granuloma of 26"]),
        finding("PeriapicalLesion", about=[26], attributes=["radiolucent"], quotes=["Apical granuloma of 26, radiolucent"]),  # the same one
        finding("Caries", about=[15], attributes=["mild"], quotes=["Deep caries of 15"]),  # graded otherwise: another
        finding("MandibularCanalCourse", side=["left"], attributes=["regular course", "no contact"],  # with no tooth: no contact
                quotes=["Regular course of the mandibular canals"]),
        finding("SinusPathology", side=["left"], attributes=["mild"], quotes=["Mild mucosal thickening of the left maxillary sinus"]),
        finding("MandibularCanalCourse", side=["left", "right"], attributes=["regular course"], quotes=["Regular course of the mandibular canals"]),
        finding("MandibularCanalCourse", about=[38], attributes=["close", "contact"], quotes=["Left mandibular canal in close relationship with 38"]),
        finding("MandibularCanalCourse", about=[48, 47], side=["right"], attributes=["close"], quotes=["Right mandibular canal close to 48 and 47"]),
        finding("MandibularCanalCourse", attributes=["lingual"], quotes=["Mandibular canal with a predominantly lingual course"]),
        finding("MandibularCondyleFinding", side=["right"], attributes=["flattening", "remodeling"], quotes=["Flattened, remodeled right condyle"])],
        lambda msg: None)
    local = lambda o: str(o).split("#")[1]
    values = lambda node, p: sorted(o.toPython() for o in g.objects(node, p))
    [implant], [abutment], caries, [lesion], [sinus] = (list(g.subjects(RDF.type, c)) for c in (
        TF.Implant, TF.HealingAbutment, TF.Caries, TF.PeriapicalLesion, TF.SinusPathology))
    assert values(implant, TF.treatmentQuality) == ["inadequate"] and values(implant, TF.periImplantResorption) == [True]
    assert values(implant, TF.severity) == [] and values(abutment, TF.treatmentQuality) == []
    assert sorted(local(g.value(a, TF.aboutStructure)) for a in g.subjects(RDF.type, TF.ToothAbsence)) == ["tooth36", "tooth46"]
    assert not any((a, TF.treatmentQuality, None) in g for a in g.subjects(RDF.type, TF.ToothAbsence))  # not the implant's
    assert sorted(values(c, TF.severity) for c in caries) == [["mild"], ["severe"]] and not any(values(c, TF.lesionKind) for c in caries)
    assert [values(lesion, p) for p in (TF.lesionKind, TF.radiodensity, TF.lesionMargins)] == [["granuloma"], ["radiolucent"], ["regular"]]
    assert local(g.value(sinus, TF.aboutStructure)) == "maxillarySinusLeft" and values(sinus, TF.severity) == ["mild"]
    canals = sorted((local(g.value(c, TF.aboutStructure)), g.value(c, TF.regularCourse) is not None,
                     sorted(map(local, g.objects(c, TF.relatedTooth))), values(c, TF.canalToothContact), values(c, TF.canalPosition))
                    for c in g.subjects(RDF.type, TF.MandibularCanalCourse))
    assert canals == [("alveolarCanalLeft", False, ["tooth38"], ["close"], []), ("alveolarCanalLeft", True, [], [], ["lingual"]),  # one per side and teeth
                      ("alveolarCanalRight", False, ["tooth47", "tooth48"], ["close"], []), ("alveolarCanalRight", True, [], [], ["lingual"])]
    [condyle] = g.subjects(RDF.type, TF.MandibularCondyleFinding)
    assert g.value(condyle, TF.aboutStructure) == N.mandibularCondyleRight and (N.mandibularCondyleRight, RDF.type, TF.MandibularCondyle) in g
    assert values(condyle, TF.condyleAlteration) == ["flattening", "remodeling"]
    assert validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[0]
    assert merge.describe(g).keys() == {implant, abutment} | set(g.subjects(RDF.type, TF.ToothAbsence))  # canals, condyles: BY_KEY

    reports = [("X001/reports_en/a.txt", "Implant in 36 with peri-implantitis."), ("X001/reports_en/b.txt", "Implant in 36, well osseointegrated.")]
    for group, why in ((["implant1", "reportImplant1", "reportImplant2"], "qualities disagree"), (["implant1", "reportImplant2"], None)):
        g = to_graph("X001", reports, [
            finding("Implant", replaces=[36], quality="inadequate", quotes=["Implant in 36 with peri-implantitis"]),
            finding("Implant", replaces=[36], quality="adequate", quotes=["Implant in 36, well osseointegrated"])], lambda msg: None)
        for t in [(N.mask, RDF.type, TF.SegmentationMask), (N.implant1, RDF.type, TF.Implant), (N.implant1, TF.replacesTooth, N.tooth36),
                  (N.implant1, TF.fromSource, N.mask), (N.implant1, TF.centroid, Literal("1 2 3"))]:
            g.add(t)
        asked, warnings = [], []
        merge.ask = lambda prompt, schema: (asked.append(prompt) or {"groups": [group]}, 0)
        merge.consolidate(g, "X001", warnings.append)
        assert '"quality": ["inadequate"]' in asked[0]
        if why:
            assert warnings == [f"X001: not merged ({why}): implant1, reportImplant1, reportImplant2"]
        else:
            assert warnings == [] and values(N.implant1, TF.treatmentQuality) == ["adequate"] and (N.reportImplant2, None, None) not in g


def test_jaw_findings():
    """A root residue and a socket are one per tooth; an absence where a socket is said is that socket. An atrophy
    or a pathological lesion is about a jawbone, one per jaw, given by its teeth when none is said; its teeth are
    related teeth, a region's too, never probable. "cortical erosion" is a lesion's look, or a condyle's alteration."""
    text = ("Root remnant of 46. Absence of 36. Post-extraction socket of 36, radiolucent. Post-extraction sockets in "
            "the symphyseal region. Severe atrophy of the left mandibular molar region, vertical and transverse, class 6. "
            "Atrophy of the premolar sectors. Marked maxillary atrophy. Diffuse atrophy. Residual cyst distal to 48, "
            "with erosion and thinning of the cortex. Eroded left condyle.")
    g = to_graph("X001", [("X001/reports_en/a.txt", text)], [
        finding("RootResidue", about=[46], quotes=["Root remnant of 46"]),
        finding("ToothAbsence", about=[36], quotes=["Absence of 36"]),  # the socket's
        finding("PostExtractionSocket", about=[36], attributes=["radiolucent", "severe"], quotes=["Post-extraction socket of 36, radiolucent"]),
        finding("PostExtractionSocket", about=[31, 41], quotes=["Post-extraction sockets in the symphyseal region"]),  # teeth not named: dropped
        finding("JawAtrophy", about=[36, 37, 38], jaw="lower", attributes=["severe", "vertical", "horizontal", "class VI", "radiolucent"],
                quotes=["Severe atrophy of the left mandibular molar region, vertical and transverse, class 6"]),
        finding("JawAtrophy", about=[14, 15, 44, 45], quotes=["Atrophy of the premolar sectors"]),  # no jaw said: one per jaw
        finding("JawAtrophy", jaw="upper", attributes=["severe"], quotes=["Marked maxillary atrophy"]),
        finding("JawAtrophy", quotes=["Diffuse atrophy"]),  # no jaw, no tooth: dropped
        finding("PathologicalLesion", about=[48], jaw="lower", attributes=["residual cyst", "granuloma", "cortical erosion", "cortical thinning"],
                quotes=["Residual cyst distal to 48, with erosion and thinning of the cortex"]),
        finding("MandibularCondyleFinding", side=["left"], attributes=["cortical erosion"], quotes=["Eroded left condyle"])],
        lambda msg: None)
    local = lambda o: str(o).split("#")[1]
    values = lambda node, p: sorted(o.toPython() for o in g.objects(node, p))
    of = lambda cls: list(g.subjects(RDF.type, cls))
    [residue], [socket], [lesion], [condyle] = (of(c) for c in (TF.RootResidue, TF.PostExtractionSocket, TF.PathologicalLesion,
                                                                  TF.MandibularCondyleFinding))
    assert local(g.value(residue, TF.aboutStructure)) == "tooth46" and local(g.value(socket, TF.aboutStructure)) == "tooth36"
    assert of(TF.ToothAbsence) == [] and len(values(socket, RDFS.comment)) == 2 and values(socket, TF.radiodensity) == ["radiolucent"]
    atrophies = sorted((local(g.value(a, TF.aboutStructure)), sorted(map(local, g.objects(a, TF.relatedTooth))), values(a, TF.severity),
                        values(a, TF.atrophyDimension), values(a, TF.cawoodHowellClass)) for a in of(TF.JawAtrophy))
    assert atrophies == [("jawboneLower", ["tooth36", "tooth37", "tooth38"], ["severe"], ["horizontal", "vertical"], [6]),
                         ("jawboneLower", ["tooth44", "tooth45"], [], [], []), ("jawboneUpper", [], ["severe"], [], []),
                         ("jawboneUpper", ["tooth14", "tooth15"], [], [], [])]
    assert not list(g.subjects(TF.probable, None))
    assert local(g.value(lesion, TF.aboutStructure)) == "jawboneLower" and list(g.objects(lesion, TF.relatedTooth)) == [N.tooth48]
    assert [values(lesion, p) for p in (TF.lesionKind, TF.lesionMorphology)] == [["residual cyst"], ["cortical erosion", "cortical thinning"]]
    assert values(condyle, TF.condyleAlteration) == ["cortical erosion"] and values(condyle, TF.lesionMorphology) == []
    assert merge.describe(g) == {}
    assert validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[0]


def test_development():
    """A tooth development pathology is one per tooth; the teeth it is impacted against ("supports") are related
    teeth, of its quadrant. Its attributes merge as any finding's, several orientations and bone losses each."""
    text = ("Teeth 38 and 48 in semi-osseous inclusion, mesiolinguoverted, impacting on the crowns of 37 and 47. "
            "Furcation involvement of 46. Severe periodontal pocket of 46. Diffuse periodontal disease.")
    g = to_graph("X001", [("X001/reports_en/a.txt", text)], [
        finding("ToothDevelopmentPathology", about=[38, 48], supports=[37, 47], jaw="lower",
                attributes=["impacted", "partial bony inclusion", "full bony inclusion", "mesioangular", "lingual", "granuloma"],
                quotes=["Teeth 38 and 48 in semi-osseous inclusion, mesiolinguoverted, impacting on the crowns of 37 and 47"]),
        finding("ToothDevelopmentPathology", about=[46], attributes=["furcation involvement"], quotes=["Furcation involvement of 46"]),
        finding("ToothDevelopmentPathology", about=[46], attributes=["vertical defect", "severe"], quotes=["Severe periodontal pocket of 46"]),
        finding("ToothDevelopmentPathology", supports=[37], quotes=["Furcation involvement of 46"]),  # no tooth of its own: dropped
        finding("ToothDevelopmentPathology", about=[16, 26], quotes=["Diffuse periodontal disease"])],  # teeth not named: dropped
        lambda msg: None)
    local = lambda o: str(o).split("#")[1]
    values = lambda node, p: sorted(o.toPython() for o in g.objects(node, p))
    found = {local(g.value(f, TF.aboutStructure)): f for f in g.subjects(RDF.type, TF.ToothDevelopmentPathology)}
    assert found.keys() == {"tooth38", "tooth48", "tooth46"}
    assert [local(o) for o in g.objects(found["tooth38"], TF.relatedTooth)] == ["tooth37"]
    assert [local(o) for o in g.objects(found["tooth48"], TF.relatedTooth)] == ["tooth47"]
    assert [values(found["tooth38"], p) for p in (TF.eruptionStatus, TF.boneInclusion, TF.toothOrientation, TF.lesionKind)] == [
        ["impacted"], ["partial"], ["lingual", "mesioangular"], []]
    assert values(found["tooth46"], TF.periodontalFeature) == ["furcation involvement", "vertical defect"]
    assert values(found["tooth46"], TF.severity) == ["severe"] and len(values(found["tooth46"], RDFS.comment)) == 2
    assert not list(g.subjects(TF.probable, None)) and merge.describe(g) == {}
    assert validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[0]
    assert all(report_parser.FREE_WORDS.search(p) for p in ("Impacted tooth 38.", "Mesioverted tooth 48.", "Pericoronitis of 38."))


def test_free():
    """--free asks only about the phrases that may name a BY_KEY finding, and keeps only those."""
    sentence = "Crown on 26, endodontic treatment of 26."
    found = {"reports": [{"file": "X001/reports_en/a.txt", "text": sentence, "sentences": [
        {"sentence": sentence, "findings": ["Crown on tooth 26.", "Endodontic treatment of tooth 26."]}]}]}
    asked = []
    report_parser.ask = lambda prompt, schema, system=None: (asked.append(prompt), ({"findings": [
        finding("Crown", about=[26]), finding("EndodonticTreatment", about=[26])]}, 1))[1]
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "X001.json").write_text(json.dumps(found))
        g, _ = report_parser.parse(Path(tmp) / "X001.json", free=True)
    assert len(asked) == 1 and "Endodontic treatment of tooth 26." in asked[0]
    assert not list(g.subjects(RDF.type, TF.Crown)) and len(list(g.subjects(RDF.type, TF.EndodonticTreatment))) == 1


def test_ask():
    """The system prompt is sent cached; an answer that did not end (a refusal, one cut off) is raised."""
    from contextlib import nullcontext
    from types import SimpleNamespace as NS
    sent, stop = [], ["end_turn"]
    reply = lambda **kw: sent.append(kw) or NS(stop_reason=stop[0], stop_details=None, usage=NS(output_tokens=5),
                                               content=[NS(type="text", text='{"ok": true}')])
    client = report_parser.client
    report_parser.client = lambda: NS(messages=NS(stream=lambda **kw: nullcontext(NS(get_final_message=lambda: reply(**kw)))))
    try:
        assert report_parser.ask("p", {}, "system") == ({"ok": True}, 5)
        assert sent[0]["system"] == [{"type": "text", "text": "system", "cache_control": {"type": "ephemeral"}}]
        stop[0] = "refusal"
        try:
            report_parser.ask("p", {})
            assert False, "a refusal is raised"
        except RuntimeError:
            pass
    finally:
        report_parser.client = client


if __name__ == "__main__":
    test_ask()
    test_jaw_findings()
    test_development()
    test_free()
    test_attributes()
    test_by_key()
    test_probable()
    test_report_parser()
    test_parse()
    print("ok")
