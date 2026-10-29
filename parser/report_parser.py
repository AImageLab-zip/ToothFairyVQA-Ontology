#!/usr/bin/env python3
"""Parse the findings split from the ToothFairy4 English radiology reports into one mouth graph (Turtle) per case,
with an LLM: step 2 of the report parsing.

    LLM_API_KEY=... python parser/report_parser.py FINDINGS OUT [--limit N] [--free]

FINDINGS is the folder of <case>.json that parser/split_reports.py (step 1) writes, or one file in it; the graph of
each case is written to OUT/<case>.ttl. The LLM (an OpenAI-compatible chat endpoint: LLM_BASE_URL, default the
lab's LiteLLM proxy, and LLM_MODEL, default "qwen-auto") types each finding on its own, answering JSON constrained by TYPE_SCHEMA:
a tooth absence, a prosthetic device, an implant, a healing abutment, an orthodontic appliance, a filling, an
endodontic treatment, caries, a periapical lesion, a sinus pathology, a mandibular canal course, a mandibular condyle
finding, a root residue, a post-extraction socket, a jaw atrophy, a pathological lesion, a tooth development
pathology (anything else about one tooth: impacted, tilted, periodontal disease...) or none of these, with the FDI
numbers, sides (of a sinus, canal or condyle) or jaw (of an atrophy or lesion) it is about and the attributes the
report gives it (ATTRIBUTES: a severity, a lesion kind, a canal position...) (TYPE_PROMPT). A finding keeps the
report sentence it was split from as its quote.
Each report is a :TextReport, and a finding comes from the reports its sentence is found in. A finding whose
sentence is found in no report is dropped with a warning on stderr: the LLM may have made it up. Findings saying
the same thing are one, whichever reports say it, the teeth a device replaces are absent, and an absence where a
post-extraction socket is said is that socket. A vaguer judgement of an endodontic treatment (none, or "inadequate")
joins the one finer judgement of it on the same tooth ("underfilled"); judged differently ("adequate" and
"underfilled"), they stay apart. Teeth the quotes do not name (stated) make a
finding :probable; no mask confirms a BY_KEY finding, so a probable one is dropped instead.
--free types only the findings no mask segments (BY_KEY), and only the phrases that may name one (FREE_WORDS), into
graphs of their own: to add them to an earlier parse without retyping it, as one more input of parser/merge.py.
LLM_SHOW=1 prints each prompt, the model's reasoning and its answer on stderr as they stream (in both steps).
Node names match the mask parser's, so the graphs of a case merge by union (parser/merge.py).
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rdflib import RDF, RDFS, Graph, Literal, Namespace

from mask_parser import DATA, TEETH, TF, add_structure, side_of

BASE_URL = os.environ.get("LLM_BASE_URL", "https://llm.example.com/v1")
MODEL = os.environ.get("LLM_MODEL", "qwen-auto")
THINKING_BUDGET = int(os.environ.get("LLM_THINKING_BUDGET", 2048))  # tokens of reasoning before the answer
SHOW = os.environ.get("LLM_SHOW")
TYPES = {"ToothAbsence": TF.ToothAbsence, "Crown": TF.Crown, "Bridge": TF.Bridge, "PostAndCore": TF.PostAndCore,
         "RemovableProsthesis": TF.RemovableProsthesis, "OrthodonticAppliance": TF.OrthodonticAppliance,
         "Implant": TF.Implant, "HealingAbutment": TF.HealingAbutment, "Filling": TF.Filling,
         "EndodonticTreatment": TF.EndodonticTreatment, "Caries": TF.Caries, "PeriapicalLesion": TF.PeriapicalLesion,
         "SinusPathology": TF.SinusPathology, "MandibularCanalCourse": TF.MandibularCanalCourse,
         "MandibularCondyleFinding": TF.MandibularCondyleFinding, "RootResidue": TF.RootResidue,
         "PostExtractionSocket": TF.PostExtractionSocket, "JawAtrophy": TF.JawAtrophy,
         "PathologicalLesion": TF.PathologicalLesion, "ToothDevelopmentPathology": TF.ToothDevelopmentPathology}
ONE_TOOTH = {"ToothAbsence", "Filling", "EndodonticTreatment", "Caries", "PeriapicalLesion", "RootResidue",
             "PostExtractionSocket"}  # one finding per tooth
# No mask finding to merge these with: to_graph merges them on their tooth or side and attributes alone, and
# parser/merge.py leaves them be.
BY_KEY = {"Filling", "EndodonticTreatment", "Caries", "PeriapicalLesion", "SinusPathology", "MandibularCanalCourse",
          "MandibularCondyleFinding", "RootResidue", "PostExtractionSocket", "JawAtrophy", "PathologicalLesion",
          "ToothDevelopmentPathology"}
# ponytail: keywords of the BY_KEY types, 63% of the 15322 phrases; none of the 249 such findings in 20 cases was
# missed (before the canal, condyle and tooth development words were added)
FREE_WORDS = re.compile(r"fill|restor|composite|amalgam|inlay|onlay|endodont|root canal|canal treat|endocanal|intracanal|"
                        r"obturat|cari|decay|apic|apex|periradic|granulom|cyst|abscess|radiolucen|rarefaction|osteoly|"
                        r"lesion|sinus|conservative|reconstruct|devital|pulp|antr|mucos|opacif|canal|nerve|neurovascular|"
                        r"foram|condyl|glenoid|temporomandib|residu|remnant|retained|fragment|socket|alveol|impression|"
                        r"troph|resor|ridge|crest|cawood|scler|condens|osteit|cortic|radiopac|thinn|expan|destruct|"
                        r"impact|inclu|erupt|odontias|inclin|vert|vers|angul|supernumer|decidu|matur|periodont|pericoron|"
                        r"furcat|bone loss|pocket|follic|dentiger", re.I)
# one finding per side: {type: {side: its structure in mask_parser.STRUCTURES}}
SIDES = {"SinusPathology": {"left": 5, "right": 6}, "MandibularCanalCourse": {"left": 3, "right": 4},
         "MandibularCondyleFinding": {"left": "condyleLeft", "right": "condyleRight"}}
QUALITY = ["", "adequate", "inadequate", "underfilled", "overfilled"]  # :treatmentQuality, "" unsaid
QUALITIES = {"EndodonticTreatment": QUALITY, "Implant": QUALITY[:3]}  # the ones each type takes
FINER = {"inadequate": {"underfilled", "overfilled"}, "": set(QUALITY[1:])}  # judgements that say more
ROLES = {"about": TF.aboutStructure, "supports": TF.supportTooth, "replaces": TF.replacesTooth}
CANAL, CONDYLE = {"MandibularCanalCourse"}, {"MandibularCondyleFinding"}
JAWS = {"JawAtrophy", "PathologicalLesion"}  # about a jawbone, located by teeth: one finding per jaw
DEVELOPMENT = {"ToothDevelopmentPathology"}  # one finding per tooth, located by the teeth it is impacted against
RELATED = {**dict.fromkeys(CANAL | JAWS, "about"), "ToothDevelopmentPathology": "supports"}  # the list of its :relatedTooth
LESIONS = {"PeriapicalLesion", "PathologicalLesion"}
# the words the LLM may give a finding as attributes: (word, property, value, types it applies to)
ATTRIBUTES = [
    *[(w, TF.severity, w, {"Caries", "SinusPathology", "JawAtrophy"} | DEVELOPMENT) for w in ("mild", "moderate", "severe")],
    *[(w, TF.radiodensity, w.split()[0], LESIONS | {"SinusPathology", "PostExtractionSocket"}) for w in ("radiolucent", "radiopaque", "mixed density")],
    *[(w, TF.lesionKind, w, {"PeriapicalLesion"}) for w in ("granuloma", "radicular cyst")],
    *[(w, TF.lesionKind, w, LESIONS) for w in ("inflammatory cyst", "cementoma")],
    *[(w, TF.lesionKind, w, {"PathologicalLesion"}) for w in ("residual cyst", "lateral periodontal cyst")],
    ("follicular cyst", TF.lesionKind, "follicular cyst", {"PathologicalLesion"} | DEVELOPMENT),
    *[(w, TF.lesionKind, w, DEVELOPMENT) for w in ("dentigerous cyst", "pericoronitis")],
    *[(w, TF.eruptionStatus, w, DEVELOPMENT) for w in ("erupted", "partially erupted", "impacted")],
    *[(f"{w} bony inclusion", TF.boneInclusion, w, DEVELOPMENT) for w in ("full", "partial")],
    *[(w, TF.toothOrientation, w, DEVELOPMENT) for w in ("vertical", "mesioangular", "distoangular", "horizontal", "inverted", "lingual", "buccal")],
    *[(w, TF.developmentFeature, w, DEVELOPMENT) for w in ("supernumerary", "deciduous", "open apex", "incomplete root")],
    *[(w, TF.periodontalFeature, w, DEVELOPMENT) for w in ("horizontal bone loss", "vertical defect", "furcation involvement",
                                                            "circumferential resorption", "pericoronal resorption", "periradicular resorption")],
    *[(w, TF.lesionMargins, w.split()[0], LESIONS) for w in ("regular margins", "irregular margins")],
    *[(w, TF.lesionMorphology, w, {"PathologicalLesion"}) for w in ("cystic", "osteosclerosis", "condensing osteitis",
                                                                     "cortical erosion", "cortical thinning", "cortical expansion", "destructive")],
    *[(w, TF.atrophyDimension, w, {"JawAtrophy"}) for w in ("vertical", "horizontal")],
    *[(f"class {r}", TF.cawoodHowellClass, n, {"JawAtrophy"}) for n, r in enumerate(("I", "II", "III", "IV", "V", "VI"), 1)],
    ("peri-implant resorption", TF.periImplantResorption, True, {"Implant"}),
    ("regular course", TF.regularCourse, True, CANAL), ("irregular course", TF.regularCourse, False, CANAL),
    *[(w, TF.canalPosition, w, CANAL) for w in ("lingual", "centrolingual", "central", "centrobuccal", "buccal")],
    *[(w, TF.canalDepth, w, CANAL) for w in ("superficial", "apical")],
    *[(w, TF.canalToothContact, w, CANAL) for w in ("contact", "close", "between roots", "no contact")],
    *[(w, TF.canalVariant, w, CANAL) for w in ("bifid", "anterior loop")],
    *[(w, TF.condyleAlteration, w, CONDYLE) for w in ("flattening", "cortical erosion", "osteophyte", "asymmetry", "remodeling", "displacement")],
]
ATTR = {(w, t): (p, v) for w, p, v, types in ATTRIBUTES for t in types}  # {(word, finding type): (property, value)}
MULTI = {TF.canalVariant, TF.condyleAlteration, TF.lesionMorphology, TF.atrophyDimension, TF.toothOrientation,
         TF.developmentFeature, TF.periodontalFeature}  # the properties that take several values

FDI = {"type": "array", "items": {"type": "integer", "enum": TEETH}}
TYPE_SCHEMA = {"type": "object", "required": ["findings"], "properties": {"findings": {"type": "array", "items": {
    "type": "object", "required": ["type", "about", "supports", "replaces", "jaw", "side", "quality", "attributes"],
    "properties": {"type": {"enum": list(TYPES)}, "about": FDI, "supports": FDI, "replaces": FDI,
                   "jaw": {"enum": ["", "upper", "lower"]}, "side": {"type": "array", "items": {"enum": ["left", "right"]}},
                   "quality": {"enum": QUALITY}, "attributes": {"type": "array", "items": {"enum": list(dict.fromkeys(w for w, *_ in ATTRIBUTES))}}}}}}}

TYPE_PROMPT = """A dental CBCT radiology report states this finding:
"{phrase}"
in the sentence: "{sentence}"

Say, as JSON, which of the following the finding is, if any. The finding is what counts; the sentence only helps \
read it: list nothing the finding does not state.
- ToothAbsence: a permanent tooth that is missing (absent, extracted, edentulous gap or ridge). "about": the missing \
tooth. Not for root remnants or post-extraction sockets (see below), and not for parts of the mouth left out of \
the scan ("scans of the maxilla are absent"). When the finding says teeth are missing without naming them ("near-total edentulism of the 3rd quadrant", \
"edentulous left molar region"), list every tooth of that quadrant or region that could be missing, leaving out the \
teeth the sentence says are present ("edentulism except 48"): such teeth are checked against the scan afterwards.
- Crown: a prosthetic crown, one item per crowned tooth, splinted crowns too. "about": the tooth it covers; for a \
crown on an implant, "replaces": the implant's tooth slot instead. A crown with no tooth under it (a pontic, \
suspended or cantilever crown) stands in for its tooth: "replaces": its slot.
- Bridge: a fixed bridge, cantilever ones too, one item per bridge. "supports": the natural teeth carrying it \
(abutments), never implants; "replaces": its pontic slots (pontics, replacement elements, suspended or cantilever \
units) and the slots of the implants carrying it. Give roles only where the sentence states them: when it gives only \
the span ("bridge 44-47", "bridge between 35 and 37"), put every tooth of the span in "about" instead, even if the \
finding names abutments and pontics.
- PostAndCore: a post in a root canal (endocanal, endodontic or radicular post, post-and-core). "about": its tooth.
- RemovableProsthesis: a removable or partial denture, overdenture or bar-retained prosthesis. "supports": the \
natural teeth holding its clasps or attachments; "replaces": the teeth it replaces, crowns on its bar or saddle \
included. A denture that names no teeth: set "jaw".
- OrthodonticAppliance: brackets, an expander, a retainer or splint bonded to the teeth. "about": those teeth.
- Implant: an endosseous implant. "replaces": the tooth slot it stands in. "quality": "adequate" when the report \
calls it well osseointegrated or stable, "inadequate" for peri-implantitis or failed or poor osseointegration, "" when \
it does not judge it. Attribute "peri-implant resorption" when it describes bone loss or resorption around the \
implant. Not for "replacement elements" (bridge pontics) or root remnants.
- HealingAbutment: a healing abutment, healing screw or cap on an implant. "replaces": the implant's tooth slot.
- Filling: a filling or conservative restoration of a tooth (composite, amalgam, inlay, onlay). "about": the tooth. \
Not a crown or a post.
- EndodonticTreatment: a root canal treatment (endodontic treatment, endodontically treated tooth, root canal \
filling). "about": the tooth. "quality": "adequate" when the report calls it adequate or reaching the apex, \
"underfilled" when the filling stops short of the apex, fills only part of a canal or is incomplete, "overfilled" \
when it goes beyond the apex or material is pushed out of the canal, "inadequate" when it is inadequate or \
incongruous without saying how, "" when the report does not judge it. Not endodontic material left in the bone or \
soft tissues after an extraction.
- Caries: a carious lesion, decay. "about": the tooth. Attribute "mild" (initial, superficial), "moderate" or \
"severe" (deep, extensive, destructive, reaching the pulp) when the report grades it.
- PeriapicalLesion: a lesion at the root tip of a tooth (periapical or periradicular radiolucency or \
osteorarefaction, apical granuloma, radicular cyst, abscess, apical periodontitis, periapical cementoma). "about": the \
teeth at whose apices it is. Attributes, when the report says: its kind, "granuloma", "radicular cyst", \
"inflammatory cyst" or "cementoma"; its density, "radiolucent" (radiolucency, osteorarefaction, hypodense), \
"radiopaque" (osteocondensation, hyperdense) or "mixed density"; its margins, "regular margins" (well defined, \
corticated) or "irregular margins" (ill defined). Not a lesion away from the root tips (PathologicalLesion).
- SinusPathology: a maxillary sinus that is not normal (mucosal thickening or hypertrophy, sinusitis, not aerated, \
a polyp or retention cyst, foreign material). "side": "left", "right", or both for "bilateral" or "the sinuses". \
Attributes, when the report says: "mild" (slight, minimal), "moderate" or "severe" (marked, extensive); "radiopaque" \
for an opacified sinus.
- MandibularCanalCourse: the course of an inferior alveolar (mandibular) canal or nerve, regular or not. "side": the \
canal's side, both for "the mandibular canals"; empty when only its teeth tell it. "about": the teeth it is described \
against ("in close relationship with the roots of 38"). Attributes, as the finding states them: "regular course" or \
"irregular course" (irregular, displaced); its position across the mandible, "lingual", "centrolingual", "central", \
"centrobuccal" or "buccal" (vestibular); its height, "superficial" (superficialized, near the alveolar crest) or \
"apical" (deep in the mandibular body, below the apices); its contact with the teeth in "about", "contact" (in \
contact, intimate or direct contact), "close" (close relationship, in proximity, in relation), "between roots" or \
"no contact" (not in contact, distant); its variants, "bifid" or "anterior loop".
- MandibularCondyleFinding: a mandibular condyle that is not normal. "side": its side, both for "the condyles". \
Attributes: "flattening", "cortical erosion", "osteophyte", "asymmetry", "remodeling", "displacement" (out of the \
glenoid fossa). Not for condyles regular in shape or correctly positioned, nor for ones outside the scan.
- RootResidue: a root, or a fragment of one, left in the jaw (root remnant, residual or retained root, root \
fragment). "about": the tooth slot of the root. Not residual endodontic or filling material.
- PostExtractionSocket: the socket of an extracted tooth, still visible (post-extraction socket or alveolus, \
impressions of the roots). "about": the extracted tooth. Attribute its density when the report says: \
"radiolucent" (osteorarefaction), "radiopaque" or "mixed density".
- JawAtrophy: loss of alveolar bone volume in a region of a jaw (atrophy of the alveolar process or ridge, a \
resorbed edentulous ridge, reduced height or width of the crest), one item per jaw. "jaw": its jaw ("mandibular \
atrophy": "lower"); "about": the teeth of the region when the finding names one ("left mandibular molar region" is \
36, 37, 38; "in the 45-47 region"), empty when it names none. Attributes, when the report says: "mild", "moderate" \
or "severe" (marked, advanced); "vertical" (its height) and "horizontal" (its width, thickness, transverse \
dimension); its Cawood and Howell class, "class I" to "class VI" ("class 6" is "class VI"). Not bone loss around \
standing teeth (ToothDevelopmentPathology) or implants (Implant).
- PathologicalLesion: a focal lesion of the jawbone away from the root tips of teeth (a cyst, a radiolucent, \
osteolytic or radiopaque area, osteosclerosis, osteocondensation, a breach, thinning or expansion of the cortex), one \
item per jaw. "jaw": its jaw; "about": the teeth it is located by or involves ("distal to 48", "in the 46-47 \
region"), empty when it names none. Attributes, when the report says: its kind, "residual cyst" (in an edentulous \
area, left after an extraction), "follicular cyst" (around the crown of an unerupted tooth the finding does not name), \
"lateral periodontal cyst", "inflammatory cyst" or "cementoma"; its density, "radiolucent", "radiopaque" or "mixed \
density"; its margins, "regular margins" or "irregular margins"; its look, any of "cystic" (cyst-like), \
"osteosclerosis" (osteocondensation, a dense bone island), "condensing osteitis", "cortical erosion" (the cortex \
interrupted, breached or eroded), "cortical thinning", "cortical expansion", "destructive" (osteolytic, destroying the \
bone), next to a socket or a tooth too. Not in a sinus (SinusPathology) or a condyle (MandibularCondyleFinding), \
nor an area the report reads as a post-extraction socket, nor a cyst or inflammation around the crown of a tooth the \
finding names (ToothDevelopmentPathology).
- ToothDevelopmentPathology: anything else the finding says about a tooth itself: how it erupted and lies (impacted, \
included, dysodontiasis, tilted), a developmental anomaly (supernumerary, retained deciduous tooth, open apex, \
incomplete root formation), a cyst or inflammation around its crown, bone loss around it (periodontal disease, \
periodontitis, a periodontal pocket, furcation involvement). "about": the tooth; "supports": the tooth it is \
impacted against, when the finding names one ("impacting on the crown of 47"). Attributes, when the report says: \
"erupted", "partially erupted" or "impacted" (impacted, included, semi-impacted); "full bony inclusion" (osteoincluded, \
in bony impaction) or "partial bony inclusion" (semi-bony, semi-osseous inclusion); its tilt, "vertical" (normoversed, \
upright), "mesioangular" (mesioverted, mesio-inclined), "distoangular" (distoverted), "horizontal" or "inverted", and \
"lingual" (linguoverted, lingually inclined) or "buccal" (vestibuloverted), both when it says both \
("mesiolinguoversion" is "mesioangular" and "lingual"); "supernumerary", "deciduous", "open apex", "incomplete root"; \
around the crown, "follicular cyst", "dentigerous cyst" or "pericoronitis"; the bone loss, any of "horizontal bone \
loss", "vertical defect" (an angular or vertical defect, a periodontal pocket), "furcation involvement" (bone lost \
between the roots), "circumferential resorption" (all around the tooth), "pericoronal resorption" (around its crown), \
"periradicular resorption" (around its root), and how bad it is, "mild", "moderate" or "severe" (advanced, marked). \
Not a missing tooth (ToothAbsence), a lesion at its root tip (PeriapicalLesion) or bone loss around an implant \
(Implant).

Rules:
- Teeth are FDI numbers 11-48 ("4.6" is 46). Expand ranges and groups into every tooth they cover, along the arch \
and across the midline ("from 45 to 47" is 45, 46, 47; "from 12 to 22" is 12, 11, 21, 22; "third molars" are 18, \
28, 38, 48). Except for missing teeth (see ToothAbsence), skip a finding you cannot tie to teeth (or, for a denture, \
to a jaw; for a sinus or condyle, to a side; for a canal, to a side or teeth; for a jaw atrophy or lesion, to a jaw \
or teeth).
- Hedged findings ("likely", "probable") are findings: list them. A statement that there is nothing to report ("no \
periapical lesions", "no osteolytic lesions", "no caries", "sinuses clear", "condyles regular") is not, but a \
canal's regular course is.
- Leave "about", "supports", "replaces" and "side" empty when they do not apply, "jaw" empty unless the finding is \
about a whole jaw and no teeth or is a JawAtrophy or PathologicalLesion, "quality" empty except for an \
EndodonticTreatment or an Implant, and "attributes" empty except as listed for the type, with only what the finding \
states.
- Incisive and lingual canals and anything else are none of these: {{"findings": []}}.

Answer one item per object, e.g. for "Bridge from 34 to 37 on abutments 34 and 37, with pontics 35 and 36.":
{{"findings": [{{"type": "Bridge", "about": [], "supports": [34, 37], "replaces": [35, 36], "jaw": "", "side": [], "quality": "", "attributes": []}}]}}
for "Bridge from 47 to 45." in the sentence "Bridge 47-45.":
{{"findings": [{{"type": "Bridge", "about": [45, 46, 47], "supports": [], "replaces": [], "jaw": "", "side": [], "quality": "", "attributes": []}}]}}
for "Mild atrophy of the left mandibular molar region.":
{{"findings": [{{"type": "JawAtrophy", "about": [36, 37, 38], "supports": [], "replaces": [], "jaw": "lower", "side": [], "quality": "", "attributes": ["mild"]}}]}}
and for "Predominantly lingual course of the left mandibular canal, in close relationship with tooth 38.":
{{"findings": [{{"type": "MandibularCanalCourse", "about": [38], "supports": [], "replaces": [], "jaw": "", "side": ["left"], "quality": "", "attributes": ["lingual", "close"]}}]}}"""


def ask(prompt, schema, tries=4):
    """(answer, generated tokens): the LLM's answer to a prompt, as parsed JSON constrained by a schema. A request
    the endpoint drops under load (502, 524, 404, a reset connection) is sent again, after 30 s, 60 s, 90 s."""
    for n in range(1, tries + 1):
        try:
            return ask_once(prompt, schema)
        except (urllib.error.URLError, ConnectionError) as e:  # HTTPError is a URLError
            if n == tries:
                raise
            print(f"LLM request failed ({e}), retrying in {30 * n} s", file=sys.stderr)
            time.sleep(30 * n)


def ask_once(prompt, schema):
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "temperature": 0,
            "stream": True, "stream_options": {"include_usage": True},
            "thinking_token_budget": THINKING_BUDGET,  # vLLM: unbounded, the model thinks 20-60k tokens per case
            "max_tokens": THINKING_BUDGET + 16384,  # answers take 1-3k; a looping one (A027: 500k chars) fails fast
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}}
    req = urllib.request.Request(f"{BASE_URL}/chat/completions", json.dumps(body).encode(), {
        "Content-Type": "application/json", "Authorization": f"Bearer {os.environ['LLM_API_KEY']}",
        "User-Agent": "toothfairy-report-parser"})  # Cloudflare rejects urllib's default User-Agent
    content, tokens = [], None
    if SHOW:
        print(f"===== prompt\n{prompt}\n===== reasoning", file=sys.stderr)
    with urllib.request.urlopen(req, timeout=600) as r:  # streamed: Cloudflare drops a reply silent for 100 s
        for line in r:
            if line.startswith(b"data: {"):
                chunk = json.loads(line[6:])
                tokens = (chunk.get("usage") or {}).get("completion_tokens", tokens)
                if chunk["choices"]:
                    delta = chunk["choices"][0]["delta"]
                    content.append(delta.get("content") or "")
                    if SHOW:
                        print(delta.get("reasoning_content") or delta.get("reasoning") or "", end="", file=sys.stderr, flush=True)
    if SHOW:
        print(f"\n===== answer ({tokens} tokens)\n{''.join(content)}", file=sys.stderr)
    return json.loads("".join(content)), tokens


def norm(s):
    return " ".join(s.lower().split()).strip(" .;:,")


NUM = r"(?<![\d.])([1-4])\.?([1-8])(?!\d)"  # an FDI number: "46", or "4.6" as some reports write it
W = r"(?:(?:teeth|tooth|elements?|e\.d\.)\s+)?"  # "from tooth 45 to tooth 47", "between teeth 22 and 24"
ARCHES = ([18, 17, 16, 15, 14, 13, 12, 11, 21, 22, 23, 24, 25, 26, 27, 28],
          [48, 47, 46, 45, 44, 43, 42, 41, 31, 32, 33, 34, 35, 36, 37, 38])


def stated(quotes):
    """FDI numbers the quotes name: written out, or inside a range of two numbers joined by "to", "through" or
    "between ... and" ("from 17 to 26", "between 32 and 42"), along the arch. Teeth joined by dashes are a list, as
    the reports write them ("38-48" is the two lower third molars, "45-46-47-48-36"). ponytail: regex reading of the reports' usual notation; a tooth it misses
    makes its finding probable, or drops it if BY_KEY."""
    fdi = lambda s: [int(a + b) for a, b in re.findall(NUM, s)]

    def between(a, b):
        arch = next((arch for arch in ARCHES if a in arch and b in arch), None)
        if arch is None:
            return {a, b}
        i, j = sorted((arch.index(a), arch.index(b)))
        return set(arch[i:j + 1])

    out = set()
    for q in quotes:
        out.update(fdi(q))
        for m in re.finditer(rf"{NUM}\s+(?:to|through)\s+{W}{NUM}|between\s+{W}{NUM}\s+and\s+{W}{NUM}", q, re.I):
            out |= between(*fdi(m.group(0)))
    return out


def jaw_of(fdi):
    return "upper" if fdi < 30 else "lower"


def to_graph(case, reports, findings, warn=lambda msg: print(msg, file=sys.stderr)):
    """Mouth graph of a case from its reports [(file name, text)] and the findings the LLM listed for them."""
    N = Namespace(f"{DATA}{case}#")
    g = Graph()
    g.bind("", TF)
    g.bind("case", N)
    for t in [(N.patient, RDF.type, TF.Patient), (N.patient, TF.hasModality, N.cbct), (N.cbct, RDF.type, TF.CBCT)]:
        g.add(t)
    for label in [*TEETH, 1, 2]:  # every patient has 32 tooth slots and both jaws, as in the mask parser
        add_structure(g, N, label)
    sources = []
    for i, (name, text) in enumerate(reports, 1):
        src = N[f"report{i}"]
        for t in [(src, RDF.type, TF.TextReport), (src, TF.filename, Literal(name)), (src, TF.ofModality, N.cbct)]:
            g.add(t)
        sources.append((src, norm(text)))

    split = []  # one finding per tooth or side where the type says so, whichever list the LLM put it in; a tooth a device replaces is absent
    for f in findings:
        t = f["type"]
        attrs = [a for a in dict.fromkeys(f["attributes"]) if (a, t) in ATTR]
        attrs = [a for i, a in enumerate(attrs)  # one value per property, the first, but for the MULTI ones
                 if ATTR[a, t][0] in MULTI or all(ATTR[b, t][0] != ATTR[a, t][0] for b in attrs[:i])]
        f = {**f, "side": f["side"] if t in SIDES else [], "attributes": attrs,
             "quality": f["quality"] if f["quality"] in QUALITIES.get(t, ()) else ""}
        teeth = list(dict.fromkeys(f["about"] + f["supports"] + f["replaces"]))
        if t in DEVELOPMENT:  # one per tooth; the teeth it is impacted against go with those of its quadrant
            split += [{**f, "about": [x], "supports": [r for r in f["supports"] if r // 10 == x // 10], "replaces": [], "jaw": ""}
                      for x in dict.fromkeys(f["about"] + f["replaces"])] or [{**f, "supports": [], "jaw": ""}]
        elif t in ONE_TOOTH:
            split += [{**f, "about": [x], "supports": [], "replaces": []} for x in teeth] or [f]
        elif t in SIDES:  # a canal's teeth are its landmarks: they go with their side, and give it when none is said
            f = {**f, "about": teeth if t in CANAL else [], "supports": [], "replaces": [], "jaw": ""}
            sides = list(dict.fromkeys(f["side"] or [side_of(x) for x in f["about"]]))
            for s in sides:
                about = [x for x in f["about"] if side_of(x) == s] if len(sides) > 1 else f["about"]
                split.append({**f, "side": [s], "about": about,  # a contact is with the roots of teeth: none named, none
                              "attributes": [a for a in f["attributes"] if about or ATTR[a, t][0] != TF.canalToothContact]})
            split += [] if sides else [f]
        elif t in JAWS:  # its teeth are landmarks too: they go with their jaw, and give it when none is said
            f = {**f, "about": teeth, "supports": [], "replaces": []}
            jaws = [f["jaw"]] if f["jaw"] else list(dict.fromkeys(jaw_of(x) for x in teeth))
            split += [{**f, "jaw": j, "about": [x for x in teeth if jaw_of(x) == j] if len(jaws) > 1 else teeth}
                      for j in jaws] or [f]
        else:
            split += [f] + [{**f, "type": "ToothAbsence", "about": [x], "supports": [], "replaces": [], "jaw": "",
                             "quality": "", "attributes": []} for x in dict.fromkeys(f["replaces"])]
    same = {}  # findings saying the same thing, in one report or several, are one
    join = lambda a, b: {**a, "quotes": list(dict.fromkeys(a["quotes"] + b["quotes"]))}
    for f in split:
        key = (f["type"], f["jaw"], tuple(f["side"]), *(tuple(sorted(set(f[k]))) for k in ROLES),
               tuple(sorted(f["attributes"])), f["quality"])  # the quality last: FINER below
        same[key] = join(same[key], f) if key in same else f
    for key in sorted((k for k in same if k[-1] in FINER), key=lambda k: not k[-1]):  # "inadequate" first, then unjudged
        if len(finer := [k for k in same if k[:-1] == key[:-1] and k[-1] in FINER[key[-1]]]) == 1:
            same[finer[0]] = join(same[finer[0]], same.pop(key))
    for key in [k for k in same if k[0] == "ToothAbsence"]:  # an absence where a socket is said is that socket
        if len(sockets := [k for k in same if k[0] == "PostExtractionSocket" and k[3] == key[3]]) == 1:
            same[sockets[0]] = join(same[sockets[0]], same.pop(key))
    # the same finding told with other attributes is one with all of them, unless two give one property two values
    clash = lambda t, attrs: max(Counter(ATTR[a, t][0] for a in set(attrs) if ATTR[a, t][0] not in MULTI).values(), default=0) > 1
    for key in list(same):
        f = same[key]
        if k := next((k for k in same if k != key and k[:6] + k[7:] == key[:6] + key[7:]  # all but the attributes
                      and not clash(key[0], same[k]["attributes"] + f["attributes"])), None):
            same[k] = {**join(same[k], same.pop(key)), "attributes": sorted(set(same[k]["attributes"]) | set(f["attributes"]))}
    count, implant_at, crowns = Counter(), {}, []
    for f in same.values():
        quotes = [q for q in f["quotes"] if any(norm(q) and norm(q) in text for _, text in sources)]
        teeth = {k: [t for t in dict.fromkeys(f[k]) if t in TEETH] for k in ROLES}
        jaw = {"upper": N.jawboneUpper, "lower": N.jawboneLower}.get(f["jaw"])
        if f["type"] not in TYPES or not quotes or not (f["side"] if f["type"] in SIDES else any(teeth.values()) or jaw):
            warn(f"{case}: {f['type']} {teeth} dropped: {'no quote found in the reports' if not quotes else 'no tooth, jaw or side'}: {f['quotes']}")
            continue
        # teeth read into a vague statement; not a region's, which only locate an atrophy or lesion
        vague = set() if f["type"] in JAWS else {t for ts in teeth.values() for t in ts} - stated(quotes)
        if vague and f["type"] in BY_KEY:  # no mask confirms these: a guessed tooth is noise
            warn(f"{case}: {f['type']} {teeth} dropped: teeth {sorted(vague)} not named: {quotes}")
            continue
        count[f["type"]] += 1
        node = N[f"report{f['type']}{count[f['type']]}"]
        g.add((node, RDF.type, TYPES[f["type"]]))
        for src, text in sources:
            if any(norm(q) in text for q in quotes):
                g.add((node, TF.fromSource, src))
        for q in quotes:
            g.add((node, RDFS.comment, Literal(q)))
        if vague:
            g.add((node, TF.probable, Literal(True)))
        for k, p in ({**ROLES, RELATED[f["type"]]: TF.relatedTooth} if f["type"] in RELATED else ROLES).items():
            for t in teeth[k]:
                g.add((node, p, N[f"tooth{t}"]))
        for s in f["side"]:
            g.add((node, TF.aboutStructure, add_structure(g, N, SIDES[f["type"]][s])))
        if f["type"] in JAWS or not any(teeth.values()) and not f["side"]:
            g.add((node, TF.aboutStructure, jaw))
        if f["quality"]:
            g.add((node, TF.treatmentQuality, Literal(f["quality"])))
        for a in f["attributes"]:
            p, v = ATTR[a, f["type"]]
            g.add((node, p, Literal(v)))
        if f["type"] == "Implant":
            implant_at.update(dict.fromkeys(teeth["replaces"], node))
        if f["type"] == "Crown":
            crowns.append((node, teeth))
    for node, teeth in crowns:  # a crown in an implant's slot sits on that implant
        for t in teeth["about"] + teeth["replaces"]:
            if t in implant_at:
                g.remove((node, TF.aboutStructure, N[f"tooth{t}"]))
                g.add((node, TF.replacesTooth, N[f"tooth{t}"]))
                g.add((node, TF.aboutImplant, implant_at[t]))
    return g


def parse(path, warn=lambda msg: print(msg, file=sys.stderr), free=False):
    """(mouth graph, tokens the LLM generated) of one case from its split findings, <case>.json: each finding is
    typed, and keeps the sentence it was split from as its quote. free: only the BY_KEY types (see --free)."""
    reports = json.loads(path.read_text())["reports"]
    phrases = [(s["sentence"], p) for r in reports for s in r["sentences"] for p in s["findings"]  # (sentence, finding)
               if not free or FREE_WORDS.search(p)]
    with ThreadPoolExecutor(1 if SHOW else 8) as pool:  # 8 requests at once; one at a time when shown, or the streams interleave
        typed = list(pool.map(lambda sp: ask(TYPE_PROMPT.format(phrase=sp[1], sentence=sp[0]), TYPE_SCHEMA), phrases))
    findings = [{**f, "quotes": [sentence]} for (sentence, _), (answer, _) in zip(phrases, typed) for f in answer["findings"]
                if not free or f["type"] in BY_KEY]
    return to_graph(path.stem, [(r["file"], r["text"]) for r in reports], findings, warn), sum(n or 0 for _, n in typed)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("findings", type=Path, help="folder of <case>.json from parser/split_reports.py, or one file")
    ap.add_argument("out", type=Path, help="output folder for <case>.ttl")
    ap.add_argument("--limit", type=int, help="parse only the first N cases, for testing")
    ap.add_argument("--free", action="store_true", help="only the findings no mask segments (fillings, endodontic "
                    "treatments, caries, periapical lesions, sinus pathologies, mandibular canals and condyles, root residues, "
                    "post-extraction sockets, jaw atrophies, pathological lesions and tooth development pathologies), "
                    "from the phrases "
                    "that may name one")
    a = ap.parse_args(argv)
    if a.limit is not None and a.limit < 1:
        ap.error("--limit must be at least 1")
    if not os.environ.get("LLM_API_KEY"):
        ap.error("set LLM_API_KEY to the API key of the LLM endpoint")
    files = ([a.findings] if a.findings.is_file() else sorted(a.findings.glob("*.json")))[:a.limit]
    if not files:
        ap.error(f"no <case>.json in {a.findings}")
    a.out.mkdir(parents=True, exist_ok=True)
    skipped = 0
    for n, f in enumerate(files, 1):
        try:
            start = time.time()
            g, tokens = parse(f, free=a.free)
            g.serialize(a.out / f"{f.stem}.ttl", format="turtle")
            print(f"[{n}/{len(files)}] {f.stem} {time.time() - start:.0f} s, {tokens} tokens", flush=True)
        except Exception as e:  # one bad case must not stop the others
            skipped += 1
            print(f"{f.stem}: skipped: {e}", file=sys.stderr)
    return 1 if skipped else 0


if __name__ == "__main__":
    sys.exit(main())
