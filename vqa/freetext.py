"""F12 free-text questions (S12.1-S12.11): "Describe ..." questions whose answer is a short paragraph.

A question collects the findings of one district (a tooth, a jaw, a canal, a sinus) as atomic facts: one sentence
per finding and one per attribute, with the ontology class, the tooth or structure, the attributes, the graph node and
the evidence level. The record keeps them as "findings" (the ground truth of a fact-level evaluation such as RadFact);
vqa/describe.py has Claude write the paragraph ("answer", "answer_text") from them and checks it.

Rules (user, 2026-11-03):
- only determined facts: unknown ones are left out; no negative facts, except one sentence for a district with no
  finding when its absence is known (closed world for presence, D2): "empty" descriptions, kept few by balance.py;
- a district holding a finding SHACL flags, or only a probable one, gives no question (D4); the district is what
  the question describes (the fillings of a jaw are not blocked by a flagged crown), and the tooth a finding is on
  must not be flagged either; a "none" sentence needs the whole region free of warnings (closed world, D2);
- districts per jaw (not per quadrant too), per side for canals and sinuses, so no description repeats another.
Imported by generate.py, which registers the schemas.
"""
from rdflib import OWL, RDF, URIRef

from generate import (FIXED, JAWS, REGIONS, RELATION_MM, TF, Q, T, VQA, canal_distances, fixed_labels, schema,
                      side_of, usable)

JAW_OF = {"jawUpper": "upper", "jawLower": "lower"}
QUALITY_TEXT = {"adequate": "are filled to the apex", "underfilled": "are filled short of the apex",
                "overfilled": "are filled beyond the apex"}
ORIENT_TEXT = {"vertical": "is upright", "mesioangular": "is tilted mesially (mesioangular)",
               "distoangular": "is tilted distally (distoangular)", "horizontal": "lies horizontally",
               "inverted": "is inverted", "lingual": "is tilted lingually", "buccal": "is tilted buccally"}
DEVELOPMENT_TEXT = {"supernumerary": "is a supernumerary tooth", "deciduous": "is a retained deciduous tooth",
                    "open apex": "has an open apex", "incomplete root": "has a root that is not fully formed"}
PERIODONTAL_TEXT = {"horizontal bone loss": "shows horizontal bone loss", "vertical defect": "shows a vertical bone defect",
                    "furcation involvement": "shows furcation involvement",
                    "circumferential resorption": "shows circumferential bone resorption",
                    "pericoronal resorption": "shows pericoronal bone resorption",
                    "periradicular resorption": "shows periradicular bone resorption"}
CROWN_LESION_TEXT = {"follicular cyst": "has a follicular cyst around its crown",
                     "dentigerous cyst": "has a dentigerous cyst around its crown",
                     "pericoronitis": "shows pericoronitis around its crown"}
KIND_TEXT = {"granuloma": "a granuloma", "radicular cyst": "a radicular cyst", "inflammatory cyst": "an inflammatory cyst",
             "cementoma": "a cementoma", "residual cyst": "a residual cyst", "follicular cyst": "a follicular cyst",
             "lateral periodontal cyst": "a lateral periodontal cyst"}
DENSITY_TEXT = {"radiolucent": "radiolucent", "radiopaque": "radiopaque", "mixed": "of mixed density"}
MARGIN_TEXT = {"regular": "regular (well-defined) margins", "irregular": "irregular (ill-defined) margins"}
MORPHOLOGY_TEXT = {"cystic": "has a cystic appearance", "osteosclerosis": "shows osteosclerosis",
                   "condensing osteitis": "shows condensing osteitis", "cortical erosion": "erodes the cortex",
                   "cortical thinning": "thins the cortex", "cortical expansion": "expands the cortex",
                   "destructive": "has a destructive appearance"}
POSITION_TEXT = {"lingual": "on the lingual side", "centrolingual": "between the centre and the lingual side",
                 "central": "in the centre", "centrobuccal": "between the centre and the buccal side",
                 "buccal": "on the buccal side"}
DIMENSION_TEXT = {"vertical": "reduces the height of the ridge", "horizontal": "reduces the width of the ridge"}
ROMAN = ["I", "II", "III", "IV", "V", "VI"]
SKIP = {TF.ToothCanalDistance, TF.MandibularCanalCourse, TF.JawAtrophy, TF.PathologicalLesion}  # not about a tooth
DENTAL_RESTORATIONS = [TF.Crown, TF.Bridge, TF.Implant, TF.PostAndCore, TF.RemovableProsthesis, TF.HealingAbutment,
                       TF.OrthodonticAppliance]


# ---- facts -------------------------------------------------------------------------------------------------------

def local(n):
    return str(n).split("#")[-1]


def fact(c, statement, node, cls=None, subject=None, **attrs):
    """One atomic fact of a description."""
    prov = c.case.provenance(node) if (node, RDF.type, TF.Finding) in c.g else {}
    return {"statement": statement, "class": local(cls or c.cls(node) or ""), "subject": subject,
            "attributes": {k: v for k, v in attrs.items() if v is not None}, "node": local(node),
            "level": prov.get("level"), "_node": node}


def teeth_text(fdis):
    fdis = sorted(fdis)
    if len(fdis) == 1:
        return f"tooth {fdis[0]}"
    return "teeth " + (", ".join(map(str, fdis[:-1])) + " and " + str(fdis[-1]))


def values(c, node, prop):
    return sorted(str(v) for v in c.g.objects(node, prop))


def fdi_of(c, t):
    return int(c.g.value(c.g.value(t, TF.hasPosition), TF.fdiNumber))


def roles(c, f):
    """(on, supports, replaces): FDI numbers of the teeth a finding sits on, supports, replaces."""
    sup, rep = c.fdis(f, TF.supportTooth), c.fdis(f, TF.replacesTooth)
    on = [x for x in c.fdis(f, TF.aboutStructure) if x not in sup and x not in rep]
    return on, sup, rep


def jaw_of_finding(c, f):
    for s in c.g.objects(f, TF.aboutStructure):
        if (s, RDF.type, TF.Jawbone) in c.g:
            return str(c.g.value(c.g.value(s, TF.hasPosition), TF.jaw))
    return None


def restoration_facts(c, f):
    """Facts of a restoration or appliance: what it is and which teeth it sits on, supports or replaces."""
    cls = c.cls(f)
    on, sup, rep = roles(c, f)
    imp = any(True for _ in c.g.objects(f, TF.aboutImplant))
    teeth = sorted(set(on + sup + rep))
    jaw = jaw_of_finding(c, f)
    where = f"in the {jaw} jaw" if jaw and not teeth else None
    out = []
    if cls == TF.Crown:
        if rep:
            out.append(f"A crown{' on an implant' if imp else ''} replaces {teeth_text(rep)}.")
        elif on:
            out.append(f"{teeth_text(on).capitalize()} {'has' if len(on) == 1 else 'have'} a crown"
                       f"{' supported by an implant' if imp else ''}.")
        elif where:
            out.append(f"A crown is present {where}.")
    elif cls == TF.Bridge:
        if sup and rep:
            out.append(f"A bridge supported by {teeth_text(sup)} replaces {teeth_text(rep)}.")
        elif rep:
            out.append(f"A bridge replaces {teeth_text(rep)}.")
        elif sup:
            out.append(f"{teeth_text(sup).capitalize()} support a bridge." if len(sup) > 1
                       else f"Tooth {sup[0]} supports a bridge.")
        elif where:
            out.append(f"A bridge is present {where}.")
        if out and c.g.value(f, VQA.cantilever) is not None and c.g.value(f, VQA.cantilever).toPython():
            out.append(f"The bridge {'replacing ' + teeth_text(rep) if rep else ''} is a cantilever bridge.".replace("  ", " "))
    elif cls == TF.Implant:
        name = f"the implant replacing {teeth_text(rep)}" if rep else "the implant"
        if rep:
            out.append(f"An implant replaces {teeth_text(rep)}.")
        elif where:
            out.append(f"An implant is present {where}.")
        if out:
            if "true" in values(c, f, TF.periImplantResorption):
                out.append(f"There is bone loss around {name} (peri-implant resorption).")
            q = values(c, f, TF.treatmentQuality)
            if q == ["adequate"]:
                out.append(f"{name.capitalize()} is well osseointegrated.")
            elif q == ["inadequate"]:
                out.append(f"{name.capitalize()} is judged inadequate (failed or poor osseointegration, or "
                           f"peri-implantitis).")
    elif cls == TF.PostAndCore:
        if on or teeth:
            out.append(f"{teeth_text(on or teeth).capitalize()} {'has' if len(on or teeth) == 1 else 'have'} a post "
                       f"and core.")
    elif cls == TF.RemovableProsthesis:
        if rep:
            out.append(f"A removable prosthesis replaces {teeth_text(rep)}"
                       + (f", supported by {teeth_text(sup)}." if sup else "."))
        elif where:
            out.append(f"A complete removable denture is present {where}.")
        elif sup:
            out.append(f"{teeth_text(sup).capitalize()} support{'s' if len(sup) == 1 else ''} a removable prosthesis.")
    elif cls == TF.HealingAbutment:
        if rep or teeth:
            out.append(f"A healing abutment is placed at {teeth_text(rep or teeth)}.")
    elif cls == TF.OrthodonticAppliance:
        if teeth:
            out.append(f"An orthodontic appliance is present on {teeth_text(teeth)}.")
        elif where:
            out.append(f"An orthodontic appliance is present {where}.")
    attrs = {"on": on or None, "supports": sup or None, "replaces": rep or None, "on_implant": imp or None}
    return [fact(c, s, f, cls, subject=teeth_text(teeth) if teeth else (f"{jaw} jaw" if jaw else None), **attrs)
            for s in out]


def tooth_finding_facts(c, f, fdi, kinds):
    """Facts of a report finding about one tooth, by kind: treatment, lesion, development, periodontal, residue."""
    cls, tooth, out = c.cls(f), f"tooth {fdi}", []
    T_ = tooth.capitalize()

    def add(kind, statement, **attrs):
        if kind in kinds:
            out.append(fact(c, statement, f, cls, subject=tooth, **attrs))
    if cls == TF.Filling:
        add("treatment", f"{T_} has a filling.")
    elif cls == TF.EndodonticTreatment:
        add("treatment", f"{T_} has had root canal treatment.")
        for q in values(c, f, TF.treatmentQuality):
            add("treatment", f"The root canals of {tooth} {QUALITY_TEXT[q]}." if q in QUALITY_TEXT
                else f"The root canal filling of {tooth} is inadequate.", treatmentQuality=q)
    elif cls == TF.Caries:
        add("lesion", f"{T_} has caries.")
        for v in values(c, f, TF.severity):
            add("lesion", f"The caries of {tooth} is {v}.", severity=v)
    elif cls == TF.PeriapicalLesion:
        add("lesion", f"{T_} has a periapical lesion.")
        for v in values(c, f, TF.radiodensity):
            add("lesion", f"The periapical lesion of {tooth} is {DENSITY_TEXT.get(v, v)}.", radiodensity=v)
        for v in values(c, f, TF.lesionKind):
            add("lesion", f"The periapical lesion of {tooth} is consistent with {KIND_TEXT.get(v, v)}.", lesionKind=v)
        for v in values(c, f, TF.lesionMargins):
            add("lesion", f"The periapical lesion of {tooth} has {MARGIN_TEXT.get(v, v)}.", lesionMargins=v)
    elif cls == TF.RootResidue:
        add("residue", f"A root residue remains in the position of {tooth}.")
    elif cls == TF.ToothDevelopmentPathology:
        for v in values(c, f, TF.eruptionStatus):
            add("development", f"{T_} is {v}.", eruptionStatus=v)
        for v in values(c, f, TF.boneInclusion):
            add("development", f"{T_} is {'fully' if v == 'full' else 'partially'} covered by bone.", boneInclusion=v)
        for v in values(c, f, TF.toothOrientation):
            if v in ORIENT_TEXT:
                add("development", f"{T_} {ORIENT_TEXT[v]}.", toothOrientation=v)
        for v in values(c, f, TF.developmentFeature):
            if v in DEVELOPMENT_TEXT:
                add("development", f"{T_} {DEVELOPMENT_TEXT[v]}.", developmentFeature=v)
        for v in values(c, f, TF.lesionKind):
            if v in CROWN_LESION_TEXT:
                add("development", f"{T_} {CROWN_LESION_TEXT[v]}.", lesionKind=v)
        for x in c.fdis(f, TF.relatedTooth):
            if x != fdi:  # a tooth impacting on itself is a parsing slip (F040, 47), not a fact
                add("development", f"{T_} impacts on tooth {x}.", relatedTooth=x)
        feats = values(c, f, TF.periodontalFeature)
        for v in feats:
            if v in PERIODONTAL_TEXT:
                add("periodontal", f"{T_} {PERIODONTAL_TEXT[v]}.", periodontalFeature=v)
        if feats:
            for v in values(c, f, TF.severity):
                add("periodontal", f"The bone loss around {tooth} is {v}.", severity=v)
    return out


def canal_relation_facts(c, fdi):
    """The roots of a lower tooth in close relationship with the canal: the mask distance <= RELATION_MM, else the
    report's contact words (where the mask gives no distance)."""
    if fdi // 10 not in (3, 4):
        return []
    side = side_of(fdi)
    d = canal_distances(c).get(fdi)
    if d is not None:
        dist, f, _ = d
        if dist <= RELATION_MM:
            return [fact(c, f"The roots of tooth {fdi} are in close relationship with the {side} mandibular canal "
                            f"({dist:.1f} mm).", f, TF.ToothCanalDistance, subject=f"tooth {fdi}", distance=dist)]
        return []
    if any(True for x in c.g.subjects(TF.aboutStructure, c.teeth[fdi]) if (x, RDF.type, TF.ToothCanalDistance) in c.g):
        return []  # measured but flagged: neither source
    out = []
    for f in sorted(c.g.subjects(RDF.type, TF.MandibularCanalCourse)):
        if fdi not in c.fdis(f, TF.relatedTooth) or not usable(c, f):
            continue
        canal = c.g.value(f, TF.aboutStructure)
        if str(c.g.value(c.g.value(canal, TF.hasPosition), TF.side)) != side:
            continue
        for v in values(c, f, TF.canalToothContact):
            if v in ("contact", "close"):
                out.append(fact(c, f"The roots of tooth {fdi} are in close relationship with the {side} mandibular "
                                   f"canal.", f, subject=f"tooth {fdi}", canalToothContact=v))
            elif v == "between roots":
                out.append(fact(c, f"The {side} mandibular canal runs between the roots of tooth {fdi}.", f,
                                subject=f"tooth {fdi}", canalToothContact=v))
    return out[:1]


def status_facts(c, fdi):
    t, st = c.teeth[fdi], c.status.get(fdi)
    out = []
    if st == "present":  # the tooth's segment: the mask shows it
        seg = sorted(x for x in c.g.subjects(TF.aboutStructure, t) if (x, RDF.type, TF.SegmentedStructure) in c.g)
        out.append(fact(c, f"Tooth {fdi} is present.", seg[0] if seg else t, TF.Tooth, subject=f"tooth {fdi}",
                        status="present"))
    elif st == "absent":
        sockets = [f for f in c.g.subjects(TF.aboutStructure, t) if (f, RDF.type, TF.PostExtractionSocket) in c.g]
        absences = [f for f in c.g.subjects(TF.aboutStructure, t) if (f, RDF.type, TF.ToothAbsence) in c.g
                    and usable(c, f)]
        node = sorted(absences)[0] if absences else t
        x = fact(c, f"Tooth {fdi} is missing.", node, TF.ToothAbsence, subject=f"tooth {fdi}", status="absent")
        if not absences:
            x["level"] = "D"  # not segmented in the scanned lower jaw (derived.py DF4)
        out.append(x)
        for s in sorted(sockets):
            if usable(c, s):
                out.append(fact(c, f"A post-extraction socket is visible at tooth {fdi}.", s, subject=f"tooth {fdi}"))
    return out


def about(c, fdi):
    """Findings about a tooth slot (any role), other than absences and measures."""
    t = c.teeth[fdi]
    return sorted(f for f in set(c.g.subjects(TF.aboutStructure, t)) if (f, RDF.type, TF.Finding) in c.g
                  and (f, RDF.type, TF.SegmentedStructure) not in c.g and (f, RDF.type, TF.ToothAbsence) not in c.g
                  and c.cls(f) not in SKIP)


def clean_tooth(c, fdi):
    """No flagged or probable finding on the tooth, its segment, or the findings about it."""
    t = c.teeth[fdi]
    nodes = [t, *c.g.subjects(TF.aboutStructure, t), *c.g.subjects(TF.relatedTooth, t)]
    return not any(c.case.flagged(n) or ((n, RDF.type, TF.Finding) in c.g and c.case.provenance(n)["probable"])
                   for n in nodes)


def tooth_ok(c, fdi):
    """The tooth's identity and status are reliable: neither it, its segments nor its absences are flagged or
    probable."""
    t = c.teeth[fdi]
    nodes = [t] + [x for x in c.g.subjects(TF.aboutStructure, t)
                   if (x, RDF.type, TF.SegmentedStructure) in c.g or (x, RDF.type, TF.ToothAbsence) in c.g]
    return not any(c.case.flagged(n) or ((n, RDF.type, TF.Finding) in c.g and c.case.provenance(n)["probable"])
                   for n in nodes)


def findings_ok(c, fs):
    """Every finding described is usable, and so are the teeth it is on, supports or replaces."""
    return all(usable(c, f) and all(tooth_ok(c, x) for x in set(sum(roles(c, f), []))) for f in fs)


def closed(c, region, classes, fixed=False):
    """Absence known for these classes in the region (D2): presence closed world, and for the fixed restorations the
    mask + reports one."""
    return (not fixed or c.is_complete(FIXED, region)) and all(c.absent_known(k, region) for k in classes)


def declared(c, cls):
    return (cls, RDF.type, OWL.Class) in c.g


def tooth_description(c, fdi):
    """Every fact about one tooth: status, restorations, treatments, lesions, root residue, development, periodontium,
    relation to the mandibular canal."""
    facts = status_facts(c, fdi)
    seen = set()
    for f in about(c, fdi):
        if c.cls(f) in DENTAL_RESTORATIONS:
            for x in restoration_facts(c, f):
                if x["statement"] not in seen:
                    seen.add(x["statement"])
                    facts.append(x)
        else:
            facts += tooth_finding_facts(c, f, fdi, {"treatment", "lesion", "residue", "development", "periodontal"})
    return facts + canal_relation_facts(c, fdi)


def empty_tooth(c, fdi):
    """A present tooth with nothing on it, where that is known."""
    q = f"quadrant{fdi // 10}"
    if not closed(c, q, [k for k in (TF.PostAndCore, TF.Filling, TF.EndodonticTreatment, TF.Caries, TF.PeriapicalLesion)
                         if declared(c, k)], fixed=True):
        return None
    return fact(c, f"No restoration, filling, root canal treatment, caries or periapical lesion is found on tooth "
                   f"{fdi}.", c.teeth[fdi], TF.Tooth, subject=f"tooth {fdi}", empty=True)


def emit(sid, text, facts, params, box=None, empty=False):
    """The question: findings in the record, no answer yet (vqa/describe.py writes it)."""
    nodes = []
    for x in facts:
        n = x.pop("_node")
        if n not in nodes:
            nodes.append(n)
    return Q(sid, text, None, [], f"describe: {len(facts)} facts", nodes, params, box=box,
             findings=facts, empty=empty)


def jaw_regions():
    return [(r, JAW_OF[r]) for r in JAWS]


# ---- schemas -----------------------------------------------------------------------------------------------------

@schema("S12.1")
def s12_1(c):
    """Dental status of a jaw: every slot present or missing, post-extraction sockets, root residues."""
    for r, jaw in jaw_regions():
        if not c.charted(r) or not all(tooth_ok(c, x) for x in c.slots(r)):
            continue
        residues = [f for x in sorted(c.slots(r)) for f in about(c, x) if c.cls(f) == TF.RootResidue]
        if not findings_ok(c, residues):
            continue
        facts = []
        for fdi in sorted(c.slots(r)):
            facts += status_facts(c, fdi)
            for f in about(c, fdi):
                facts += tooth_finding_facts(c, f, fdi, {"residue"})
        yield emit("S12.1", T("Describe the dental status of the {region}.", region=REGIONS[r]), facts,
                   {"region": r})


@schema("S12.2")
def s12_2(c):
    """One tooth: everything known about it."""
    for fdi in sorted(c.teeth):
        if c.status.get(fdi) == "unknown" and not about(c, fdi) or not clean_tooth(c, fdi):
            continue
        facts = tooth_description(c, fdi)
        empty = False
        if c.status.get(fdi) == "present" and len(facts) == 1:
            e = empty_tooth(c, fdi)
            if e is None:
                continue
            facts.append(e)
            empty = True
        if facts:
            yield emit("S12.2", T("Describe tooth {fdi}.", fdi=fdi), facts, {"fdi": fdi}, empty=empty)


@schema("S12.3")
def s12_3(c):
    """The tooth or the fixed restoration in the box (grounded descriptions)."""
    from generate import boxes, box_list
    for t, b in boxes(c, ":Tooth"):
        fdi = fdi_of(c, t)
        if c.status.get(fdi) != "present" or not clean_tooth(c, fdi):
            continue
        facts = tooth_description(c, fdi)
        empty = False
        if len(facts) == 1:
            e = empty_tooth(c, fdi)
            if e is None:
                continue
            facts.append(e)
            empty = True
        yield emit("S12.3", T("Describe the tooth in the box."), facts, {"object": "tooth", "fdi": fdi},
                   box=box_list(b), empty=empty)
    for f, b in boxes(c, FIXED):
        if c.case.flagged(f) or c.case.provenance(f)["probable"]:
            continue
        teeth = sorted(set(sum(roles(c, f), [])))
        if not all(clean_tooth(c, x) for x in teeth):
            continue
        facts = restoration_facts(c, f)
        if facts:
            yield emit("S12.3", T("Describe the restoration in the box."), facts,
                       {"object": c.label(c.cls(f)), "fdi": teeth[0] if teeth else None}, box=box_list(b))


def region_findings(c, region, classes):
    """Findings of these classes on the teeth of a region, or about its jawbone; each once, in tooth order."""
    found = []
    for fdi in sorted(c.slots(region)):
        for f in about(c, fdi):
            if c.cls(f) in classes and f not in found:
                found.append(f)
    jaw = JAW_OF.get(region)
    for cls in classes:
        for f in sorted(c.g.subjects(RDF.type, cls)):
            if f not in found and jaw and jaw_of_finding(c, f) == jaw and not c.fdis(f, TF.aboutStructure):
                found.append(f)
    return found


@schema("S12.4")
def s12_4(c):
    """Prosthetic restorations and appliances of a jaw."""
    classes = [k for k in DENTAL_RESTORATIONS if declared(c, k)]
    for r, jaw in jaw_regions():
        if not c.scanned(r):
            continue
        fs = region_findings(c, r, classes)
        if not findings_ok(c, fs):
            continue
        facts, seen = [], set()
        for f in fs:
            for x in restoration_facts(c, f):
                if x["statement"] not in seen:
                    seen.add(x["statement"])
                    facts.append(x)
        empty = False
        if not facts:
            if not closed(c, r, [k for k in classes if k not in (TF.Crown, TF.Bridge, TF.Implant)], fixed=True):
                continue
            facts = [fact(c, f"No prosthetic restorations or orthodontic appliances are present in the {jaw} jaw.",
                          c.region(r), TF.Restoration, subject=f"{jaw} jaw", empty=True)]
            empty = True
        yield emit("S12.4", T("Describe the prosthetic restorations in the {region}.", region=REGIONS[r]), facts,
                   {"region": r}, empty=empty)


def tooth_kind_schema(sid, frame, kinds, classes, empty_text, closed_classes):
    """A jaw-level description of report findings about teeth: treatments, lesions, periodontium..."""
    def gen(c):
        cls_ok = [k for k in classes if declared(c, k)]
        if not cls_ok:
            return
        for r, jaw in jaw_regions():
            if not c.scanned(r):
                continue
            fs = [(fdi, f) for fdi in sorted(c.slots(r)) for f in about(c, fdi) if c.cls(f) in cls_ok]
            if not findings_ok(c, [f for _, f in fs]):
                continue
            facts = []
            for fdi, f in fs:
                facts += tooth_finding_facts(c, f, fdi, kinds)
            empty = False
            if not facts:
                if not empty_text or not closed_classes or not closed(c, r, [k for k in closed_classes if declared(c, k)]):
                    continue
                facts = [fact(c, empty_text.format(jaw=jaw), c.region(r), closed_classes[0], subject=f"{jaw} jaw",
                              empty=True)]
                empty = True
            yield emit(sid, T(frame, region=REGIONS[r]), facts, {"region": r}, empty=empty)
    schema(sid)(gen)
    return gen


tooth_kind_schema("S12.5", "Describe the fillings and root canal treatments in the {region}.", {"treatment"},
                  [TF.Filling, TF.EndodonticTreatment], "No fillings or root canal treatments are present in the {jaw} jaw.",
                  [TF.Filling, TF.EndodonticTreatment])
tooth_kind_schema("S12.6", "Describe the caries and periapical lesions in the {region}.", {"lesion"},
                  [TF.Caries, TF.PeriapicalLesion], "No caries or periapical lesions are found in the {jaw} jaw.",
                  [TF.Caries, TF.PeriapicalLesion])
tooth_kind_schema("S12.11", "Describe the periodontal status of the {region}.", {"periodontal"},
                  [TF.ToothDevelopmentPathology], None, None)


@schema("S12.7")
def s12_7(c):
    """Impacted and partially erupted teeth of a jaw: development findings and relation to the canal."""
    if not declared(c, TF.ToothDevelopmentPathology):
        return
    for r, jaw in jaw_regions():
        if not c.scanned(r):
            continue
        dev = [f for x in sorted(c.slots(r)) for f in about(c, x) if c.cls(f) == TF.ToothDevelopmentPathology]
        if not findings_ok(c, dev):
            continue
        facts = []
        for fdi in sorted(c.slots(r)):
            fs = [f for f in about(c, fdi) if c.cls(f) == TF.ToothDevelopmentPathology
                  and set(values(c, f, TF.eruptionStatus)) & {"impacted", "partially erupted"}]
            for f in fs:
                facts += tooth_finding_facts(c, f, fdi, {"development"})
            if fs:
                facts += canal_relation_facts(c, fdi)
        if facts:
            yield emit("S12.7", T("Describe the impacted teeth in the {region}.", region=REGIONS[r]), facts,
                       {"region": r})


@schema("S12.8")
def s12_8(c):
    """A mandibular canal: its course in the reports, the teeth whose roots are close to it."""
    if not declared(c, TF.MandibularCanalCourse):
        return
    for side in ("left", "right"):
        canals = [n for n in c.g.subjects(RDF.type, TF.AlveolarCanal)
                  if str(c.g.value(c.g.value(n, TF.hasPosition), TF.side)) == side]
        if len(canals) != 1 or c.case.flagged(canals[0]):
            continue
        canal = canals[0]
        courses = sorted(f for f in c.g.subjects(TF.aboutStructure, canal) if (f, RDF.type, TF.MandibularCanalCourse) in c.g)
        if any(not usable(c, f) for f in courses):
            continue
        facts, name = [], f"the {side} mandibular canal"
        for prop, text in ((TF.canalPosition, lambda v: f"runs {POSITION_TEXT.get(v, v)} of the mandibular body"),
                           (TF.canalDepth, lambda v: "runs close to the alveolar crest" if v == "superficial"
                            else "runs deep, below the root apices"),
                           (TF.regularCourse, lambda v: "has a regular course" if v == "true" else "has an irregular course"),
                           (TF.canalVariant, lambda v: "is bifid" if v == "bifid" else "has an anterior loop")):
            vals = sorted({v for f in courses for v in values(c, f, prop)})
            if len(vals) == 1:  # sentences that disagree are left out
                f = next(f for f in courses if vals[0] in values(c, f, prop))
                facts.append(fact(c, f"{name.capitalize()} {text(vals[0])}.", f, subject=name,
                                  **{local(prop): vals[0]}))
        for fdi in sorted(x for x in c.teeth if x // 10 == (3 if side == "left" else 4)):
            if tooth_ok(c, fdi):
                facts += canal_relation_facts(c, fdi)
        if facts:
            yield emit("S12.8", T("Describe the {side} mandibular canal.", side=side), facts, {"side": side})


@schema("S12.9")
def s12_9(c):
    """A maxillary sinus: its pathology, or none where that is known (as S13.5)."""
    if not declared(c, TF.SinusPathology):
        return
    for side in ("left", "right"):
        sinus = [n for n in c.g.subjects(RDF.type, TF.MaxillarySinus)
                 if str(c.g.value(c.g.value(n, TF.hasPosition), TF.side)) == side]
        if len(sinus) != 1:
            continue
        s = sinus[0]
        fs = sorted(f for f in c.g.subjects(TF.aboutStructure, s) if (f, RDF.type, TF.SinusPathology) in c.g)
        if c.case.flagged(s) or any(not usable(c, f) for f in fs):
            continue
        name, facts, empty = f"the {side} maxillary sinus", [], False
        for f in fs:
            facts.append(fact(c, f"{name.capitalize()} shows a pathology.", f, subject=name))
            for v in values(c, f, TF.severity):
                facts.append(fact(c, f"The pathology of {name} is {v}.", f, subject=name, severity=v))
            for v in values(c, f, TF.radiodensity):
                facts.append(fact(c, f"The content of {name} is {DENSITY_TEXT.get(v, v)}.", f, subject=name,
                                  radiodensity=v))
        if not fs:
            segmented = any((x, RDF.type, TF.SegmentedStructure) in c.g for x in c.g.subjects(TF.aboutStructure, s))
            if not c.reports or not segmented:
                continue
            facts, empty = [fact(c, f"{name.capitalize()} shows no pathology.", s, TF.MaxillarySinus, subject=name,
                                 empty=True)], True
        yield emit("S12.9", T("Describe the {side} maxillary sinus.", side=side), facts, {"side": side}, empty=empty)


@schema("S12.10")
def s12_10(c):
    """The bone of a jaw: atrophy of the ridge, bone lesions not at a root apex."""
    classes = [k for k in (TF.JawAtrophy, TF.PathologicalLesion) if declared(c, k)]
    for r, jaw in jaw_regions():
        if not c.scanned(r):
            continue
        fs = sorted(f for k in classes for f in c.g.subjects(RDF.type, k) if jaw_of_finding(c, f) == jaw)
        if not fs or any(not usable(c, f) for f in fs):
            continue
        facts = []
        for f in fs:
            teeth = c.fdis(f, TF.relatedTooth)
            if c.cls(f) == TF.JawAtrophy:
                where = f"the alveolar ridge in the region of {teeth_text(teeth)}" if teeth else f"the {jaw} jaw"
                facts.append(fact(c, f"There is bone atrophy of {where}.", f, subject=where, region=teeth or None))
                for v in values(c, f, TF.severity):
                    facts.append(fact(c, f"The bone atrophy of {where} is {v}.", f, subject=where, severity=v))
                dims = values(c, f, TF.atrophyDimension)
                if len(dims) == 2:
                    facts.append(fact(c, f"The bone atrophy of {where} reduces both the height and the width of the "
                                         f"ridge.", f, subject=where, atrophyDimension="both"))
                elif dims:
                    facts.append(fact(c, f"The bone atrophy of {where} {DIMENSION_TEXT[dims[0]]}.", f, subject=where,
                                      atrophyDimension=dims[0]))
                for v in values(c, f, TF.cawoodHowellClass):
                    facts.append(fact(c, f"The ridge in {where.replace('the alveolar ridge in ', '')} corresponds to "
                                         f"Cawood–Howell class {ROMAN[int(v) - 1]}.", f, subject=where,
                                      cawoodHowellClass=int(v)))
            else:
                where = f"near {teeth_text(teeth)}" if teeth else f"in the {jaw} jaw"
                name = f"the bone lesion {where}"
                facts.append(fact(c, f"There is a bone lesion {where}.", f, subject=name, region=teeth or None))
                for v in values(c, f, TF.radiodensity):
                    facts.append(fact(c, f"The bone lesion {where} is {DENSITY_TEXT.get(v, v)}.", f, subject=name,
                                      radiodensity=v))
                for v in values(c, f, TF.lesionKind):
                    facts.append(fact(c, f"The bone lesion {where} is consistent with {KIND_TEXT.get(v, v)}.", f,
                                      subject=name, lesionKind=v))
                for v in values(c, f, TF.lesionMargins):
                    facts.append(fact(c, f"The bone lesion {where} has {MARGIN_TEXT.get(v, v)}.", f, subject=name,
                                      lesionMargins=v))
                for v in values(c, f, TF.lesionMorphology):
                    if v in MORPHOLOGY_TEXT:
                        facts.append(fact(c, f"The bone lesion {where} {MORPHOLOGY_TEXT[v]}.", f, subject=name,
                                          lesionMorphology=v))
        if facts:
            yield emit("S12.10", T("Describe the bone of the {region}.", region=REGIONS[r]), facts, {"region": r})
