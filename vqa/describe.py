#!/usr/bin/env python3
"""Step 5 of question generation: the answer paragraphs of the free-text questions (S12), written by Claude from each
question's findings and checked against them.

    python vqa/describe.py data/vqa/v1 --pilot 20      # a few questions with the normal API, to look at and price
    python vqa/describe.py data/vqa/v1                 # all of them through the Batch API (half price)

For every free-text question of the splits: Claude writes a short report-style paragraph that states every finding,
groups related ones ("Teeth 36, 37 and 38 are missing.") and adds nothing; a second call checks it against the
findings (each stated, nothing added or contradicted) and code checks that every number in it comes from them. A
paragraph that fails is written again with the reasons, up to --rounds times; a question still failing is left out
of the splits. The paragraph becomes "answer" and "answer_text" (user, 2026-11-03, D17).

Paragraphs are cached in <dir>/free_text_cache.json by question and findings, so rerunning balance.py does not pay
for them again; submitted batches are recorded there too, so an interrupted run resumes them. The API key comes from
ANTHROPIC_API_KEY or ~/.config/toothfairy-vqa/anthropic_key.
"""
import argparse
import hashlib
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import anthropic

from balance import SPLITS, stats

MODEL = "claude-opus-5-5"
PRICE = {"input": 4.0, "output": 20.0, "cache_read": 0.4, "cache_write": 5.0}  # $ per million tokens; batch: half

WRITER = """You write answers for a visual question answering dataset on dental cone-beam CT (CBCT). Each question asks \
to describe part of a scan ("Describe tooth 46.", "Describe the prosthetic restorations in the lower jaw."). You are \
given the findings for it, as numbered atomic sentences: they are the complete and only truth about that part of the \
scan.

Write the answer: one short paragraph in the style of a dental radiology report.
- State every finding, with the same meaning. Keep tooth numbers (FDI), sides (the patient's left and right) and \
measurements exactly as given.
- Add nothing: no other teeth or structures, no normal findings that are not given, no causes, recommendations, \
hedging or uncertainty that is not in the findings.
- Group related findings into natural sentences, e.g. "Teeth 36, 37 and 38 are missing." or "Tooth 26 has had root \
canal treatment, with the canals filled to the apex, and has a filling." Do not list them one per sentence.
- Use the findings' terms (root canal treatment, periapical lesion, bridge, pontic...); a synonym only if it means \
exactly the same.
- Plain prose: no headings, bullet points or line breaks. Do not repeat the question."""

CHECKER = """You check answers of a dental CBCT question answering dataset. Each answer is a paragraph that must \
state exactly a given list of numbered findings: every finding, with the same meaning (tooth numbers, sides, \
measurements and qualifiers exact), and nothing else. Grouping several findings into one sentence is fine. Be strict: \
a finding stated vaguely, with another tooth, side or value, or only implied, is not stated; any claim the findings \
do not support (another tooth, a normal finding not given, a cause, a hedge) is unsupported."""

WRITE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["paragraph"],
                "properties": {"paragraph": {"type": "string"}}}
CHECK_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["missing", "unsupported", "contradicted", "pass"],
                "properties": {"missing": {"type": "array", "items": {"type": "integer"}},
                               "unsupported": {"type": "array", "items": {"type": "string"}},
                               "contradicted": {"type": "array", "items": {"type": "string"}},
                               "pass": {"type": "boolean"}}}


def cache_key(r):
    """The same question with the same findings gets the same paragraph, whatever its id."""
    text = r.get("question_canonical", r["question"]) + "\n" + "\n".join(x["statement"] for x in r["findings"])
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def findings_text(r):
    return "\n".join(f"{i}. {x['statement']}" for i, x in enumerate(r["findings"], 1))


def write_request(r, feedback=None):
    q = r.get("question_canonical", r["question"])
    content = f"Question: {q}\n\nFindings:\n{findings_text(r)}"
    if feedback:
        content += f"\n\nA previous answer was rejected:\n\"{feedback['paragraph']}\"\nReasons: {feedback['reasons']}\n" \
                   "Write a new answer that fixes them."
    return {"model": MODEL, "max_tokens": 4000,
            "system": [{"type": "text", "text": WRITER, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": WRITE_SCHEMA}}}


def check_request(r, paragraph):
    q = r.get("question_canonical", r["question"])
    content = (f"Question: {q}\n\nFindings:\n{findings_text(r)}\n\nAnswer:\n{paragraph}\n\nList the numbers of the "
               f"findings the answer does not state, the claims it makes that the findings do not support, and the "
               f"claims that contradict a finding. pass = true only if all three lists are empty.")
    return {"model": MODEL, "max_tokens": 4000,
            "system": [{"type": "text", "text": CHECKER, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": CHECK_SCHEMA}}}


def numbers(text):
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def number_check(r, paragraph):
    """Every number in the paragraph comes from the findings (tooth numbers, mm, Cawood-Howell classes...)."""
    extra = numbers(paragraph) - numbers(" ".join(x["statement"] for x in r["findings"]))
    return [f"numbers not in the findings: {sorted(extra)}"] if extra else []


def parse(message):
    if message.stop_reason in ("refusal", "max_tokens"):
        return None
    text = next((b.text for b in message.content if b.type == "text"), None)
    try:
        return json.loads(text) if text else None
    except json.JSONDecodeError:
        return None


def usage_add(tok, u, batch):
    f = 0.5 if batch else 1.0
    tok["input"] += u.input_tokens * f
    tok["output"] += u.output_tokens * f
    tok["cache_read"] += (getattr(u, "cache_read_input_tokens", 0) or 0) * f
    tok["cache_write"] += (getattr(u, "cache_creation_input_tokens", 0) or 0) * f


def run_sync(client, requests, tok):
    out = {}
    for cid, params in requests.items():
        m = client.messages.create(**params)
        usage_add(tok, m.usage, False)
        out[cid] = parse(m)
    return out


def run_batch(client, requests, tok, cache, path, label):
    """Submits requests (custom ids must be [a-zA-Z0-9_-]{1,64}), waits, returns {custom id: parsed output}."""
    if not requests:
        return {}
    b = client.messages.batches.create(requests=[{"custom_id": k, "params": v} for k, v in requests.items()])
    cache["_batches"].append({"id": b.id, "label": label, "n": len(requests)})
    save(cache, path)
    print(f"  batch {b.id}: {len(requests)} {label} requests", flush=True)
    while True:
        b = client.messages.batches.retrieve(b.id)
        if b.processing_status == "ended":
            break
        time.sleep(60)
    out = {}
    for res in client.messages.batches.results(b.id):
        if res.result.type == "succeeded":
            usage_add(tok, res.result.message.usage, True)
            out[res.custom_id] = parse(res.result.message)
        else:
            out[res.custom_id] = None
    c = Counter("ok" if v else "failed" for v in out.values())
    print(f"  batch {b.id} ended: {dict(c)}", flush=True)
    return out


def save(cache, path):
    json.dump(cache, open(path, "w"), indent=1, ensure_ascii=False)


def api_key():
    import os
    k = os.environ.get("ANTHROPIC_API_KEY")
    p = Path.home() / ".config/toothfairy-vqa/anthropic_key"
    return k or (p.read_text().strip() if p.exists() else sys.exit("no API key"))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dir", type=Path)
    ap.add_argument("--pilot", type=int, default=0, help="only this many questions, with the normal API")
    ap.add_argument("--rounds", type=int, default=3)
    a = ap.parse_args()
    path = a.dir / "free_text_cache.json"
    cache = json.load(open(path)) if path.exists() else {"_batches": []}
    recs = {s: [json.loads(line) for line in open(a.dir / f"{s}.jsonl")] for s in SPLITS}
    free = [r for s in SPLITS for r in recs[s] if r["answer_type"] == "free_text"]
    todo = {}
    for r in free:
        k = cache_key(r)
        if not cache.get(k, {}).get("pass"):
            todo.setdefault(k, r)
    if a.pilot:  # spread over the schemas
        by = {}
        for k, r in todo.items():
            by.setdefault(r["schema"], []).append((k, r))
        todo = {}
        while len(todo) < a.pilot and any(by.values()):
            for v in by.values():
                if v and len(todo) < a.pilot:
                    k, r = v.pop(0)
                    todo[k] = r
    pilot = dict(todo)
    print(f"{len(free):,} free-text questions, {len(todo):,} paragraphs to write", flush=True)
    client = anthropic.Anthropic(api_key=api_key(), max_retries=4)
    tok = Counter()
    feedback = {k: cache.get(k, {}).get("feedback") for k in todo}
    for rnd in range(1, a.rounds + 1):
        if not todo:
            break
        print(f"round {rnd}: writing {len(todo):,}", flush=True)
        reqs = {k: write_request(r, feedback.get(k)) for k, r in todo.items()}
        written = run_sync(client, reqs, tok) if a.pilot else run_batch(client, reqs, tok, cache, path, f"write {rnd}")
        paras = {k: w["paragraph"].strip() for k, w in written.items() if w and w.get("paragraph")}
        reqs = {k: check_request(todo[k], p) for k, p in paras.items()}
        checked = run_sync(client, reqs, tok) if a.pilot else run_batch(client, reqs, tok, cache, path, f"check {rnd}")
        left = {}
        for k, r in todo.items():
            p, ch = paras.get(k), checked.get(k)
            reasons = []
            if not p:
                reasons.append("no paragraph written")
            elif not ch:
                reasons.append("not checked")
            else:
                reasons += [f"finding {i} not stated: {r['findings'][i - 1]['statement']}" for i in ch["missing"]
                            if 0 < i <= len(r["findings"])]
                reasons += [f"unsupported: {x}" for x in ch["unsupported"]] + [f"contradicts: {x}" for x in ch["contradicted"]]
                reasons += number_check(r, p)
                if not ch["pass"] and not reasons:
                    reasons.append("the checker did not pass it")
            entry = cache.setdefault(k, {})
            entry.update({"paragraph": p, "pass": not reasons, "round": rnd})
            if reasons:
                entry["feedback"] = feedback[k] = {"paragraph": p or "", "reasons": "; ".join(reasons)}
                left[k] = r
            else:
                entry.pop("feedback", None)
        save(cache, path)
        print(f"round {rnd}: {len(todo) - len(left):,} passed, {len(left):,} to write again", flush=True)
        todo = left
    cost = sum(tok[k] * PRICE[k] for k in PRICE) / 1e6
    cache.setdefault("_cost", 0)
    cache["_cost"] += cost
    save(cache, path)
    print(f"this run: about ${cost:.2f} (tokens {dict((k, int(v)) for k, v in tok.items())}); total ${cache['_cost']:.2f}")
    if a.pilot:  # show them, to judge before paying for all
        for k, r in pilot.items():
            e = cache.get(k, {})
            print(f"\n[{r['id']}] {r.get('question_canonical', r['question'])}  ({'PASS' if e.get('pass') else 'FAIL'}, "
                  f"round {e.get('round')})")
            for x in r["findings"]:
                print(f"   - {x['statement']}")
            print(f"   => {e.get('paragraph')}")
            if not e.get("pass"):
                print(f"   reasons: {e.get('feedback', {}).get('reasons')}")
        return
    # write the paragraphs into the splits; questions without a checked paragraph leave them
    dropped = Counter()
    for s in SPLITS:
        keep = []
        for r in recs[s]:
            if r["answer_type"] == "free_text":
                e = cache.get(cache_key(r), {})
                if not e.get("pass"):
                    dropped[r["schema"]] += 1
                    continue
                r["answer"] = r["answer_text"] = e["paragraph"]
            keep.append(r)
        recs[s] = keep
        with open(a.dir / f"{s}.jsonl", "w") as fh:
            for r in keep:
                fh.write(json.dumps(r) + "\n")
    st = json.load(open(a.dir / "stats.json"))
    st["after"] = {s: stats(recs[s]) for s in SPLITS}
    st["free_text_dropped"] = dict(dropped)
    json.dump(st, open(a.dir / "stats.json", "w"), indent=1)
    print(f"paragraphs written into the splits; left out (no checked paragraph): {dict(dropped) or 'none'}")


if __name__ == "__main__":
    main()
