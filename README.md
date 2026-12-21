<div align="center">

# ToothFairy-VQA: Ontology-Driven Visual Question Answering on 3D Maxillofacial CBCT

**Kevin Marchesini**\* · **Nicola Morelli**\* · **Costantino Grana** · **Federico Bolelli**†

University of Modena and Reggio Emilia, Italy

<sub>\* Equal contribution · † Corresponding author</sub>

[![Project page](https://img.shields.io/badge/Project-Page-blue)](https://ditto.ing.unimore.it/toothfairyvqa/)
[![Dataset](https://img.shields.io/badge/Dataset-ToothFairy--VQA-green)](https://ditto.ing.unimore.it/toothfairyvqa/)
[![Data license](https://img.shields.io/badge/Data-CC%20BY--NC--SA%204.0-lightgrey)](https://creativecommons.org/licenses/by-nc-sa/4.0/)

</div>

<img src="assets/teaser.png" align="right" width="420" alt="Example question-answer pairs on a CBCT scan">

**ToothFairy-VQA** is the first visual question answering dataset for 3D maxillofacial CBCT:
**140,147 question-answer pairs** on **622 scans** from ToothFairy4. Questions and answers are not written by hand.
We define a clinician-validated ontology, turn each scan's segmentation mask and radiology reports into a patient
knowledge graph, let clinicians resolve the inconsistencies between the two sources, and then query the graphs to
generate questions with verifiable answers. **ToothFairy-Bench** scores each answer type with its own metric and
free-text answers with a clinician-calibrated version of GREEN.

This repository contains the ontology, the parsers that build the patient graphs, the question-generation pipeline,
the reference scorer and the graph viewer.

## Highlights

- **Ontology and patient graphs.** 47 classes, 11 object properties, 33 attribute properties and 51 SHACL shapes
  (OWL 2 / RDF / Turtle). One graph per scan merges the segmentation mask and up to two radiology reports, and every
  finding keeps its source.
- **Clinician-reviewed annotations.** SHACL flagged 1,023 of 40,571 findings. Clinicians confirmed 662 annotation
  errors, which led to corrections in 222 segmentation masks and 194 reports.
- **80 question schemas, 97 templates, 16 families, 6 tiers.** The schemas cover recognition, localization,
  measurement, relational reasoning, clinical assessment and free-text synthesis. Answers come from SPARQL queries
  and three-valued (Kleene) logic, so the dataset never contains a question whose answer cannot be determined.
- **Debiased.** After balancing, a question-only oracle scores 39% instead of 80%.
- **Unseen wordings.** Each template has up to 9 wordings in three styles (clinical, plain, terse). Two wordings
  appear only in the test set (6,874 questions).

<p align="center"><img src="assets/patient_graphs.png" width="100%" alt="Patient graph generation and validation"></p>
<p align="center"><img src="assets/qa_generation.png" width="100%" alt="Question-answer generation"></p>

## Dataset

| | Train | Test | Total |
|---|---:|---:|---:|
| Scans | 498 | 124 | 622 |
| Questions | 112,543 | 27,604 | 140,147 |
| Structured | 105,256 | 25,624 | 130,880 |
| Free text | 7,287 | 1,980 | 9,267 |

Scans are split 80/20, stratified by scanner and institution. All questions about one scan belong to the same split.
There is no validation split: hold out part of the training scans. Both packages are available on the [project page](https://ditto.ing.unimore.it/toothfairyvqa/)

## Results

Fine-tuned 3D medical VLMs on the ToothFairy-VQA test set (ToothFairy-Bench). Accuracy, F1, IoU and GREEN in %;
MAE in teeth (count) and mm (distance).

| Model | Yes/No ↑ | FDI ↑ | Choice ↑ | Count ↓ | Dist. ↓ | FDI set ↑ | Span set ↑ | Choice set ↑ | Box IoU ↑ | GREEN ↑ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Med3DVLM | **80.0** | **86.6** | **82.4** | **0.47** | 1.57 | **65.5** | **60.7** | **54.9** | **32.6** | **39.6** |
| RadFM | 75.1 | 82.2 | 79.4 | 0.60 | 1.55 | 60.2 | 47.0 | 39.2 | 27.8 | 37.7 |
| M3D-LaMed | 78.7 | 81.0 | 41.1 | 0.49 | **1.52** | 64.1 | 56.1 | 46.6 | 29.4 | 38.9 |
| CT-CHAT | 73.4 | 75.8 | 79.6 | 0.69 | 1.55 | 57.4 | 48.8 | 39.2 | 23.6 | 36.7 |

The paper also reports zero-shot results, blind controls (zeroed volumes) and breakdowns by tier, family and
held-out wording.

## Citation

```bibtex
@article{marchesini2026toothfairy,
  title={ToothFairy-VQA: Ontology-Driven Visual Question Answering on 3D Maxillofacial CBCT},
  author={Marchesini, Kevin and Morelli, Nicola and Grana, Costantino and Bolelli, Federico},
  journal={arXiv preprint arXiv:2612.20110},
  year={2026}
}
```

## License

The ToothFairy-VQA annotations and the ToothFairy4 patient graphs are released under
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). The CBCT volumes, segmentation masks and
radiology reports belong to ToothFairy4 and are subject to its own terms.
