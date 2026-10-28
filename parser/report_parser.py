#!/usr/bin/env python3
"""Parse the findings split from the ToothFairy4 English radiology reports into one mouth graph (Turtle) per case,
with an LLM: step 2 of the report parsing.

    LLM_API_KEY=... python parser/report_parser.py FINDINGS OUT [--limit N] [--free]

FINDINGS is the folder of <case>.json that parser/split_reports.py (step 1) writes, or one file in it; the graph of
each case is written to OUT/<case>.ttl. The LLM (an OpenAI-compatible chat endpoint: LLM_BASE_URL, default the
lab's LiteLLM proxy, and LLM_MODEL, default "qwen-auto") types each finding on its own, answering JSON constrained by TYPE_SCHEMA:
a tooth absence, a prosthetic device, an implant, an orthodontic appliance, a filling, an endodontic treatment, caries,
a periapical lesion, a sinus pathology or none of these, with the FDI numbers or sinuses it is about (TYPE_PROMPT). A
finding keeps the report sentence it was split from as its quote.
Each report is a :TextReport, and a finding comes from the reports its sentence is found in. A finding whose
sentence is found in no report is dropped with a warning on stderr: the LLM may have made it up. Findings saying
the same thing are one, whichever reports say it, and the teeth a device replaces are absent. A vaguer judgement of an
endodontic treatment (none, or "inadequate") joins the one finer judgement of it on the same tooth ("underfilled");
judged differently ("adequate" and "underfilled"), they stay apart. Teeth the quotes do not name (stated) make a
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

from mask_parser import DATA, TEETH, TF, add_structure

BASE_URL = os.environ.get("LLM_BASE_URL", "https://llm.example.com/v1")
MODEL = os.environ.get("LLM_MODEL", "qwen-auto")
THINKING_BUDGET = int(os.environ.get("LLM_THINKING_BUDGET", 2048))  # tokens of reasoning before the answer
SHOW = os.environ.get("LLM_SHOW")
TYPES = {"ToothAbsence": TF.ToothAbsence, "Crown": TF.Crown, "Bridge": TF.Bridge, "PostAndCore": TF.PostAndCore,
         "RemovableProsthesis": TF.RemovableProsthesis, "OrthodonticAppliance": TF.OrthodonticAppliance,
         "Implant": TF.Implant, "Filling": TF.Filling, "EndodonticTreatment": TF.EndodonticTreatment,
         "Caries": TF.Caries, "PeriapicalLesion": TF.PeriapicalLesion, "SinusPathology": TF.SinusPathology}
ONE_TOOTH = {"ToothAbsence", "Filling", "EndodonticTreatment", "Caries", "PeriapicalLesion"}  # one finding per tooth
# No mask segments these: to_graph merges them on their tooth or sinus alone, and parser/merge.py leaves them be.
BY_KEY = {"Filling", "EndodonticTreatment", "Caries", "PeriapicalLesion", "SinusPathology"}
# ponytail: keywords of the BY_KEY types, a third of the phrases; none of the 249 such findings in 20 cases was missed
FREE_WORDS = re.compile(r"fill|restor|composite|amalgam|inlay|onlay|endodont|root canal|canal treat|endocanal|intracanal|"
                        r"obturat|cari|decay|apic|apex|periradic|granulom|cyst|abscess|radiolucen|rarefaction|osteoly|"
                        r"lesion|sinus|conservative|reconstruct|devital|pulp|antr|mucos|opacif", re.I)
SINUS = {"left": 5, "right": 6}  # mask labels (mask_parser.STRUCTURES)
QUALITY = ["", "adequate", "inadequate", "underfilled", "overfilled"]  # :treatmentQuality, "" unsaid
FINER = {"inadequate": {"underfilled", "overfilled"}, "": set(QUALITY[1:])}  # judgements that say more
ROLES = {"about": TF.aboutStructure, "supports": TF.supportTooth, "replaces": TF.replacesTooth}

FDI = {"type": "array", "items": {"type": "integer", "enum": TEETH}}
TYPE_SCHEMA = {"type": "object", "required": ["findings"], "properties": {"findings": {"type": "array", "items": {
    "type": "object", "required": ["type", "about", "supports", "replaces", "jaw", "sinus", "quality"],
    "properties": {"type": {"enum": list(TYPES)}, "about": FDI, "supports": FDI, "replaces": FDI,
                   "jaw": {"enum": ["", "upper", "lower"]}, "sinus": {"type": "array", "items": {"enum": list(SINUS)}},
                   "quality": {"enum": QUALITY}}}}}}

TYPE_PROMPT = """A dental CBCT radiology report states this finding:
"{phrase}"
in the sentence: "{sentence}"

Say, as JSON, which of the following the finding is, if any. The finding is what counts; the sentence only helps \
read it: list nothing the finding does not state.
- ToothAbsence: a permanent tooth that is missing (absent, extracted, edentulous gap or ridge). "about": the missing \
tooth. Not for root remnants, and not for parts of the mouth left out of the scan ("scans of the maxilla are \
absent"). When the finding says teeth are missing without naming them ("near-total edentulism of the 3rd quadrant", \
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
- Implant: an endosseous implant. "replaces": the tooth slot it stands in. Not for "replacement elements" (bridge \
pontics) or root remnants.
- Filling: a filling or conservative restoration of a tooth (composite, amalgam, inlay, onlay). "about": the tooth. \
Not a crown or a post.
- EndodonticTreatment: a root canal treatment (endodontic treatment, endodontically treated tooth, root canal \
filling). "about": the tooth. "quality": "adequate" when the report calls it adequate or reaching the apex, \
"underfilled" when the filling stops short of the apex, fills only part of a canal or is incomplete, "overfilled" \
when it goes beyond the apex or material is pushed out of the canal, "inadequate" when it is inadequate or \
incongruous without saying how, "" when the report does not judge it.
- Caries: a carious lesion, decay. "about": the tooth.
- PeriapicalLesion: a lesion at the root tip of a tooth (periapical or periradicular radiolucency or \
osteorarefaction, apical granuloma, radicular cyst, abscess, apical periodontitis). "about": the teeth at whose \
apices it is. Not a lesion of the jaw tied to no tooth, nor one around the crown of an unerupted tooth.
- SinusPathology: a maxillary sinus that is not normal (mucosal thickening or hypertrophy, sinusitis, not aerated, \
a polyp or retention cyst, foreign material). "sinus": "left", "right", or both for "bilateral" or "the sinuses".

Rules:
- Teeth are FDI numbers 11-48 ("4.6" is 46). Expand ranges and groups into every tooth they cover, along the arch \
and across the midline ("from 45 to 47" is 45, 46, 47; "from 12 to 22" is 12, 11, 21, 22; "third molars" are 18, \
28, 38, 48). Except for missing teeth (see ToothAbsence), skip a finding you cannot tie to teeth (or, for a denture, \
to a jaw; for a sinus pathology, to a sinus).
- Hedged findings ("likely", "probable") are findings: list them. A statement that there is nothing to report ("no \
periapical lesions", "no caries", "sinuses clear") is not.
- Leave "about", "supports", "replaces" and "sinus" empty when they do not apply, "jaw" empty unless the finding is \
about a whole jaw and no teeth, and "quality" empty except for an EndodonticTreatment.
- Canals, impacted teeth, root remnants, jaw lesions, bone atrophy and anything else are none of these: \
{{"findings": []}}.

Answer one item per object, e.g. for "Bridge from 34 to 37 on abutments 34 and 37, with pontics 35 and 36.":
{{"findings": [{{"type": "Bridge", "about": [], "supports": [34, 37], "replaces": [35, 36], "jaw": "", "sinus": [], "quality": ""}}]}}
and for "Bridge from 47 to 45." in the sentence "Bridge 47-45.":
{{"findings": [{{"type": "Bridge", "about": [45, 46, 47], "supports": [], "replaces": [], "jaw": "", "sinus": [], "quality": ""}}]}}"""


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

    split = []  # one finding per tooth or sinus where the type says so, whichever list the LLM put it in; a tooth a device replaces is absent
    for f in findings:
        f = {**f, "sinus": f["sinus"] if f["type"] == "SinusPathology" else [],
             "quality": f["quality"] if f["type"] == "EndodonticTreatment" else ""}
        if f["type"] in ONE_TOOTH:
            split += [{**f, "about": [t], "supports": [], "replaces": []} for t in dict.fromkeys(f["about"] + f["supports"] + f["replaces"])] or [f]
        elif f["type"] == "SinusPathology":
            f = {**f, "about": [], "supports": [], "replaces": [], "jaw": ""}
            split += [{**f, "sinus": [s]} for s in dict.fromkeys(f["sinus"])] or [f]
        else:
            split += [f] + [{**f, "type": "ToothAbsence", "about": [t], "supports": [], "replaces": [], "jaw": ""} for t in dict.fromkeys(f["replaces"])]
    same = {}  # findings saying the same thing, in one report or several, are one
    join = lambda a, b: {**a, "quotes": list(dict.fromkeys(a["quotes"] + b["quotes"]))}
    for f in split:
        key = (f["type"], f["jaw"], tuple(f["sinus"]), *(tuple(sorted(set(f[k]))) for k in ROLES), f["quality"])
        same[key] = join(same[key], f) if key in same else f
    for key in sorted((k for k in same if k[-1] in FINER), key=lambda k: not k[-1]):  # "inadequate" first, then unjudged
        if len(finer := [k for k in same if k[:-1] == key[:-1] and k[-1] in FINER[key[-1]]]) == 1:
            same[finer[0]] = join(same[finer[0]], same.pop(key))
    count, implant_at, crowns = Counter(), {}, []
    for f in same.values():
        quotes = [q for q in f["quotes"] if any(norm(q) and norm(q) in text for _, text in sources)]
        teeth = {k: [t for t in dict.fromkeys(f[k]) if t in TEETH] for k in ROLES}
        jaw = {"upper": N.jawboneUpper, "lower": N.jawboneLower}.get(f["jaw"])
        if f["type"] not in TYPES or not quotes or not (any(teeth.values()) or jaw or f["sinus"]):
            warn(f"{case}: {f['type']} {teeth} dropped: {'no quote found in the reports' if not quotes else 'no tooth, jaw or sinus'}: {f['quotes']}")
            continue
        vague = {t for ts in teeth.values() for t in ts} - stated(quotes)  # teeth read into a vague statement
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
        for k, p in ROLES.items():
            for t in teeth[k]:
                g.add((node, p, N[f"tooth{t}"]))
        for s in f["sinus"]:
            g.add((node, TF.aboutStructure, add_structure(g, N, SINUS[s])))
        if not any(teeth.values()) and not f["sinus"]:
            g.add((node, TF.aboutStructure, jaw))
        if f["quality"]:
            g.add((node, TF.treatmentQuality, Literal(f["quality"])))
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
                    "treatments, caries, periapical lesions, sinus pathologies), from the phrases that may name one")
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
