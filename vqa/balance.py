#!/usr/bin/env python3
"""Step 4 of question generation: split the generated questions by patient and balance each split.

    python vqa/balance.py data/vqa/questions_v1.jsonl --out data/vqa/v1 [--cap 15000] [--split 80 20]
                          [--patients CASE_TO_PATIENT.csv] [--seed 0]

Decisions (vqa/catalog.xlsx, D13, user 2026-10-31):

1. Split first, then balance each split alike, so the test set is balanced too. The split is by patient (a patient's
   cases all go to one split), stratified by series (A, F, P, S), train 80 / test 20. There is no validation
   split: users take one from train, by patient (user, 2026-11-04; was 70 / 10 / 20). ToothFairy4 has no patient
   identifier and no two cases share a scan or a report, so a case is taken as a patient unless --patients maps
   cases to patients (CSV: case,patient). Each split has its own random stream, so one split's questions do not
   depend on another's.
2. Redundant questions are cut first: one question per fact and scan (user, 2026-11-01). A fact asked in another
   wording (present / missing), as its negation or as an exclusive alternative (is it a crown / a bridge), in another
   form of the same property (choice / yes-no: S5.2-S5.4, S8.4 / S8.4b, S13.3 / S13.4, S14.1 / S14.2), the location
   of one boxed object (S6.2 / S6.4), one pair of teeth under several logical operators (S1.4) or one tooth reached
   by several relations (S9.1) adds nothing: one of them is kept, the one step 3 is most likely to keep (an answer
   its question text lacks), so that as many different facts as possible survive. Questions asking for another
   skill stay (a list and its count, locate and identify, a tooth number and a box). A schema that would be left
   with no question in a split is balanced again with its redundant questions (user, 2026-11-01).
3. Answers are balanced per question text (all the questions with the same text across patients, e.g. every "Is
   tooth 18 present?"): no answer may outnumber the second most frequent one. For yes/no this is 50/50; for more
   answers the rare ones are all kept and the frequent ones cut to the runner-up. A text with one answer only is
   dropped: its answer comes from the text (anatomy), not from the image. Texts asked fewer than MIN_GROUP times
   (they name something of one case, e.g. "the bridge supported by tooth 33") are pooled per schema and balanced
   there. Lists are balanced on empty / not empty when the schema has both, else on the list; distances on a band;
   boxes are not answer-balanced.
4. Then each schema is cut to --cap questions (over the splits, in their proportions), keeping the balance of
   step 2 (the same share of every text and answer).
5. Rare cases (generate.RARE, D11) skip steps 3 and 4: all kept.
6. Free-text questions (S12, freetext.py) have no answer to balance: select_free() keeps, in every split, every
   description stating at least one finding besides a tooth being there or not (S12.1, the dentition, all), at most
   MAX_SAME with the same question and the same findings, plus descriptions of a district with nothing in it as
   EMPTY_SHARE of the schema, molars and third molars first (user, 2026-11-04; v1.0 of 2026-11-03 drew at most
   1,000 per schema, 2,500 for teeth).

Writes <out>/{train,test}.jsonl (each record gains "split"), <out>/splits.json (case -> split) and
<out>/stats.json (counts before and after, per schema, answer, split; blind text-prior accuracy).
"""
import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from generate import LIST_TYPES, RARE

SPLITS = ("train", "test")
BANDS = (1.0, 2.0, 4.0)  # mm: answer key of a distance question
MIN_GROUP = 10  # texts asked fewer times are balanced together, per schema
COARSE = set()  # schemas whose lists are balanced on empty / not empty (set in main)


# fact identity: parameters that only vary the wording, and schemas that ask another form of a property
VARIANT = {"S1.1": ("polarity",), "S1.2": ("polarity",), "S1.3": ("polarity",), "S1.5": ("polarity",),
           "S1.4": ("op",), "S5.3": ("distractor",), "S5.4": ("class", "role"), "S6.2": ("findingClass", "regionKind"),
           "S6.4": ("findingClass", "quadrant"), "S10.2": ("relation",), "S13.4": ("quality",), "S14.2": ("position",)}
FORM = {"S5.3": "S5.2", "S5.4": "S5.2", "S11.3": "S5.2", "S6.4": "S6.2", "S8.4b": "S8.4", "S13.4": "S13.3", "S14.2": "S14.1"}
UNORDERED = {"S10.2": ("A", "B"), "S13.6": ("A", "B")}  # the same pair either way round


def related(fdi, relation):
    """FDI number of the tooth S9.1 reaches from fdi by relation (vqa/derived.py DF5-DF7)."""
    q, d = divmod(fdi, 10)
    if relation == "mesial":
        return {11: 21, 21: 11, 31: 41, 41: 31}.get(fdi, fdi - 1)
    if relation == "distal":
        return fdi + 1
    return 10 * {"antagonist": {1: 4, 4: 1, 2: 3, 3: 2}, "contralateral": {1: 2, 2: 1, 3: 4, 4: 3}}[relation][q] + d


def fact(r):
    """What a question asks about one scan, whatever its wording or form."""
    s, p = r["schema"], dict(r["params"])
    for k in VARIANT.get(s, ()):
        p.pop(k, None)
    if s in UNORDERED:
        a, b = UNORDERED[s]
        p[a], p[b] = sorted((p[a], p[b]))
    if s == "S9.1":
        p = {"tooth": related(p["fdi"], p["relation"])}
    return r["case"], FORM.get(s, s), json.dumps(p, sort_keys=True), json.dumps(r.get("box"))


def dedupe(records, rnd):
    """One question per fact (step 2). Facts in random order; each takes the wording or form whose (question text,
    answer) is the least chosen so far: the answers of each text fill up evenly, so step 3 cuts as few facts as
    possible."""
    size = Counter((r["schema"], r["question"]) for r in records)

    def cell(r):
        q = r["question"] if size[(r["schema"], r["question"])] >= MIN_GROUP else None
        return r["schema"], q, key(r)

    per = defaultdict(list)
    for r in records:
        per[fact(r)].append(r)
    facts = list(per.values())
    rnd.shuffle(facts)
    filled, chosen = Counter(), []
    for v in facts:
        rnd.shuffle(v)
        r = min(v, key=lambda r: filled[cell(r)])
        filled[cell(r)] += 1
        chosen.append(r)
    return chosen


EMPTY_SHARE = 0.05  # descriptions of an empty district: this share of a schema's free-text questions, per split
MAX_SAME = 20  # the same question with the same findings (another scan): at most this many per split
TOOTH_FREE = ("S12.2", "S12.3")
TOOTH_WEIGHT = {8: 4.0, 7: 2.5, 6: 2.5, 5: 1.0, 4: 1.0, 3: 0.8, 2: 0.8, 1: 0.8}  # by the FDI digit: which empties first
STATUS_ONLY = {"Tooth", "ToothAbsence"}  # facts that only say a tooth is there or not
ALL_FREE = ("S12.1",)  # the dentition: its findings are the teeth there or not; every description kept


def content(r):
    """Findings besides a tooth being there or not."""
    return sum(x["class"] not in STATUS_ONLY for x in r["findings"])


def described(r):
    """A description stating at least one finding (the ones kept all)."""
    return not r.get("empty") and (content(r) >= 1 or r["schema"] in ALL_FREE)


def same(r):
    """The same question with the same findings: describe.py writes them one paragraph."""
    return r["question"], tuple(x["statement"] for x in r["findings"])


def select_free(records, seed):
    """The free-text questions of one schema in one split: every description with a finding, at most MAX_SAME alike,
    and EMPTY_SHARE of empty districts. Order (which of a repeated description, which empties) by a seeded hash per
    question, weighted for empties towards molars and third molars."""
    import hashlib
    import math

    def order(r):
        u = (int.from_bytes(hashlib.sha256(f"{seed}|free|{r['id']}".encode()).digest()[:8], "big") + 1) / 2 ** 64
        fdi = (r.get("params") or {}).get("fdi")
        w = TOOTH_WEIGHT[fdi % 10] if r["schema"] in TOOTH_FREE and fdi else 1.0
        return -math.log(u) / w, r["id"]
    out, seen = [], Counter()
    for r in sorted(records, key=order):
        if described(r) and seen[same(r)] < MAX_SAME:
            out.append(r)
            seen[same(r)] += 1
    room = round(len(out) * EMPTY_SHARE / (1 - EMPTY_SHARE))
    for r in sorted((r for r in records if r.get("empty")), key=order):
        if room <= 0:
            break
        if seen[same(r)] < MAX_SAME:
            out.append(r)
            seen[same(r)] += 1
            room -= 1
    return out


def key(r):
    """What the balance is computed on: the answer, or a coarse key of it."""
    a, t = r["answer"], r["answer_type"]
    if t == "free_text":
        return "free text"
    if t in LIST_TYPES and r["schema"] in COARSE:
        return "empty" if not a else "not empty"
    if t == "number":
        return next((f"< {b} mm" for b in BANDS if a < b), f">= {BANDS[-1]} mm")
    return json.dumps(a)


def split_cases(cases, fractions, patients, seed):
    """{case: split}: patients shuffled per series and cut by the fractions."""
    by_series = defaultdict(lambda: defaultdict(list))
    for c in sorted(cases):
        by_series[c[0]][patients.get(c, c)].append(c)
    out = {}
    for series in sorted(by_series):
        ps = sorted(by_series[series])
        random.Random(f"{seed}-{series}").shuffle(ps)
        n, cut, start = len(ps), [], 0
        for f in fractions[:-1]:
            start += round(n * f)
            cut.append(start)
        for i, p in enumerate(ps):
            s = SPLITS[sum(i >= x for x in cut)]
            for c in by_series[series][p]:
                out[c] = s
    return out


def balance(records, rnd):
    """Step 2 on one schema's records of one split."""
    if records[0]["answer_type"] == "box":
        return list(records)
    size = Counter(r["question"] for r in records)
    groups = defaultdict(lambda: defaultdict(list))
    for r in records:
        groups[r["question"] if size[r["question"]] >= MIN_GROUP else None][key(r)].append(r)
    out = []
    for g in groups.values():
        if len(g) < 2:
            continue
        runner_up = sorted((len(v) for v in g.values()), reverse=True)[1]
        for v in g.values():
            rnd.shuffle(v)
            out += v[:runner_up]
    return out


def cap(records, n, rnd):
    """Step 3: n records, the same share of every (text, answer key)."""
    if len(records) <= n:
        return records
    size = Counter(r["question"] for r in records)
    cells = defaultdict(list)
    for r in records:
        cells[(r["question"] if size[r["question"]] >= MIN_GROUP else None, key(r))].append(r)
    f, out = n / len(records), []
    for v in cells.values():
        rnd.shuffle(v)
        out += v[:round(len(v) * f)]
    return out


def blind(records):
    """Accuracy of answering every question with the most frequent answer of its text (a model that never looks at
    the image), on the answer-balanced types."""
    per = defaultdict(Counter)
    for r in records:
        if r["answer_type"] not in ("box", "number", "free_text"):
            per[r["question"]][key(r)] += 1
    n = sum(sum(c.values()) for c in per.values())
    return round(sum(c.most_common(1)[0][1] for c in per.values()) / n, 4) if n else None


def stats(records):
    by = defaultdict(list)
    for r in records:
        by[r["schema"]].append(r)
    return {"questions": len(records), "cases": len({r["case"] for r in records}), "blind_text_prior": blind(records),
            "per_answer_type": dict(Counter(r["answer_type"] for r in records)),
            "per_schema": {s: {"n": len(rs), "answers": dict(Counter(key(r) for r in rs).most_common(12)),
                               "blind_text_prior": blind(rs)} for s, rs in sorted(by.items())}}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("questions", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cap", type=int, default=15000, help="questions per schema at most, over all splits")
    ap.add_argument("--split", type=float, nargs=2, default=(80, 20), metavar=("TRAIN", "TEST"))
    ap.add_argument("--patients", type=Path, help="CSV case,patient: cases of one patient go to one split")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    records = sorted((json.loads(line) for line in open(a.questions)), key=lambda r: r["id"])  # input order no matter
    lists = defaultdict(set)
    for r in records:
        if r["answer_type"] in LIST_TYPES:
            lists[r["schema"]].add(bool(r["answer"]))
    COARSE.update(s for s, v in lists.items() if len(v) == 2)
    patients = {row["case"]: row["patient"] for row in csv.DictReader(open(a.patients))} if a.patients else {}
    fractions = [x / sum(a.split) for x in a.split]
    split_of = split_cases({r["case"] for r in records}, fractions, patients, a.seed)
    per = defaultdict(lambda: defaultdict(list))  # split -> schema -> records
    for r in records:
        per[split_of[r["case"]]][r["schema"]].append(r)
    unique = defaultdict(lambda: defaultdict(list))
    rnds = {s: random.Random(f"{a.seed}-{s}") for s in SPLITS}  # one stream per split
    for s in SPLITS:
        for r in dedupe([r for sid in sorted(per[s]) for r in per[s][sid]], rnds[s]):
            unique[s][r["schema"]].append(r)
    out = {s: [] for s in SPLITS}
    redundant = {s: [] for s in SPLITS}  # schemas balanced with their redundant questions
    for s in SPLITS:
        f, rnd = fractions[SPLITS.index(s)], rnds[s]
        for sid in sorted(per[s]):
            rs = unique[s].get(sid, [])
            if rs and rs[0]["answer_type"] == "free_text":
                rs = select_free(rs, a.seed)
            elif sid not in RARE:
                rs = cap(balance(rs, rnd), round(a.cap * f), rnd) if rs else []
                if not rs:  # no question left: allow the redundant ones (user, 2026-11-01)
                    rs = cap(balance(per[s][sid], rnd), round(a.cap * f), rnd)
                    redundant[s].append(sid)
            if not rs:
                continue
            for r in rs:
                r["split"] = s
            out[s] += sorted(rs, key=lambda r: r["id"])
    a.out.mkdir(parents=True, exist_ok=True)
    for s in SPLITS:
        with open(a.out / f"{s}.jsonl", "w") as fh:
            for r in out[s]:
                fh.write(json.dumps(r) + "\n")
    json.dump(dict(sorted(split_of.items())), open(a.out / "splits.json", "w"), indent=0)
    before = {s: stats([r for rs in per[s].values() for r in rs]) for s in SPLITS}
    deduped = {s: stats([r for rs in unique[s].values() for r in rs]) for s in SPLITS}
    after = {s: stats(out[s]) for s in SPLITS}
    json.dump({"settings": {"cap": a.cap, "split": list(a.split), "seed": a.seed, "rare": sorted(RARE),
                            "patients": str(a.patients) if a.patients else "case = patient"},
               "redundant_kept": redundant, "before": before, "deduplicated": deduped, "after": after}, open(a.out / "stats.json", "w"), indent=1)
    for s in SPLITS:
        print(f"{s:5}: {before[s]['cases']:3} cases, {before[s]['questions']:7} -> {deduped[s]['questions']:7} without "
              f"redundancy -> {after[s]['questions']:6} questions;"
              f" blind text prior {before[s]['blind_text_prior']:.0%} -> {after[s]['blind_text_prior']:.0%}")


if __name__ == "__main__":
    main()
