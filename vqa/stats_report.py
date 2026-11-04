#!/usr/bin/env python3
"""Statistics document of a balanced dataset version, before and after balancing, from balance.py's stats.json.

    python vqa/stats_report.py data/vqa/v1/stats.json --out data/vqa/v1/STATISTICS.md
"""
import argparse
import json
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
SPLITS = ("train", "test")


def order(s):
    return [int(t) if t.isdigit() else t for t in s[1:].replace("b", ".9").split(".")]


def pct(x):
    return "–" if x is None else f"{100 * x:.0f}%"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("stats", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    st = json.load(open(a.stats))
    B, D, A, cfg = st["before"], st["deduplicated"], st["after"], st["settings"]
    meta = {s["id"]: s for s in yaml.safe_load(open(HERE / "templates/schemas.yaml"))["schemas"]}
    schemas = sorted({s for sp in B.values() for s in sp["per_schema"]}, key=order)

    def n(side, split, s):
        return side[split]["per_schema"].get(s, {}).get("n", 0)

    def answers(side, s):
        c = Counter()
        for sp in SPLITS:
            c.update(side[sp]["per_schema"].get(s, {}).get("answers", {}))
        return c

    L = [f"# ToothFairy4-VQA {a.stats.parent.name}: statistics", "",
         f"Before and after balancing (`vqa/balance.py`): split by patient {'/'.join(map(str, map(int, cfg['split'])))}"
         f" (train/test, stratified by series; {cfg['patients']}; no validation split: take one from train by patient),"
         f" one question per fact and scan (redundant "
         f"wordings and forms cut), answers balanced per question text, at most "
         f"{cfg['cap']:,} questions per schema, rare cases ({', '.join(cfg['rare'])}) kept whole; free text: every "
         f"description with a finding (at most 20 alike per split) and 5% empty districts. Seed {cfg['seed']}.",
         "", "*Blind text prior*: accuracy of always giving the most frequent answer of the question's exact text "
         "(a model that never looks at the image), on the answer-balanced types (not boxes and distances).", "",
         "## Splits", "", "| Split | Cases | Questions generated | Without redundancy | After balancing | "
         "Blind text prior before | after |", "|---|---|---|---|---|---|---|"]
    for sp in SPLITS:
        L.append(f"| {sp} | {B[sp]['cases']} | {B[sp]['questions']:,} | {D[sp]['questions']:,} | "
                 f"{A[sp]['questions']:,} | {pct(B[sp]['blind_text_prior'])} | {pct(A[sp]['blind_text_prior'])} |")
    L.append(f"| **all** | {sum(B[s]['cases'] for s in SPLITS)} | {sum(B[s]['questions'] for s in SPLITS):,} | "
             f"{sum(D[s]['questions'] for s in SPLITS):,} | {sum(A[s]['questions'] for s in SPLITS):,} | | |")

    def table(title, keyf):
        rows = Counter(), Counter(), {sp: Counter() for sp in SPLITS}
        for s in schemas:
            k = keyf(s)
            rows[0][k] += sum(n(B, sp, s) for sp in SPLITS)
            rows[1][k] += sum(n(A, sp, s) for sp in SPLITS)
            for sp in SPLITS:
                rows[2][sp][k] += n(A, sp, s)
        out = ["", f"## {title}", "", f"| {title.split(' ')[-1].capitalize()} | Before | After | Train | Val | Test |",
               "|---|---|---|---|---|---|"]
        for k in sorted(rows[0], key=lambda k: -rows[0][k]):
            out.append(f"| {k} | {rows[0][k]:,} | {rows[1][k]:,} | " +
                       " | ".join(f"{rows[2][sp][k]:,}" for sp in SPLITS) + " |")
        return out

    L += table("Questions per answer type", lambda s: meta[s]["answer_type"])
    L += table("Questions per family", lambda s: meta[s]["family"])
    L += table("Questions per tier", lambda s: meta[s]["tier"])

    L += ["", "## Per schema", "", "Answers after balancing: the most frequent (lists: empty / not empty when the "
          "schema has both; distances: bands).", "",
          "| Schema | Family | Type | Before | Unique | After | Train | Val | Test | Blind prior before → after (test) | "
          "Answers after |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in schemas:
        ans = answers(A, s)
        tot = sum(ans.values()) or 1
        top = ", ".join(f"{k.strip(chr(34))[:28]} {100 * v / tot:.0f}%" for k, v in ans.most_common(4))
        top += " …" if len(ans) > 4 else ""
        rare = " *(rare)*" if s in cfg["rare"] else ""
        bp = B["test"]["per_schema"].get(s, {}).get("blind_text_prior")
        ap_ = A["test"]["per_schema"].get(s, {}).get("blind_text_prior")
        L.append(f"| {s}{rare} | {meta[s]['family']} | {meta[s]['answer_type']} | "
                 f"{sum(n(B, sp, s) for sp in SPLITS):,} | {sum(n(D, sp, s) for sp in SPLITS):,} | "
                 f"{sum(n(A, sp, s) for sp in SPLITS):,} | "
                 + " | ".join(f"{n(A, sp, s):,}" for sp in SPLITS) + f" | {pct(bp)} → {pct(ap_)} | {top} |")

    L += ["", "## Rare cases", "", "Kept whole however few or skewed (decision D11); report their results apart.", "",
          "| Schema | Question | Questions | Answers |", "|---|---|---|---|"]
    for s in cfg["rare"]:
        ans = answers(A, s)
        L.append(f"| {s} | {meta[s]['frame']} | {sum(ans.values()):,} | "
                 + ", ".join(f"{k.strip(chr(34))} {v}" for k, v in ans.most_common()) + " |")
    shrunk = [(s, sum(n(B, sp, s) for sp in SPLITS), sum(n(A, sp, s) for sp in SPLITS)) for s in schemas
              if s not in cfg["rare"]]
    shrunk = sorted([x for x in shrunk if x[2] < 0.15 * x[1]], key=lambda x: x[2] / x[1])
    L += ["", "## Schemas that balancing cut most", "",
          "Below 15% of their questions kept: mostly answers the text predicts (anatomy, e.g. third molars missing, "
          "the posterior tooth closer to the canal) or one dominant answer (absent findings).", "",
          "| Schema | Question | Before | After | Kept |", "|---|---|---|---|---|"]
    for s, b, a_ in shrunk:
        L.append(f"| {s} | {meta[s]['frame']} | {b:,} | {a_:,} | {100 * a_ / b:.1f}% |")
    missing = [s for s in schemas if any(n(A, sp, s) == 0 for sp in SPLITS)]
    if missing:
        L += ["", "Schemas missing from a split after balancing: " + ", ".join(
            f"{s} ({', '.join(sp for sp in SPLITS if n(A, sp, s) == 0)})" for s in missing) + "."]
    a.out.write_text("\n".join(L) + "\n")
    print(f"{a.out}: {len(L)} lines")


if __name__ == "__main__":
    main()
