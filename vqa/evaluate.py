#!/usr/bin/env python3
"""Evaluate predictions on ToothFairy4-VQA.

    python evaluate.py test.jsonl predictions.jsonl [--out results.json]

predictions.jsonl: one JSON object per line, {"id": <question id>, "prediction": <answer>}. The prediction may be
the model's free text ("Yes, tooth 46 is present.", "It looks radiolucent") or an answer already in the dataset's
form ("yes", 3, [34, 35], "radiolucent", [i0, j0, k0, i1, j1, k1]). Free text is mapped to the answer form of the
question's type (parse()): this is how the open-ended mode is scored; in the multiple-choice mode the model answers
with an option and the same code scores it. Questions without a prediction count as wrong.

Scores per question: "correct" (0/1, exact after mapping) and, by answer type, a graded score: set F1 (tooth lists),
absolute error (counts, mm), steps along the order (ordered choices), 3D IoU (boxes). Lists whose items are a
composition of answer types ("answer_element": S9.2 edentulous spans [fdi, fdi], S8.6 replaced teeth
[fdi, choice_set]) are scored like every list (exact set, F1 on whole items) and also by "f1_teeth", the F1 on the
teeth alone (the missing teeth a span covers; the replaced teeth), which credits the right teeth with a wrong
replacement or span limit. Reported overall, macro-averaged over schemas, and by answer type, answer form (the answer
type, with the composite lists apart), family, tier, operation, schema, series, evidence level, wording
(seen / test-only), rare cases. Free-text questions are counted, not scored (fact-level metric). Standard library
only.
"""
import argparse
import json
import re
from collections import defaultdict

WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                       "fourteen fifteen sixteen".split())}
# words a free-text answer may use for an option (open-ended mode); keys are the dataset's options
SYNONYMS = {
    "radiolucent": ["dark", "hypodense", "lucent", "radiolucency"],
    "radiopaque": ["bright", "hyperdense", "opaque", "radiopacity", "sclerotic"],
    "mixed": ["mixed density", "both dark and bright"],
    "lingual": ["tongue side", "lingually"], "buccal": ["cheek side", "vestibular", "buccally"],
    "central": ["centre", "center", "centrally", "middle"],
    "centrolingual": ["centro-lingual", "between central and lingual"],
    "centrobuccal": ["centro-buccal", "between central and buccal"],
    "upright": ["vertical", "vertically", "straight"], "tilted mesially": ["mesioangular", "mesially", "mesial tilt"],
    "tilted distally": ["distoangular", "distally", "distal tilt"], "horizontal": ["horizontally"],
    "inverted": ["upside down"], "close to the alveolar crest": ["superficial", "near the crest", "high"],
    "deep, below the root apices": ["deep", "apical", "below the apices", "low"],
    "filled to the apex": ["adequate", "to the apex", "reaches the apex"],
    "filled short of the apex": ["underfilled", "short of the apex", "short"],
    "filled beyond the apex": ["overfilled", "beyond the apex", "extruded"],
    "by an implant": ["implant", "implant-supported"], "by a natural tooth": ["natural tooth", "tooth-supported"],
    "yes, fully": ["fully", "completely", "full"], "yes, partially": ["partially", "partly", "partial"],
    "height": ["vertical", "vertically"], "width": ["horizontal", "horizontally", "transverse"],
    "the same number": ["same", "equal", "neither"],
}
VOCABULARY = {}  # schema -> its possible answers, for class questions without options (schemas.json)
YES = re.compile(r"^\W*(yes|yeah|correct|true|present)\b")
NO = re.compile(r"^\W*(no|not|false|absent|none)\b")


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.,–-]", " ", str(s).lower())).strip(" .")


def fdis(text):
    return [int(x) for x in re.findall(r"\b([1-4][1-8])\b", str(text))]


def first_number(text, skip=()):
    """The number a text answers with: one followed by mm if any, else the first not taken from the question."""
    t = str(text)
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*mm\b", t)
    if m:
        return float(m.group(1))
    nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", t)]
    rest = [x for x in nums if x not in skip]
    if rest or nums:
        return (rest or nums)[0]
    w = next((WORDS[t] for t in norm(text).split() if t in WORDS), None)
    return None if w is None else float(w)


def match_option(text, options):
    """The option a free text names: verbatim, else the one option (or synonym) it contains, the longest first."""
    t = norm(text)
    for o in options:
        if t == norm(o):
            return o
    hits = []
    for o in options:
        for form in [o] + SYNONYMS.get(o, []):
            if re.search(r"\b" + re.escape(norm(form)) + r"\b", t):
                hits.append((len(norm(form)), o))
    named = {o for _, o in hits}
    if len(named) == 1:
        return named.pop()
    if "the same number" in named:  # "X and Y have the same number": the tie, though it names both regions
        return "the same number"
    return None  # several options named: unreadable, not guessed


def parse(q, pred):
    """The prediction in the form of the question's answer, or None when it cannot be read."""
    t = q["answer_type"]
    if pred is None:
        return None
    if t == "bool":
        if isinstance(pred, bool):
            return "yes" if pred else "no"
        s = norm(pred)
        return "yes" if YES.search(s) else "no" if NO.search(s) else None
    asked = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", q.get("question", ""))}  # slot values, not answers
    if t in ("count", "fdi", "number"):
        if isinstance(pred, (int, float)) and not isinstance(pred, bool):
            v = float(pred)
        elif t == "fdi":
            v = next((f for f in fdis(pred) if f not in asked), (fdis(pred) or [None])[0])
        else:
            v = first_number(pred, asked)
        return None if v is None else (round(v, 1) if t == "number" else int(v))
    if t == "fdi_set":
        if isinstance(pred, list):
            return pred
        s = norm(pred)
        if element(q) == SPAN:  # spans "17–18", a single tooth "18" a span of one
            return [sorted([int(a), int(b or a)]) for a, b in
                    re.findall(r"\b([1-4][1-8])(?:\s*(?:–|-|to)\s*([1-4][1-8]))?\b", s)]
        if element(q) == TOOTH_CHOICES:  # "36 (crown, implant)": each tooth with the options named after it
            names = "|".join(re.escape(norm(o)) for o in q.get("options") or ("crown", "bridge", "implant"))
            parts = re.split(r"\b(?=[1-4][1-8]\b)", s)
            return [[int(x[:2]), sorted(set(re.findall(rf"\b({names})s?\b", x[2:])))]
                    for x in parts if re.match(r"[1-4][1-8]\b", x)]
        if re.search(r"\b(none|no teeth|no tooth|nothing|empty)\b", s) and not fdis(s):
            return []
        return sorted({f for f in fdis(s) if f not in asked})
    if t == "box":
        if isinstance(pred, list):
            v = pred
        else:
            m = re.search(r"\[([^\]]*)\]", str(pred))  # a bracketed box, else the last six integers
            v = [int(x) for x in re.findall(r"-?\d+", m.group(1) if m else str(pred))][-6:]
        return v if len(v) == 6 else None
    options = q.get("options") or VOCABULARY.get(q["schema"]) or []
    if options:
        return match_option(pred, options)
    return norm(pred)  # no list of answers known: compared as normalised text


SPAN, TOOTH_CHOICES = ["fdi", "fdi"], ["fdi", "choice_set"]  # composite list items (answer_element)
ARCHES = ([18, 17, 16, 15, 14, 13, 12, 11, 21, 22, 23, 24, 25, 26, 27, 28],
          [48, 47, 46, 45, 44, 43, 42, 41, 31, 32, 33, 34, 35, 36, 37, 38])


def element(q):
    """What one item of a list answer is (files without the field: by schema)."""
    return q.get("answer_element") or {"S9.2": SPAN, "S8.6": TOOTH_CHOICES}.get(q["schema"], "fdi")


def teeth(q, items):
    """The teeth of a composite list: the slots a span covers along its arch; the replaced teeth."""
    out = set()
    for x in items:
        if not isinstance(x, list):  # a plain tooth number given instead of an item
            out.add(x)
        elif element(q) == SPAN:
            arch = next((a for a in ARCHES if x[0] in a and x[-1] in a), None)
            if arch:
                i, j = sorted((arch.index(x[0]), arch.index(x[-1])))
                out.update(arch[i:j + 1])
        else:
            out.add(x[0])
    return out


def f1(a, b):
    return 1.0 if not a and not b else 2 * len(a & b) / (len(a) + len(b))


def answer_form(q):
    """The answer type, with composite lists apart."""
    e = element(q) if q["answer_type"] == "fdi_set" else "fdi"
    return q["answer_type"] if e == "fdi" else f"fdi_set of {json.dumps(e)}"


def iou(a, b):
    inter = 1
    for d in range(3):
        lo, hi = max(a[d], b[d]), min(a[d + 3], b[d + 3])
        if hi < lo:
            return 0.0
        inter *= hi - lo + 1
    vol = lambda x: (x[3] - x[0] + 1) * (x[4] - x[1] + 1) * (x[5] - x[2] + 1)
    return inter / (vol(a) + vol(b) - inter)


def score(q, p):
    """{"correct": 0/1, plus the graded score of the answer type}."""
    a, t = q["answer"], q["answer_type"]
    if p is None:
        out = {"correct": 0, "parsed": 0}
        if t == "fdi_set":
            out["f1"] = 0.0
            if element(q) != "fdi":
                out["f1_teeth"] = 0.0
        if t == "box":
            out["iou"] = 0.0
        return out
    out = {"parsed": 1}
    if t == "fdi_set":
        if element(q) == TOOTH_CHOICES:  # [fdi, choice_set]: the tooth and its replacement both count
            ga = {(f, tuple(sorted(c))) for f, c in a}
            gp = {(f, tuple(sorted(c))) for f, c in p} if p and isinstance(p[0], list) else {(f, ()) for f in p}
        else:
            ga, gp = {tuple(x) if isinstance(x, list) else x for x in a}, {tuple(x) if isinstance(x, list) else x for x in p}
        out["correct"] = int(ga == gp)
        out["f1"] = f1(ga, gp)
        if element(q) != "fdi":
            out["f1_teeth"] = f1(teeth(q, a), teeth(q, [list(x) if isinstance(x, tuple) else x for x in gp]))
    elif t == "box":
        out["iou"] = iou(a, p)
        out["correct"] = int(out["iou"] >= 0.5)
    elif t == "number":
        out["abs_error"] = abs(float(a) - p)
        out["correct"] = int(out["abs_error"] <= 0.5)
    elif t == "count":
        out["abs_error"] = abs(a - p)
        out["correct"] = int(a == p)
    elif t == "ordinal" or q.get("ordered"):  # options with an order: steps away too
        o = q["options"]
        out["correct"] = int(a == p)
        out["steps"] = abs(o.index(a) - o.index(p))
    elif t == "class" and not q.get("options"):
        out["correct"] = int(norm(a) == p)
    else:
        out["correct"] = int(a == p)
    return out


def summary(rows):
    out = {"n": len(rows), "accuracy": round(sum(r["correct"] for r in rows) / len(rows), 4),
           "parsed": round(sum(r["parsed"] for r in rows) / len(rows), 4)}
    for k, name in (("f1", "f1"), ("f1_teeth", "f1_teeth"), ("iou", "iou"), ("abs_error", "mean_abs_error"), ("steps", "mean_steps")):
        v = [r[k] for r in rows if k in r]
        if v:
            out[name] = round(sum(v) / len(v), 4)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("questions", help="a split file, e.g. test.jsonl")
    ap.add_argument("predictions", help='JSONL: {"id": ..., "prediction": ...}')
    ap.add_argument("--out", help="write all results as JSON")
    ap.add_argument("--schemas", help="schemas.json (default: next to the questions file), for the answer vocabularies")
    a = ap.parse_args()
    from pathlib import Path
    sp = Path(a.schemas) if a.schemas else Path(a.questions).resolve().parent.parent / "schemas.json"
    if not sp.exists():
        sp = Path(a.questions).resolve().parent / "schemas.json"
    if sp.exists():
        VOCABULARY.update({s["id"]: s["vocabulary"] for s in json.load(open(sp)) if s.get("vocabulary")})
    qs = [json.loads(line) for line in open(a.questions)]
    preds = {}
    for line in open(a.predictions):
        p = json.loads(line)
        preds[p["id"]] = p["prediction"]
    free = [q for q in qs if q["answer_type"] == "free_text"]  # scored by a fact-level metric, not here
    qs = [q for q in qs if q["answer_type"] != "free_text"]
    rows = []
    for q in qs:
        s = score(q, parse(q, preds.get(q["id"])))
        s.update({k: q.get(k) for k in ("schema", "family", "tier", "operation", "answer_type")})
        s["answer_form"] = answer_form(q)
        s["series"] = q["case"][0]
        s["evidence"] = "mask or agreeing sources (A/B)" if q.get("levels") and set(q["levels"]) <= set("AB") \
            else "one report or inferred (C/D)"
        s["wording"] = "test-only" if q.get("template_heldout") else "seen in training"
        s["rare"] = bool(q.get("rare"))
        rows.append(s)
    by = defaultdict(lambda: defaultdict(list))
    for r in rows:
        for k in ("answer_type", "answer_form", "family", "tier", "operation", "schema", "series", "evidence", "wording",
                  "rare"):
            by[k][str(r[k])].append(r)
    schemas = [summary(v)["accuracy"] for v in by["schema"].values()]
    res = {"overall": summary(rows), "macro_accuracy_over_schemas": round(sum(schemas) / len(schemas), 4),
           "missing_predictions": sum(q["id"] not in preds for q in qs),
           "free_text_not_scored": len(free),
           **{f"by_{k}": {g: summary(v) for g, v in sorted(groups.items())} for k, groups in by.items()}}
    print(f"overall accuracy {res['overall']['accuracy']:.3f} (n={res['overall']['n']:,}, "
          f"{res['overall']['parsed']:.1%} parsed); macro over schemas {res['macro_accuracy_over_schemas']:.3f}; "
          f"missing predictions {res['missing_predictions']:,}"
          + (f"; {res['free_text_not_scored']:,} free-text questions not scored here (fact-level metric)"
             if res["free_text_not_scored"] else ""))
    for k in ("answer_form", "wording", "evidence"):
        print(f"\nby {k}:")
        for g, s in res[f"by_{k}"].items():
            extra = ", ".join(f"{m} {v}" for m, v in s.items() if m not in ("n", "accuracy", "parsed"))
            print(f"  {g:36} {s['accuracy']:.3f}  n={s['n']:,}" + (f"  ({extra})" if extra else ""))
    if a.out:
        json.dump(res, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
