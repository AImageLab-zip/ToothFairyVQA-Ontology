#!/usr/bin/env python3
"""Step 6 of question generation: apply the reviewed wordings and full-sentence answers to the balanced splits.

    python vqa/rephrase.py data/vqa/v1 [--seed 0] [--heldout 0.25]

Reads the candidates (vqa/templates/paraphrase_candidates.json) and their review in vqa/catalog.xlsx, sheet
"Paraphrases": a row marked "rejected" is left out, "edited" uses its edited text, any other status is used (user,
2026-11-02: all applied before the review; rerun after it). Rewrites <dir>/{train,test}.jsonl in place; the
original question is kept in "question_canonical", so a rerun starts from it again.

Decisions (D14, user 2026-11-02):
- train: each question gets one of the shared wordings at random: the original + the 6 shared rewordings;
- test: a quarter of the questions of each schema, spread evenly over its answers, get one of the 2 test-only wordings
  ("template_heldout": true), never seen in training; the rest a shared wording, as in train;
- every question gets "answer_text", a full sentence from the answer templates (scoring keeps "answer").
Choices are seeded per question id: the output does not depend on the order of the input.
"""
import argparse
import hashlib
import json
import string
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl

from balance import key as answer_key

HERE = Path(__file__).resolve().parent
CANDIDATES = HERE / "templates/paraphrase_candidates.json"
SPLITS = ("train", "test")


def slots_of(text):
    return sorted(f for _, f, _, _ in string.Formatter().parse(text) if f)


def reviewed():
    """{(schema, frame): {"shared": [(id, style, text)], "heldout": [...], "answers": {key: text}}} after review."""
    status = {}
    ws = openpyxl.load_workbook(HERE / "catalog.xlsx", read_only=True)["Paraphrases"]
    for r in ws.iter_rows(min_row=2, values_only=True):
        if r[0] and r[2] != "original":
            status[(r[0], r[1], r[2])] = ((r[8] or "proposed").strip().lower(), r[9])
    out = {}
    for d in json.load(open(CANDIDATES)).values():
        t = out.setdefault((d["schema"], d["frame"]), {"shared": [("original", "clinical", d["frame"])],
                                                        "heldout": [], "answers": {}})
        for x in d["items"]:
            st, edited = status.get((d["schema"], d["frame"], x["id"]), ("proposed", None))
            if st == "rejected":
                continue
            text = edited.strip() if st == "edited" and edited else x["text"]
            if x["kind"] == "question":
                if slots_of(text) != slots_of(d["frame"]):
                    raise SystemExit(f"{d['schema']} {x['id']}: slots of {text!r} differ from the template's")
                t["heldout" if x["test_only"] else "shared"].append((x["id"], x["style"], text))
            else:
                t["answers"][x["key"]] = text
    return out


def listing(items):
    items = [str(i) for i in items]
    if not items:
        return "none"
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def render_answer(r):
    """The answer as words for {answer}."""
    a = r["answer"]
    if r["answer_type"] == "fdi_set":
        if a and isinstance(a[0], list) and len(a[0]) == 2 and isinstance(a[0][1], list):  # S8.6: [fdi, [classes]]
            return listing(f"{f} ({', '.join(c)})" for f, c in a)
        if a and isinstance(a[0], list):  # S9.2: spans [first, last]
            return listing(f"{x}" if x == y else f"{x}–{y}" for x, y in a)
        return listing(a)
    if r["answer_type"] == "box":
        return "[" + ", ".join(map(str, a)) + "]"
    return str(a)


def answer_text(r, answers):
    a, t = r["answer"], r["answer_type"]
    if t == "bool":
        k = a
    elif t == "fdi_set":
        k = "not empty" if a else "empty"
    elif a == "the same number" and "the same number" in answers:
        k = "the same number"
    else:
        k = "any"
    if k not in answers:
        return None
    s = answers[k].format(**r["slots"], answer=render_answer(r))
    return s[0].upper() + s[1:]


def pick(seed, rid, n, salt=""):
    return int(hashlib.sha256(f"{seed}|{salt}|{rid}".encode()).hexdigest(), 16) % n


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dir", type=Path)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--heldout", type=float, default=0.25, help="share of the test questions with a test-only wording")
    a = ap.parse_args()
    temps = reviewed()
    stats = {}
    for split in SPLITS:
        path = a.dir / f"{split}.jsonl"
        recs = [json.loads(line) for line in open(path)]
        held = set()
        if split == "test":  # per schema, sorted by answer (then a seeded hash): every 1/heldout-th question
            per = defaultdict(list)
            for r in recs:
                if temps[(r["schema"], r["frame"])]["heldout"]:
                    per[r["schema"]].append(r)
            for rs in per.values():
                rs.sort(key=lambda r: (answer_key(r), pick(a.seed, r["id"], 2 ** 62, "heldout")))
                held.update(r["id"] for n, r in enumerate(rs) if int((n + 1) * a.heldout) > int(n * a.heldout))
        c = Counter()
        for r in recs:
            r.setdefault("question_canonical", r["question"])
            t = temps[(r["schema"], r["frame"])]
            pool = t["heldout"] if r["id"] in held else t["shared"]
            tid, style, text = pool[pick(a.seed, r["id"], len(pool), "wording")]
            q = text.format(**r["slots"])
            r["question"] = q[0].upper() + q[1:]
            r["template"], r["style"], r["template_heldout"] = tid, style, r["id"] in held
            r["answer_text"] = r["answer"] if r["answer_type"] == "free_text" else answer_text(r, t["answers"])
            c["questions"] += 1
            c[f"style {style}"] += 1
            c["heldout"] += r["id"] in held
            c["original wording"] += tid == "original"
            c["no answer_text"] += r["answer_text"] is None
        with open(path, "w") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
        stats[split] = dict(c)
        print(f"{split:5}: " + ", ".join(f"{k} {v:,}" for k, v in c.items()))
    json.dump({"seed": a.seed, "heldout": a.heldout, "per_split": stats}, open(a.dir / "rephrase_stats.json", "w"),
              indent=1)


if __name__ == "__main__":
    main()
