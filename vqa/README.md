# vqa/: question generation from the mouth graphs

Turns each case's RDF graph (mask + report findings) into question–answer pairs for the ToothFairy4 VQA dataset.
Design and decisions (D1–D7): `docs/superpowers/specs/2026-10-22-vqa-generation-design.md`.
Dataset reference for building baselines (record format, answer types, conventions): `DATASET.md`.

Run everything from the repository root, with the personal venv (`~/.venvs/toothfairy-ontology`, see
`requirements.txt`).

## Pipeline

```
data/ttl_report/<case>.ttl ──► load.py ──► derived.py ──► generate.py ──► questions.jsonl
  (merged mask + reports)      (+ closure.py,  (vqa: facts)    ▲  (+ program.py)
                                SHACL)                         │
catalog.xlsx ──► catalog_to_yaml.py ──► templates/schemas.yaml ┘
```

The steps were built in this order:

| Step | File | What it is for | Input | Output |
|---|---|---|---|---|
| 0 | `make_catalog.py` | Built the first version of the catalogue. **Obsolete: do not run again**, it would overwrite the review. | – | `catalog.xlsx` |
| 0 | `catalog.xlsx` | The catalogue: families, schemas, parameters, derived facts, answer types, decisions. **The place to edit schemas.** Status column: approved / later / … | edited by hand | – |
| 1 | `closure.py` | RDFS closure: adds the triples the ontology implies (a crown is also a restoration; `supportTooth` is also `aboutStructure`) and records why each was added (D5). | a graph | inferred triples + derivations |
| 1 | `load.py` | Loads one case: ontology + case graph(s), closure, SHACL validation (reuses `visualization/ontology_viz.py`), provenance of each finding (D3). | case `.ttl` file(s), ontology, shapes | `Case` object (in memory) |
| 2 | `derived.py` | Derived facts DF1–DF12 in the `vqa:` namespace: tooth type, status present/absent/unknown (D1), neighbours, antagonist, regions and `charted`, edentulous spans, cantilever, centroids in mm, pulp ratio. Kept in memory only (D6). | `Case` | `Case` with `vqa:` facts |
| 3 | `catalog_to_yaml.py` | Exports the catalogue's schemas to YAML for the generator. Rerun after each edit of the workbook. | `catalog.xlsx` | `templates/schemas.yaml` |
| 3 | `program.py` | Programs (`select / filter / relate / query`), their compilation to SPARQL, and the three-valued (Kleene) AND/OR/XOR/NOR. | a program | SPARQL query, rows |
| 3 | `generate.py` | One function per approved schema: enumerates parameters, runs the programs, keeps a question only if its answer is determined; drops questions on SHACL-flagged or probable evidence (D4); attaches evidence and sources (D3). | case `.ttl` file(s), `schemas.yaml` | JSONL, one question per line |
| – | `test_load.py`, `test_derived.py`, `test_generate.py` | Tests on small hand-written graphs + the F002 case. | – | `ok` |

## Commands

```bash
# inspect one case
python vqa/load.py    data/ttl_report/F002.ttl
python vqa/derived.py data/ttl_report/F002.ttl --show tooth46
python vqa/closure.py data/ttl_report/F002.ttl --explain tooth46

# after editing catalog.xlsx
python vqa/catalog_to_yaml.py

# generate questions
python vqa/generate.py data/ttl_report/F002.ttl data/ttl_report/P001.ttl \
    --show 2 --out questions.jsonl

# tests
python vqa/test_load.py && python vqa/test_derived.py && python vqa/test_generate.py
```

Closed world (decision D2), only in a region the scan covers (its jawbone is segmented) where SHACL warns about
nothing, in a case with a report:
- crown, bridge, implant (annotated by both the mask and the reports, `JOINT` in `generate.py`): lists, counts and
  "no"; the case needs a mask too;
- classes only the reports give (post and core, removable prosthesis, healing abutment, filling, endodontic
  treatment, caries, periapical lesion, sinus pathology: `REPORT_ONLY`): "no" to presence questions, never counts or lists;
- missing teeth: in a lower jaw the mask segments, a tooth the mask does not segment is absent unless a finding is on
  it, or a canal is described against its roots (`derived.py`, DF4, note "not segmented"). Not in the upper jaw,
  which the scan often cuts.

Attributes the reports give a finding (an endodontic treatment's quality, a canal's position...) are asked only where
the finding has one value; a mandibular canal described in several sentences is read as one, and not asked about if
they disagree.

Resolving the warnings (clinicians) opens more regions. Cases without a mask give no "no" about findings.

## A question record (JSONL)

```json
{"id": "F002-S1.1-0001", "case": "F002", "schema": "S1.1", "family": "F1", "operation": "verify", "tier": "T1",
 "hops": 1, "answer_type": "bool", "policy": "explicit",
 "question": "Is tooth 11 present?", "answer": "yes",
 "params": {"fdi": 11, "polarity": "present"},
 "program": ["select(:Tooth) filter(fdi=11) query(status)"], "op": "status == present",
 "sparql": ["SELECT DISTINCT ?x0 ?status WHERE { ... }"],
 "evidence": [{"node": "tooth11Segment", "class": "SegmentedStructure", "mask": true, "reports": [],
               "probable": false, "level": "A", "box": [178, 352, 195, 208, 383, 263]}],
 "levels": "A"}
```

Choice questions also have `options`; identify questions have the input `box` (voxel indices
`imin jmin kmin imax jmax kmax`). Evidence level: A from the mask, B two or more sources agree (also a report absence the mask confirms by not
showing the tooth), C one report, D a tooth absent only because the mask does not segment it (lower jaw).

## Not done yet

- Balancing across all cases (answer distributions, constant-answer patterns), train/test splits.
- Paraphrases of the question wording (now one frame per schema, in `generate.py`).
- Margins for comparisons (`MARGIN` in `generate.py`, provisional).
- Proposed schemas of 2026-10-29 (S13.7–S13.10, F14) wait for review; S13.9, S13.10 and S14.6 are not coded.
- Cases without a mask: "no" answers once the report parser records which jaws the scan includes.
- S10.3 and S12.1 (status *later*).
