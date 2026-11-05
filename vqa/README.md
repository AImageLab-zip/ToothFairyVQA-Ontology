# vqa/: the ToothFairy4-VQA dataset

Turns each case's mouth graph (segmentation mask + radiology reports, merged by `parser/`) into question–answer
pairs on its CBCT, then balances, splits, rephrases and packages them. Run from the repository root with the
packages in `requirements.txt`; outputs go to `data/vqa/` (not in git).

## Workflow

```
 catalog.xlsx ─ catalog_to_yaml.py ─► templates/schemas.yaml       question templates and decisions
                                            │
 data/ttl_report/<case>.ttl ─► load.py ─► derived.py ─► generate.py ─► data/vqa/questions_v1.jsonl
  (merged graphs)            (closure.py,  (tooth status,  (program.py:            all questions
                              SHACL,        neighbours,     templates → SPARQL,
                              provenance)   regions...)     three-valued answers;
                                                            freetext.py: "Describe..."
                                                            questions with their findings)
                                                                │
                                         balance.py ◄───────────┘
                     split by patient, one question per fact, answers balanced, cap per schema
                                │                                     stats_report.py ─► STATISTICS.md
                                ▼
                     data/vqa/v1/{train,test}.jsonl
                                │
                     describe.py ─► free-text answers: Claude writes each paragraph from the findings,
                                │   a second pass checks it (Batch API)
                                ▼
 paraphrase.py ─► templates/paraphrase_candidates.json ─► catalog.xlsx (sheet Paraphrases, reviewed)
 (Claude writes and judges          │
  rewordings + answer sentences)    ▼
                               rephrase.py ─► the splits, reworded, with answer_text
                                    │
                               package.py ─► data/vqa/release/ToothFairy4-VQA-v1.0/   (+ evaluate.py)
```

## Files

| File | Role |
|---|---|
| `catalog.xlsx` | The catalogue, the place to change the dataset: families, schemas (status approved / later / rejected), parameters, derived facts, answer types, decisions D1–D15, and the review of the wordings (sheet *Paraphrases*). |
| `catalog_to_yaml.py` | Exports the approved schemas to `templates/schemas.yaml`, which the generator reads. Rerun after editing the catalogue. |
| `load.py`, `closure.py` | Load a case: ontology + graph, RDFS closure, SHACL validation, provenance of each finding (mask / reports). |
| `derived.py` | Derived facts in the `vqa:` namespace: tooth type and status (present / absent / unknown), neighbours, antagonists, regions, edentulous spans, centroids, pulp ratio. |
| `program.py` | Question programs (`select / filter / relate / query`), compiled to SPARQL, and three-valued logic. |
| `generate.py` | One function per schema: keeps a question only when its answer is determined, applies the closed-world rules for "no" answers, drops questions resting on SHACL-flagged findings, records evidence, template and slots. |
| `freetext.py` | The free-text schemas (S12): the findings of one district (tooth, box, jaw, canal, sinus) as atomic facts with ontology class, attributes, node and evidence level; a district holding a flagged finding gives no question. |
| `describe.py` | Writes the free-text answers with Claude (`--pilot N` to try a few with the normal API; else the Batch API): a paragraph per question from its findings, checked against them, rewritten until it passes; cached, so reruns do not pay twice. |
| `balance.py` | Splits by patient (train 80 / test 20; no validation split, users take one from train), keeps one question per fact and scan, balances answers per question text, caps each schema at 15,000, keeps rare cases whole; keeps every free-text description with a finding (at most 20 alike per split) and a few empty ones (5%). |
| `stats_report.py` | `STATISTICS.md`: numbers before and after balancing. |
| `paraphrase.py` | Rewordings of each question template (8: clinical, plain, terse; 2 test-only) and full-sentence answer templates, written and judged by `claude-opus-5-5`; `regen` rewrites the ones the judge rejects; `sheet` puts them in the catalogue for review. |
| `rephrase.py` | Applies the reviewed wordings to the splits (test-only wordings on 25% of test) and adds `answer_text`. Rerun after each review. |
| `evaluate.py` | Scores predictions, given as answers or as free text mapped to the answer list, overall and by answer type, schema, family, tier, evidence level, wording; the lists of composite items (`fdi_span_set` S9.2 spans, `fdi_choice_set` S8.6 replaced teeth) also on their teeth alone. |
| `package.py` | The release package: dataset card, licence, slim and full splits, `schemas.json`, statistics, `evaluate.py`, checksums. |
| `test_*.py` | Tests on hand-written graphs and case F002. |

## Usage

```bash
# one case, to inspect
python vqa/generate.py data/ttl_report/F002.ttl --show 2

# the dataset (outputs are reproducible: same input, same files)
python vqa/catalog_to_yaml.py                    # after editing catalog.xlsx
python vqa/generate.py data/ttl_report/*.ttl --workers 24 --out data/vqa/questions_v1.jsonl
python vqa/balance.py data/vqa/questions_v1.jsonl --out data/vqa/v1 --cap 15000
(cd vqa && python describe.py ../data/vqa/v1)    # free-text answers (Claude, Batch API; key as below)
python vqa/stats_report.py data/vqa/v1/stats.json --out data/vqa/v1/STATISTICS.md
(cd vqa && python rephrase.py ../data/vqa/v1)
python vqa/package.py data/vqa/v1 --out data/vqa/release/ToothFairy4-VQA-v1.0 --version 1.0

# new or changed templates only: candidate wordings (API key in ANTHROPIC_API_KEY or
# ~/.config/toothfairy-vqa/anthropic_key), then review the sheet and rerun rephrase.py
python vqa/paraphrase.py write data/vqa/questions_v1.jsonl
python vqa/paraphrase.py regen data/vqa/questions_v1.jsonl
python vqa/paraphrase.py sheet

# scoring
python vqa/evaluate.py data/vqa/v1/test.jsonl predictions.jsonl --out results.json

# tests
python vqa/test_load.py && python vqa/test_derived.py && python vqa/test_generate.py
```

A record, the answer types and the conventions (FDI numbering, patient's left and right, boxes in voxel indices) are
described in the package's README (`package.py` writes it).
