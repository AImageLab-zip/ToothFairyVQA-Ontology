#!/usr/bin/env python3
"""Split the ToothFairy4 English radiology reports into their findings, with an LLM: step 1 of the report parsing.

    LLM_API_KEY=... python parser/split_reports.py DATA OUT [--limit N] [--jobs 8]

DATA is the ToothFairy4 folder or one case folder in it. Each <case>/reports_en/*.txt goes to the LLM on its own
(report_parser.ask), with the Italian original it was translated from (reports_it/, same name) to check the
translation against. The LLM goes through the English report sentence by sentence, copying each, and splits each sentence into its
findings: one phrase per object (a missing tooth, a crown, a bridge...), understandable without the report
(PROMPT). They are written with the reports to OUT/<case>.json:
{"reports": [{"file", "text", "sentences": [{"sentence", "findings": [phrase, ...]}]}]}.
Step 2, parser/report_parser.py, types the findings into mouth graphs; it can be rerun as the ontology grows without
splitting again. A case whose OUT/<case>.json exists is not split again: delete the file to redo it.
A sentence not copied verbatim, a report sentence left out of the split, or a finding naming a tooth its sentence
does not (report_parser.stated) is warned about on stderr.
"""
import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from report_parser import SHOW, ask, norm, stated

SCHEMA = {"type": "object", "required": ["sentences"], "additionalProperties": False, "properties": {"sentences": {
    "type": "array", "items": {"type": "object", "required": ["sentence", "findings"], "additionalProperties": False,
    "properties": {"sentence": {"type": "string"}, "findings": {"type": "array", "items": {"type": "string"}}}}}}}

PROMPT = """You split a dental CBCT radiology report into its findings, as JSON. You get its English translation \
and the Italian original it was translated from.

Go through the English report sentence by sentence, leaving none out. For each sentence give:
- "sentence": the sentence, copied character for character from the English report. When a finding is told over several sentences, copy \
them all into one "sentence".
- "findings": the findings it states, one short phrase each, that can be understood without the report:
  - One phrase per object, with all the report says about it: a missing tooth, a crown, an implant, a post, a \
lesion... ("Inadequate endodontic treatment of tooth 17.", not also "Endodontic treatment of tooth 17."). Where a \
report lists teeth with the same finding, write one phrase per tooth ("Absence of 35, 36" gives "Absence of tooth \
35." and "Absence of tooth 36."). But a bridge, a denture, a splint or a lesion across several teeth is one object: \
one phrase with all its teeth, and what each one does where the report says it ("Bridge from 34 to 37 on abutments \
34 and 37, with pontics 35 and 36.").
  - A range of teeth runs along the arch, through the midline: "from 13 to 23" is teeth 13, 12, 11, 21, 22 and 23, \
one phrase each. But teeth joined by dashes are a list: "38-48" is teeth 38 and 48, "16-25-28" is teeth 16, 25 and 28.
  - Write out what only the context tells: the section heading, in every phrase under it ("No fracture lines in the \
mandible."), "the tooth", "the same", "the corresponding", "described above", and teeth named by kind ("the lower \
third molars" are teeth 38 and 48: one phrase each).
  - Keep the report's tooth numbers and add none: a region stays a region ("Edentulism of the left mandibular molar \
region.").
  - Keep normal findings ("Implant in position 46, well osseointegrated.", "No other lesions in the mandible.") and \
hedges ("probable", "likely", "compatible with"), on every finding they cover.
  - Leave out what the scan includes or misses, image quality and advice: a sentence with only these gets no \
findings.
  - Write the findings in English. The translation can be wrong (a tooth number, a tooth called missing that is \
present, a side): where it disagrees with the Italian, the findings follow the Italian.

For example, the report
Mandible: absence of e.d. 46-47. Implant in 36 with a prosthetic crown. Maxilla not included in the scan.
gives
{{"sentences": [
 {{"sentence": "Mandible: absence of e.d. 46-47.", "findings": ["Absence of tooth 46.", "Absence of tooth 47."]}},
 {{"sentence": "Implant in 36 with a prosthetic crown.", "findings": ["Implant in position 36.", "Prosthetic crown on the implant in position 36."]}},
 {{"sentence": "Maxilla not included in the scan.", "findings": []}}]}}

The Italian original:
{italian}

The English translation:
{report}"""


def warn(msg):
    print(msg, file=sys.stderr)


def split_report(name, text, italian):
    """({"file", "text", "sentences"}, tokens the LLM generated) of one report, warning about what looks wrong."""
    answer, tokens = ask(PROMPT.format(report=text.strip(), italian=italian.strip()), SCHEMA)
    said = [norm(s["sentence"]) for s in answer["sentences"]]
    for s in answer["sentences"]:
        if norm(s["sentence"]) not in norm(text):  # step 2 drops its findings: no quote found
            warn(f"{name}: sentence not in the report: {s['sentence']}")
        for p in s["findings"]:  # a tooth the sentence does not name, by number or range, is likely misread
            if extra := stated([p]) - stated([s["sentence"]]):
                warn(f"{name}: teeth {sorted(extra)} not in the sentence: {p}")
    for piece in re.split(r"(?<=[.:;)])\s+|\n+", text):  # headings aside, what the split left out is a finding missed
        if norm(piece) and not piece.strip().endswith(":") and not any(norm(piece) in s for s in said):
            warn(f"{name}: sentence left out of the split: {piece.strip()}")
    return {"file": name, "text": text, "sentences": answer["sentences"]}, tokens or 0


def split(case_dir):
    """({"reports": [...]}, tokens the LLM generated) of one case folder: its English reports split into findings."""
    done = [split_report(f"{case_dir.name}/reports_en/{p.name}", p.read_text(), (p.parent.parent / "reports_it" / p.name).read_text())
            for p in sorted((case_dir / "reports_en").glob("*.txt"))]
    return {"reports": [r for r, _ in done]}, sum(n for _, n in done)


def cases(data):
    """Case folders with English reports, sorted: DATA itself if it is one."""
    if (data / "reports_en").is_dir():
        return [data]
    return sorted(p.parent for p in data.glob("*/reports_en") if any(p.glob("*.txt")))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data", type=Path, help="ToothFairy4 folder or one case folder")
    ap.add_argument("out", type=Path, help="output folder for <case>.json")
    ap.add_argument("--limit", type=int, help="split only the first N cases, for testing")
    ap.add_argument("--jobs", type=int, default=8, help="cases split at once, each asking the LLM one report at a time")
    a = ap.parse_args(argv)
    if a.limit is not None and a.limit < 1:
        ap.error("--limit must be at least 1")
    if a.jobs < 1:
        ap.error("--jobs must be at least 1")
    if not os.environ.get("LLM_API_KEY"):
        ap.error("set LLM_API_KEY to an Anthropic API key")
    dirs = cases(a.data)[:a.limit]
    if not dirs:
        ap.error(f"no <case>/reports_en/*.txt under {a.data}")
    a.out.mkdir(parents=True, exist_ok=True)

    def run(n, d):
        out = a.out / f"{d.name}.json"
        if out.exists():
            print(f"[{n}/{len(dirs)}] {d.name} split already", flush=True)
            return 0
        try:
            start = time.time()
            found, tokens = split(d)
            part = out.with_suffix(".part")  # written whole or not at all: a file there is never split again
            part.write_text(json.dumps(found, indent=1, ensure_ascii=False))
            part.replace(out)
            print(f"[{n}/{len(dirs)}] {d.name} {time.time() - start:.0f} s, {tokens} tokens", flush=True)
            return 0
        except Exception as e:  # one bad case must not stop the others
            warn(f"{d.name}: skipped: {e}")
            return 1

    with ThreadPoolExecutor(1 if SHOW else a.jobs) as pool:  # one at a time when shown, or the streams interleave
        skipped = sum(pool.map(run, range(1, len(dirs) + 1), dirs))
    return 1 if skipped else 0


if __name__ == "__main__":
    sys.exit(main())
