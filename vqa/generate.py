#!/usr/bin/env python3
"""Step 3 of question generation: questions of one or more cases, from the approved schemas.

    python vqa/generate.py CASE.ttl [CASE.ttl ...] [--out questions.jsonl] [--ontology ONTOLOGY.ttl]
                           [--shapes SHAPES.ttl] [--show N]

Each CASE.ttl is one case's graph, e.g. data/ttl_report/F002.ttl (mask and reports, merged). For every approved
schema of vqa/templates/schemas.yaml (python vqa/catalog_to_yaml.py), the function registered here under its id
enumerates the parameters, builds the programs (vqa/program.py), runs them and keeps a question only when its
answer is determined (three-valued facts). Then, for every question:
  D4  a question with evidence that SHACL flags (warning, violation) is dropped, and so is one resting on a probable
      finding; a case with a violation gives no questions
  D3  the record lists its evidence: each finding, its class, sources and evidence level, its box
The output is candidates: balancing and the split into train/test come after, over all the cases.

Closed-world schemas (a "no", a full list or a count over findings, decision D2): the mask and the reports together
are complete for the classes both annotate (JOINT: crown, bridge, implant), in a scanned region with no SHACL
warning (Ctx.is_complete). Classes from one source only give "yes" answers, and no lists or counts.
"""
import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from multiprocessing import Pool
from pathlib import Path

import yaml
from rdflib import OWL, RDF, RDFS, Literal, URIRef

from derived import ARCH, VQA, derive
from load import ONTOLOGY, SHAPES, TF, load_case
from program import compile_program, k_and, k_nor, k_or, k_xor, render, run

HERE = Path(__file__).resolve().parent
MASK_CLASSES = {TF.Implant, TF.Crown, TF.Bridge}  # finding classes of the mask (parser/mask_parser.py RESTORATIONS)
REPORT_CLASSES = {TF.ToothAbsence, TF.Crown, TF.Bridge, TF.PostAndCore, TF.RemovableProsthesis,  # report_parser.TYPES
                  TF.OrthodonticAppliance, TF.Implant, TF.Filling, TF.EndodonticTreatment, TF.Caries,
                  TF.PeriapicalLesion, TF.SinusPathology, TF.HealingAbutment, TF.RootResidue}
# not here: canal, condyle and tooth development findings, which describe a structure (not objects there or not);
# post-extraction sockets, a kind of absence; jaw atrophies and pathological lesions (presence not decided)
JOINT = MASK_CLASSES & REPORT_CLASSES  # closed world together: crown, bridge, implant (D2, decided 2026-10-27)
REPORT_ONLY = REPORT_CLASSES - MASK_CLASSES - {TF.ToothAbsence}  # closed world for presence only (D2, 2026-10-27)
FIXED = (":Crown", ":Bridge", ":Implant")  # the restorations of JOINT, as a program's class choice
TOOTH_FINDINGS = [TF.Filling, TF.EndodonticTreatment, TF.Caries, TF.PeriapicalLesion]  # about one tooth, reports
QUALITY = {"adequate": "filled to the apex", "underfilled": "filled short of the apex",
           "overfilled": "filled beyond the apex"}  # :treatmentQuality of an endodontic treatment
POSITION = {"lingual": "on the lingual side", "central": "in the centre", "buccal": "on the buccal side"}  # :canalPosition
# (S14.2); S14.1 asks the five values of the reports, in order from the tongue to the cheek (ordinal)
POSITION5 = ["lingual", "centrolingual", "central", "centrobuccal", "buccal"]
DEPTH = {"superficial": "close to the alveolar crest", "apical": "deep, below the root apices"}  # :canalDepth
DENSITY = ["radiolucent", "radiopaque", "mixed"]  # :radiodensity
# Choice questions are asked in open form (user, 2026-10-30): the text names no options, the record keeps them in
# "options" (for a multiple-choice evaluation) and the answer is one of them. Comparisons still name the two things
# they compare. Rare: kept as rare cases however few (user, 2026-10-30); records carry "rare": true.
RARE = {"S13.9", "S13.10", "S14.6", "S15.4", "S15.5", "S16.5"}
# choice questions whose options have an order, scored also by steps along it (user, 2026-11-03: ordinal merged into
# choice); the options are listed in that order
ORDERED = {"S13.10", "S14.1", "S16.1", "S16.5"}
# list answer types (D18, user 2026-11-05), each a sorted list, possibly empty:
#   fdi_set         [fdi, ...]                             teeth
#   fdi_span_set    [[fdi, fdi], ...]                      S9.2: edentulous spans, first and last missing tooth
#   fdi_choice_set  [[fdi, [choice, ...]], ...]            S8.6: a replaced tooth and the set of what replaces it,
#                                                          from the question's options (a choice_set)
LIST_TYPES = ("fdi_set", "fdi_span_set", "fdi_choice_set")
STRUCTURE_OPTIONS = ["mandible", "maxilla", "left alveolar canal", "right alveolar canal", "left incisive canal",
                     "right incisive canal", "lingual canal", "left maxillary sinus", "right maxillary sinus"]  # S4.2
RELATION_MM, APART_MM = 1.0, 2.0  # tooth-canal distance: in close relationship (the reports' "contact" and "close",
# median 0.42 and 0.52 mm over 72 and 318 statements) / not (their "no contact", median 2.98 mm over 29); in between
# not asked (user, 2026-10-30)
CLOSER_MM = 1.0  # S14.7: two teeth's distances to the canal must differ by this much
ORIENTATION = {"vertical": "upright", "mesioangular": "tilted mesially", "distoangular": "tilted distally",
               "horizontal": "horizontal", "inverted": "inverted"}  # :toothOrientation along the arch (Winter)
SEVERITY = ["mild", "moderate", "severe"]  # ordinal
CAWOOD = ["class I", "class II", "class III", "class IV", "class V", "class VI"]  # Cawood-Howell, ordinal
MARGIN = {"volume": 0.15, "ratio": 0.15, "mm": 3.0}  # S2-5, open: provisional values, to be decided
REGIONS = {"quadrant1": "upper right quadrant", "quadrant2": "upper left quadrant", "quadrant3": "lower left quadrant",
           "quadrant4": "lower right quadrant", "jawUpper": "upper jaw", "jawLower": "lower jaw"}
QUADRANTS, JAWS = list(REGIONS)[:4], list(REGIONS)[4:]
TOOTH_TYPES = ["incisor", "canine", "premolar", "molar", "third molar"]
FINDING_CLASSES = [TF.Restoration, TF.ProstheticDevice, TF.Crown, TF.Bridge, TF.Implant, TF.PostAndCore,
                   TF.RemovableProsthesis, TF.Filling, TF.EndodonticTreatment, TF.OrthodonticAppliance]  # those the
# ontology declares are used (Ctx.finding_classes)
STRUCTURES = [TF.AlveolarCanal, TF.IncisiveCanal, TF.LingualCanal, TF.MaxillarySinus, TF.Jawbone]
RELATIONS = {"mesial": "the tooth mesial to tooth {fdi}", "distal": "the tooth distal to tooth {fdi}",
             "antagonist": "the opposing tooth of tooth {fdi}", "contralateral": "the contralateral tooth of tooth {fdi}"}
ROLES = {"at": "is at", "supportedBy": "is supported by", "replaces": "replaces"}  # finding described by a tooth


class Text(str):
    """A question's text that remembers the template and slot values it was made from, so the rephrasing step can
    put the same values in another wording. Records keep them as "frame" and "slots"."""

    def __new__(cls, frame, **slots):
        t = super().__new__(cls, frame.format(**slots))
        t.frame, t.slots = frame, slots
        return t


def T(frame, **slots):
    return Text(frame, **slots)


@dataclass
class Q:
    schema: str
    question: str
    answer: object
    programs: list
    op: str  # what the schema does with the rows of its programs
    evidence: list  # nodes the answer rests on
    params: dict = field(default_factory=dict)
    options: list = None  # choice questions
    box: list = None  # identify questions: the box given with the question
    findings: list = None  # free-text questions (freetext.py): the facts the answer states
    empty: bool = False  # free-text question about a district with no finding (one sentence says so)


class Ctx:
    """A derived case with the lookups the schemas share."""

    def __init__(self, case):
        self.case, self.g = case, case.graph
        g = self.g
        self.teeth = {int(f): t for t, f in g.query("SELECT ?t ?f WHERE { ?t a :Tooth ; :hasPosition/:fdiNumber ?f }",
                                                     initNs={"": TF})}
        self.status = {f: str(g.value(t, VQA.status)) for f, t in self.teeth.items()}
        self.base = str(next(iter(self.teeth.values()))).rsplit("#", 1)[0] + "#"
        self.mask = next(g.subjects(RDF.type, TF.SegmentationMask), None)
        self.reports = len(set(g.subjects(RDF.type, TF.TextReport)))
        self.finding_classes = [c for c in FINDING_CLASSES if (c, RDF.type, OWL.Class) in g]

    def run(self, program):
        return run(self.case, program)

    def region(self, name):
        return URIRef(self.base + name)

    def slots(self, name):
        return [f for f in self.teeth if self.g.value(self.teeth[f], VQA.inRegion) is not None
                and (self.teeth[f], VQA.inRegion, self.region(name)) in self.g]

    def charted(self, name):
        return self.g.value(self.region(name), VQA.charted) == Literal(True)

    def label(self, cls):
        return str(self.g.value(cls, RDFS.label) or cls.split("#")[-1])

    def cls(self, node):
        """The most specific class of a node, when it has one."""
        c = self.case.most_specific(node)
        return next(iter(c)) if len(c) == 1 else None

    def leaves(self, top=TF.Restoration):
        g = self.g
        sub = {c for c in g.subjects(RDFS.subClassOf, top) if c.startswith(TF)} | {top}
        return sorted(c for c in sub if c != top and not any(d != c for d in g.subjects(RDFS.subClassOf, c)))

    def siblings(self, cls):
        """Leaf classes of the restoration hierarchy that a finding of class cls cannot also be, nearest first."""
        parent = self.g.value(cls, RDFS.subClassOf)
        same = [c for c in self.leaves(parent) if c != cls] if parent else []
        return same + [c for c in self.leaves() if c != cls and c not in same]

    def classes(self, cls):
        """Leaf classes of cls (a class, a prefixed name or a tuple of them)."""
        out = []
        for c in cls if isinstance(cls, tuple) else (cls,):
            c = TF[c[1:]] if isinstance(c, str) and c.startswith(":") else c
            out += self.leaves(c) or [c]
        return out

    def is_complete(self, cls, region):
        """Closed world for lists, counts and "no" over findings (D2, decided 2026-10-27): the mask and the reports
        together are complete for the classes both annotate (JOINT), in a region the scan covers (its jawbone is
        segmented) and where SHACL warns about nothing. Every leaf class under cls must be in JOINT, and the case
        must have both a mask and a report."""
        if not all(l in JOINT for l in self.classes(cls)) or self.mask is None or self.reports == 0:
            return False
        return self.scanned(region) and not self.warnings(region)

    def absent_known(self, cls, region):
        """Closed world for presence only ("is there a <cls>?" may be answered "no", D2, 2026-10-27): as
        is_complete for JOINT classes; the reports alone are taken as complete for the presence of the classes only
        they give (they describe the same CBCT), but not for counts or lists. The case needs a report, a mask when
        a JOINT class is involved, a scanned region and no SHACL warning in it."""
        leaves = self.classes(cls)
        if not all(l in JOINT | REPORT_ONLY for l in leaves) or self.reports == 0:
            return False
        if any(l in JOINT for l in leaves) and self.mask is None:
            return False
        return self.scanned(region) and not self.warnings(region)

    def scanned(self, region):
        """The region is in the scan: its jawbone is segmented; in a case without a mask (the A series) both jaws
        are (their field of view always holds both, user 2026-10-31)."""
        if self.mask is None:
            return True
        jaw = "upper" if region in ("quadrant1", "quadrant2", "jawUpper") else "lower"
        return bool(self.run([("select", ":Jawbone"), ("filter", "jaw", jaw), ("query", "box")]))

    def warnings(self, region):
        """Nodes in a region that SHACL warns about: its teeth, and the findings and segments about them."""
        g, out = self.g, []
        for f in self.slots(region):
            t = self.teeth[f]
            out += [n for n in [t, *g.subjects(TF.aboutStructure, t)] if self.case.flagged(n)]
        return sorted(set(out))

    def restorations(self):
        return sorted(set(self.g.subjects(RDF.type, TF.Restoration)))

    def fdis(self, node, p):
        return sorted(int(self.g.value(self.g.value(t, TF.hasPosition), TF.fdiNumber))
                      for t in self.g.objects(node, p) if (t, RDF.type, TF.Tooth) in self.g)

    def describe(self, f, cls):
        """A description of finding f that picks it out among the findings of class cls by one of its teeth:
        (filter step, text), e.g. (("filter", "replaces", 46), "replacing tooth 46"), or None."""
        for attr, prop, text in (("replaces", TF.replacesTooth, "replacing"), ("supportedBy", TF.supportTooth,
                                 "supported by"), ("at", TF.aboutStructure, "at")):
            for fdi in self.fdis(f, prop):
                if {r["x0"] for r in self.run([("select", cls), ("filter", attr, fdi)])} == {f}:
                    return ("filter", attr, fdi), f"{text} tooth {fdi}"
        return None

    def rng(self, *key):
        return random.Random("-".join(map(str, (self.case.name,) + key)))


SCHEMAS = {}


def an(word):
    return ("an " if word[0] in "aeiou" else "a ") + word


def plural(word):
    return {"post and core": "posts and cores", "removable prosthesis": "removable prostheses"}.get(word, word + "s")


def schema(sid):
    def register(fn):
        SCHEMAS[sid] = fn
        return fn
    return register


def P_status(fdi):
    return [("select", ":Tooth"), ("filter", "fdi", fdi), ("query", "status")]


def status_of(c, fdi):
    rows = c.run(P_status(fdi))
    return str(rows[0]["status"]) if len(rows) == 1 else "unknown"


def present(c, fdi):
    """Three-valued: tooth fdi is present."""
    return {"present": True, "absent": False}.get(status_of(c, fdi))


# ---- F1 tooth presence and absence ----------------------------------------------------------------------------

@schema("S1.1")
def s1_1(c):
    for fdi in sorted(c.teeth):
        v = present(c, fdi)
        if v is None:
            continue
        for pol in ("present", "missing"):
            yield Q("S1.1", T('Is tooth {fdi} {polarity}?', fdi=fdi, polarity=pol), "yes" if v == (pol == "present") else "no", [P_status(fdi)],
                    f"status == {'present' if pol == 'present' else 'absent'}", [c.teeth[fdi]],
                    {"fdi": fdi, "polarity": pol})


def P_region(region, status=None, extra=()):
    p = [("select", ":Tooth"), ("filter", "region", region), *extra]
    return p + ([("filter", "status", status), ("query", "fdi")] if status else [("query", "fdi"), ("query", "status")])


@schema("S1.2")
def s1_2(c):
    for r in REGIONS:
        if not c.charted(r):
            continue
        for pol, st in (("present", "present"), ("missing", "absent")):
            p = P_region(c.region(r), st)
            rows = c.run(p)
            yield Q("S1.2", T('Which teeth are {polarity} in the {region}?', polarity=pol, region=REGIONS[r]), sorted(int(x["fdi"]) for x in rows), [p],
                    "set(fdi)", [c.teeth[f] for f in c.slots(r)], {"region": r, "polarity": pol})


@schema("S1.3")
def s1_3(c):
    for q in s1_2(c):
        yield Q("S1.3", T(q.question.frame.replace("Which teeth are", "How many teeth are"), **q.question.slots), len(q.answer), q.programs,
                "count", q.evidence, q.params)


@schema("S1.4")
def s1_4(c):
    ops = {"AND": (k_and, "Are both teeth {a} and {b} present?"),
           "OR": (k_or, "Is at least one of teeth {a} and {b} present?"),
           "XOR": (k_xor, "Is exactly one of teeth {a} and {b} present?"),
           "NOR": (k_nor, "Are teeth {a} and {b} both missing?")}
    for q in QUADRANTS:
        for a, b in combinations(sorted(f for f in c.teeth if f // 10 == int(q[-1])), 2):
            va, vb = present(c, a), present(c, b)
            for op, (fn, text) in ops.items():
                v = fn(va, vb)
                if v is None:
                    continue
                known = [c.teeth[f] for f, x in ((a, va), (b, vb)) if x is not None]
                yield Q("S1.4", T(text.replace("{a}", "{fdi1}").replace("{b}", "{fdi2}"), fdi1=a, fdi2=b), "yes" if v else "no", [P_status(a), P_status(b)],
                        f"{op.lower()}(status(a) == present, status(b) == present)  # Kleene", known,
                        {"fdi1": a, "fdi2": b, "op": op})


@schema("S1.5")
def s1_5(c):
    pairs = list(combinations(QUADRANTS, 2)) + [tuple(JAWS)]
    for r1, r2 in pairs:
        if not (c.charted(r1) and c.charted(r2)):
            continue
        for pol, st in (("present", "present"), ("missing", "absent")):
            p1, p2 = P_region(c.region(r1), st), P_region(c.region(r2), st)
            n1, n2 = len(c.run(p1)), len(c.run(p2))
            opts = [f"the {REGIONS[r1]}", f"the {REGIONS[r2]}", "the same number"]
            ans = opts[0] if n1 > n2 else opts[1] if n2 > n1 else opts[2]
            yield Q("S1.5", T('Are more teeth {polarity} in the {region1} or in the {region2}, or the same number?', polarity=pol, region1=REGIONS[r1], region2=REGIONS[r2]),
                    ans, [p1, p2], "compare(count, count)", [c.teeth[f] for f in c.slots(r1) + c.slots(r2)],
                    {"region1": r1, "region2": r2, "polarity": pol}, options=opts)


@schema("S1.6")
def s1_6(c):
    for j in JAWS:
        p = P_region(c.region(j))
        st = {int(r["fdi"]): str(r["status"]) for r in c.run(p)}
        if any(s == "present" for s in st.values()):
            ev, ans = [c.teeth[min(f for f, s in st.items() if s == "present")]], "no"
        elif st and all(s == "absent" for s in st.values()):
            ev, ans = [c.teeth[f] for f in st], "yes"
        else:
            continue
        yield Q("S1.6", T('Is the {region} edentulous?', region=REGIONS[j]), ans, [p], "all(status == absent)", ev, {"jaw": j})


# ---- F2 tooth type ---------------------------------------------------------------------------------------------

def type_filter(k):
    return ("filter", "thirdMolar", True) if k == "third molar" else ("filter", "toothType", k)


@schema("S2.1")
def s2_1(c):
    for r in REGIONS:
        for k in TOOTH_TYPES:
            p = P_region(c.region(r), extra=[type_filter(k)])
            st = {int(x["fdi"]): str(x["status"]) for x in c.run(p)}
            if st and all(s != "unknown" for s in st.values()):
                yield Q("S2.1", T('How many {tooth_types} are present in the {region}?', tooth_types=k + "s", region=REGIONS[r]),
                        sum(s == "present" for s in st.values()), [p], "count(status == present)",
                        [c.teeth[f] for f in st], {"region": r, "toothType": k})


@schema("S2.2")
def s2_2(c):
    for r in REGIONS:
        for k in TOOTH_TYPES:
            p = P_region(c.region(r), extra=[type_filter(k)])
            st = {int(x["fdi"]): str(x["status"]) for x in c.run(p)}
            yes = [f for f, s in st.items() if s == "present"]
            if yes:
                ev, ans = [c.teeth[min(yes)]], "yes"
            elif st and all(s == "absent" for s in st.values()):
                ev, ans = [c.teeth[f] for f in st], "no"
            else:
                continue
            yield Q("S2.2", T('Are there any {tooth_types} in the {region}?', tooth_types=k + "s", region=REGIONS[r]), ans, [p], "exist(status == present)", ev,
                    {"region": r, "toothType": k})


def boxes(c, cls):
    """(node, box) of the nodes of cls that have one box (their own, or their segment's)."""
    per = defaultdict(set)
    for r in c.run([("select", cls), ("query", "box")]):
        per[r["x0"]].add(str(r["box"]))
    for n in sorted(per):
        if len(per[n]) == 1:
            yield n, next(iter(per[n]))


def box_list(b):
    return [int(x) for x in str(b).split()]


@schema("S2.3")
def s2_3(c):
    for t, b in boxes(c, ":Tooth"):
        if c.status.get(int(c.g.value(c.g.value(t, TF.hasPosition), TF.fdiNumber))) != "present":
            continue
        p = [("select", ":Tooth"), ("filter", "box", Literal(b)), ("query", "toothType")]
        rows = c.run(p)
        if len(rows) == 1:
            yield Q("S2.3", T("What type of tooth is in the box?"), str(rows[0]["toothType"]), [p], "unique query",
                    [t], box=box_list(b), options=TOOTH_TYPES[:4])


# ---- F3 pulp ---------------------------------------------------------------------------------------------------

@schema("S3.1")
def s3_1(c):
    for pulp, b in boxes(c, ":Pulp"):
        fdi = int(c.g.value(c.g.value(pulp, TF.hasPosition), TF.fdiNumber))
        p = [("select", ":Pulp"), ("filter", "fdi", fdi), ("query", "box")]
        rows = c.run(p)
        if len(rows) == 1:
            yield Q("S3.1", T('Locate the pulp of tooth {fdi}.', fdi=fdi), box_list(rows[0]["box"]), [p], "unique box", [pulp],
                    {"fdi": fdi})


@schema("S3.2")
def s3_2(c):
    for pulp, b in boxes(c, ":Pulp"):
        p = [("select", ":Pulp"), ("filter", "box", Literal(b)), ("query", "fdi")]
        rows = c.run(p)
        if len(rows) == 1:
            yield Q("S3.2", T("Which tooth does the pulp in the box belong to?"), int(rows[0]["fdi"]), [p],
                    "unique query", [pulp], box=box_list(b))


def ratio_pairs(c):
    """Contralateral pairs: teeth of one type, so that which is larger is not knowledge of anatomy (an upper
    central incisor is larger than its lower antagonist in every mouth)."""
    pairs = set()
    for rel in (VQA.contralateral,):
        for a, b in c.g.subject_objects(rel):
            fa, fb = (int(c.g.value(c.g.value(t, TF.hasPosition), TF.fdiNumber)) for t in (a, b))
            if fa < fb:
                pairs.add((fa, fb))
    yield from sorted(pairs)  # the graph's order changes from run to run, and with it the question ids


@schema("S3.3")
def s3_3(c):
    for a, b in ratio_pairs(c):
        pa, pb = ([("select", ":Tooth"), ("filter", "fdi", f), ("query", "pulpToothRatio")] for f in (a, b))
        ra, rb = c.run(pa), c.run(pb)
        if len(ra) != 1 or len(rb) != 1:
            continue
        va, vb = float(ra[0]["pulpToothRatio"]), float(rb[0]["pulpToothRatio"])
        if abs(va - vb) <= MARGIN["ratio"] * max(va, vb):
            continue
        yield Q("S3.3", T('Which tooth has the larger pulp relative to its size, {tooth1} or {tooth2}?', tooth1=a, tooth2=b),
                f"tooth {a}" if va > vb else f"tooth {b}", [pa, pb], f"compare(a, b, margin={MARGIN['ratio']})",
                [c.teeth[a], c.teeth[b]], {"fdi1": a, "fdi2": b}, options=[f"tooth {a}", f"tooth {b}"])


# ---- F4 other anatomical structures ----------------------------------------------------------------------------

def structure_name(c, node):
    """Name of a structure: 'left alveolar canal', 'mandible'..."""
    cls, pos = c.cls(node), c.g.value(node, TF.hasPosition)
    side, jaw = str(c.g.value(pos, TF.side) or ""), str(c.g.value(pos, TF.jaw) or "")
    if cls == TF.Jawbone:
        return {"upper": "maxilla", "lower": "mandible"}[jaw]
    return (f"{side} " if side in ("left", "right") else "") + c.label(cls)


def structure_filter(c, node):
    """The filter that picks a structure among those of its class: side, or jaw for a jawbone."""
    pos = c.g.value(node, TF.hasPosition)
    side = c.g.value(pos, TF.side)
    return ("filter", "side", side) if side is not None and str(side) != "midline" else \
        ("filter", "jaw", c.g.value(pos, TF.jaw))


@schema("S4.1")
def s4_1(c):
    for cls in STRUCTURES:
        for node, b in boxes(c, cls):
            p = [("select", cls), structure_filter(c, node), ("query", "box")]
            rows = c.run(p)
            if len(rows) == 1:
                yield Q("S4.1", T('Locate the {structure}.', structure=structure_name(c, node)), box_list(rows[0]["box"]), [p], "unique box",
                        [node], {"structClass": c.label(cls), "side": str(p[1][2])})


@schema("S4.2")
def s4_2(c):
    for cls in STRUCTURES:
        for node, b in boxes(c, cls):
            p = [("select", ":AnatomicalStructure"), ("filter", "box", Literal(b)), ("query", "class")]
            rows = c.run(p)
            if len(rows) == 1:
                yield Q("S4.2", T("Which anatomical structure is in the box?"), structure_name(c, node), [p],
                        "unique query(class, side)", [node], box=box_list(b), options=STRUCTURE_OPTIONS)


@schema("S4.3")
def s4_3(c):
    for cls in (TF.AlveolarCanal, TF.IncisiveCanal, TF.MaxillarySinus):
        ps = {s: [("select", cls), ("filter", "side", s), ("query", "volume")] for s in ("left", "right")}
        rows = {s: c.run(p) for s, p in ps.items()}
        if any(len(r) != 1 for r in rows.values()):
            continue
        vl, vr = (float(rows[s][0]["volume"]) for s in ("left", "right"))
        if abs(vl - vr) <= MARGIN["volume"] * max(vl, vr):
            continue
        name = c.label(cls)
        yield Q("S4.3", T('Which is larger, the left or the right {structure}?', structure=name), "left" if vl > vr else "right",
                list(ps.values()), f"compare(volume, margin={MARGIN['volume']})",
                [rows["left"][0]["x0"], rows["right"][0]["x0"]], {"pairClass": name}, options=["left", "right"])


# ---- F5 restoration presence and type --------------------------------------------------------------------------

def in_region(cls, region):
    return [("select", cls), ("relate", ":aboutStructure"), ("filter", "region", region)]


def usable(c, f):
    return not c.case.flagged(f) and not c.case.provenance(f)["probable"]


@schema("S5.1")
def s5_1(c):
    for cls in c.finding_classes:
        for r in REGIONS:
            p = in_region(cls, c.region(r))
            found = sorted({x["x0"] for x in c.run(p)})
            ok = [f for f in found if usable(c, f)]
            if ok:
                ans, ev = "yes", ok[:1]
            elif not found and c.absent_known(cls, r):
                ans, ev = "no", [c.teeth[f] for f in c.slots(r)]
            else:
                continue
            yield Q("S5.1", T('Is there any {finding} in the {region}?', finding=c.label(cls), region=REGIONS[r]), ans, [p],
                    "exist" + ("" if ans == "yes" else "  # D2: closed world for presence"), ev,
                    {"findingClass": c.label(cls), "region": r})


def fixed_at(c, attr="at"):
    """(fdi, finding, class, program): the one crown, bridge or implant at each tooth (attr: at, supportedBy,
    replaces), where the quadrant is closed world for them, so that it is really the only one."""
    for fdi in sorted(c.teeth):
        p = [("select", FIXED), ("filter", attr, fdi), ("query", "class")]
        rows = c.run(p)
        if len(rows) == 1 and c.is_complete(FIXED, f"quadrant{fdi // 10}"):
            yield fdi, rows[0]["x0"], URIRef(rows[0]["class"]), p


def fixed_labels(c):
    return [c.label(TF[x[1:]]) for x in FIXED]


@schema("S5.2")
def s5_2(c):
    for fdi, f, cls, p in fixed_at(c):
        yield Q("S5.2", T('Which fixed restoration is at tooth {fdi}?', fdi=fdi), c.label(cls), [p],
                "unique query(class)  # D2: mask + reports complete", [f], {"fdi": fdi}, options=fixed_labels(c))


@schema("S5.3")
def s5_3(c):
    for fdi, f, cls, p in fixed_at(c):
        for d in [x for x in fixed_labels(c) if x != c.label(cls)]:
            opts = [c.label(cls), d]
            c.rng("S5.3", fdi, d).shuffle(opts)
            yield Q("S5.3", T('Is the fixed restoration at tooth {fdi} {a_option1} or {a_option2}?', fdi=fdi, a_option1=an(opts[0]), a_option2=an(opts[1])), c.label(cls),
                    [p], "unique query(class)  # D2: mask + reports complete", [f], {"fdi": fdi, "distractor": d},
                    options=opts)


@schema("S5.4")
def s5_4(c):
    """Exclusive: yes for the class of the restoration, no for another fixed class. By a tooth (closed-world
    quadrant) or by its box (one object of the mask)."""
    def pair(key, cls):
        others = [x for x in fixed_labels(c) if x != c.label(cls)]
        return [(c.label(cls), "yes"), (others[c.rng("S5.4", *key).randrange(len(others))], "no")]
    for role, text in ROLES.items():
        for fdi, f, cls, p in fixed_at(c, role):
            for asked, ans in pair((role, fdi), cls):
                yield Q("S5.4", T('Is the fixed restoration that {role} tooth {fdi} {a_class}?', role=text, fdi=fdi, a_class=an(asked)), ans, [p],
                        f"unique query(class) == {asked}  # exclusive", [f], {"fdi": fdi, "role": role, "class": asked})
    for f, b in boxes(c, FIXED):
        p = [("select", FIXED), ("filter", "box", Literal(b)), ("query", "class")]
        rows = c.run(p)
        if len(rows) == 1:
            for asked, ans in pair((b,), URIRef(rows[0]["class"])):
                yield Q("S5.4", T('Is the restoration in the box {a_class}?', a_class=an(asked)), ans, [p],
                        f"unique query(class) == {asked}  # exclusive", [f], {"class": asked}, box=box_list(b))


# ---- F6 restoration localisation -------------------------------------------------------------------------------

def described(c, cls):
    """(finding, description step, text) of the findings of cls that a question can name without saying where they
    are: by their box (mask findings), or as 'the <class>' when it is the only one in the mouth and the mouth is
    complete for cls (D2)."""
    for f, b in boxes(c, cls):
        if c.cls(f) == cls:
            yield f, ("filter", "box", Literal(b)), "in the box", box_list(b)
    rows = {r["x0"] for r in c.run([("select", cls)])}
    if len(rows) == 1 and all(c.is_complete(cls, j) for j in JAWS):
        yield next(iter(rows)), None, "", None


@schema("S6.1")
def s6_1(c):
    verbs = {":aboutStructure": "Which teeth is the {c} {d} on?", ":replacesTooth": "Which teeth does the {c} {d} replace?",
             ":supportTooth": "Which teeth support the {c} {d}?"}
    for cls in c.finding_classes[2:]:
        for f, step, d, b in described(c, cls):
            for role, text in verbs.items():
                if role == ":aboutStructure" and any(c.g.objects(f, p) for p in (TF.replacesTooth, TF.supportTooth)):
                    continue  # on: only for findings that sit on their teeth
                p = [("select", cls)] + ([step] if step else []) + [("relate", role), ("query", "fdi")]
                rows = c.run(p)
                if rows and len({r["x0"] for r in rows}) == 1:
                    yield Q("S6.1", T(text.replace("{c}", "{finding}").replace("{d}", "{description}" if d else "").replace("  ", " ")
                              .replace(" ?", "?"), finding=c.label(cls), **({"description": d} if d else {})),
                            sorted(int(r["fdi"]) for r in rows), [p], "unique query(fdi)", [f],
                            {"findingClass": c.label(cls), "role": role}, box=b)


REGION_KINDS = {"jaw": ["upper", "lower"], "side": ["left", "right"],
                "quadrant": ["upper right", "upper left", "lower left", "lower right"]}


@schema("S6.2")
def s6_2(c):
    for cls in c.finding_classes[2:]:
        for f, step, d, b in described(c, cls):
            for kind, opts in REGION_KINDS.items():
                attr = "quadrant" if kind == "quadrant" else kind
                p = [("select", cls)] + ([step] if step else []) + [("relate", ":aboutStructure"),
                                                                     ("filter", "a", ":Tooth"), ("query", attr)]
                vals = {str(r[attr]) for r in c.run(p)}
                if len(vals) != 1 or len({r["x0"] for r in c.run(p)}) != 1:
                    continue
                v = next(iter(vals))
                ans = opts[int(v) - 1] if kind == "quadrant" else v
                yield Q("S6.2", T(f"{'On' if kind == 'side' else 'In'} which {kind} is the {{finding}}" + (" {description}" if d else "") + "?",
                          finding=c.label(cls), **({"description": d} if d else {})),
                        ans if kind != "jaw" else f"{ans} jaw", [p], f"unique query({attr})", [f],
                        {"findingClass": c.label(cls), "regionKind": kind}, box=b,
                        options=[o + " jaw" if kind == "jaw" else o for o in opts])


@schema("S6.3")
def s6_3(c):
    for cls in c.finding_classes:
        for r in REGIONS:
            if not c.is_complete(cls, r):
                continue
            p = in_region(cls, c.region(r)) + [("query", "fdi")]
            rows = c.run(p)
            yield Q("S6.3", T('Which teeth have {a_finding} in the {region}?', a_finding=an(c.label(cls)), region=REGIONS[r]),
                    sorted({int(x["fdi"]) for x in rows}), [p], "set(fdi)  # D2: mask + reports complete",
                    sorted({x["x0"] for x in rows}) or [c.teeth[f] for f in c.slots(r)],
                    {"findingClass": c.label(cls), "region": r})


@schema("S6.4")
def s6_4(c):
    names = [REGIONS[q] for q in QUADRANTS]
    for cls in c.finding_classes[2:]:
        for f, step, d, b in described(c, cls):
            p = [("select", cls)] + ([step] if step else []) + [("relate", ":aboutStructure"), ("filter", "a", ":Tooth"),
                                                                 ("query", "quadrant")]
            vals = {int(r["quadrant"]) for r in c.run(p)}
            if len(vals) != 1:
                continue
            q = next(iter(vals))
            for i, name in enumerate(names, 1):
                yield Q("S6.4", T("Is the {finding}" + (" {description}" if d else "") + " in the {region}?", finding=c.label(cls), region=name,
                          **({"description": d} if d else {})),
                        "yes" if i == q else "no", [p], f"unique query(quadrant) == {i}  # exclusive", [f],
                        {"findingClass": c.label(cls), "quadrant": i}, box=b)


# ---- F7 counting -----------------------------------------------------------------------------------------------

@schema("S7.1")
def s7_1(c):
    for cls in c.finding_classes:
        for r in REGIONS:
            if not c.is_complete(cls, r):
                continue
            p = in_region(cls, c.region(r))
            found = sorted({x["x0"] for x in c.run(p)})
            yield Q("S7.1", T('How many {findings} are in the {region}?', findings=plural(c.label(cls)), region=REGIONS[r]), len(found), [p],
                    "count(x0)  # D2: mask + reports complete", found or [c.teeth[f] for f in c.slots(r)],
                    {"findingClass": c.label(cls), "region": r})


# ---- F8 roles and multi-hop relations ---------------------------------------------------------------------------

def bridges(c, anchor):
    """(bridge, anchor fdi, description step) of the bridges that one tooth in role anchor picks out."""
    for b in sorted(set(c.g.subjects(RDF.type, TF.Bridge))):
        d = None
        for fdi in c.fdis(b, {"replaces": TF.replacesTooth, "supportedBy": TF.supportTooth}[anchor]):
            if {r["x0"] for r in c.run([("select", ":Bridge"), ("filter", anchor, fdi)])} == {b}:
                d = fdi
                break
        if d is not None:
            yield b, d, ("filter", anchor, d)


@schema("S8.1")
def s8_1(c):
    for b, fdi, step in bridges(c, "replaces"):
        p = [("select", ":Bridge"), step, ("relate", ":supportTooth"), ("query", "fdi")]
        rows = c.run(p)
        if rows:
            yield Q("S8.1", T('Which teeth support the bridge replacing tooth {fdi}?', fdi=fdi), sorted(int(r["fdi"]) for r in rows),
                    [p], "unique query(fdi)", [b], {"fdi": fdi})


@schema("S8.2")
def s8_2(c):
    for b, fdi, step in bridges(c, "supportedBy"):
        p = [("select", ":Bridge"), step, ("relate", ":replacesTooth"), ("query", "fdi")]
        rows = c.run(p)
        if rows:
            yield Q("S8.2", T('How many teeth does the bridge supported by tooth {fdi} replace?', fdi=fdi), len(rows), [p],
                    "unique count", [b], {"fdi": fdi})


@schema("S8.3")
def s8_3(c):
    for b, fdi, step in bridges(c, "supportedBy"):
        p = [("select", ":Bridge"), step, ("query", "cantilever")]
        rows = c.run(p)
        if len(rows) == 1:
            yield Q("S8.3", T('Is the bridge supported by tooth {fdi} a cantilever bridge?', fdi=fdi),
                    "yes" if rows[0]["cantilever"].toPython() else "no", [p], "unique query(cantilever)", [b],
                    {"fdi": fdi})


def crowns(c):
    """(fdi, crown, program, on implant): the one crown at each tooth, and what it sits on: True on an implant,
    False on a present natural tooth, None when unknown."""
    for fdi in sorted(c.teeth):
        p = [("select", ":Crown"), ("filter", "at", fdi), ("query", "onImplant")]
        rows = c.run(p)
        if len(rows) != 1:
            continue
        f, imp = rows[0]["x0"], rows[0]["onImplant"].toPython()
        natural = fdi in c.fdis(f, TF.aboutStructure) and fdi not in c.fdis(f, TF.replacesTooth) and \
            present(c, fdi) is True
        yield fdi, f, p, True if imp else False if natural else None


@schema("S8.4")
def s8_4(c):
    opts = ["by an implant", "by a natural tooth"]
    for fdi, f, p, imp in crowns(c):
        if imp is not None:
            ev = [f] + ([] if imp else [c.teeth[fdi]])
            yield Q("S8.4", T('Is the crown at tooth {fdi} supported by an implant or by a natural tooth?', fdi=fdi),
                    opts[0] if imp else opts[1], [p] + ([] if imp else [P_status(fdi)]),
                    "onImplant ? implant : (status == present ? natural)", ev, {"fdi": fdi}, options=opts)


@schema("S8.4b")
def s8_4b(c):
    for fdi, f, p, imp in crowns(c):
        if imp is not None:
            yield Q("S8.4b", T('Is the crown at tooth {fdi} supported by an implant?', fdi=fdi), "yes" if imp else "no",
                    [p] + ([] if imp else [P_status(fdi)]), "onImplant  # exclusive: natural tooth present",
                    [f] + ([] if imp else [c.teeth[fdi]]), {"fdi": fdi})


@schema("S8.5")
def s8_5(c):
    for fdi in sorted(c.teeth):
        sel = [("select", ":Implant"), ("filter", "replaces", fdi)]
        imps = {r["x0"] for r in c.run(sel)}
        if len(imps) != 1:
            continue
        p = sel + [("relate", "^:aboutImplant"), ("filter", "a", ":Crown")]
        rows = c.run(p)
        quadrant = f"quadrant{fdi // 10}"
        if rows:
            ans, ev = "yes", list(imps) + [rows[0]["x1"]]
        elif c.is_complete(TF.Crown, quadrant):
            ans, ev = "no", list(imps)
        else:
            continue
        yield Q("S8.5", T('Does the implant replacing tooth {fdi} carry a crown?', fdi=fdi), ans, [p],
                "exist" + ("" if ans == "yes" else "  # D2: mask + reports complete"), ev, {"fdi": fdi})


def replaced(c, r):
    """{missing fdi: class labels of the implant, bridge or crown that replaces it} in a region, the program, the
    replacing findings."""
    p = [("select", ":Tooth"), ("filter", "region", c.region(r)), ("filter", "status", "absent"), ("query", "fdi"),
         ("relate", "^:replacesTooth"), ("filter", "a", FIXED), ("query", "class")]
    out, rows = defaultdict(set), c.run(p)
    for x in rows:
        out[int(x["fdi"])].add(c.label(URIRef(x["class"])))
    return out, p, sorted({x["x1"] for x in rows})


@schema("S8.6")
def s8_6(c):
    for r in REGIONS:
        if not (c.charted(r) and c.is_complete(FIXED, r)):
            continue
        out, p, ev = replaced(c, r)
        yield Q("S8.6", T('Which missing teeth in the {region} have been replaced by an implant or a bridge, and by what?', region=REGIONS[r]),
                [[f, sorted(v)] for f, v in sorted(out.items())], [p], "set(fdi, class)  # D2: mask + reports complete",
                ev or [c.teeth[f] for f in c.slots(r)], {"region": r}, options=fixed_labels(c))


@schema("S8.7")
def s8_7(c):
    for r in REGIONS:
        if not (c.charted(r) and c.is_complete(FIXED, r)):
            continue
        out, p, ev = replaced(c, r)
        missing = P_region(c.region(r), "absent")
        ans = sorted({int(x["fdi"]) for x in c.run(missing)} - set(out))
        yield Q("S8.7", T('Which missing teeth in the {region} have not been replaced by an implant or a bridge?', region=REGIONS[r]), ans, [missing, p],
                "diff(set(fdi), replaced)  # D2: mask + reports complete", [c.teeth[f] for f in c.slots(r)], {"region": r})


# ---- F9 arch-level reasoning -----------------------------------------------------------------------------------

@schema("S9.1")
def s9_1(c):
    for fdi in sorted(c.teeth):
        for rel, text in RELATIONS.items():
            p = [("select", ":Tooth"), ("filter", "fdi", fdi), ("relate", f"vqa:{rel}"), ("query", "status")]
            rows = c.run(p)
            if len(rows) != 1 or str(rows[0]["status"]) == "unknown":
                continue
            yield Q("S9.1", T(f"Is {text} present?", fdi=fdi), "yes" if str(rows[0]["status"]) == "present" else "no",
                    [p], "status == present", [rows[0]["x1"]], {"fdi": fdi, "relation": rel})


@schema("S9.2")
def s9_2(c):
    for j in JAWS:
        if not c.charted(j):
            continue
        p = [("select", "vqa:EdentulousSpan"), ("filter", "inJaw", c.region(j)), ("query", "fromSlot"),
             ("query", "toSlot")]
        spans = sorted(sorted([int(r["fromSlot"]), int(r["toSlot"])]) for r in c.run(p))
        yield Q("S9.2", T('Where are the edentulous spans in the {region}? Give the first and last missing tooth of each.', region=REGIONS[j]), spans, [p], "set(fromSlot, toSlot)", [c.teeth[f] for f in c.slots(j)], {"region": j})


@schema("S9.3")
def s9_3(c):
    """Free-end saddle: the missing teeth reach the end of the arch. Third molars are left out (to review with a
    dentist): the end is tooth 7 of the quadrant. Yes when it is absent and the jaw keeps a tooth; no when present."""
    for j, jaw in zip(JAWS, ("upper", "lower")):
        for side, end in (("right", ARCH[jaw][1]), ("left", ARCH[jaw][-2])):
            p = P_region(c.region(j))
            st = {int(r["fdi"]): str(r["status"]) for r in c.run(p)}
            if st.get(end) == "present":
                ans, ev = "no", [c.teeth[end]]
            elif st.get(end) == "absent" and any(s == "present" for f, s in st.items() if f % 10 != 8):
                ans, ev = "yes", [c.teeth[end], c.teeth[min(f for f, s in st.items() if s == "present")]]
            else:
                continue
            yield Q("S9.3", T('Is there a free-end saddle on the {side} side of the {region}?', side=side, region=REGIONS[j]), ans, [p],
                    f"status({end}) == absent and exist(status == present)", ev, {"jaw": j, "side": side})


# ---- F10 geometry ----------------------------------------------------------------------------------------------

def mask_restorations(c):
    """(finding, class, description step, text) of mask restorations that a tooth picks out."""
    for f in c.restorations():
        cls = c.cls(f)
        if cls is None or c.g.value(f, TF.boundingBox) is None:
            continue
        d = c.describe(f, cls)
        if d:
            yield f, cls, d[0], f"the {c.label(cls)} {d[1]}"


@schema("S10.1")
def s10_1(c):
    items = [(f"tooth {a}", [("select", ":Tooth"), ("filter", "fdi", a)], f"tooth {b}",
              [("select", ":Tooth"), ("filter", "fdi", b)]) for a, b in ratio_pairs(c)]
    imps = [(t, [("select", cls), step]) for f, cls, step, t in mask_restorations(c) if cls == TF.Implant]
    items += [(a[0], a[1], b[0], b[1]) for a, b in combinations(imps, 2)]
    for na, pa, nb, pb in items:
        pa, pb = pa + [("query", "volume")], pb + [("query", "volume")]
        ra, rb = c.run(pa), c.run(pb)
        if len(ra) != 1 or len(rb) != 1:
            continue
        va, vb = float(ra[0]["volume"]), float(rb[0]["volume"])
        if abs(va - vb) <= MARGIN["volume"] * max(va, vb):
            continue
        yield Q("S10.1", T('Which is larger, {object1} or {object2}?', object1=na, object2=nb), na if va > vb else nb, [pa, pb],
                f"compare(volume, margin={MARGIN['volume']})", [ra[0]["x0"], rb[0]["x0"]], {"A": na, "B": nb},
                options=[na, nb])


AXES = {"to the right of": (0, 1), "to the left of": (0, -1), "in front of": (1, 1), "behind": (1, -1),
        "above": (2, 1), "below": (2, -1)}


@schema("S10.2")
def s10_2(c):
    """Pairs whose relation is not fixed by anatomy: a mask restoration and the alveolar canal or maxillary sinus of
    its side. Whether a pattern varies enough across the dataset is checked when balancing."""
    for f, cls, step, name in mask_restorations(c):
        pf = [("select", cls), step, ("query", "centroidRAS")]
        rf = c.run(pf)
        sides = {str(c.g.value(c.g.value(t, TF.hasPosition), TF.side)) for t in c.g.objects(f, TF.aboutStructure)
                 if (t, RDF.type, TF.Tooth) in c.g}
        if len(rf) != 1 or len(sides) != 1:
            continue
        for scls in (TF.AlveolarCanal, TF.MaxillarySinus):
            for side in sides:
                ps = [("select", scls), ("filter", "side", side), ("query", "centroidRAS")]
                rs = c.run(ps)
                if len(rs) != 1:
                    continue
                a, b = ([float(x) for x in str(r[0]["centroidRAS"]).split()] for r in (rf, rs))
                for rel, (axis, sign) in AXES.items():
                    d = sign * (a[axis] - b[axis])
                    if abs(d) <= MARGIN["mm"]:
                        continue
                    other = f"the {side} {c.label(scls)}"
                    yield Q("S10.2", T('Is {object1} {relation} {object2}?', object1=name, relation=rel, object2=other), "yes" if d > 0 else "no", [pf, ps],
                            f"compare(centroidRAS[{'xyz'[axis]}], margin={MARGIN['mm']} mm)",
                            [f, rs[0]["x0"]], {"A": name, "B": other, "relation": rel})


# ---- F11 grounding ---------------------------------------------------------------------------------------------

@schema("S11.1")
def s11_1(c):
    for t, b in boxes(c, ":Tooth"):
        fdi = int(c.g.value(c.g.value(t, TF.hasPosition), TF.fdiNumber))
        p = [("select", ":Tooth"), ("filter", "fdi", fdi), ("query", "box")]
        if c.status.get(fdi) == "present" and len(c.run(p)) == 1:
            yield Q("S11.1", T('Locate tooth {fdi}.', fdi=fdi), box_list(b), [p], "unique box", [t], {"description": f"tooth {fdi}"})
    for f, cls, step, name in mask_restorations(c):
        p = [("select", cls), step, ("query", "box")]
        rows = c.run(p)
        if len(rows) == 1:
            yield Q("S11.1", T('Locate {structure}.', structure=name), box_list(rows[0]["box"]), [p], "unique box", [f],
                    {"description": name})


@schema("S11.2")
def s11_2(c):
    """The FDI number of the present tooth in the box (user, 2026-11-03: was "What is in the box?")."""
    for t, b in boxes(c, ":Tooth"):
        p = [("select", ":Tooth"), ("filter", "box", Literal(b)), ("query", "fdi")]
        rows = c.run(p)
        if len(rows) == 1 and c.status.get(int(rows[0]["fdi"])) == "present":
            yield Q("S11.2", T("Which tooth is in the box?"), int(rows[0]["fdi"]), [p], "unique query(fdi)", [t],
                    box=box_list(b))


@schema("S11.3")
def s11_3(c):
    """The class of the fixed restoration in the box: crown, bridge or implant (user, 2026-11-03). The same fact as
    the box form of S5.4: balance.py keeps one of them per box."""
    for f, b in boxes(c, FIXED):
        p = [("select", FIXED), ("filter", "box", Literal(b)), ("query", "class")]
        rows = c.run(p)
        if len(rows) == 1:
            yield Q("S11.3", T("What restoration is in the box?"), c.label(URIRef(rows[0]["class"])), [p],
                    "unique query(class)", [f], box=box_list(b), options=fixed_labels(c))


# ---- F13 treatments and pathologies (reports) ---------------------------------------------------------------

def tooth_findings(c):
    return [x for x in TOOTH_FINDINGS if (x, RDF.type, OWL.Class) in c.g]


def art(label):
    return label if label == "caries" else an(label)


def has(c, cls, fdi):
    """Three-valued: tooth fdi has a finding of cls (a crown: one sitting on the tooth, not replacing it), with the
    evidence and the program. False only where the absence is known (Ctx.absent_known)."""
    p = [("select", cls), ("filter", "at", fdi)]
    found = sorted({r["x0"] for r in c.run(p)})
    if cls == TF.Crown:
        found = [f for f in found if fdi not in c.fdis(f, TF.replacesTooth)]
    ok = [f for f in found if usable(c, f)]
    if ok:
        return True, ok[:1], p
    if not found and c.absent_known(cls, f"quadrant{fdi // 10}"):
        return False, [c.teeth[fdi]], p
    return None, [], p


def note(v):
    return "exist" + ("" if v else "  # D2: closed world for presence")


@schema("S13.1")
def s13_1(c):
    for fdi in sorted(f for f, s in c.status.items() if s == "present"):
        for cls in tooth_findings(c):
            v, ev, p = has(c, cls, fdi)
            if v is not None:
                yield Q("S13.1", T('Does tooth {fdi} have {a_finding}?', fdi=fdi, a_finding=art(c.label(cls))), "yes" if v else "no", [p], note(v), ev,
                        {"fdi": fdi, "toothFinding": c.label(cls)})


@schema("S13.2")
def s13_2(c):
    for t, b in boxes(c, ":Tooth"):
        fdi = int(c.g.value(c.g.value(t, TF.hasPosition), TF.fdiNumber))
        if c.status.get(fdi) != "present":
            continue
        pt = [("select", ":Tooth"), ("filter", "box", Literal(b)), ("query", "fdi")]
        if len(c.run(pt)) != 1:
            continue
        for cls in tooth_findings(c):
            v, ev, p = has(c, cls, fdi)
            if v is not None:
                yield Q("S13.2", T('Does the tooth in the box have {a_finding}?', a_finding=art(c.label(cls))), "yes" if v else "no", [pt, p],
                        "unique query(fdi) -> " + note(v), [t] + ev, {"toothFinding": c.label(cls)}, box=box_list(b))


def endo_quality(c):
    """(fdi, treatment, quality, program) of the teeth with one endodontic treatment whose quality is said."""
    if (TF.EndodonticTreatment, RDF.type, OWL.Class) not in c.g:
        return
    for fdi in sorted(c.teeth):
        p = [("select", ":EndodonticTreatment"), ("filter", "at", fdi), ("query", "treatmentQuality")]
        rows = c.run(p)
        if len(rows) == 1 and len({r["x0"] for r in c.run(p[:2])}) == 1:
            yield fdi, rows[0]["x0"], str(rows[0]["treatmentQuality"]), p


@schema("S13.3")
def s13_3(c):
    for fdi, f, q, p in endo_quality(c):
        if q in QUALITY:
            yield Q("S13.3", T('How far are the root canals of tooth {fdi} filled, with respect to the apex?', fdi=fdi),
                    QUALITY[q], [p], "unique query(treatmentQuality)", [f], {"fdi": fdi}, options=list(QUALITY.values()))


@schema("S13.4")
def s13_4(c):
    for fdi, f, q, p in endo_quality(c):
        for asked, text in QUALITY.items():
            if q in QUALITY:
                ans = "yes" if q == asked else "no"
            elif q == "inadequate" and asked == "adequate":
                ans = "no"
            else:
                continue
            yield Q("S13.4", T('Are the root canals of tooth {fdi} {quality}?', fdi=fdi, quality=text), ans, [p],
                    f"unique query(treatmentQuality) == {asked}  # exclusive", [f], {"fdi": fdi, "quality": asked})


@schema("S13.5")
def s13_5(c):
    """No pathology is known where the case has a report, the mask segments the sinus (it is in the scan) and SHACL
    warns about neither the sinus nor a finding about it."""
    if (TF.SinusPathology, RDF.type, OWL.Class) not in c.g:
        return
    for side in ("left", "right"):
        p = [("select", ":SinusPathology"), ("relate", ":aboutStructure"), ("filter", "side", side)]
        found = sorted({r["x0"] for r in c.run(p)})
        ok = [f for f in found if usable(c, f)]
        sinus = c.run([("select", ":MaxillarySinus"), ("filter", "side", side), ("query", "box")])
        if ok:
            ans, ev = "yes", ok[:1]
        elif not found and c.reports and len(sinus) == 1 and not any(
                c.case.flagged(n) for n in [sinus[0]["x0"], *c.g.subjects(TF.aboutStructure, sinus[0]["x0"])]):
            ans, ev = "no", [sinus[0]["x0"]]
        else:
            continue
        yield Q("S13.5", T('Does the {side} maxillary sinus show a pathology?', side=side), ans, [p], note(ans == "yes"), ev,
                {"side": side})


@schema("S13.6")
def s13_6(c):
    """Does tooth X, which has A, have B? A is known on the tooth; B is answered with the closed world for presence."""
    classes = tooth_findings(c) + [TF.Crown]
    for fdi in sorted(c.teeth):
        known = {cls: has(c, cls, fdi) for cls in classes}
        for a in classes:
            if known[a][0] is not True:
                continue
            for b in classes:
                vb, evb, pb = known[b]
                if b == a or vb is None:
                    continue
                yield Q("S13.6", T('Does tooth {fdi}, which has {a_finding1}, have {a_finding2}?', fdi=fdi, a_finding1=art(c.label(a)), a_finding2=art(c.label(b))),
                        "yes" if vb else "no", [known[a][2], pb], "exist(a) and " + note(vb), known[a][1] + evb,
                        {"fdi": fdi, "A": c.label(a), "B": c.label(b)})


@schema("S13.7")
def s13_7(c):
    """Radiodensity of the one periapical lesion of a tooth, when the report says it."""
    if (TF.PeriapicalLesion, RDF.type, OWL.Class) not in c.g:
        return
    for fdi in sorted(c.teeth):
        p = [("select", ":PeriapicalLesion"), ("filter", "at", fdi), ("query", "radiodensity")]
        rows = c.run(p)
        if len(rows) == 1 and len(c.run(p[:2])) == 1 and str(rows[0]["radiodensity"]) in DENSITY:
            yield Q("S13.7", T('What is the radiodensity of the periapical lesion of tooth {fdi}?', fdi=fdi),
                    str(rows[0]["radiodensity"]), [p], "unique query(radiodensity)", [rows[0]["x0"]], {"fdi": fdi},
                    options=DENSITY)


@schema("S13.8")
def s13_8(c):
    """Bone loss around an implant: yes when the report describes it; no when the report judges the implant adequate
    (well osseointegrated, stable) and describes none."""
    for fdi in sorted(c.teeth):
        p = [("select", ":Implant"), ("filter", "replaces", fdi)]
        found = sorted({r["x0"] for r in c.run(p)})
        if len(found) != 1 or not usable(c, found[0]):
            continue
        f = found[0]
        if (f, TF.periImplantResorption, Literal(True)) in c.g:
            ans = "yes"
        elif (f, TF.treatmentQuality, Literal("adequate")) in c.g:
            ans = "no"
        else:
            continue
        yield Q("S13.8", T('Is there bone loss around the implant replacing tooth {fdi}?', fdi=fdi), ans,
                [p + [("query", "periImplantResorption")], p + [("query", "treatmentQuality")]],
                "query(periImplantResorption) or not query(treatmentQuality) == adequate", [f], {"fdi": fdi})


def canal_attr(c, attr, values, fdi=None):
    """(side, findings, canal, value, program) of the canals whose course findings give attr one value, one of
    values. A report often describes a canal in several sentences, one finding each (where it runs, how close to a
    tooth): they are read together, and the canal is not asked about if they disagree or SHACL flags one of them.
    fdi: only the findings describing the canal against that tooth."""
    if (TF.MandibularCanalCourse, RDF.type, OWL.Class) not in c.g:
        return
    for side in ("left", "right"):
        p = [("select", ":MandibularCanalCourse")] + ([("filter", "related", fdi)] if fdi else []) + \
            [("query", attr), ("relate", ":aboutStructure"), ("filter", "side", side)]  # query reads the finding
        rows = c.run(p)
        vals = {str(r[attr]) for r in rows}
        fs = sorted({r["x0"] for r in rows})
        if len(vals) == 1 and vals <= set(values) and all(usable(c, f) for f in fs) and not c.case.flagged(rows[0]["x1"]):
            yield side, fs, rows[0]["x1"], vals.pop(), p


@schema("S14.1")
def s14_1(c):
    for side, fs, canal, v, p in canal_attr(c, "canalPosition", POSITION5):
        yield Q("S14.1", T('Across the mandibular body, from the tongue side to the cheek side, where does the {side} mandibular canal run?', side=side), v, [p], "unique query(canalPosition)", fs + [canal], {"side": side},
                options=POSITION5)


@schema("S14.2")
def s14_2(c):
    for side, fs, canal, v, p in canal_attr(c, "canalPosition", POSITION):
        for asked, text in POSITION.items():
            yield Q("S14.2", T('Does the {side} mandibular canal run {position} of the mandibular body?', side=side, position=text),
                    "yes" if v == asked else "no", [p], f"unique query(canalPosition) == {asked}  # exclusive",
                    fs + [canal], {"side": side, "position": asked})


@schema("S14.3")
def s14_3(c):
    for side, fs, canal, v, p in canal_attr(c, "canalDepth", DEPTH):
        yield Q("S14.3", T('How deep in the mandibular body does the {side} mandibular canal run?', side=side), DEPTH[v], [p],
                "unique query(canalDepth)", fs + [canal], {"side": side},
                options=list(DEPTH.values()))


CONTACT = {"contact", "close", "between roots", "no contact"}  # :canalToothContact


def canal_contact(c):
    """(side, fdi, findings, canal, contact, program) for each tooth a canal course is described against."""
    teeth = sorted({int(r["related"]) for r in c.run([("select", ":MandibularCanalCourse"), ("query", "related")])})
    for fdi in teeth:
        for side, fs, canal, v, p in canal_attr(c, "canalToothContact", CONTACT, fdi):
            yield side, fdi, fs, canal, v, p


# ---- proposed 2026-10-30: tooth-canal distance (mask), root residues, sockets, impacted teeth, jaw atrophy -----

def side_of(fdi):
    return "right" if fdi // 10 in (1, 4) else "left"


def canal_distances(c):
    """{fdi: (distance mm, finding, program)} of the present lower teeth whose distance to the canal on their side
    the mask gives, where SHACL flags neither the tooth, the canal nor the measure."""
    out = {}
    if (TF.ToothCanalDistance, RDF.type, OWL.Class) not in c.g:
        return out
    for fdi in sorted(f for f, st in c.status.items() if st == "present" and f // 10 in (3, 4)):
        p = [("select", ":ToothCanalDistance"), ("filter", "at", fdi), ("query", "distance")]
        rows = c.run(p)
        if len(rows) != 1 or not usable(c, rows[0]["x0"]):
            continue
        f = rows[0]["x0"]
        if any(c.case.flagged(n) for n in c.g.objects(f, TF.aboutStructure)):
            continue
        out[fdi] = (float(rows[0]["distance"]), f, p)
    return out


@schema("S10.3")
def s10_3(c):
    """From the mask distance where there is one (yes <= RELATION_MM, no >= APART_MM); else from the report (yes:
    contact, close, between roots; no: no contact), for the teeth the mask does not measure (no mask, or a tooth it
    does not segment). One question per tooth, so the sources never give two answers (user, 2026-10-30)."""
    text = "Are the roots of tooth {fdi} in close relationship with the {side} mandibular canal?"
    dist = canal_distances(c)
    for fdi, (d, f, p) in dist.items():
        if d <= RELATION_MM or d >= APART_MM:
            yield Q("S10.3", T(text, fdi=fdi, side=side_of(fdi)), "yes" if d <= RELATION_MM else "no", [p],
                    f"query(distance) <= {RELATION_MM} (no if >= {APART_MM})",
                    [f, *c.g.objects(f, TF.aboutStructure)], {"fdi": fdi, "source": "mask"})
    measured = {fdi for fdi in c.teeth if c.run([("select", ":ToothCanalDistance"), ("filter", "at", fdi)])}
    for side, fdi, fs, canal, v, p in canal_contact(c):
        if fdi not in measured and side == side_of(fdi):
            yield Q("S10.3", T(text, fdi=fdi, side=side), "no" if v == "no contact" else "yes", [p],
                    "query(canalToothContact) != no contact", fs + [canal], {"fdi": fdi, "source": "report"})


@schema("S14.7")
def s14_7(c):
    """Of two neighbouring lower teeth, the one closer to the canal on their side."""
    dist = canal_distances(c)
    for a in sorted(dist):
        b = a + 1
        if b not in dist or b % 10 == 1:
            continue
        (da, fa, pa), (db, fb, pb) = dist[a], dist[b]
        if abs(da - db) < CLOSER_MM:
            continue
        opts = [f"tooth {a}", f"tooth {b}"]
        if c.rng("S14.7", a).random() < 0.5:
            opts.reverse()
        yield Q("S14.7", T('Which is closer to the {side} mandibular canal, {option1} or {option2}?', side=side_of(a), option1=opts[0], option2=opts[1]),
                f"tooth {a if da < db else b}", [pa, pb], f"argmin(query(distance)), margin {CLOSER_MM} mm",
                [fa, fb, *c.g.objects(fa, TF.aboutStructure), *c.g.objects(fb, TF.aboutStructure)],
                {"fdi1": a, "fdi2": b}, options=opts)


@schema("S14.8")
def s14_8(c):
    for fdi, (d, f, p) in canal_distances(c).items():
        if d <= 10:
            yield Q("S14.8", T('What is the shortest distance between tooth {fdi} and the {side} mandibular canal, in mm?', fdi=fdi, side=side_of(fdi)), round(d, 1), [p], "query(distance)", [f, *c.g.objects(f, TF.aboutStructure)],
                    {"fdi": fdi})


@schema("S13.11")
def s13_11(c):
    """A root residue in a slot: yes from the reports; no where the reports are complete for presence (D2)."""
    if (TF.RootResidue, RDF.type, OWL.Class) not in c.g:
        return
    for fdi in sorted(c.teeth):
        v, ev, p = has(c, TF.RootResidue, fdi)
        if v or v is False and c.status[fdi] in ("present", "absent"):  # a residue often leaves the status unknown
            yield Q("S13.11", T('Is there a root residue in the slot of tooth {fdi}?', fdi=fdi), "yes" if v else "no", [p],
                    note(v), ev, {"fdi": fdi})


@schema("S13.12")
def s13_12(c):
    """A post-extraction socket in the slot of a missing tooth: yes from the reports; no where the tooth is absent,
    the case has a report, the quadrant is scanned and SHACL warns about nothing in it."""
    if (TF.PostExtractionSocket, RDF.type, OWL.Class) not in c.g:
        return
    for fdi in sorted(f for f, st in c.status.items() if st == "absent"):
        p = [("select", ":PostExtractionSocket"), ("filter", "at", fdi)]
        found = sorted({r["x0"] for r in c.run(p)})
        q = f"quadrant{fdi // 10}"
        if found and all(usable(c, f) for f in found):
            ans, ev = "yes", found[:1]
        elif not found and c.reports and c.scanned(q) and not c.warnings(q):
            ans, ev = "no", [c.teeth[fdi]]
        else:
            continue
        yield Q("S13.12", T('Is there a post-extraction socket in the slot of tooth {fdi}?', fdi=fdi), ans, [p],
                note(ans == "yes"), ev, {"fdi": fdi})


def development(c, attr, values):
    """(fdi, finding, value, program) of the teeth whose one tooth development finding gives attr one of values."""
    if (TF.ToothDevelopmentPathology, RDF.type, OWL.Class) not in c.g:
        return
    for fdi in sorted(c.teeth):
        p = [("select", ":ToothDevelopmentPathology"), ("filter", "at", fdi), ("query", attr)]
        rows = c.run(p)
        vals = {str(r[attr]) for r in rows} & set(values)
        if len(vals) == 1 and len({r["x0"] for r in c.run(p[:2])}) == 1 and usable(c, rows[0]["x0"]):
            yield fdi, rows[0]["x0"], vals.pop(), p


@schema("S15.1")
def s15_1(c):
    for fdi, f, v, p in development(c, "eruptionStatus", ("impacted", "erupted", "partially erupted")):
        yield Q("S15.1", T('Is tooth {fdi} impacted?', fdi=fdi), "yes" if v == "impacted" else "no", [p],
                "query(eruptionStatus) == impacted  # exclusive", [f], {"fdi": fdi})


@schema("S15.2")
def s15_2(c):
    """Fully or partially covered (:boneInclusion), or not covered: a tooth the report calls erupted."""
    opts = {"full": "yes, fully", "partial": "yes, partially", "erupted": "no"}
    found = {fdi: (f, v, p) for fdi, f, v, p in development(c, "boneInclusion", ("full", "partial"))}
    for fdi, f, v, p in development(c, "eruptionStatus", ("erupted",)):
        if fdi not in found and not list(c.g.objects(f, TF.boneInclusion)):
            found[fdi] = (f, v, p)
    for fdi, (f, v, p) in sorted(found.items()):
        yield Q("S15.2", T('Is tooth {fdi} covered by bone?', fdi=fdi), opts[v], [p],
                "query(boneInclusion) or query(eruptionStatus) == erupted", [f], {"fdi": fdi},
                options=list(opts.values()))


@schema("S15.3")
def s15_3(c):
    for fdi, f, v, p in development(c, "toothOrientation", ORIENTATION):
        yield Q("S15.3", T('How is tooth {fdi} oriented along the arch?', fdi=fdi),
                ORIENTATION[v], [p], "query(toothOrientation)  # along the arch", [f], {"fdi": fdi},
                options=list(ORIENTATION.values()))


def region_text(fdis):
    fdis = sorted(fdis)
    return f"tooth {fdis[0]}" if len(fdis) == 1 else f"teeth {fdis[0]}–{fdis[-1]}" if len(fdis) > 2 else \
        f"teeth {fdis[0]} and {fdis[1]}"


def atrophies(c, attr, values, several=False):
    """(text, finding, value, program) of the jaw atrophies a question can name: by the teeth of their region, or
    as the atrophy of a jaw when it is the jaw's only one."""
    if (TF.JawAtrophy, RDF.type, OWL.Class) not in c.g:
        return
    per_jaw = defaultdict(list)
    for f in sorted(c.g.subjects(RDF.type, TF.JawAtrophy)):
        for j in c.g.objects(f, TF.aboutStructure):
            per_jaw[str(c.g.value(c.g.value(j, TF.hasPosition), TF.jaw))].append(f)
    for jaw, fs in per_jaw.items():
        for f in fs:
            vals = {str(v) for v in c.g.objects(f, TF[attr])}
            if several and len(vals) > 1:  # both dimensions
                vals = {"both"}
            if len(vals) != 1 or not vals <= set(values) or not usable(c, f):
                continue
            teeth = c.fdis(f, TF.relatedTooth)
            if teeth:
                text, step = f"the alveolar ridge in the region of {region_text(teeth)}", ("filter", "related", teeth[0])
            elif len(fs) == 1:
                text, step = f"the {jaw} jaw", ("filter", "about", c.g.value(f, TF.aboutStructure))
            else:
                continue
            yield text, f, vals.pop(), [("select", ":JawAtrophy"), step, ("query", attr)]


@schema("S16.1")
def s16_1(c):
    for text, f, v, p in atrophies(c, "severity", SEVERITY):
        yield Q("S16.1", T('How severe is the bone atrophy of {region}?', region=text), v, [p],
                "query(severity)", [f], {"region": text}, options=SEVERITY)


@schema("S16.2")
def s16_2(c):
    opts = {"vertical": "height", "horizontal": "width", "both": "both"}
    for text, f, v, p in atrophies(c, "atrophyDimension", opts, several=True):
        yield Q("S16.2", T('Which dimension of the ridge does the bone atrophy of {region} reduce?', region=text), opts[v], [p],
                "query(atrophyDimension)", [f], {"region": text}, options=list(opts.values()))


@schema("S16.3")
def s16_3(c):
    """Radiodensity of a pathological lesion of a jaw, named by the teeth it lies by."""
    if (TF.PathologicalLesion, RDF.type, OWL.Class) not in c.g:
        return
    for f in sorted(c.g.subjects(RDF.type, TF.PathologicalLesion)):
        vals = {str(v) for v in c.g.objects(f, TF.radiodensity)}
        teeth = c.fdis(f, TF.relatedTooth)
        if len(vals) != 1 or not vals <= set(DENSITY) or not teeth or not usable(c, f):
            continue
        p = [("select", ":PathologicalLesion"), ("filter", "related", teeth[0]), ("query", "radiodensity")]
        if len({r["x0"] for r in c.run(p)}) != 1:
            continue
        yield Q("S16.3", T('What is the radiodensity of the bone lesion near {teeth}?', teeth=region_text(teeth)), vals.pop(), [p],
                "unique query(radiodensity)", [f], {"fdi": teeth[0]}, options=DENSITY)


@schema("S16.5")
def s16_5(c):
    for text, f, v, p in atrophies(c, "cawoodHowellClass", [str(i) for i in range(1, 7)]):
        yield Q("S16.5", T('What is the Cawood–Howell class of {region}?', region=text), CAWOOD[int(v) - 1], [p],
                "query(cawoodHowellClass)", [f], {"region": text}, options=CAWOOD)


@schema("S16.6")
def s16_6(c):
    """Where the atrophy of a jaw is, when the jaw has one atrophy and the report names its teeth. No 'no' is
    possible for atrophy (rule 8): this asks where instead."""
    if (TF.JawAtrophy, RDF.type, OWL.Class) not in c.g:
        return
    for jaw in ("upper", "lower"):
        p = [("select", ":JawAtrophy"), ("relate", ":aboutStructure"), ("filter", "jaw", jaw)]
        fs = sorted({r["x0"] for r in c.run(p)})
        if len(fs) == 1 and usable(c, fs[0]) and c.fdis(fs[0], TF.relatedTooth):
            yield Q("S16.6", T('In the region of which teeth is the bone atrophy of the {jaw} jaw?', jaw=jaw),
                    c.fdis(fs[0], TF.relatedTooth), [p[:1] + [("query", "related")] + p[1:]],
                    "unique, query(related)", fs, {"jaw": jaw})


@schema("S16.7")
def s16_7(c):
    """Where the bone lesion is, when the case has one pathological lesion and the report names its teeth."""
    if (TF.PathologicalLesion, RDF.type, OWL.Class) not in c.g:
        return
    p = [("select", ":PathologicalLesion"), ("query", "related")]
    fs = sorted({r["x0"] for r in c.run(p)})
    if len(fs) == 1 and usable(c, fs[0]) and len(list(c.g.subjects(RDF.type, TF.PathologicalLesion))) == 1:
        yield Q("S16.7", T("Near which teeth is the bone lesion that is not at a root apex?"),
                c.fdis(fs[0], TF.relatedTooth), [p], "unique, query(related)", fs)


def one_value(c, cls, attr, fdi, values):
    """(finding, value, program) when the one cls finding at tooth fdi has one value of attr among values."""
    p = [("select", cls), ("filter", "at", fdi), ("query", attr)]
    rows = c.run(p)
    vals = {str(r[attr]) for r in rows}
    if len({r["x0"] for r in c.run(p[:2])}) == 1 and len(vals) == 1 and vals <= set(values) and usable(c, rows[0]["x0"]):
        return rows[0]["x0"], vals.pop(), p
    return None


LESION_KIND = ["granuloma", "radicular cyst", "inflammatory cyst", "cementoma"]  # of a periapical lesion
PERIODONTAL = ["horizontal bone loss", "vertical defect", "furcation involvement", "circumferential resorption",
               "pericoronal resorption", "periradicular resorption"]
DEVELOPMENT = ["supernumerary", "deciduous", "open apex", "incomplete root"]


@schema("S13.9")
def s13_9(c):
    for fdi in sorted(c.teeth):
        if (found := one_value(c, ":PeriapicalLesion", "lesionKind", fdi, LESION_KIND)):
            f, v, p = found
            yield Q("S13.9", T('What kind of lesion is the periapical lesion of tooth {fdi}?', fdi=fdi), v, [p],
                    "unique query(lesionKind)", [f], {"fdi": fdi}, options=LESION_KIND)


@schema("S13.10")
def s13_10(c):
    for fdi in sorted(c.teeth):
        if (found := one_value(c, ":Caries", "severity", fdi, SEVERITY)):
            f, v, p = found
            yield Q("S13.10", T('How severe is the caries of tooth {fdi}?', fdi=fdi), v, [p], "unique query(severity)", [f],
                    {"fdi": fdi}, options=SEVERITY)


@schema("S14.6")
def s14_6(c):
    for side, fs, canal, v, p in canal_attr(c, "regularCourse", ("true", "false")):
        yield Q("S14.6", T('Is the course of the {side} mandibular canal regular?', side=side), "yes" if v == "true" else "no", [p],
                "unique query(regularCourse)  # exclusive", fs + [canal], {"side": side})


@schema("S15.4")
def s15_4(c):
    if (TF.ToothDevelopmentPathology, RDF.type, OWL.Class) in c.g:
        for fdi in sorted(c.teeth):
            if (found := one_value(c, ":ToothDevelopmentPathology", "periodontalFeature", fdi, PERIODONTAL)):
                f, v, p = found
                yield Q("S15.4", T('What kind of bone loss is there around tooth {fdi}?', fdi=fdi), v, [p],
                        "unique query(periodontalFeature)", [f], {"fdi": fdi}, options=PERIODONTAL)


@schema("S15.5")
def s15_5(c):
    if (TF.ToothDevelopmentPathology, RDF.type, OWL.Class) in c.g:
        for fdi in sorted(c.teeth):
            if (found := one_value(c, ":ToothDevelopmentPathology", "developmentFeature", fdi, DEVELOPMENT)):
                f, v, p = found
                yield Q("S15.5", T('What developmental anomaly does tooth {fdi} show?', fdi=fdi), v, [p],
                        "unique query(developmentFeature)", [f], {"fdi": fdi}, options=DEVELOPMENT)


# ---- records ---------------------------------------------------------------------------------------------------

def evidence(c, nodes):
    """The findings behind a question's evidence nodes: a finding is itself, a tooth is the findings that set its
    status, another structure its segment. [(finding node, record)]."""
    g, out = c.g, []
    for n in nodes:
        if (n, RDF.type, TF.Finding) in g:
            fs = [n]
        elif (n, RDF.type, TF.Tooth) in g:
            st = c.status.get(int(g.value(g.value(n, TF.hasPosition), TF.fdiNumber)))
            want = TF.SegmentedStructure if st == "present" else TF.ToothAbsence
            fs = sorted(f for f in g.subjects(TF.aboutStructure, n) if (f, RDF.type, want) in g
                        and not c.case.provenance(f)["probable"]) + [n]  # sorted: the graph's order varies by run
            if st == "absent" and len(fs) == 1:  # absent only because the mask does not segment it: level D
                if not any(n == m for m, _ in out):
                    out.append((n, {"node": n.split("#")[-1], "class": "Tooth", "mask": True, "reports": [],
                                    "probable": False, "level": "D",
                                    "inferred": "not segmented in the scanned lower jaw"}))
                continue
        else:
            fs = sorted(f for f in g.subjects(TF.aboutStructure, n) if (f, RDF.type, TF.SegmentedStructure) in g) + [n]
        for f in fs:
            if any(f == n for n, _ in out):
                continue
            cls = c.cls(f)
            rec = {"node": f.split("#")[-1], "class": f.split("#")[-1] if cls is None else cls.split("#")[-1]}
            if (f, RDF.type, TF.Finding) in g:
                rec.update(c.case.provenance(f))
                b = g.value(f, TF.boundingBox)
                if b is not None:
                    rec["box"] = box_list(b)
            out.append((f, rec))
    return out


def generate(case, meta):
    """Records of the approved schemas on a loaded, derived case, and the counts of what was dropped and why."""
    c, out, dropped = Ctx(case), [], Counter()
    if case.violations():
        dropped["case has a SHACL violation"] += 1
        return out, dropped
    counter = Counter()
    for sid, fn in SCHEMAS.items():
        if meta.get(sid, {}).get("status") != "approved":
            continue
        for q in fn(c):
            ev = evidence(c, q.evidence)
            if any(c.case.flagged(n) for n, _ in ev):
                dropped[f"{sid}: evidence flagged by SHACL (D4)"] += 1
                continue
            if any(r.get("probable") for _, r in ev):
                dropped[f"{sid}: probable evidence"] += 1
                continue
            m = meta[sid]
            counter[sid] += 1
            rec = {"id": f"{case.name}-{sid}-{counter[sid]:04d}", "case": case.name, "schema": sid,
                   "family": m["family"], "operation": m["operation"], "tier": m["tier"], "hops": m["hops"],
                   "answer_type": m["answer_type"], "policy": m["policy"], "question": q.question, "answer": q.answer}
            if q.options:
                rec["options"] = q.options
            if sid in RARE:
                rec["rare"] = True
            if sid in ORDERED:
                rec["ordered"] = True
            if q.findings is not None:
                rec["findings"] = q.findings
                rec["empty"] = q.empty
            rec["frame"], rec["slots"] = q.question.frame, q.question.slots  # for the rephrasing step
            if q.box:
                rec["box"] = q.box
            rec.update({"params": q.params, "program": [render(p) for p in q.programs], "op": q.op,
                        "sparql": [compile_program(p) for p in q.programs],
                        "evidence": sorted((r for _, r in ev if "level" in r), key=lambda r: r["node"]),  # no order meant
                        "levels": "".join(sorted({r["level"] for _, r in ev if r.get("level")}))})
            out.append(rec)
    return out, dropped


def load_meta(path=HERE / "templates/schemas.yaml"):
    meta = {s["id"]: s for s in yaml.safe_load(open(path))["schemas"]}
    approved = {k for k, s in meta.items() if s["status"] == "approved"}
    missing = sorted(approved - set(SCHEMAS))
    if missing:
        sys.exit(f"approved schemas with no implementation in generate.py: {missing}")
    return meta


# the free-text schemas (F12) live in freetext.py, which imports this module: make "generate" this very module when
# it runs as a script, so their schemas register here
sys.modules.setdefault("generate", sys.modules[__name__])
import freetext  # noqa: E402,F401


def one_case(job):
    path, ontology, shapes, meta = job
    case = derive(load_case(path, ontology, shapes))
    return (case.name, *generate(case, meta))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("case", type=Path, nargs="+", help="one graph per case, e.g. data/ttl_report/F002.ttl")
    ap.add_argument("--out", type=Path, help="JSONL file of the questions (default: print a summary only)")
    ap.add_argument("--ontology", type=Path, default=ONTOLOGY)
    ap.add_argument("--shapes", type=Path, default=SHAPES)
    ap.add_argument("--show", type=int, default=0, metavar="N", help="print N example questions per schema")
    ap.add_argument("--workers", type=int, default=1, help="cases generated in parallel")
    a = ap.parse_args()
    meta = load_meta()
    records, dropped = [], Counter()
    jobs = [(p, a.ontology, a.shapes, meta) for p in sorted(a.case)]
    with Pool(a.workers) as pool:  # results come back in case order: the output does not depend on the workers
        for name, recs, drop in pool.imap(one_case, jobs):
            records += recs
            dropped += drop
            per = Counter(r["schema"] for r in recs)
            print(f"{name}: {len(recs)} questions;", " ".join(f"{s}={n}" for s, n in sorted(per.items())), flush=True)
    print("dropped:", dict(sorted(dropped.items())) or "none")
    print(f"\n{'schema':7} {'n':>5}  answers")
    for sid in meta:
        rs = [r for r in records if r["schema"] == sid]
        if meta[sid]["status"] != "approved":
            print(f"{sid:7} {'':>5}  ({meta[sid]['status']})")
            continue
        ans = Counter(json.dumps(r["answer"]) if not isinstance(r["answer"], str) else r["answer"] for r in rs)
        top = ", ".join(f"{k[:30]}: {v}" for k, v in ans.most_common(4)) + (" ..." if len(ans) > 4 else "")
        print(f"{sid:7} {len(rs):5}  {top}")
    if a.show:
        for sid in meta:
            for r in [r for r in records if r["schema"] == sid][:a.show]:
                print(f"\n[{r['id']}] {r['question']}" + (f"  box={r['box']}" if "box" in r else "")
                      + (f"  options={r['options']}" if "options" in r else ""))
                print(f"   answer: {json.dumps(r['answer'])}   evidence: "
                      + ", ".join(f"{e['node']}({e['level']})" for e in r["evidence"]))
                print("   program:", " | ".join(r["program"]), "->", r["op"])
    if a.out:
        with open(a.out, "w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")
        print(f"\n{len(records)} questions written to {a.out}")


if __name__ == "__main__":
    main()
