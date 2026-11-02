#!/usr/bin/env python3
"""Merge the mouth graphs of each case from several parsers into one.

    python parser/merge.py OUT IN [IN ...] [--jobs N]

OUT/<case>.ttl gets every triple of <case>.ttl in every input folder IN. The parsers name the patient, its scans
and its structures alike (mask_parser.add_structure), so their findings meet on the same nodes.

Findings that say the same thing are then merged into one finding with all their sources: from different sources,
or from one report describing an object more than once (a bridge by its span, then by one of its abutments).
In a case with report findings, an LLM (report_parser.ask, so LLM_API_KEY is needed) groups the findings
describing the same object, and a group is merged only if its findings are of one class, hold at most one mask
finding (each has its own geometry), are chained by shared teeth, give no tooth two roles (sits on / supports /
replaces; a bridge given only by its span agrees with any role) and judge it alike (an implant's :treatmentQuality).
The merged finding keeps the node of its mask
finding, and so its geometry, and gets the sources, tooth roles and quotes of all. Findings that disagree stay
apart, each with its own source: shapes.ttl flags them for a clinician to decide (:SourcesDisagreeShape).
Fillings, endodontic treatments, caries, periapical lesions, sinus pathologies, mandibular canal and condyle
findings, root residues, post-extraction sockets, jaw atrophies, pathological lesions and tooth development
pathologies are left as they are: there is no mask finding to merge them with, and report_parser merged them already
on their tooth, side or jaw (report_parser.BY_KEY).
"""
import argparse
import json
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rdflib import RDF, RDFS, Graph

from mask_parser import TF
from report_parser import ARCHES, BY_KEY, ask

ROLES = {TF.aboutStructure: "about", TF.supportTooth: "supports", TF.replacesTooth: "replaces"}
GEOMETRY = (TF.boundingBox, TF.centroid, TF.volume, TF.segmentationLabel)

PROMPT = """These findings describe one patient's mouth. They come from different sources: the segmentation mask \
of a CBCT scan, and the radiology reports of the same scan. Teeth are FDI numbers; "about" is the tooth a crown \
or post sits on (for a bridge: teeth of its span, roles not given), "supports" the abutments of a bridge, \
"replaces" the slots of missing teeth that a pontic, implant or crown on an implant stands in.

Group the findings that say the same thing: the same object (the same crown, bridge, implant...) on the same \
teeth, from different sources or from one report describing it more than once (a bridge by its span in one \
sentence and by one of its abutments in another), with nothing in one contradicting the other. A finding that is \
only less precise (a bridge given by its span, without abutments and pontics) says the same thing as a precise one. \
A group holds findings of one class (a bridge and its crowns, or an implant and its crown, are different objects) \
and at most one finding of the segmentation mask. Do not group findings that disagree, e.g. a \
crown sitting on a tooth in one and replacing it in the other, a bridge with other abutments, or an implant of \
another quality: they stay apart and a clinician will decide. Each finding goes in at most one group; list only groups of two or more findings.

{findings}"""


def warn(msg):
    print(msg, file=sys.stderr)


def local(t):
    return str(t).split("#")[-1]


def describe(g):
    """{finding node: description for the LLM} of the case's findings, segments, tooth-canal distances and BY_KEY
    classes aside."""
    fdi = lambda t: g.value(g.value(t, TF.hasPosition), TF.fdiNumber)
    out = {}
    for f in sorted(set(g.subjects(TF.fromSource, None))):
        types = [local(c) for c in g.objects(f, RDF.type)]
        if {"SegmentedStructure", "ToothCanalDistance", *BY_KEY} & set(types):
            continue
        d = out[f] = {"id": local(f), "class": types[0], "sources": sorted(str(g.value(s, TF.filename)) for s in g.objects(f, TF.fromSource))}
        for p, role in ROLES.items():
            d[role] = sorted(int(fdi(t)) for t in g.objects(f, p) if fdi(t) is not None)
        d["jaw"] = sorted(local(t) for t in g.objects(f, TF.aboutStructure) if fdi(t) is None)
        d["on implant"] = sorted(local(i) for i in g.objects(f, TF.aboutImplant))
        if quality := sorted(map(str, g.objects(f, TF.treatmentQuality))):
            d["quality"] = quality
        d["quotes"] = sorted(map(str, g.objects(f, RDFS.comment)))
    return out


def confirm_probable(g, case, warn):
    """Resolves the probable tooth absences (teeth read into a vague statement). Where the mask shows the tooth (a
    segment of it, or a mask finding on it or supported by it), or a finding of a report names it (a filling on it,
    an abutment...; not a bridge given by its span, which holds its pontics), the absence is dropped; elsewhere it
    stands, no longer probable, with the mask as a second source. Without a mask they stay probable."""
    masks = set(g.subjects(RDF.type, TF.SegmentationMask))
    findings = set(g.subjects(TF.fromSource, None))
    shown = {t for f in findings if set(g.objects(f, TF.fromSource)) & masks
             for p in (TF.aboutStructure, TF.supportTooth) for t in g.objects(f, p)}
    named = {t for f in findings if (f, TF.probable, None) not in g and (f, RDF.type, TF.ToothAbsence) not in g
             for p in (TF.supportTooth,) + (() if (f, RDF.type, TF.Bridge) in g else (TF.aboutStructure,))
             for t in g.objects(f, p)}
    for f in list(g.subjects(TF.probable, None)):
        if (f, RDF.type, TF.ToothAbsence) not in g or not g.value(f, TF.probable).toPython():
            continue
        tooth = g.value(f, TF.aboutStructure)
        if tooth in shown | named:
            warn(f"{case}: probable absence of {local(tooth)} dropped: {'the mask shows it' if tooth in shown else 'a report names it'}")
            g.remove((f, None, None))
            g.remove((None, None, f))
        elif masks:
            g.remove((f, TF.probable, None))
            for m in masks:
                g.add((f, TF.fromSource, m))


NEAR = {t: {t, *a[max(i - 1, 0):i + 2]} for a in ARCHES for i, t in enumerate(a)}  # a tooth and its arch neighbours


def linked(d):
    """Whether the findings d are chained by shared teeth (or jaws): each shares one with another, all in one chain.
    The parts of a device spanning teeth (a bridge's abutment and pontic) need only be neighbours on the arch."""
    teeth = [{*x["about"], *x["supports"], *x["replaces"], *x["jaw"]} for x in d]
    spans = d[0]["class"] in ("Bridge", "RemovableProsthesis", "OrthodonticAppliance")
    reach = [{n for t in ts for n in NEAR.get(t, {t})} if spans else ts for ts in teeth]
    reached, todo = {0}, [0]
    while todo:
        i = todo.pop()
        new = {j for j in range(len(d)) if j not in reached and reach[i] & teeth[j]}
        reached |= new
        todo += new
    return len(reached) == len(d)


def consolidate(g, case, warn):
    """Merges in g the findings that say the same thing (see the module docstring).
    Returns the tokens the LLM generated, None when the case needed no LLM."""
    found = describe(g)
    masks = set(g.subjects(RDF.type, TF.SegmentationMask))
    if len(found) < 2 or not any((s, RDF.type, TF.TextReport) in g for f in found for s in g.objects(f, TF.fromSource)):
        return None  # nothing to group: a mask's findings are all different objects
    ids = {d["id"]: f for f, d in found.items()}
    schema = {"type": "object", "required": ["groups"], "additionalProperties": False, "properties": {"groups": {
        "type": "array", "items": {"type": "array", "items": {"enum": sorted(ids)}}}}}  # structured outputs reject minItems 2
    answer, tokens = ask(PROMPT.format(findings="\n".join(json.dumps(d) for d in found.values())), schema)
    used = set()
    for group in answer["groups"]:
        if len(group) < 2:  # a group of one says nothing
            continue
        members = list(dict.fromkeys(ids[i] for i in group))
        d = [found[m] for m in members]
        roles = defaultdict(set)
        for x in d:
            for role in ROLES.values():
                for t in x[role]:
                    roles[t].add(role)
        loose = {"about"} if d[0]["class"] == "Bridge" else set()  # a span agrees with any role
        why = ("in another group" if used & set(members) else
               "of different classes" if len({x["class"] for x in d}) > 1 else
               "qualities disagree" if len({q for x in d for q in x.get("quality", [])}) > 1 else
               "two from the mask" if sum(bool(set(g.objects(m, TF.fromSource)) & masks) for m in members) > 1 else
               "no tooth in common" if not linked(d) else
               "tooth roles disagree" if any(len(rs - loose) > 1 for rs in roles.values()) else None)
        if why or len(members) < 2:
            warn(f"{case}: not merged ({why or 'one finding'}): {', '.join(x['id'] for x in d)}")
            continue
        used |= set(members)
        keep = next((m for m in members if (m, TF.centroid, None) in g), members[0])  # the mask's, with its geometry
        for m in members:
            if m != keep:
                for p, o in list(g.predicate_objects(m)):
                    if p not in GEOMETRY or (keep, p, None) not in g:
                        g.add((keep, p, o))
                for s, p in list(g.subject_predicates(m)):  # e.g. a crown on a merged implant
                    g.add((s, p, keep))
                g.remove((m, None, None))
                g.remove((None, None, m))
        for t in list(g.objects(keep, TF.aboutStructure)):  # a span the roles now give precisely
            if (keep, TF.supportTooth, t) in g or (keep, TF.replacesTooth, t) in g:
                g.remove((keep, TF.aboutStructure, t))
    return tokens


def merge_case(name, inputs, out, warn):
    case = name.removesuffix(".ttl")
    g = Graph()
    for d in inputs:
        if (d / name).is_file():
            g.parse(d / name)
    confirm_probable(g, case, warn)
    tokens = consolidate(g, case, warn)
    g.serialize(out / name, format="turtle")
    if tokens is not None:
        print(f"{case}: merged by the LLM ({tokens} tokens)", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out", type=Path, help="output folder for the merged <case>.ttl")
    ap.add_argument("inputs", type=Path, nargs="+", help="folders of <case>.ttl, e.g. from the mask and report parsers")
    ap.add_argument("--jobs", type=int, default=8, help="cases merged at once (LLM requests in parallel)")
    a = ap.parse_args(argv)
    names = sorted({p.name for d in a.inputs for p in d.glob("*.ttl")})
    a.out.mkdir(parents=True, exist_ok=True)
    failed = []

    def run(name):
        try:
            merge_case(name, a.inputs, a.out, warn)
        except Exception as e:  # one bad case must not stop the others
            failed.append(name)
            warn(f"{name}: skipped: {e}")

    with ThreadPoolExecutor(a.jobs) as pool:
        list(pool.map(run, names))
    print(f"{len(names) - len(failed)} cases merged into {a.out}" + (f", {len(failed)} skipped" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
