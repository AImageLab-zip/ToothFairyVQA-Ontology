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
parser/            one parser per annotation type (to be written)
visualization/     tools to inspect the ontology and the mouth graphs
data/              input datasets (symlinks, not versioned)
  ToothFairy3/                CBCT volumes + segmentation masks
  ToothFairy3_only_reports/   radiology reports for the same CBCTs
```

## Data currently available

### ToothFairy3: CBCT + segmentation masks

[ToothFairy3](https://ditto.ing.unimore.it/toothfairy3/), CC-BY-SA 4.0, nnU-Net layout.

- 532 volumes, `imagesTr/<case>_0000.nii.gz`, each with a mask in `labelsTr/<case>.nii.gz`.
- 77 classes, listed in `dataset.json`:
  - jaws (1–2), inferior alveolar canals (3–4), maxillary sinuses (5–6), pharynx (7)
  - bridge, crown and implant (8–10)
  - teeth (11–48): **the label value is the FDI number**
  - incisive and lingual canals (103–105)
  - pulps (111–148): **the label value is FDI + 100**

### ToothFairy3 reports: free-text radiology reports

- `reportsTr/<case>_<NNNN>.txt`: 893 reports covering 529 cases.
- `<NNNN>` numbers independent reports of the same scan. Most cases have 2 and a
  few have 3. They often disagree, which is why provenance matters.
- The reports are written in Italian and organised by region (*Mandibola*,
  *Mascellare superiore*, *Condili mandibolari*). Teeth are cited by FDI number:

  > Assenza di e.d. 46-47-48-38. Otturazioni a carico di e.d. 41-42-44-45-33.
  > Trattamento endodontico su e.d. 35 congruo, con corona protesica sovrastante.
  > Impianto endosseo in posizione 36.

IOS and IOP sources will be added later.

## Tech stack

- **RDF 1.1** data model, **Turtle** serialization
- **OWL 2** for the ontology
- **SHACL** for validation
- **PROV-O** for provenance
- Python: `rdflib` to build graphs and `pySHACL` to validate them

Install: `pip install -r requirements.txt`

View the ontology and shapes as a 3D graph (three.js), served on localhost only:

```bash
python visualization/ontology_viz.py            # or: ... a.ttl b.ttl --port 8765
# open http://127.0.0.1:8765/  — the page reloads by itself when a .ttl file changes
```

Left panel: layout, colour/size/labels, isolate-by-hops, and filters by kind, branch, file, namespace and
link predicate (remembered in the browser). Shape encodes the kind of term; arrowheads on
`rdfs:domain`/`rdfs:range` links read domain → property → range; the right panel shows the
selected term's attributes and relations; a sortable table view lists the visible terms.

All JavaScript is bundled locally in `visualization/web/vendor.js`, so no CDN or internet access is needed.

Validate a mouth graph:

```bash
pyshacl -s ontology/shapes.ttl -e ontology/ontology.ttl -i rdfs <case>.ttl
```

## Open decisions

- Namespace IRI for the ontology.
- Whether to align with existing vocabularies such as OHD (Oral Health and Disease
  Ontology), FMA or SNOMED CT, or stay self-contained.
- How to parse the reports: hand-written rules, an LLM, or both.
- Output granularity: one `.ttl` file per patient, or one graph for the whole dataset.
