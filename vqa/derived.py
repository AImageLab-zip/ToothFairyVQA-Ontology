#!/usr/bin/env python3
"""Step 2 of question generation: derived facts, computed from a loaded case (vqa/load.py).

    python vqa/derived.py CASE.ttl [CASE2.ttl ...] [--ontology ONTOLOGY.ttl] [--show NODE]

A derived fact is a triple (s, vqa:p, o) computed by a fixed rule from the case's closed graph. Derived facts are
added to case.graph so templates can query them, also kept apart in case.derived, and never written to a file.
case.derived_by gives the rule of each. Rules (vqa/catalog.xlsx, sheet "Derived facts"):

  DF1  vqa:toothType       incisor (FDI digit 1-2), canine (3), premolar (4-5), molar (6-8)
  DF2  vqa:thirdMolar      digit 8
  DF3  vqa:quadrant        first FDI digit
  DF4  vqa:status          present: a :SegmentedStructure is about the tooth; absent: a :ToothAbsence is, other
                           than a probable one; unknown otherwise, also when both hold (vqa:statusNote "conflict",
                           for a clinician) or when the only absence is probable (vqa:statusNote "probable absence")
                           absent also, in a lower jaw the mask segments, when the mask does not segment the tooth and
                           no finding is on it (vqa:statusNote "not segmented"; D2, user 2026-10-28)
  DF5  vqa:mesial          tooth -> its mesial neighbour: same quadrant, digit - 1; 11/21 and 31/41 across the
       vqa:distal          midline (FDI convention: 11 and 21 are each other's mesial neighbour). vqa:distal is the
                           inverse within a quadrant: nothing is distal across the midline
  DF6  vqa:antagonist      opposing tooth: quadrants 1-4 and 2-3, same digit
  DF7  vqa:contralateral   quadrants 1-2 and 3-4, same digit
  DF8  vqa:Region          one node per quadrant (case:quadrant1..4) and per jaw (case:jawUpper, case:jawLower);
                           vqa:inRegion from each tooth slot; vqa:charted true when every slot of the region is
                           present or absent, so lists and counts over it are known
  DF9  vqa:EdentulousSpan  maximal run of consecutive absent slots in arch order (18..11 21..28, 48..41 31..38),
                           each end a present tooth or the end of the arch: vqa:inJaw, vqa:slot, vqa:fromSlot,
                           vqa:toSlot, vqa:size, vqa:freeEnd (reaches the end of the arch)
  DF10 vqa:cantilever      a bridge with supports and pontics in one jaw: true when all its pontics are on one side
                           of all its supports in arch order
  DF11 vqa:centroidRAS     centroid of a mask finding in mm, patient axes RAS+ (x right, y anterior, z superior),
                           from the voxel centroid, spacing and orientation of its acquisition; relative positions
                           only (the origin is the image's)
  DF12 vqa:pulpToothRatio  volume of the pulp segment / volume of the tooth segment, both segmented
"""
import argparse
from collections import defaultdict
from pathlib import Path

from rdflib import RDF, Graph, Literal, Namespace, URIRef

from load import ONTOLOGY, SHAPES, TF, load_case

VQA = Namespace("https://ditto.ing.unimore.it/toothfairy/vqa#")
ARCH = {"upper": [18, 17, 16, 15, 14, 13, 12, 11, 21, 22, 23, 24, 25, 26, 27, 28],
        "lower": [48, 47, 46, 45, 44, 43, 42, 41, 31, 32, 33, 34, 35, 36, 37, 38]}
RULES = [  # (id, SPARQL CONSTRUCT over the closed graph), in order: a rule may use the facts of earlier ones
    ("DF1", """CONSTRUCT { ?t vqa:toothType ?k } WHERE {
        ?t a :Tooth ; :hasPosition/:fdiNumber ?f . BIND (?f - 10 * FLOOR(?f / 10) AS ?d)
        BIND (IF(?d <= 2, "incisor", IF(?d = 3, "canine", IF(?d <= 5, "premolar", "molar"))) AS ?k) }"""),
    ("DF2", """CONSTRUCT { ?t vqa:thirdMolar true } WHERE {
        ?t a :Tooth ; :hasPosition/:fdiNumber ?f . FILTER (?f - 10 * FLOOR(?f / 10) = 8) }"""),
    ("DF3", """CONSTRUCT { ?t vqa:quadrant ?q } WHERE {
        ?t a :Tooth ; :hasPosition/:fdiNumber ?f . BIND (xsd:integer(FLOOR(?f / 10)) AS ?q) }"""),
    ("DF4", """CONSTRUCT { ?t vqa:status ?st . ?t vqa:statusNote ?note } WHERE {
        ?t a :Tooth .
        BIND (EXISTS { ?s a :SegmentedStructure ; :aboutStructure ?t } AS ?seg)
        BIND (EXISTS { ?a a :ToothAbsence ; :aboutStructure ?t FILTER NOT EXISTS { ?a :probable true } } AS ?abs)
        BIND (EXISTS { ?a a :ToothAbsence ; :aboutStructure ?t ; :probable true } AS ?prob)
        # D2: in a lower jaw the mask segments, a tooth it does not segment and nothing is said to be on (a
        # finding about it other than an absence or a replacement, or a canal described against its roots; the related
        # tooth of an atrophy or a lesion may be absent) is absent
        BIND (EXISTS { ?t :hasPosition/:jaw "lower" . ?j a :Jawbone ; :hasPosition/:jaw "lower" .
                       ?sj a :SegmentedStructure ; :aboutStructure ?j } AS ?scanned)
        BIND (EXISTS { { ?f :aboutStructure ?t FILTER NOT EXISTS { ?f a :ToothAbsence }
                         FILTER NOT EXISTS { ?f :replacesTooth ?t } } UNION { ?f a :MandibularCanalCourse ; :relatedTooth ?t } } AS ?on)
        BIND (!?seg && !?abs && ?scanned && !?on AS ?silent)
        BIND (IF(?seg && ?abs, "unknown", IF(?seg, "present", IF(?abs || ?silent, "absent", "unknown"))) AS ?st)
        # 1/0 is an error, which leaves ?note unbound: no note for the other teeth
        BIND (IF(?seg && ?abs, "conflict", IF(?silent, "not segmented",
              IF(!?seg && !?abs && ?prob, "probable absence", 1/0))) AS ?note) }"""),
    # DF5-DF7 compute the FDI number of the related tooth, then look it up: much faster in rdflib than comparing
    # all pairs. rdflib's arithmetic gives xsd:decimal, which never equals the stored xsd:integer: hence the casts.
    ("DF5", """CONSTRUCT { ?a vqa:mesial ?b . ?b vqa:distal ?a } WHERE {
        ?a a :Tooth ; :hasPosition/:fdiNumber ?f . FILTER (?f - 10 * FLOOR(?f / 10) > 1)
        BIND (xsd:integer(?f - 1) AS ?g) ?b :hasPosition/:fdiNumber ?g ; a :Tooth . }"""),
    ("DF5", """CONSTRUCT { ?a vqa:mesial ?b } WHERE {
        ?a a :Tooth ; :hasPosition/:fdiNumber ?f . FILTER (?f IN (11, 21, 31, 41))
        BIND (xsd:integer(IF(?f = 11, 21, IF(?f = 21, 11, IF(?f = 31, 41, 31)))) AS ?g)
        ?b :hasPosition/:fdiNumber ?g ; a :Tooth . }"""),  # across the midline: mesial both ways, never distal
    ("DF6", """CONSTRUCT { ?a vqa:antagonist ?b } WHERE {
        ?a a :Tooth ; :hasPosition/:fdiNumber ?f . BIND (xsd:integer(FLOOR(?f / 10)) AS ?q)
        BIND (xsd:integer(?f + 10 * (IF(?q = 1, 4, IF(?q = 4, 1, IF(?q = 2, 3, 2))) - ?q)) AS ?g)
        ?b :hasPosition/:fdiNumber ?g ; a :Tooth . }"""),
    ("DF7", """CONSTRUCT { ?a vqa:contralateral ?b } WHERE {
        ?a a :Tooth ; :hasPosition/:fdiNumber ?f . BIND (xsd:integer(FLOOR(?f / 10)) AS ?q)
        BIND (xsd:integer(?f + 10 * (IF(?q = 1, 2, IF(?q = 2, 1, IF(?q = 3, 4, 3))) - ?q)) AS ?g)
        ?b :hasPosition/:fdiNumber ?g ; a :Tooth . }"""),
]


def derive(case):
    """Adds the derived facts to case.graph; sets case.derived (a Graph of them) and case.derived_by
    ({triple: rule id}). Returns case."""
    g = case.graph
    g.namespace_manager.bind("vqa", VQA)
    case.derived, case.derived_by = Graph(namespace_manager=g.namespace_manager), {}

    def add(rule, t):
        if t not in g:
            g.add(t)
            case.derived.add(t)
            case.derived_by[t] = rule

    for rule, sparql in RULES:
        for t in g.query(sparql, initNs={"": TF, "vqa": VQA, "xsd": URIRef("http://www.w3.org/2001/XMLSchema#")}):
            add(rule, t)
    teeth = {int(f): t for t, f in g.query("SELECT ?t ?f WHERE { ?t a :Tooth ; :hasPosition/:fdiNumber ?f }",
                                            initNs={"": TF})}
    status = {f: str(g.value(t, VQA.status)) for f, t in teeth.items()}
    base = str(next(iter(teeth.values()))).rsplit("#", 1)[0] + "#" if teeth else None
    if base:
        regions(case, add, teeth, status, base)
        spans(add, teeth, status, base)
    cantilever(g, add)
    centroids(g, add)
    pulp_ratio(g, add)
    return case


def regions(case, add, teeth, status, base):
    """DF8: quadrant and jaw nodes, membership, charted."""
    groups = {f"quadrant{q}": [f for f in teeth if f // 10 == q] for q in (1, 2, 3, 4)}
    groups["jawUpper"] = [f for f in teeth if f // 10 in (1, 2)]
    groups["jawLower"] = [f for f in teeth if f // 10 in (3, 4)]
    for name, fdis in groups.items():
        r = URIRef(base + name)
        add("DF8", (r, RDF.type, VQA.Quadrant if name.startswith("quadrant") else VQA.Jaw))
        add("DF8", (r, RDF.type, VQA.Region))
        add("DF8", (r, VQA.charted, Literal(all(status[f] in ("present", "absent") for f in fdis))))
        for f in fdis:
            add("DF8", (teeth[f], VQA.inRegion, r))


def spans(add, teeth, status, base):
    """DF9: edentulous spans whose ends are known (a present tooth or the end of the arch)."""
    for jaw, order in ARCH.items():
        i = 0
        while i < len(order):
            if status.get(order[i]) != "absent":
                i += 1
                continue
            j = i
            while j + 1 < len(order) and status.get(order[j + 1]) == "absent":
                j += 1
            ends = [order[i - 1] if i > 0 else None, order[j + 1] if j + 1 < len(order) else None]
            if all(e is None or status.get(e) == "present" for e in ends):
                s = URIRef(f"{base}span{order[i]}_{order[j]}")
                add("DF9", (s, RDF.type, VQA.EdentulousSpan))
                add("DF9", (s, VQA.inJaw, URIRef(base + ("jawUpper" if jaw == "upper" else "jawLower"))))
                add("DF9", (s, VQA.fromSlot, teeth[order[i]]))
                add("DF9", (s, VQA.toSlot, teeth[order[j]]))
                add("DF9", (s, VQA.size, Literal(j - i + 1)))
                add("DF9", (s, VQA.freeEnd, Literal(None in ends)))
                for f in order[i:j + 1]:
                    add("DF9", (s, VQA.slot, teeth[f]))
            i = j + 1


def cantilever(g, add):
    """DF10: one-sided bridges."""
    index = {f: (jaw, k) for jaw, order in ARCH.items() for k, f in enumerate(order)}
    fdi = lambda t: int(g.value(g.value(t, TF.hasPosition), TF.fdiNumber))
    for b in g.subjects(RDF.type, TF.Bridge):
        sup = [index[fdi(t)] for t in g.objects(b, TF.supportTooth)]
        pon = [index[fdi(t)] for t in g.objects(b, TF.replacesTooth)]
        if not sup or not pon or len({j for j, _ in sup + pon}) > 1:
            continue
        lo, hi = min(k for _, k in sup), max(k for _, k in sup)
        add("DF10", (b, VQA.cantilever, Literal(all(k < lo for _, k in pon) or all(k > hi for _, k in pon))))


def centroids(g, add):
    """DF11: centroids of mask findings in mm, RAS+ patient axes."""
    sign = {"R": (0, 1), "L": (0, -1), "A": (1, 1), "P": (1, -1), "S": (2, 1), "I": (2, -1)}
    for f, c in g.subject_objects(TF.centroid):
        meta = next((g.value(g.value(s, TF.ofModality), TF.hasMetadata) for s in g.objects(f, TF.fromSource)
                     if (s, RDF.type, TF.SegmentationMask) in g), None)
        code, spacing = (g.value(meta, TF.orientationName), g.value(meta, TF.spacing)) if meta else (None, None)
        if not code or not spacing:
            continue
        ras = [0.0, 0.0, 0.0]
        for v, mm, letter in zip(map(float, str(c).split()), map(float, str(spacing).split()), str(code)):
            axis, s = sign[letter]
            ras[axis] = s * v * mm
        add("DF11", (f, VQA.centroidRAS, Literal(" ".join(f"{x:.1f}" for x in ras))))


def pulp_ratio(g, add):
    """DF12, in Python: the same rule as a SPARQL join takes rdflib about 30 s per case."""
    volume = {g.value(s, TF.aboutStructure): g.value(s, TF.volume) for s in g.subjects(RDF.type, TF.SegmentedStructure)}
    for p in g.subjects(RDF.type, TF.Pulp):
        pos = g.value(p, TF.hasPosition)
        t = next((t for t in g.subjects(TF.hasPosition, pos) if (t, RDF.type, TF.Tooth) in g), None)
        if volume.get(p) is not None and volume.get(t):
            add("DF12", (t, VQA.pulpToothRatio, Literal(round(volume[p].toPython() / volume[t].toPython(), 4))))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("case", type=Path, nargs="+", help="graph(s) of one case, e.g. its mask and report graphs")
    ap.add_argument("--ontology", type=Path, default=ONTOLOGY)
    ap.add_argument("--shapes", type=Path, default=SHAPES)
    ap.add_argument("--show", metavar="NODE", help="local name of a node, e.g. tooth36: print its derived facts")
    a = ap.parse_args()
    c = derive(load_case(a.case, a.ontology, a.shapes, shacl=False))
    per = defaultdict(int)
    for r in c.derived_by.values():
        per[r] += 1
    print(f"{c.name}: {len(c.derived)} derived triples:", ", ".join(f"{r} {n}" for r, n in sorted(per.items())))
    st = defaultdict(list)
    for t, s in c.graph.subject_objects(VQA.status):
        st[str(s)].append(int(c.graph.value(c.graph.value(t, TF.hasPosition), TF.fdiNumber)))
    for s in ("present", "absent", "unknown"):
        print(f"  {s:8}", " ".join(map(str, sorted(st[s]))))
    for t, note in c.graph.subject_objects(VQA.statusNote):
        print(f"  note: {t.split('#')[-1]} {note}")
    for r in sorted(c.graph.subjects(RDF.type, VQA.Region)):
        print(f"  {r.split('#')[-1]:10} charted={c.graph.value(r, VQA.charted)}")
    for s in sorted(c.graph.subjects(RDF.type, VQA.EdentulousSpan)):
        print(f"  span {s.split('#')[-1]} size={c.graph.value(s, VQA.size)} freeEnd={c.graph.value(s, VQA.freeEnd)}")
    if a.show:
        for t in sorted(t for t in c.derived if str(t[0]).endswith("#" + a.show)):
            print("  ", c.derived_by[t], " ".join(x.n3(c.graph.namespace_manager) for x in t))


if __name__ == "__main__":
    main()
