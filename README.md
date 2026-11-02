# ToothFairy-Ontology

An ontology for dentistry, and the parsers that fill it.

Dental imaging data comes with annotations of many kinds: radiology reports,
segmentation masks, classification labels, landmarks. Each describes part of the
same mouth, in its own format. This project parses every annotation type and
merges the results into a single RDF graph per patient: a **mouth model** that
holds every finding, along with the annotation it came from.

## Scope

| Imaging source | Typical annotations |
|---|---|
| **CBCT** (cone-beam CT) | 3D segmentation masks, free-text radiology reports |
| **IOS** (intraoral scans) | per-tooth mesh segmentation, labels |
| **IOP** (intraoral periapical radiographs) | classification labels, bounding boxes, keypoints |

This project provides:

1. **The ontology** (`ontology/ontology.ttl`): OWL classes and properties for the
   mouth model, covering anatomy, teeth, findings, treatments and provenance.
2. **The shapes** (`ontology/shapes.ttl`): SHACL rules that a valid mouth model
   must satisfy, such as cardinalities, allowed FDI codes and required provenance.
3. **The parsers** (`parser/`): one per annotation type. Each turns raw
   annotations into RDF triples that use the ontology.
4. **The merge**: all triples for one patient are combined into one mouth graph,
   then validated against the shapes.

Out of scope: producing annotations (segmentation, report writing, training
models). This project only consumes them.

```
 CBCT masks   ─► mask parser   ─┐
 CBCT reports ─► report parser ─┤
 IOS labels   ─► IOS parser    ─┼─► merge ─► mouth graph (.ttl) ─► SHACL validation
 IOP labels   ─► IOP parser    ─┘                ▲                       ▲
                                         ontology.ttl              shapes.ttl
```

## The mouth model

- **Anatomy**: Patient → Mouth → Maxilla / Mandible → Teeth (with pulp and roots),
  plus surrounding structures: inferior alveolar and incisive canals, lingual
  canal, maxillary sinuses, pharynx, mandibular condyles.
- **Findings** attached to anatomical entities: missing tooth, filling, endodontic
  treatment, crown, bridge, implant, bone atrophy, osteolytic lesion, and so on.
- **Provenance** on every finding: the source file, the annotation type, and the
  annotator or report it came from.

Design principles:

- **FDI (ISO 3950) tooth numbering is the join key.** Both the segmentation labels
  and the reports already use it, so findings from different sources about the
  same tooth meet on the same node.
- **Findings do not depend on their source.** A "crown on 35" is the same class
  whether it comes from a mask or a report. Only its provenance differs.
- **The merge keeps every finding and never overwrites one.** When two
  annotators disagree, both statements stay, each with its own provenance.
  Reconciling them is a query, not a parsing step.
- **OWL describes and SHACL checks.** OWL reasons under the open-world
  assumption; the closed-world checks belong in SHACL ("every tooth has exactly
  one FDI code").

## Repository layout

```
ontology/
  ontology.ttl     OWL ontology (Turtle)
  shapes.ttl       SHACL shapes (Turtle)
parser/            one parser per annotation type (mask_parser.py: CBCT segmentation masks,
                   report_parser.py: radiology reports), merge.py to join their graphs per case
visualization/     tools to inspect the ontology and the mouth graphs
data/              input datasets (symlinks, not versioned)
  ToothFairy4/                CBCT volumes, segmentation masks and reports, one folder per case
```

## Data currently available

### ToothFairy4: CBCT, segmentation masks and reports

One folder per case (`data/ToothFairy4/<case>/`), 622 cases in four series (A, F, P, S):

- `cbct/volume.nii.gz`: the CBCT volume. All headers are LAS and anatomically correct on all three axes.
- `mask/mask.nii.gz`: the segmentation mask, for the 527 F, P and S cases (the 95 A cases have none).
  Same voxel grid as the volume. Labels are listed in `dataset.json`:
  - jaws (1–2), inferior alveolar canals (3–4), maxillary sinuses (5–6), pharynx (7)
  - bridge, crown and implant (8–10)
  - teeth (11–48): **the label value is the FDI number**
  - supernumerary tooth (60) and its pulp (160), only in S0048
  - incisive and lingual canals (103–105)
  - pulps (111–148): **the label value is FDI + 100**
- `reports_en/*.txt`, `reports_it/*.txt`: free-text radiology reports, in English and in the original
  Italian, 1000 in all. Most cases have 1 or 2 independent reports of the same scan. They often
  disagree, which is why provenance matters. They are organised by region (*Mandible*, *Maxilla*,
  *Mandibular condyles*) and cite teeth by FDI number.

`data/ToothFairy3` (nnU-Net layout) now holds the same F, P and S volumes and masks; the original
ToothFairy3 release had mirrored left/right label names and upside-down headers.

IOS and IOP sources will be added later.

## Tech stack

- **RDF 1.1** data model, **Turtle** serialization
- **OWL 2** for the ontology
- **SHACL** for validation
- **PROV-O** for provenance
- Python: `rdflib` to build graphs and `pySHACL` to validate them; `nibabel`, `numpy` and `scipy`
  to read the masks; `anthropic` to ask Claude

Install: `pip install -r requirements.txt`

Parse the ToothFairy4 segmentation masks into one mouth graph per case (`<case>.ttl`):

```bash
python parser/mask_parser.py data/ToothFairy4 data/ttl_segmentation_report
#   --limit 5   parse only the first 5 cases, for testing
#   a single case: python parser/mask_parser.py data/ToothFairy4/<case> data/ttl_segmentation_report
```

Each mask label becomes a segmented-structure finding about its anatomical structure, with bounding
box, centroid and volume. Each segmented lower tooth also gets a tooth-canal distance finding, about the tooth and
the alveolar canal on its side: the shortest distance between them in mm (`docs/geometric-findings.md`). Bridge, crown and implant labels are split into connected components and
tied to teeth by what they touch (see the docstring of `parser/mask_parser.py`). A restoration whose
tooth cannot be found is attached to its jawbone, reported on stderr and flagged by a SHACL warning.
An implant with a tooth segmented on top of it is tied to that tooth with a warning: a tooth cannot sit on an
implant, so that segment is really the implant's crown, mislabelled in the mask.
P-series scans often cut the maxilla off above the crowns, so the roots are not in the scan: there an upper crown
that caps no segmented tooth and sits on no implant is taken to sit on its tooth, present but not segmented, and a
bridge it belongs to is supported by that tooth (17 P cases, e.g. P322). The info "tooth not segmented" still
marks each such crown.
About 5 s per case; cases are independent, so a full run can be split across processes:
`ls -d data/ToothFairy4/*/mask | xargs -n1 dirname | xargs -P 24 -I{} python parser/mask_parser.py {} data/ttl_segmentation_report`
(527 cases in about 4 minutes).

Parse the English reports with Claude (`LLM_API_KEY` is an Anthropic API key, kept in the git-ignored `.env`:
`set -a; . ./.env; set +a` exports it; `LLM_MODEL` overrides the default model,
`claude-opus-5-5`, and `LLM_EFFORT` how much it thinks, default `medium`), then merge each case's mask and report graphs:

```bash
LLM_API_KEY=... python parser/split_reports.py data/ToothFairy4 data/report_findings         # step 1, once per case
LLM_API_KEY=... python parser/report_parser.py data/report_findings data/ttl_textual_report  # step 2; --limit N, or one <case>.json
LLM_API_KEY=... python parser/report_parser.py data/report_findings data/ttl_textual_report_free --free
python parser/merge.py data/ttl_report data/ttl_segmentation_report data/ttl_textual_report data/ttl_textual_report_free
# view with --cases data/ttl_report
```

The LLM reads the reports in two steps, answering JSON. Step 1 splits each report into its findings, one phrase per
object (a missing tooth, a crown, a bridge...), each with the report sentence it comes from, copied verbatim, and
writes them to `<case>.json`; a case split already is not split again. Step 2 types each finding on its own as a
tooth absence, a prosthetic device, an implant, a healing abutment, an orthodontic appliance, a filling, an endodontic
treatment, caries, a periapical lesion, a sinus pathology, a mandibular canal course, a mandibular condyle finding or
none of these, with its teeth or sides and the attributes the report gives it (an implant's or treatment's quality, a
severity, a lesion kind, a canal's position...; see `docs/report-findings.md`): rerun it alone when the ontology gains
finding types or attributes. A finding comes from the reports its sentence is found in; one whose
sentence is found nowhere is dropped with a warning on stderr, and step 1 warns about a report sentence it left out
or a finding naming a tooth its sentence does not, by number or range.
The same finding in several reports is one finding. No mask finding matches fillings, endodontic treatments, caries,
periapical lesions, sinus pathologies, mandibular canal courses or condyle findings: they are one finding per tooth or
side, merged on it and their attributes alone, and the merge leaves them out of the LLM grouping. `--free` types only these, and only the phrases that may name one (a third),
into a folder of their own: that is how they were added to `data/ttl_textual_report` without retyping the prostheses
and absences checked against the masks, so give both folders to the merge (a step 2 without `--free` types them
too: then leave the `--free` folder out). `LLM_SHOW=1` prints every prompt, a summary of the model's reasoning
and its answer. In the merged graph the
shapes compare the two sources: a tooth a report calls absent that the mask segments, a report crown or bridge no
mask crown or bridge meets.

View the ontology, the shapes and the parsed mouth graphs in 3D (three.js), served on localhost only:

```bash
python visualization/ontology_viz.py            # or: ... a.ttl b.ttl --port 8765 --cases data/ttl_segmentation_report
python visualization/ontology_viz.py --cases sonnet=data/ttl_report opus=data/ttl_report_opus  # two runs side by side
# open http://127.0.0.1:8765/  — the page reloads by itself when a .ttl file changes
```

- **Ontology** tab: every class, property, individual and shape as a node. Shape encodes the kind of term;
  arrowheads on `rdfs:domain`/`rdfs:range` links read domain → property → range.
- **Case** tab: one mouth graph from the cases folder (default `data/ttl_segmentation_report`; ‹ › or `[` `]` step
  through them, `?case=<name>` links to one). Given several cases folders (`--cases NAME=DIR ...`), a selector
  next to the case list shows the same case from another folder, `&set=<name>` in the link. The anatomical layout puts each segmented structure and
  restoration at its centroid, seen from the front, with its bounding box; teeth absent from the mask
  are faint, placed between their neighbours. Above it, an FDI dental chart: one badge per crown, bridge
  or implant on the tooth it is on, supported by or replaces; restorations tied to no tooth are listed
  under the chart. The case is validated against the shapes in the background (a few seconds): results
  show as haloes, amber chart cells, a *Validation (SHACL)* facet and in the right panel. All cases are
  also validated in the background when the server starts (~3 min for 527, redone when a file changes):
  the case list marks ⚠ warnings and ✖ violations. The header bar shows the image orientation from the
  header and the one the anatomy implies (red when they disagree). Arrows from the image origin, voxel
  (0, 0, 0), point along increasing i, j, k (red, green, blue); zoom out to see them.

Both tabs: left panel with layout, colour, labels, isolate-by-hops and facet filters (remembered in the
browser, per tab); right panel with the selected node's attributes and relations; a sortable table view.

All JavaScript is bundled locally in `visualization/web/vendor.js`, so no CDN or internet access is needed.

Validate a mouth graph:

```bash
pyshacl -s ontology/shapes.ttl -e ontology/ontology.ttl -i rdfs <case>.ttl
```

Warnings (e.g. a restoration that could not be tied to a tooth) count as failures unless
`--allow-warnings` is passed.

## Open decisions

- Namespace IRI for the ontology.
- Whether to align with existing vocabularies such as OHD (Oral Health and Disease
  Ontology), FMA or SNOMED CT, or stay self-contained.
- How to parse the reports: hand-written rules, an LLM, or both.
- Output granularity: one `.ttl` file per patient, or one graph for the whole dataset.
