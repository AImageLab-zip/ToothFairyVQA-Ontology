#!/usr/bin/env python3
"""Step 5 of question generation: candidate rewordings of the question templates, written and judged by Claude, for
review in vqa/catalog.xlsx (sheet "Paraphrases").

    python vqa/paraphrase.py write data/vqa/questions_v1.jsonl   # candidates -> vqa/templates/paraphrase_candidates.json
    python vqa/paraphrase.py regen data/vqa/questions_v1.jsonl   # rewrite the candidates the judge flagged
    python vqa/paraphrase.py sheet                                # candidates -> catalog.xlsx, sheet "Paraphrases"

Decisions (user, 2026-11-02): per template, 8 wordings in English: mostly clinical, at least one plain and one terse;
6 shared by train and test, 2 for the test split only (a quarter of the test questions, to measure unseen
wordings). Each wording keeps the template's slots, so the same values fill it, and asks exactly the same thing: the
answer does not change. A full-sentence answer template comes with each question template (answer_text; scoring
keeps the short answer). Written by claude-opus-5-5; a second call judges every candidate; the user reviews them all.

The API key is read from ANTHROPIC_API_KEY or ~/.config/toothfairy-vqa/anthropic_key. Candidates are cached per
template in the output file, so an interrupted run resumes where it stopped.
"""
import argparse
import json
import os
import re
import string
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import anthropic
import yaml

HERE = Path(__file__).resolve().parent
CANDIDATES = HERE / "templates/paraphrase_candidates.json"
MODEL = "claude-opus-5-5"
N_SHARED, N_TEST = 6, 2
STYLES = ("clinical", "plain", "terse")

# what {answer} holds in an answer template, per answer type
ANSWER_FORMS = {
    "count": "a number, e.g. 3", "fdi": "an FDI tooth number, e.g. 36",
    "fdi_set": "FDI tooth numbers written as a list, e.g. \"34, 35 and 36\"",
    "fdi_span_set": "spans of teeth written as a list, e.g. \"17–18 and 26–27\"",
    "fdi_choice_set": "teeth each with what replaces them, written as a list, e.g. \"36 (crown, implant)\"",
    "choice": "one of the options, verbatim", "ordinal": "one of the options, verbatim",
    "class": "a short label, e.g. \"molar\", \"left alveolar canal\", \"tooth 33\"", "number": "a number of mm, e.g. 3.9",
    "box": "a 3D box in voxel indices, e.g. [101, 222, 110, 154, 315, 158]",
}

SYSTEM = """You write alternative wordings of question templates for a visual question answering dataset on dental \
cone-beam CT (CBCT) scans. A model sees the 3D scan and a question and must answer it. Every question comes from a \
template whose {slots} are filled with values; your wordings are filled with the same values and must ask exactly the \
same thing, so that the same answer stays correct.

Conventions the questions follow:
- Teeth are named by FDI number (11-48): first digit the quadrant (1 upper right, 2 upper left, 3 lower left, \
4 lower right), second the position from the midline (1 central incisor ... 8 third molar). A wording may say \
"tooth 46", "element 46" or "the 46" (radiology style), never a tooth name instead of the number.
- Left and right are always the patient's, never the viewer's. Do not add "the patient's" if it makes the sentence \
clumsy, but never write anything that could mean the viewer's side.
- "mesial" is towards the midline along the arch, "distal" away from it; "antagonist"/"opposing" is the tooth in the \
other jaw, "contralateral" the mirror tooth on the other side. Keep these relations exactly.
- "in the box" refers to a 3D box given with the question; a wording may say "the boxed region", "the box shown", \
"the marked box", but must keep referring to that box.
- Questions are open-ended: a wording must not list the possible answers, unless the original names the two things \
it compares (e.g. "tooth 31 or tooth 32").

Rules for a wording:
1. Use every slot of the original template exactly once, spelled exactly as in the original, e.g. {fdi}. No other \
braces. No slot may be dropped, renamed or duplicated.
2. It must read correctly for every value each slot can take (singular/plural, articles: the slot values include \
their article when the original does).
3. Same meaning and same answer as the original: do not add or remove a condition, a qualifier, a region, a time, a \
cause; do not turn a yes/no question into another type or the reverse; do not negate it ("is X missing" for "is X \
present" flips the answer: not allowed).
4. Do not add tooth numbers, measurements or facts that are not in the original.
5. Ask the fact directly. Not "would you report", "should it be considered", "can you tell me", "do you think": \
they ask about a judgment or an ability, and "yes" could answer them whatever the scan shows.
6. Natural, idiomatic English a dental radiologist or a patient might write.

Styles: "clinical" (radiology register, the main one), "plain" (everyday words a patient would understand), "terse" \
(short, query-like, still a complete and unambiguous question).

Answer templates: a short full sentence that answers the question, used as an alternative training target. They may \
use the original template's slots and the slot {answer}. They must not add information beyond the answer and the \
question's own values."""


JUDGE_SYSTEM = SYSTEM.split("Rules for a wording:")[0] + """Your task: check candidate rewordings of such a template, \
written by someone else, strictly against these conventions. "element 46" and "the 46" are accepted ways to name a \
tooth; judge meaning, answer and naturalness, not register. Terse wordings are short on purpose (\"Tooth {fdi} \
{polarity}?\"): accept them when they are unambiguous; flag them only if they could be read as another question."""
PRICE = {"input": 4.0, "output": 20.0}  # $ per million tokens, claude-opus-5-5


def slots_of(text):
    return [f for _, f, _, _ in string.Formatter().parse(text) if f]


def collect(questions):
    """{(schema, frame): info} with example values, answers and options, from the generated questions."""
    meta = {s["id"]: s for s in yaml.safe_load(open(HERE / "templates/schemas.yaml"))["schemas"]}
    info = {}
    values = defaultdict(lambda: defaultdict(Counter))
    for line in open(questions):
        r = json.loads(line)
        k = (r["schema"], r["frame"])
        i = info.setdefault(k, {"schema": r["schema"], "frame": r["frame"], "n": 0, "answer_type": r["answer_type"],
                                "answers": Counter(), "options": None, "examples": [], "box": "box" in r})
        i["n"] += 1
        i["answers"][json.dumps(r["answer"])] += 1
        if r.get("options"):
            i["options"] = r["options"]
        for s, v in r["slots"].items():
            values[k][s][str(v)] += 1
        if len(i["examples"]) < 3 and r["question"] not in [e["question"] for e in i["examples"]]:
            i["examples"].append({"question": r["question"], "answer": r["answer"]})
    for k, i in info.items():
        m = meta[i["schema"]]
        i["values"] = {s: [v for v, _ in c.most_common(12)] for s, c in values[k].items()}
        i["answers"] = [json.loads(a) for a, _ in i["answers"].most_common(6)]
        i["family"], i["program"], i["operation"] = m["family"], m["program"], m["operation"]
    return info


def answer_keys(i):
    if i["answer_type"] == "free_text":  # the answer is a paragraph written by describe.py, not a template
        return []
    if "the same number" in (i["options"] or []):  # a region, or a tie: no one sentence reads well for both
        return ["any", "the same number"]
    if i["answer_type"] == "bool":
        return ["yes", "no"]
    if i["answer_type"] in ("fdi_set", "fdi_span_set", "fdi_choice_set"):
        return ["not empty", "empty"]
    return ["any"]


def schema_for(i):
    """JSON schema of the answer Claude must give for one template."""
    keys = answer_keys(i)
    item = {"type": "object", "additionalProperties": False, "required": ["text", "style", "test_only"],
            "properties": {"text": {"type": "string"}, "style": {"type": "string", "enum": list(STYLES)},
                           "test_only": {"type": "boolean"}}}
    ans = {"type": "object", "additionalProperties": False, "required": ["key", "text"],
           "properties": {"key": {"type": "string", "enum": keys}, "text": {"type": "string"}}}
    if not keys:  # free text: no answer templates
        return {"type": "object", "additionalProperties": False, "required": ["wordings"],
                "properties": {"wordings": {"type": "array", "items": item}}}
    return {"type": "object", "additionalProperties": False, "required": ["wordings", "answers"],
            "properties": {"wordings": {"type": "array", "items": item}, "answers": {"type": "array", "items": ans}}}


JUDGE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["verdicts"], "properties": {
    "verdicts": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "verdict", "reason"],
        "properties": {"id": {"type": "string"}, "verdict": {"type": "string", "enum": ["same", "doubtful", "different"]},
                       "reason": {"type": "string"}}}}}}


def describe(i):
    lines = [f"Schema {i['schema']} (family {i['family']}, operation {i['operation']}); {i['n']} questions use it.",
             f"Original template: {i['frame']}",
             f"Graph program that computes the answer: {i['program']}",
             f"Answer type: {i['answer_type']}; frequent answers: {json.dumps(i['answers'])}"]
    if i["options"]:
        lines.append(f"Possible answers (kept apart from the question, never listed in it unless the original "
                     f"does): {json.dumps(i['options'])}")
    if i["box"]:
        lines.append("A 3D box is given with every question of this template.")
    for s, vs in i["values"].items():
        lines.append(f"Values of {{{s}}}: {json.dumps(vs)}")
    lines.append("Examples: " + "; ".join(f"{e['question']} -> {json.dumps(e['answer'])}" for e in i["examples"]))
    return "\n".join(lines)


def ask(client, system, prompt, schema, effort="high"):
    r = client.beta.messages.create(
        model=MODEL, max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        system=system, messages=[{"role": "user", "content": prompt}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
    if r.stop_reason == "refusal":
        raise RuntimeError(f"refused: {r.stop_details}")
    if r.stop_reason == "max_tokens":
        raise RuntimeError("output cut at max_tokens")
    return json.loads(next(b.text for b in r.content if b.type == "text")), r.usage


def problems(i, out):
    """What breaks the rules in a candidate set (checked in code, not by the model)."""
    want = sorted(slots_of(i["frame"]))
    errs = []
    w = out["wordings"]
    if len(w) != N_SHARED + N_TEST:
        errs.append(f"{len(w)} wordings, not {N_SHARED + N_TEST}")
    if sum(x["test_only"] for x in w) != N_TEST:
        errs.append(f"{sum(x['test_only'] for x in w)} test-only wordings, not {N_TEST}")
    styles = Counter(x["style"] for x in w)
    for st in ("plain", "terse"):
        if not styles[st]:
            errs.append(f"no {st} wording")
    if styles["clinical"] < max(styles["plain"], styles["terse"]):
        errs.append("clinical is not the main style")
    digits = set(re.findall(r"\d+", re.sub(r"\{\w+\}", "", i["frame"])))
    texts = [x["text"] for x in w]
    for t in texts:
        if sorted(slots_of(t)) != want:
            errs.append(f"slots {sorted(slots_of(t))} instead of {want}: {t}")
        if set(re.findall(r"\d+", re.sub(r"\{\w+\}", "", t))) - digits:
            errs.append(f"adds a number: {t}")
        for o in i["options"] or []:
            if len(o) > 3 and o.lower() in t.lower() and o.lower() not in i["frame"].lower():
                errs.append(f"lists the option {o!r}: {t}")
    if len({t.lower() for t in texts}) < len(texts) or i["frame"] in texts:
        errs.append("repeats a wording or the original")
    keys = [a["key"] for a in out["answers"]]
    if sorted(keys) != sorted(answer_keys(i)):
        errs.append(f"answer keys {keys}, not {answer_keys(i)}")
    allowed = set(want) | {"answer"}
    for a in out["answers"]:
        if not set(slots_of(a["text"])) <= allowed:
            errs.append(f"answer template uses unknown slots: {a['text']}")
        if a["key"] not in ("yes", "no", "empty", "the same number") and "{answer}" not in a["text"]:
            errs.append(f"answer template without {{answer}}: {a['text']}")
    return errs


def example_answer(i, k):
    """An answer of the kind answer template key k states, to show it filled."""
    if k not in ("any", "not empty"):
        return None
    return next((a for a in i["answers"] if a not in ("the same number", [])), i["answers"][0])


def fill(text, values, answer=None):
    v = {s: vs[0] for s, vs in values.items()}
    v["answer"] = "" if answer is None else answer if isinstance(answer, str) else json.dumps(answer)
    return text.format(**v)


def write_one(client, i):
    keys = answer_keys(i)
    prompt = (f"{describe(i)}\n\nWrite {N_SHARED + N_TEST} wordings of this template: {N_TEST} with test_only true "
              f"(they will appear only in the test split, so make them differ in structure from the others), "
              f"{N_SHARED} with test_only false. Mostly clinical; at least one plain and one terse, and among the "
              f"test-only ones at least one non-clinical. " + (
                  f"Then write one answer template for each answer key {keys}: {ANSWER_GUIDE[keys[0]]} {{answer}} holds "
                  f"{ANSWER_FORMS.get(i['answer_type'], 'the answer')}." if keys else
                  "Write no answer template (answers: an empty list): the answer is a paragraph written elsewhere."))
    out, usage = ask(client, SYSTEM, prompt, schema_for(i))
    out.setdefault("answers", [])
    errs = problems(i, out)
    if errs:  # one retry with the reasons
        prompt += "\n\nA previous attempt broke these rules; avoid them:\n- " + "\n- ".join(errs)
        out, usage2 = ask(client, SYSTEM, prompt, schema_for(i))
        out.setdefault("answers", [])
        errs = problems(i, out)
    items = [{"id": f"w{n + 1}", "kind": "question", "text": x["text"], "example": fill(x["text"], i["values"])}
             for n, x in enumerate(out["wordings"])]
    items += [{"id": f"a-{a['key']}", "kind": "answer", "text": a["text"],
               "example": fill(a["text"], i["values"], example_answer(i, a["key"]))}
              for a in out["answers"]]
    judge_prompt = (f"{describe(i)}\n\nOriginal question, e.g.: {i['examples'][0]['question']}\n\nJudge each candidate "
                    f"below. For a question wording: 'same' if it asks exactly the same thing with the same answer for "
                    f"every slot value, 'doubtful' if it could be read differently or is awkward, 'different' if the "
                    f"meaning or answer changes. For an answer template: 'same' if it correctly states the answer of "
                    f"its key (yes / no / any value / empty list / not empty) and adds nothing. Give a short reason "
                    f"for anything not 'same'.\n\n" +
                    "\n".join(f"{x['id']} ({x['kind']}): {x['text']}   e.g. \"{x['example']}\"" for x in items))
    verdicts, usage3 = ask(client, JUDGE_SYSTEM, judge_prompt, JUDGE_SCHEMA)
    spent = [usage] + ([usage2] if "usage2" in locals() else []) + [usage3]
    by = {v["id"]: v for v in verdicts["verdicts"]}
    for x, w in zip(items, out["wordings"] + [None] * len(out["answers"])):
        if w:
            x["style"], x["test_only"] = w["style"], w["test_only"]
        else:
            x["key"] = x["id"][2:]
        v = by.get(x["id"], {"verdict": "doubtful", "reason": "not judged"})
        x["judge"], x["judge_reason"] = v["verdict"], v["reason"]
    return {"schema": i["schema"], "frame": i["frame"], "n": i["n"], "answer_type": i["answer_type"],
            "problems": errs, "items": items,
            "tokens": {"input": sum(u.input_tokens for u in spent), "output": sum(u.output_tokens for u in spent)}}


ANSWER_GUIDE = {"the same number": "a sentence saying both regions have the same number (no {answer}).","yes": "for 'yes' and 'no' write the sentence answering yes / no (no {answer} slot needed).",
                "not empty": "for 'not empty' a sentence giving the list in {answer}; for 'empty' a sentence saying "
                             "there are none (no {answer}).",
                "any": "for 'any' a sentence giving the answer in {answer}."}


# guidance for candidates the judge kept rejecting (user, 2026-11-02)
HINTS = {
    ("S1.5", "Are more teeth {polarity} in the {region1} or in the {region2}, or the same number?", "a-any"):
        "This template is used only when the answer is one of the two regions ({answer} = e.g. 'the upper left "
        "quadrant'); a tie has its own template. Say that this region has more teeth, e.g. 'More teeth are "
        "{polarity} in {answer}.' Do not start the sentence with {answer}.",
    ("S9.1", "Is the tooth mesial to tooth {fdi} present?", "w5"):
        "Keep it short and plain, with no brackets and no definition of mesial: the accepted plain wording 'the tooth "
        "that sits next to tooth {fdi} on the side closer to the midline' works; ask the same with another sentence "
        "structure.",
    ("S12.1", "Describe the dental status of the {region}.", "w7"):
        "A clinical wording (plain ones read as vaguer than 'dental status'; the template's plain wording is w5): an "
        "open request for the dental status of the {region}, in a structure unlike the other wordings.",
}


KEY_NOTE = {"any": ", used only when the answer is one of the two regions: a tie has its own template",
            "the same number": ", used only when the answer is a tie"}


REGEN_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["replacements"], "properties": {
    "replacements": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "text"],
        "properties": {"id": {"type": "string"}, "text": {"type": "string"}}}}}}


def item_problems(i, x, text, others):
    """The rules of problems() for one rewritten candidate."""
    want = sorted(slots_of(i["frame"]))
    errs = []
    if x["kind"] == "question":
        if sorted(slots_of(text)) != want:
            errs.append(f"slots {sorted(slots_of(text))} instead of {want}")
        if set(re.findall(r"\d+", re.sub(r"\{\w+\}", "", text))) - set(re.findall(r"\d+", re.sub(r"\{\w+\}", "", i["frame"]))):
            errs.append("adds a number")
        for o in i["options"] or []:
            if len(o) > 3 and o.lower() in text.lower() and o.lower() not in i["frame"].lower():
                errs.append(f"lists the option {o!r}")
        if text.lower() in {t.lower() for t in others} or text == i["frame"]:
            errs.append("repeats another wording or the original")
    else:
        if not set(slots_of(text)) <= set(want) | {"answer"}:
            errs.append("uses unknown slots")
        if x["key"] not in ("yes", "no", "empty", "the same number") and "{answer}" not in text:
            errs.append("has no {answer}")
        if x["key"] in ("yes", "no", "empty", "the same number") and "{answer}" in text:
            errs.append("uses {answer}, which this key does not fill")
    return errs


def regen_one(client, i, d, rounds=5):
    """Rewrites the items of one template that the judge did not pass, until it passes them all (or rounds run out).
    Each keeps its id, style, test-only flag or answer key; the old texts and reasons stay in its history."""
    for _ in range(rounds):
        bad = [x for x in d["items"] if x["judge"] != "same"]
        if not bad:
            break
        good = [x["text"] for x in d["items"] if x["judge"] == "same" and x["kind"] == "question"]
        asks = "\n".join(
            f"{x['id']}: " + (f"a question wording, style {x['style']}" + (", test-only (differ in structure from the "
                              "others)" if x.get("test_only") else "") if x["kind"] == "question"
                              else f"the answer template for answer key '{x['key']}': {ANSWER_GUIDE.get(x['key'], '')}")
            + (f". Rejected: \"{x['text']}\" because: {x['judge_reason']}" if x["text"] else "")
            + (f" Hint: {HINTS[(i['schema'], i['frame'], x['id'])]}" if (i["schema"], i["frame"], x["id"]) in HINTS else "")
            for x in bad)
        prompt = (f"{describe(i)}\n\nThese wordings of the template are accepted (do not repeat them):\n- "
                  + "\n- ".join(good) + f"\n\nWrite a new candidate for each id below, avoiding the reason it was "
                  f"rejected. Prefer a simple, natural, unambiguous wording to an original one. {{answer}} holds "
                  f"{ANSWER_FORMS.get(i['answer_type'], 'the answer')}.\n\n{asks}")
        out, u1 = ask(client, SYSTEM, prompt, REGEN_SCHEMA)
        new = {r["id"]: r["text"] for r in out["replacements"]}
        judged = []
        for x in bad:
            text = new.get(x["id"])
            if not text:
                continue
            others = [y["text"] for y in d["items"] if y is not x and y["kind"] == "question"]
            errs = item_problems(i, x, text, others)
            x.setdefault("history", []).append({"text": x["text"], "judge": x["judge"], "reason": x["judge_reason"]})
            x["text"], x["example"] = text, fill(text, i["values"], example_answer(i, x.get("key")))
            if errs:
                x["judge"], x["judge_reason"] = "different", "rule check: " + "; ".join(errs)
            else:
                judged.append(x)
        if judged:
            jp = (f"{describe(i)}\n\nOriginal question, e.g.: {i['examples'][0]['question']}\n\nJudge each candidate "
                  f"below as before: 'same' only if it asks exactly the same thing with the same answer for every slot "
                  f"value and reads naturally; 'doubtful' or 'different' otherwise, with a short reason.\n\n" +
                  "\n".join(f"{x['id']} ({x['kind']}{', key ' + x['key'] if x.get('key') else ''}"
                            f"{KEY_NOTE.get(x.get('key'), '') if 'the same number' in answer_keys(i) else ''}): {x['text']}   "
                            f"e.g. \"{x['example']}\"" for x in judged))
            verdicts, u2 = ask(client, JUDGE_SYSTEM, jp, JUDGE_SCHEMA)
            by = {v["id"]: v for v in verdicts["verdicts"]}
            for x in judged:
                v = by.get(x["id"], {"verdict": "doubtful", "reason": "not judged"})
                x["judge"], x["judge_reason"] = v["verdict"], v["reason"]
        for u in [u1] + ([u2] if judged else []):
            d["tokens"]["input"] += u.input_tokens
            d["tokens"]["output"] += u.output_tokens
    return d


def cmd_regen(a):
    info = collect(a.questions)
    done = json.load(open(CANDIDATES))
    todo = [k for k, d in done.items() if any(x["judge"] != "same" for x in d["items"])]
    print(f"{len(todo)} templates with flagged candidates", flush=True)
    client = anthropic.Anthropic(api_key=key(), max_retries=4)
    with ThreadPoolExecutor(a.workers) as pool:
        futures = {pool.submit(regen_one, client, info[tuple(k.split("|", 1))], done[k]): k for k in todo}
        for f in as_completed(futures):
            k = futures[f]
            try:
                done[k] = f.result()
            except Exception as e:
                print(f"{k}: FAILED {type(e).__name__}: {e}", flush=True)
                continue
            json.dump(dict(sorted(done.items())), open(CANDIDATES, "w"), indent=1, ensure_ascii=False)
            left = [x["id"] for x in done[k]["items"] if x["judge"] != "same"]
            print(f"{k[:80]!r}: " + (f"still flagged {left}" if left else "all pass"), flush=True)
    flagged = sum(x["judge"] != "same" for d in done.values() for x in d["items"])
    tok = Counter()
    for d in done.values():
        tok.update(d.get("tokens", {}))
    print(f"{flagged} candidates still flagged; total spent about ${sum(tok[k] * PRICE[k] for k in PRICE) / 1e6:.2f}")


def key():
    k = os.environ.get("ANTHROPIC_API_KEY")
    if not k:
        p = Path.home() / ".config/toothfairy-vqa/anthropic_key"
        k = p.read_text().strip() if p.exists() else None
    if not k:
        sys.exit("no API key: set ANTHROPIC_API_KEY or write ~/.config/toothfairy-vqa/anthropic_key")
    return k


def cmd_write(a):
    info = collect(a.questions)
    done = json.load(open(CANDIDATES)) if CANDIDATES.exists() else {}
    todo = [i for k, i in sorted(info.items()) if f"{k[0]}|{k[1]}" not in done]
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(info)} templates, {len(done)} done, {len(todo)} to write", flush=True)
    client = anthropic.Anthropic(api_key=key(), max_retries=4)
    with ThreadPoolExecutor(a.workers) as pool:
        futures = {pool.submit(write_one, client, i): i for i in todo}
        for f in as_completed(futures):
            i = futures[f]
            try:
                res = f.result()
            except Exception as e:  # report and go on: a rerun retries it
                print(f"{i['schema']} {i['frame']!r}: FAILED {type(e).__name__}: {e}", flush=True)
                continue
            done[f"{i['schema']}|{i['frame']}"] = res
            json.dump(dict(sorted(done.items())), open(CANDIDATES, "w"), indent=1, ensure_ascii=False)
            bad = sum(x["judge"] != "same" for x in res["items"])
            print(f"{i['schema']:6} {i['frame'][:70]!r}: {len(res['items'])} items, {bad} flagged by the judge"
                  + (f", {len(res['problems'])} rule problems" if res["problems"] else ""), flush=True)
    tok = Counter()
    for d in done.values():
        tok.update(d.get("tokens", {}))
    cost = sum(tok[k] * PRICE[k] for k in PRICE) / 1e6
    print(f"{len(done)}/{len(info)} templates in {CANDIDATES}; tokens {dict(tok)}, about ${cost:.2f}")


def cmd_sheet(a):
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    done = json.load(open(CANDIDATES))
    path = HERE / "catalog.xlsx"
    wb = openpyxl.load_workbook(path)
    if "Paraphrases" in wb.sheetnames:
        old = wb["Paraphrases"]
        keep = {(r[0], r[1], r[2]): (r[8], r[9], r[10]) for r in old.iter_rows(min_row=2, values_only=True) if r[0]}
        del wb["Paraphrases"]
    else:
        keep = {}
    ws = wb.create_sheet("Paraphrases")
    head = ["Schema", "Template", "Id", "Kind", "Style / key", "Test only", "Text", "Example", "Status", "Edited text",
            "Reviewer notes", "Judge", "Judge reason", "Rule problems", "Replaced (earlier candidates)"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, name="Arial")
    yellow = PatternFill("solid", fgColor="FFF2CC")
    red = PatternFill("solid", fgColor="F4CCCC")
    for k in sorted(done, key=lambda k: ([int(t) if t.isdigit() else t for t in k.split("|")[0][1:].replace("b", ".9").split(".")], k)):
        d = done[k]
        ws.append([d["schema"], d["frame"], "original", "question", "", "", d["frame"], "", "", "", "", "", "",
                   f"{d['n']:,} questions"])
        for x in d["items"]:
            status, edited, notes = keep.get((d["schema"], d["frame"], x["id"]), ("proposed", None, None))
            ws.append([d["schema"], d["frame"], x["id"], x["kind"], x.get("style") or x.get("key"),
                       "yes" if x.get("test_only") else "", x["text"], x["example"], status, edited, notes,
                       x["judge"], x["judge_reason"] if x["judge"] != "same" else "", "; ".join(d["problems"]),
                       " | ".join(h["text"] for h in x.get("history", []) if h["text"])])
            row = ws.max_row
            for col in (9, 10, 11):
                ws.cell(row, col).fill = yellow
            if x["judge"] != "same":
                ws.cell(row, 12).fill = red
    dv = DataValidation(type="list", formula1='"proposed,approved,edited,rejected"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"I2:I{ws.max_row}")
    for col, w in zip("ABCDEFGHIJKLMNO", (8, 40, 9, 9, 10, 8, 55, 55, 10, 40, 30, 10, 40, 30, 50)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
            c.font = Font(name="Arial")
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:O{ws.max_row}"
    wb.save(path)
    n = sum(len(d["items"]) for d in done.values())
    flagged = sum(x["judge"] != "same" for d in done.values() for x in d["items"])
    print(f"{path}: sheet Paraphrases, {len(done)} templates, {n} candidates, {flagged} flagged by the judge")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write")
    w.add_argument("questions", type=Path)
    w.add_argument("--workers", type=int, default=6)
    w.add_argument("--limit", type=int, default=0, help="write only this many templates (a trial)")
    r = sub.add_parser("regen")
    r.add_argument("questions", type=Path)
    r.add_argument("--workers", type=int, default=8)
    sub.add_parser("sheet")
    a = ap.parse_args()
    {"write": cmd_write, "regen": cmd_regen, "sheet": cmd_sheet}[a.cmd](a)


if __name__ == "__main__":
    main()
