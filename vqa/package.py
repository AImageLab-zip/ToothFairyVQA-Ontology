#!/usr/bin/env python3
"""Step 7: the release package of a dataset version, for users and for our own baselines.

    python vqa/package.py data/vqa/v1 --out data/vqa/release/ToothFairy4-VQA-v1.0 --version 1.0

Writes README.md (the dataset card), LICENSE, data/{train,test}.jsonl (the fields models and evaluation need),
full/{train,test}.full.jsonl (every field, with programs, SPARQL and evidence, for analysis), schemas.json,
splits.json, STATISTICS.md, evaluate.py and SHA256SUMS. The CBCT volumes are not included: they are ToothFairy4's,
paired by the "case" field (user, 2026-11-02). Annotations under CC BY-NC 4.0.
"""
import argparse
import hashlib
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl
import yaml

from generate import ANSWER_ELEMENT, ORDERED, RARE  # noqa: F401

HERE = Path(__file__).resolve().parent
SPLITS = ("train", "test")
SLIM = ["id", "case", "split", "schema", "family", "tier", "operation", "hops", "answer_type", "answer_element", "question", "options",
        "ordered", "box", "answer", "answer_text", "findings", "empty", "question_canonical", "template", "style", "template_heldout", "rare",
        "levels", "evidence_boxes", "params"]
LICENSE = """ToothFairy4-VQA {version} (question-answer annotations)

Licensed under the Creative Commons Attribution-NonCommercial 4.0 International License (CC BY-NC 4.0).
Full text: https://creativecommons.org/licenses/by-nc/4.0/legalcode

You may share and adapt the annotations for non-commercial purposes, giving appropriate credit (see README.md,
Citation). The CBCT volumes, segmentation masks and radiology reports are not part of this package: they belong to
the ToothFairy4 dataset and are subject to its own terms.
"""


def slim(r):
    out = {k: r[k] for k in SLIM if k in r and k != "evidence_boxes"}
    boxes = [e["box"] for e in r.get("evidence", []) if e.get("box")]
    if boxes:
        out["evidence_boxes"] = boxes
    out.setdefault("rare", False)
    return out


def schema_table(records):
    """schemas.json: one entry per schema in the dataset, with what a user needs to read and score it."""
    meta = {s["id"]: s for s in yaml.safe_load(open(HERE / "templates/schemas.yaml"))["schemas"]}
    ws = openpyxl.load_workbook(HERE / "catalog.xlsx", read_only=True)["Families"]
    families = {r[0]: r[1] for r in ws.iter_rows(min_row=2, values_only=True) if r[0]}
    n = defaultdict(Counter)
    vocab, options = defaultdict(set), {}
    for r in records:
        n[r["schema"]][r["split"]] += 1
        if r["answer_type"] == "class" and not r.get("options"):
            vocab[r["schema"]].add(r["answer"])
        if r.get("options") and r.get("ordered") and r["schema"] not in options:
            options[r["schema"]] = r["options"]
    out = []
    for sid in sorted(n, key=lambda x: [int(t) if t.isdigit() else t for t in x[1:].replace("b", ".9").split(".")]):
        m = meta[sid]
        e = {"id": sid, "family": m["family"], "family_name": families.get(m["family"]), "operation": m["operation"],
             "tier": m["tier"], "hops": m["hops"], "answer_type": m["answer_type"], "template": m["frame"],
             "negative_policy": m["policy"], "rare": sid in RARE,
             "questions": {s: n[sid][s] for s in SPLITS}}
        if m["answer_type"] == "fdi_set":  # what one item of the list is (D18)
            e["answer_element"] = ANSWER_ELEMENT.get(sid, "fdi")
        if sid in vocab:
            e["vocabulary"] = sorted(vocab[sid])
        if sid in options:  # ordered choice: the order of its options
            e["order"] = options[sid]
        out.append(e)
    return out


def readme(version, counts, at, schemas, rare, held, cases, examples):
    fam = Counter()
    for s in schemas:
        fam[(s["family"], s["family_name"])] += sum(s["questions"].values())
    fam_rows = "\n".join(f"| {f} | {name} | {n:,} |" for (f, name), n in
                         sorted(fam.items(), key=lambda x: int(x[0][0][1:])))
    at_rows = "\n".join(f"| `{t}` | {n:,} |" for t, n in at.most_common())
    ex = "\n".join("```json\n" + json.dumps(e, indent=None) + "\n```" for e in examples)
    return f"""# ToothFairy4-VQA {version}

Visual question answering on dental cone-beam CT. {sum(counts.values()):,} question-answer pairs on {cases} CBCT
scans of the ToothFairy4 dataset (TODO: link), generated from a knowledge graph of
each scan (segmentation mask + radiology reports) by {len(schemas)} question templates, balanced, split by patient
and phrased in several wordings.

| Split | Questions | Scans |
|---|---|---|
""" + "\n".join(f"| {s} | {counts[s]:,} | {cases_per[s]} |" for s, cases_per in [(s, CASES) for s in SPLITS]) + f"""

There is no validation split: take one from `train`, by scan (each scan is one patient; `splits.json`), for
example 10% of the training scans stratified by series (the first letter of `case`).

## What is in the package

| Path | Content |
|---|---|
| `data/{{train,test}}.jsonl` | the questions, one JSON object per line: the fields to train and evaluate |
| `full/{{train,test}}.full.jsonl` | the same questions with every field: graph programs, SPARQL, evidence nodes and sources (analysis only) |
| `schemas.json` | the {len(schemas)} question templates: family, operation, tier, answer type, counts, answer vocabularies |
| `splits.json` | the split of every scan |
| `STATISTICS.md` | numbers before and after balancing, per split, answer type, family, tier and schema |
| `evaluate.py` | the evaluation script (Python 3, standard library only) |
| `SHA256SUMS` | checksums of every file |

The images are not included. Download ToothFairy4 and pair each question with
`ToothFairy4/<case>/cbct/volume.nii.gz` through the `case` field. Never give a model the masks or the reports: many
answers come from them.

## A question

{ex}

| Field | Use | Meaning |
|---|---|---|
| `case` | input | the scan: `ToothFairy4/<case>/cbct/volume.nii.gz` |
| `question` | input | the question, in one of the wordings of its template |
| `box` | input | only for "what is in the box" questions: `[imin, jmin, kmin, imax, jmax, kmax]` voxel indices (max included) |
| `options` | input in multiple-choice evaluation | the possible answers of a choice question, in order when `ordered` is `true` (severity, canal position, Cawood–Howell); for S8.6 the choices of its items; the question text does not list them |
| `answer` | target | the short answer, the one scored |
| `answer_text` | optional target | the answer as a sentence, for generative training (free text: the paragraph itself) |
| `findings` | free text only | the facts the paragraph states: `statement` (one atomic sentence), `class` (ontology), `subject`, `attributes`, `node`, `level`; the ground truth of a fact-level evaluation |
| `empty` | free text only | `true` when the described district has no finding and the paragraph says so |
| `answer_type` | evaluation | `bool`, `count`, `fdi`, `fdi_set`, `choice`, `box`, `number`, `free_text` |
| `answer_element` | evaluation, lists only | what one item of an `fdi_set` answer is: `"fdi"` (a tooth), or a composition of answer types: `["fdi", "fdi"]` an edentulous span (first and last missing tooth, S9.2), `["fdi", "choice_set"]` a replaced tooth and what replaces it, from `options` (S8.6) |
| `schema`, `family`, `tier`, `operation`, `hops` | breakdowns | the template and its place in the taxonomy (`schemas.json`) |
| `template`, `style`, `template_heldout` | breakdowns | the wording used, its style (clinical / plain / terse), and `true` for a wording never used in train |
| `levels` | breakdowns | evidence: A mask, B two or more sources agree, C one report, D a tooth inferred absent (unsegmented in the scanned lower jaw) |
| `rare` | breakdowns | `true` for the rare-case schemas |
| `question_canonical`, `params`, `evidence_boxes` | analysis | the template's original wording, its parameters, the boxes of the objects the answer rests on (never an input) |

## Answers and scoring

| Answer type | Questions | Form | Scored by |
|---|---|---|---|
""" + "\n".join(f"| `{t}` | {at[t]:,} | {FORMS[t][0]} | {FORMS[t][1]} |" for t, _ in at.most_common()) + f"""

`evaluate.py test.jsonl predictions.jsonl` scores a JSONL of `{{"id": ..., "prediction": ...}}`. The prediction is
either the answer in the dataset's form or the model's free text ("Yes, tooth 46 is present."), which the script maps
to the answer form: this is the **open-ended** mode. For the **multiple-choice** mode, show the `options` in the prompt.
Lists of composite items (`answer_element` other than `"fdi"`) are scored like every list, on whole items (a span
right only with both its ends, a replaced tooth only with all its replacements), and also by `f1_teeth`, the F1 on
the teeth alone (the missing teeth a span covers, the replaced teeth); the script reports them in the `fdi_set`
group and apart, as answer forms `fdi_set of ["fdi", "fdi"]` and `fdi_set of ["fdi", "choice_set"]`.

Report both, plus the breakdowns the script prints: answer type, schema (macro average), family, tier, evidence level,
series, seen vs test-only wording ({held:,} test questions use a wording never seen in training), rare cases.

## Conventions

- Teeth by FDI number: first digit the quadrant (1 upper right, 2 upper left, 3 lower left, 4 lower right), second
  1 (central incisor) to 8 (third molar).
- **Left and right are the patient's.** Volumes are in LAS orientation: array axis i runs to the patient's left, j to
  anterior, k to superior. Never flip left-right in augmentation: it changes answers.
- Boxes are voxel indices of `cbct/volume.nii.gz` as loaded by nibabel, max included; 0.3 mm voxels in the F, P and S
  series. The A series (95 scans) has no mask, hence no box, locate or identify questions.

## How it was built

1. **Graphs.** Each scan's segmentation mask and radiology reports were parsed into one RDF graph following the
   ToothFairy ontology (reports by an LLM, then checked with SHACL shapes).
2. **Templates.** {len(schemas)} templates in {len(fam)} families ask about tooth presence, tooth types, pulps,
   anatomical structures, restorations, bridges and implants, arch relations, geometry, grounding, treatments and
   pathologies, the mandibular canal, impacted teeth and the jawbone. Each template is a graph program; a question
   is kept only when its answer is determined: facts are true, false or unknown, and unknown facts make no question.
3. **"No" answers** come from explicit facts or from stated closed-world rules (e.g. crowns, bridges and implants
   are annotated by both mask and reports; findings only reports give are complete for presence, not for counts),
   only in scanned regions without validation warnings. Questions resting on a flagged or uncertain finding are
   dropped.
4. **Balance.** Split by patient (train 80 / test 20, stratified by series; no validation split); one question per fact and scan (no fact asked
   twice in another wording or form); answers balanced per question text (yes/no 50/50 for every exact question), so a
   model answering from the text alone scores about 40% instead of 80%; at most 15,000 questions per schema.
   {rare:,} questions of rare-case schemas are kept whole however few or skewed.
5. **Descriptions.** Free-text questions ("Describe tooth 46.", "Describe the left mandibular canal.") collect
   the findings of one district (a tooth, a boxed tooth or restoration, a jaw, a canal, a sinus) as atomic facts;
   Claude Opus 5.5 wrote the paragraph from them, grouping related facts, and a second pass checked that it states
   every fact and nothing else. Every description stating a finding is included (a tooth only present or missing is
   not), at most 20 times the same question with the same findings per split; a district with nothing in it is
   described as such only where that is known, as 5% of the descriptions. A description whose district holds a
   flagged or uncertain finding is left out.
6. **Wordings.** Every template has 9 wordings: the original, 6 shared rewordings (clinical, plain, terse) used in
   all splits, and 2 used only for 25% of the test questions. Rewordings were written and checked by Claude Opus 5.5
   and reviewed by the authors.

Answers are derived automatically from masks and reports. Evidence levels A/B (mask, or agreeing sources) cover most
questions; a level-C answer rests on one report.

## Licence and citation

Annotations: CC BY-NC 4.0 (`LICENSE`). Images, masks and reports: ToothFairy4 and its terms.

```bibtex
@misc{{toothfairy4vqa,
  title  = {{ToothFairy4-VQA: visual question answering on dental CBCT}},
  author = {{TODO}},
  year   = {{2026}},
  note   = {{Version {version}}}
}}
```

Contact: TODO.
"""


FORMS = {"bool": ('`"yes"` / `"no"`', "accuracy"),
         "free_text": ("a paragraph; `findings` lists the facts it states", "fact level (e.g. RadFact); not in `evaluate.py`"),
         "box": ("6 voxel indices", "3D IoU; correct at IoU >= 0.5"),
         "count": ("integer", "exact match, mean absolute error"),
         "choice": ("one of `options`", "accuracy; ordered options also mean steps away"),
         "fdi_set": ("list of items, each as `answer_element`: an FDI number, or a composition (`[fdi, fdi]` span, `[fdi, choice_set]`)",
                     "exact set, F1 on items; composite items also F1 on teeth"),
         "fdi": ("FDI number", "accuracy"), "number": ("mm, 0.1 precision", "absolute error; correct within 0.5 mm"),
}
CASES = None


def main():
    global CASES
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("version_dir", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--version", default="1.0")
    a = ap.parse_args()
    if a.out.exists():
        shutil.rmtree(a.out)
    (a.out / "data").mkdir(parents=True)
    (a.out / "full").mkdir()
    recs = {s: [json.loads(line) for line in open(a.version_dir / f"{s}.jsonl")] for s in SPLITS}
    for s in SPLITS:
        with open(a.out / "data" / f"{s}.jsonl", "w") as fs, open(a.out / "full" / f"{s}.full.jsonl", "w") as ff:
            for r in recs[s]:
                fs.write(json.dumps(slim(r)) + "\n")
                ff.write(json.dumps(r) + "\n")
    allr = [r for s in SPLITS for r in recs[s]]
    schemas = schema_table(allr)
    json.dump(schemas, open(a.out / "schemas.json", "w"), indent=1)
    splits = json.load(open(a.version_dir / "splits.json"))
    json.dump(splits, open(a.out / "splits.json", "w"), indent=0)
    shutil.copy(a.version_dir / "STATISTICS.md", a.out / "STATISTICS.md")
    shutil.copy(HERE / "evaluate.py", a.out / "evaluate.py")
    (a.out / "LICENSE").write_text(LICENSE.format(version=a.version))
    CASES = {s: len({r["case"] for r in recs[s]}) for s in SPLITS}
    examples = [slim(next(r for r in recs["test"] if r["schema"] == sid)) for sid in ("S13.1", "S11.2")]
    for e in examples:
        e.pop("params", None)
    text = readme(a.version, {s: len(recs[s]) for s in SPLITS}, Counter(r["answer_type"] for r in allr), schemas,
                  sum(bool(r.get("rare")) for r in allr), sum(r.get("template_heldout", False) for r in recs["test"]),
                  len(splits), examples)
    (a.out / "README.md").write_text(text)
    sums = []
    for p in sorted(a.out.rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS":
            sums.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(a.out)}")
    (a.out / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    size = sum(p.stat().st_size for p in a.out.rglob("*") if p.is_file())
    print(f"{a.out}: {len(allr):,} questions, {len(schemas)} schemas, {size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
