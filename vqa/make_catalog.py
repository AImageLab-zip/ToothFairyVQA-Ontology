"""Builds vqa/catalog.xlsx: the question catalogue for review (families, schemas, parameters, derived facts, answer
types, decisions). It overwrites the workbook, review notes included: once the review has started, edit the
workbook instead and run this no more."""
import sys
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

OUT = sys.argv[1] if len(sys.argv) > 1 else "vqa/catalog.xlsx"  # run from the repository root
FONT = "Arial"
HEAD = PatternFill("solid", fgColor="1F3864")
EDIT = PatternFill("solid", fgColor="FFF2CC")  # cells the reviewer edits
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

wb = Workbook()


def sheet(title, headers, rows, widths, edit_cols=(), status_col=None, first=False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.append(headers)
    for r in rows:
        ws.append(list(r) + [""] * (len(headers) - len(r)))
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
        for cell in row:
            cell.font = Font(name=FONT, size=10, bold=cell.row == 1, color="FFFFFF" if cell.row == 1 else "000000")
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.border = BOX
            if cell.row == 1:
                cell.fill = HEAD
            elif headers[cell.column - 1] in edit_cols:
                cell.fill = EDIT
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    if status_col:
        col = get_column_letter(headers.index(status_col) + 1)
        dv = DataValidation(type="list", formula1='"proposed,accepted,changed,rejected,later"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{max(ws.max_row, 2) + 50}")
    return ws


# ---------------------------------------------------------------- Legend
legend = [
    ("What this is", "The catalogue of question families and schemas for generating VQA from the mouth graphs. One row "
     "of Schemas is a question schema: the generator expands it over every combination of its parameters (sheet "
     "Parameters) and every case, and keeps a question only when its answer is determined (principle below)."),
    ("Principle: three-valued facts", "Every atomic fact is TRUE (an explicit finding says so), FALSE (an explicit "
     "finding says the opposite) or UNKNOWN (nothing says). Tooth present = a SegmentedStructure about it; tooth absent "
     "= a ToothAbsence about it; neither = unknown, never false (rule D1). The program of a question is evaluated "
     "with these values (Kleene logic: 'A or B' is TRUE when A is TRUE even if B is unknown; a count or a list is "
     "determined only when every slot it covers is known). The question is generated only when the result is not "
     "unknown."),
    ("Negative policy (column)", "explicit: a 'no' comes from an explicit opposite finding (ToothAbsence vs "
     "SegmentedStructure). | closed-world: a 'no' / a count / a full list needs the source to be complete for that "
     "class and region, listed in Decisions D2 (empty by default, so these schemas give positive answers only). | "
     "positive: the answer is a value of an existing finding, never a negation. | contrastive: choose between two "
     "options, both read from findings. | exclusive: a 'no' follows from an explicit fact that rules the asked one "
     "out (a finding lies in one quadrant only, has one most specific class, a crown sits on an implant or on a "
     "natural tooth): the main source of 'no' answers besides tooth status."),
    ("Data now (column)", "mask: works on data/ttl_folder today. | merged: needs report findings (ToothAbsence...) "
     "as in the merged graphs. | future: needs findings or properties not yet in the ontology."),
    ("Axis A: operation", "verify (yes/no), query (one value from a closed vocabulary), choose (one of 2-3 options "
     "shown), count, compare, logical, locate (answer is a box), identify (a box is given, answer is a name), "
     "measure (a number), describe (free text: future, outside this framework for now)."),
    ("Axis C: tier", "T1 recognition (one fact) | T2 localisation (finding to place, or place to finding) | T3 "
     "measurement (geometry from the masks) | T4 relational / compositional (2+ hops, logic, sets, aggregation) | "
     "T5 clinical reasoning (a domain rule, e.g. free-end saddle) | T6 synthesis (free text describing several facts)."),
    ("Program notation", "select(C) nodes of class C (closure: subclasses included) | filter(k=v) by position "
     "(jaw, side, quadrant, fdi, toothType) | relate(p) follow property p (relate(p^-1) backwards) | status "
     "present/absent/unknown of tooth slots (D1) | unique fails unless one node | exist, count, query(attr), "
     "and/or/xor/nor, union/inter/diff, compare(op), box."),
    ("How to review", "Yellow cells are yours: Status (dropdown) and Reviewer notes. Everything else is the "
     "proposal. Example of a reviewed row: Status = changed, Reviewer notes = 'restrict to lower jaw until reports "
     "say what the scan includes'. Add a schema by copying a row and giving it a new Schema id."),
    ("Source of truth", "This workbook is the catalogue while it is being designed. Once accepted, a script converts "
     "the accepted rows to vqa/templates/*.yaml, which the generator reads. Text frames (wording) are added then."),
]
ws = sheet("Legend", ["Topic", "Explanation"], legend, [26, 120], first=True)

# ---------------------------------------------------------------- Families
families = [
    ("F1", "Tooth presence and absence", "?t a :Tooth ; :hasPosition/:fdiNumber ?fdi . status from ?s a :SegmentedStructure "
     "; :aboutStructure ?t (present) or ?a a :ToothAbsence ; :aboutStructure ?t (absent)", "Presence from masks, "
     "absence from reports only (D1). Lists and counts need a charted region (every slot known).", "mask (yes only), merged"),
    ("F2", "Tooth type", "derived vqa:toothType from the FDI digit, combined with F1 status", "Counts by type, "
     "third molars, identify the type of a boxed tooth. 'What type is tooth 36?' is knowledge only: excluded.", "mask, merged"),
    ("F3", "Pulp", "?p a :Pulp ; :hasPosition ?pos . ?t a :Tooth ; :hasPosition ?pos . ?s :aboutStructure ?p",
     "Localisation and measures only (box, centroid, pulp-to-tooth volume ratio). No visibility questions: the "
     "ontology does not model visibility.", "mask"),
    ("F4", "Other anatomical structures", "?x a ?C (AlveolarCanal, IncisiveCanal, LingualCanal, MaxillarySinus, "
     "Jawbone) ; :hasPosition [ :side ?s ; :jaw ?j ]", "Locate, identify, compare left and right.", "mask"),
    ("F5", "Restoration presence and type", "?r a ?C . ?C rdfs:subClassOf* :Restoration . ?r :aboutStructure ?t",
     "Class-parametric over the hierarchy: new classes from the reports produce questions with no new schema.", "mask, merged"),
    ("F6", "Restoration localisation", "?r a ?C ; ?role ?t . ?t :hasPosition [ :fdiNumber ?fdi ; :jaw ?j ; :side ?s ]",
     "Finding to place (which tooth, quadrant, jaw).", "mask, merged"),
    ("F7", "Counting", "aggregation over F1/F5 patterns", "Count of a class in a region; needs D2 completeness "
     "for findings, a charted region for teeth.", "mask, merged"),
    ("F8", "Roles and multi-hop relations", ":supportTooth, :replacesTooth, :aboutImplant, :aboutStructure",
     "Abutments, pontics, implant-borne crowns, replaced and unreplaced missing teeth.", "mask, merged"),
    ("F9", "Arch-level reasoning", "derived vqa:mesial, vqa:distal, vqa:antagonist, vqa:contralateral, "
     "vqa:edentulousSpan", "Neighbours, opposing teeth, gaps, free-end saddles.", "merged"),
    ("F10", "Geometry and measurement", ":volume, :centroid, :boundingBox, derived vqa:centroidRAS",
     "Comparisons with a margin; relative positions. Its own tier (T3) so it can be reported or dropped apart.", "mask"),
    ("F11", "Grounding", ":boundingBox of the evidence nodes", "Locate (answer a box) and identify (question "
     "carries a box). Every question also stores its evidence boxes.", "mask"),
    ("F12", "Free-text synthesis", "composition of elementary schemas", "Describe a region; the answer text is "
     "assembled from the answers of elementary schemas and scored fact by fact. Future, outside this framework.", "future"),
]
ws = sheet("Families", ["Family", "Name", "Ontology pattern (core)", "Scope and notes", "Data now", "Schemas",
                        "Status", "Reviewer notes"], families, [8, 26, 60, 60, 16, 9, 12, 40],
           edit_cols=("Status", "Reviewer notes"), status_col="Status")
for r in range(2, ws.max_row + 1):
    ws.cell(r, 6, f'=COUNTIF(Schemas!$B:$B,A{r})')
    ws.cell(r, 6).font = Font(name=FONT, size=10)

# ---------------------------------------------------------------- Schemas
S = []


def s(*row):
    S.append(row)


# id, family, operation, tier, hops, parameters, question (example frame), program, answer type, negative policy, data, notes
s("S1.1", "F1", "verify", "T1", 1, "fdi; polarity in {present, missing}", "Is tooth {fdi} {polarity}?",
  "select(Tooth) filter(fdi) status exist", "bool", "explicit", "mask (yes only), merged",
  "yes/no from SegmentedStructure vs ToothAbsence; unknown slots skipped; a slot with both is flagged by SHACL (D4).")
s("S1.2", "F1", "query", "T1", 1, "region; polarity", "Which teeth are {polarity} in the {region}?",
  "select(Tooth) filter(region) status filter(polarity) query(fdi)", "fdi_set", "explicit", "merged",
  "Only for a charted region (vqa:charted). Without it the list may miss teeth.")
s("S1.3", "F1", "count", "T1", 1, "region; polarity", "How many teeth are {polarity} in the {region}?",
  "select(Tooth) filter(region) status filter(polarity) count", "count", "explicit", "merged", "Charted region only.")
s("S1.4", "F1", "logical", "T4", 2, "fdi1, fdi2; op in Logical", "{op_frame(fdi1 present, fdi2 present)}",
  "op(status(fdi1)=present, status(fdi2)=present)", "bool", "explicit", "mask, merged",
  "Kleene logic: e.g. OR is yes when one is present even if the other is unknown. Pairs from the same region.")
s("S1.5", "F1", "compare", "T4", 2, "region1, region2; polarity", "Are more teeth {polarity} in the {region1} or in the "
  "{region2}?", "compare(count(S1.3, region1), count(S1.3, region2))", "choice", "explicit", "merged",
  "Answer region1 / region2 / same. Both regions charted.")
s("S1.6", "F1", "verify", "T1", 1, "jaw", "Is the {jaw} jaw edentulous?", "select(Tooth) filter(jaw) status "
  "all(absent)", "bool", "explicit", "mask (no only), merged", "'no' is determined by one segmented tooth; 'yes' needs "
  "every slot absent. Today 892 no, 0 yes: complete edentulism is read as probable absences (unknown, S2-1).")
s("S2.1", "F2", "count", "T4", 2, "region; toothType", "How many {toothType}s are present in the {region}?",
  "select(Tooth) filter(region, toothType) status filter(present) count", "count", "explicit", "merged",
  "Charted for those slots only.")
s("S2.2", "F2", "verify", "T1", 1, "region; toothType", "Are there any {toothType}s in the {region}?",
  "select(Tooth) filter(region, toothType) status exist(present)", "bool", "explicit", "mask (yes only), merged",
  "Third molars are the useful case.")
s("S2.3", "F2", "identify", "T2", 1, "box of a present tooth", "What type of tooth is in the box?",
  "box -> node -> query(toothType)", "class", "positive", "mask", "The box is the tooth's segment bbox.")
s("S3.1", "F3", "locate", "T2", 1, "fdi", "Locate the pulp of tooth {fdi}.", "select(Pulp) filter(fdi) unique box",
  "box", "positive", "mask", "")
s("S3.2", "F3", "identify", "T2", 1, "box of a pulp", "Which tooth does the pulp in the box belong to?",
  "box -> node -> relate(hasPosition) query(fdi)", "fdi", "positive", "mask", "")
s("S3.3", "F3", "compare", "T3", 2, "fdi1, fdi2", "Which tooth has the larger pulp relative to its size, {fdi1} or "
  "{fdi2}?", "compare(vqa:pulpToothRatio(fdi1), vqa:pulpToothRatio(fdi2), margin)", "choice", "positive", "mask",
  "Pulp-to-tooth volume ratio is an age marker in CBCT studies. Only with a clear margin. Optional.")
s("S4.1", "F4", "locate", "T2", 1, "structClass; side", "Locate the {side} {structClass}.",
  "select(structClass) filter(side) unique box", "box", "positive", "mask", "")
s("S4.2", "F4", "identify", "T2", 1, "box of a structure", "Which anatomical structure is in the box?",
  "box -> node -> query(class, side)", "class", "positive", "mask", "Vocabulary: structClass x side.")
s("S4.3", "F4", "compare", "T3", 2, "pairClass", "Which is larger, the left or the right {pairClass}?",
  "compare(volume(left), volume(right), margin)", "choice", "positive", "mask", "Sinuses only in 54 cases.")
s("S5.1", "F5", "verify", "T1", 1, "findingClass; region", "Is there any {findingClass} in the {region}?",
  "select(findingClass) filter(region) exist", "bool", "closed-world", "mask, merged",
  "'no' only if (source, findingClass, region) is complete in D2; otherwise yes-only.")
s("S5.2", "F5", "query", "T1", 1, "fdi; level", "What kind of {level} is at tooth {fdi}?",
  "select(Restoration) relate(aboutStructure) filter(fdi) unique query(class at level)", "class", "positive",
  "mask, merged", "level: a node of the hierarchy (Restoration, ProstheticDevice); answer its subclass on the path.")
s("S5.3", "F5", "choose", "T1", 1, "fdi; distractor class", "Is the restoration at tooth {fdi} a {cls1} or a {cls2}?",
  "S5.2 + distractor sibling", "choice", "contrastive", "mask, merged", "Distractor: a sibling class in the hierarchy.")
s("S5.4", "F5", "verify", "T1", 1, "fdi; role; class", "Is the restoration that {role} tooth {fdi} a {cls}?",
  "select(Restoration) relate(role) filter(fdi) unique query(class) == cls", "bool", "exclusive", "mask, merged",
  "yes for its class, no for a sibling class (one most specific class per finding). ~1.9k yes + 1.9k no.")
s("S6.1", "F6", "query", "T2", 2, "findingClass; region; role", "Which tooth does the {findingClass} in the {region} "
  "{role}?", "select(findingClass) filter(region) unique relate(role) query(fdi)", "fdi_set", "positive", "mask, merged",
  "The description must pick one finding (unique).")
s("S6.2", "F6", "query", "T2", 2, "findingClass; regionKind", "In which {regionKind} is the {findingClass}?",
  "select(findingClass) unique relate(aboutStructure) query(regionKind)", "choice", "positive", "mask, merged",
  "regionKind: jaw, quadrant, side.")
s("S6.3", "F6", "query", "T2", 2, "findingClass; region", "Which teeth have a {findingClass} in the {region}?",
  "select(findingClass) filter(region) relate(aboutStructure) query(fdi)", "fdi_set", "closed-world", "mask, merged",
  "A full list needs D2 completeness.")
s("S6.4", "F6", "verify", "T2", 2, "findingClass; fdi or description; quadrant", "Is the {findingClass} {description} in "
  "the {quadrant}?", "select(findingClass) unique relate(aboutStructure) query(quadrant) == quadrant", "bool",
  "exclusive", "mask, merged", "A finding about teeth of one quadrant: yes for it, no for the other three. "
  "~1.8k yes + 5.4k no before balancing.")
s("S7.1", "F7", "count", "T1", 1, "findingClass; region", "How many {findingClass}s are in the {region}?",
  "select(findingClass) filter(region) count", "count", "closed-world", "mask, merged",
  "Crown counts depend on how the parser splits fused crowns (decision).")
s("S8.1", "F8", "query", "T2", 2, "region", "Which teeth support the bridge in the {region}?",
  "select(Bridge) filter(region) unique relate(supportTooth) query(fdi)", "fdi_set", "positive", "mask, merged",
  "A finding's own roles are complete for that finding.")
s("S8.2", "F8", "count", "T2", 2, "region", "How many teeth does the bridge in the {region} replace?",
  "select(Bridge) filter(region) unique relate(replacesTooth) count", "count", "positive", "mask, merged", "Pontics.")
s("S8.3", "F8", "verify", "T5", 2, "region", "Is the bridge in the {region} a cantilever bridge?",
  "select(Bridge) filter(region) unique query(vqa:cantilever)", "bool", "positive", "mask, merged",
  "Derived: all pontics on one side of all abutments.")
s("S8.4", "F8", "choose", "T4", 2, "fdi", "Is the crown at {fdi} supported by an implant or by a natural tooth?",
  "select(Crown) filter(fdi) unique (relate(aboutImplant) ? implant : natural)", "choice", "contrastive", "mask, merged",
  "Both options are explicit: aboutImplant vs aboutStructure a Tooth.")
s("S8.4b", "F8", "verify", "T4", 2, "fdi", "Is the crown at tooth {fdi} supported by an implant?",
  "select(Crown) filter(fdi) unique exist(relate(aboutImplant))", "bool", "exclusive", "mask, merged",
  "no when the crown is on a present natural tooth. ~195 yes + 605 no.")
s("S8.5", "F8", "verify", "T4", 2, "fdi", "Does the implant replacing {fdi} carry a crown?",
  "select(Implant) relate(replacesTooth) filter(fdi) unique exist(relate(aboutImplant^-1))", "bool", "closed-world",
  "mask, merged", "'no' needs the mask complete for crowns (D2).")
s("S8.6", "F8", "query", "T4", 3, "region", "Which missing teeth in the {region} have been replaced, and by what?",
  "select(Tooth) filter(region) status filter(absent) relate(replacesTooth^-1) query(fdi, class)", "fdi_set",
  "positive", "merged", "Answer pairs (fdi, class); scored as a set.")
s("S8.7", "F8", "query", "T4", 3, "region", "Which missing teeth in the {region} have not been replaced?",
  "select(Tooth) filter(region) status filter(absent) diff(relate(replacesTooth^-1)) query(fdi)", "fdi_set",
  "closed-world", "merged", "Untreated gaps. Needs D2 completeness for restorations.")
s("S9.1", "F9", "verify", "T4", 2, "fdi; relation in Arch relations", "Is the {relation} of tooth {fdi} present?",
  "select(Tooth) filter(fdi) relate(relation) status exist(present)", "bool", "explicit", "mask (yes only), merged", "")
s("S9.2", "F9", "query", "T4", 2, "region", "Between which teeth is there an edentulous span in the {region}?",
  "select(vqa:EdentulousSpan) filter(region) query(bounds)", "fdi_set", "explicit", "merged",
  "Span bounded by present teeth or the arch end; charted region.")
s("S9.3", "F9", "verify", "T5", 3, "jaw; side", "Is there a free-end saddle on the {side} side of the {jaw} jaw?",
  "spans filter(jaw, side) exist(span reaching the arch end)", "bool", "explicit", "merged",
  "Domain rule; review with a dentist.")
s("S10.1", "F10", "compare", "T3", 2, "node pair of one class", "Which is larger, {A} or {B}?",
  "compare(volume(A), volume(B), margin)", "choice", "positive", "mask", "Margin e.g. 15%.")
s("S10.2", "F10", "verify", "T3", 2, "node pair; spatial relation", "Is {A} {spatialRel} {B}?",
  "compare(vqa:centroidRAS(A), vqa:centroidRAS(B), axis, margin)", "bool", "positive", "mask",
  "above/below, left/right (patient), anterior/posterior.")
s("S10.3", "F10", "verify", "T3", 2, "fdi", "Is the root of tooth {fdi} in contact with the inferior alveolar canal?",
  "needs a distance property", "bool", "positive", "future", "Clinically central for third molars; needs the parser.")
s("S11.1", "F11", "locate", "T2", 1, "any node with a box (description)", "Locate {description}.",
  "description -> unique node -> box", "box", "positive", "mask", "description from S4.1, S5, S6 phrases.")
s("S11.2", "F11", "identify", "T2", 1, "box of a node", "What is in the box?", "box -> node -> name",
  "class", "positive", "mask", "Name = class (+ FDI for teeth).")
s("S12.1", "F12", "describe", "T6", "n", "region", "Describe the dental status of the {region}.",
  "concatenate the answers of S1.2, S5.2, S8.1, S8.6 on the region", "free_text", "explicit", "future",
  "Answer assembled from elementary answers; scored per fact. Later, outside this framework.")

ws = sheet("Schemas", ["Schema id", "Family", "Operation (A)", "Tier (C)", "Hops", "Parameters", "Question (example frame)",
                       "Program", "Answer type", "Negative policy", "Data now", "Notes", "Status", "Reviewer notes"],
           S, [9, 7, 11, 8, 6, 28, 46, 52, 11, 13, 16, 50, 12, 40],
           edit_cols=("Status", "Reviewer notes"), status_col="Status")
for r in range(2, ws.max_row + 1):
    ws.cell(r, 13, "proposed")

# ---------------------------------------------------------------- Parameters
P = [
    ("region", "jaw", "upper | lower", "the upper jaw / the lower jaw", "Upper jaw: positive facts only until reports say what the scan includes."),
    ("region", "quadrant", "1 | 2 | 3 | 4", "the upper right / upper left / lower left / lower right quadrant", "FDI quadrant digit."),
    ("region", "side of a jaw", "jaw x {left, right}", "the left side of the lower jaw", "Patient's left and right."),
    ("region", "mouth", "all", "the mouth", ""),
    ("toothType", "incisor", "FDI digit 1-2", "incisor", "vqa:toothType"),
    ("toothType", "canine", "3", "canine", ""),
    ("toothType", "premolar", "4-5", "premolar", ""),
    ("toothType", "molar", "6-8", "molar", ""),
    ("toothType", "third molar", "8", "third molar", "Also a molar."),
    ("structClass", ":AlveolarCanal", "", "inferior alveolar canal", ""),
    ("structClass", ":IncisiveCanal", "", "incisive canal", ""),
    ("structClass", ":LingualCanal", "", "lingual canal", "midline"),
    ("structClass", ":MaxillarySinus", "", "maxillary sinus", "54 cases"),
    ("structClass", ":Jawbone", "", "maxilla / mandible", ""),
    ("pairClass", "left/right pairs", ":AlveolarCanal, :IncisiveCanal, :MaxillarySinus", "", ""),
    ("findingClass", ":Restoration", "level 1", "restoration", "Any class with at least one instance in the dataset is used; "
     "classes added by the reports join automatically."),
    ("findingClass", ":ProstheticDevice", "level 2", "prosthetic device", ""),
    ("findingClass", ":Crown", "level 3", "crown", ""),
    ("findingClass", ":Bridge", "level 3", "bridge", ""),
    ("findingClass", ":Implant", "level 2", "implant", ""),
    ("findingClass", ":PostAndCore", "level 3", "post and core", "no instances yet"),
    ("findingClass", ":RemovableProsthesis", "level 3", "removable prosthesis", "no instances yet"),
    ("findingClass", ":OrthodonticAppliance", "level 1", "orthodontic appliance", "no instances yet"),
    ("role", ":aboutStructure", "", "is on", "Inferred from every role (closure)."),
    ("role", ":supportTooth", "", "is supported by", ""),
    ("role", ":replacesTooth", "", "replaces", ""),
    ("role", ":aboutImplant", "Crown -> Implant", "sits on", ""),
    ("logical", "AND", "T if both T; F if either F; else unknown", "Are both {a} and {b} ...?", "Kleene"),
    ("logical", "OR", "T if either T; F if both F; else unknown", "Is {a} or {b} ...?", ""),
    ("logical", "XOR", "known only if both known", "Is exactly one of {a} and {b} ...?", ""),
    ("logical", "NOR", "T if both F; F if either T; else unknown", "Are neither {a} nor {b} ...?", ""),
    ("compare", "more / fewer / same", "on counts", "", ""),
    ("compare", "larger / smaller", "on volumes, with margin", "", "margin is a decision"),
    ("set", "union / intersection / difference", "on node sets", "", ""),
    ("arch relation", "mesial neighbour", "same quadrant digit-1; 11<->21, 31<->41", "the tooth mesial to {fdi}", "vqa:mesial"),
    ("arch relation", "distal neighbour", "same quadrant digit+1", "the tooth distal to {fdi}", "vqa:distal"),
    ("arch relation", "antagonist", "quadrants 1<->4, 2<->3, same digit", "the opposing tooth of {fdi}", "vqa:antagonist"),
    ("arch relation", "contralateral", "quadrants 1<->2, 3<->4, same digit", "the contralateral tooth of {fdi}", "vqa:contralateral"),
    ("spatial relation", "above / below", "centroid z in mm, margin", "", "needs vqa:centroidRAS"),
    ("spatial relation", "left of / right of", "patient x", "", ""),
    ("spatial relation", "anterior to / posterior to", "patient y", "", ""),
]
sheet("Parameters", ["List", "Value", "Definition", "Text in a question", "Notes"], P, [16, 30, 40, 42, 50])

# ---------------------------------------------------------------- Derived facts
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from derived import RULES  # the SPARQL rules exactly as implemented

SPARQL = {}
for rule, q in RULES:
    SPARQL[rule] = (SPARQL[rule] + "\n\n" if rule in SPARQL else "") + " ".join(q.split())
D = [
    ("DF1", "vqa:toothType", ":Tooth", "incisor | canine | premolar | molar", "d = fdi mod 10: 1-2 incisor, 3 canine, 4-5 premolar, 6-8 molar"),
    ("DF2", "vqa:thirdMolar", ":Tooth", "true", "d = 8"),
    ("DF3", "vqa:quadrant", ":Tooth", "1-4", "q = floor(fdi / 10)"),
    ("DF4", "vqa:status, vqa:statusNote", ":Tooth", "present | absent | unknown; note conflict | probable absence",
     "present if a :SegmentedStructure is about it; absent if a :ToothAbsence that is not probable is; unknown otherwise. "
     "Segment + absence = unknown with note 'conflict' (for a clinician, S2-2); only probable absences = unknown with note "
     "'probable absence' (S2-1)"),
    ("DF5", "vqa:mesial / vqa:distal", ":Tooth -> :Tooth", "a tooth slot", "mesial: same quadrant, digit - 1; across the midline "
     "11 and 21 (31 and 41) are each other's mesial neighbour (FDI convention, S2-4). distal: inverse within a quadrant only"),
    ("DF6", "vqa:antagonist", ":Tooth -> :Tooth", "a tooth slot", "quadrants 1<->4 and 2<->3, same digit (36 <-> 26)"),
    ("DF7", "vqa:contralateral", ":Tooth -> :Tooth", "a tooth slot", "quadrants 1<->2 and 3<->4, same digit (36 <-> 46)"),
    ("DF8", "vqa:Region (vqa:Quadrant, vqa:Jaw), vqa:inRegion, vqa:charted", "case:quadrant1-4, case:jawUpper, case:jawLower",
     "charted true | false", "one node per quadrant and per jaw (S2-3); charted when every slot of it is present or absent"),
    ("DF9", "vqa:EdentulousSpan", "case:span<from>_<to>", "vqa:inJaw, vqa:slot, vqa:fromSlot, vqa:toSlot, vqa:size, vqa:freeEnd",
     "a maximal run of consecutive absent slots in arch order (18..11 21..28 / 48..41 31..38) whose two ends are a present tooth "
     "or the end of the arch; freeEnd when it reaches the end. Needs no charted region: its ends are known."),
    ("DF10", "vqa:cantilever", ":Bridge", "true | false", "a bridge with supports and pontics in one jaw: true when every pontic "
     "lies on one side (in arch order) of every support"),
    ("DF11", "vqa:centroidRAS", "finding with :centroid", "\"x y z\" in mm, RAS+ (x right, y anterior, z superior)",
     "voxel centroid x spacing, axes signed by the acquisition's :orientationName. Relative positions only (image origin)"),
    ("DF12", "vqa:pulpToothRatio", ":Tooth", "decimal", "volume of the pulp segment / volume of the tooth segment, both segmented"),
]
D = [r + (SPARQL.get(r[0], "Python (see vqa/derived.py)"), "vqa/derived.py", "implemented") for r in D]
sheet("Derived facts", ["Id", "Predicate", "Subject", "Value", "Definition", "Rule (SPARQL CONSTRUCT as implemented)",
                        "Implemented in", "Status", "Reviewer notes"], D, [7, 24, 20, 28, 55, 80, 14, 13, 36],
      edit_cols=("Status", "Reviewer notes"), status_col="Status")

# ---------------------------------------------------------------- Answer types
A = [
    ("bool", "yes | no", "accuracy", "Balanced per schema and parameter group."),
    ("fdi", "integer 11-48", "accuracy", ""),
    ("fdi_set", "sorted list of FDI numbers (or of [fdi, class] pairs)", "set F1 + exact match", ""),
    ("class", "ontology class; text uses its rdfs:label", "accuracy; optional partial credit by hierarchy distance", ""),
    ("count", "integer", "exact match + mean absolute error", ""),
    ("choice", "one of the options shown in the question", "accuracy", ""),
    ("box", "voxel bbox [imin jmin kmin imax jmax kmax] + mm", "3D IoU", ""),
    ("number", "decimal with unit", "relative error", "Measurements (F10); optional."),
    ("free_text", "string", "per-fact recall/precision against the elementary answers it was built from", "Future (F12)."),
]
sheet("Answer types", ["Type", "Canonical form", "Metric", "Notes"], A, [12, 50, 55, 40])

# ---------------------------------------------------------------- Decisions
DEC = [
    ("D1", "Presence only from :SegmentedStructure, absence only from :ToothAbsence; otherwise unknown.", "accepted", "user, 2026-10-23"),
    ("D2", "'No' answers: explicit (tooth status), exclusive (one quadrant, one class, implant vs natural tooth) and "
     "contrastive schemas now; a completeness list (source kind, class, region), empty by default, added entry by entry "
     "after a dentist checks a sample. Estimated on 616 cases before balancing: S1.1 12k no, S6.4 5.4k no, S9.1 4.2k no, "
     "S5.4 1.9k no, S1.6 892 no, S8.4b 605 no.", "accepted", "user wants enough 'no' answers, 2026-10-26"),
    ("D3", "Every question records its sources and evidence level (A mask, B two or more reports, C one report).", "accepted", ""),
    ("D4", "Nodes with SHACL warnings or violations are not asked about; cases with violations are skipped.", "accepted", ""),
    ("D5", "RDFS closure before querying (vqa/closure.py).", "implemented", ""),
    ("D6", "Derived facts (sheet Derived facts) in a separate graph, vqa: namespace.", "implemented", "vqa/derived.py"),
    ("D7", "Answer types incl. number and free_text (sheet Answer types).", "accepted", ""),
    ("S2-1", "Probable absences (:probable true): unknown.", "accepted", "1224 of the 2912 report absences are probable. "
     "'Complete edentulism' is read as probable too, so no jaw is ever edentulous (S1.6 has no yes): ask the report "
     "parser to mark absences implied by a complete statement as not probable?"),
    ("S2-2", "Conflict slots (segment and absence): unknown, with vqa:statusNote 'conflict' to list them for a clinician.", "accepted", ""),
    ("S2-3", "Charted regions: quadrant and jaw.", "accepted", ""),
    ("S2-4", "Midline: 11 and 21 (31 and 41) are each other's mesial neighbour, FDI convention.", "accepted", ""),
    ("S2-5", "Geometry margins for comparisons.", "open", "depends on the reports too"),
    ("S2-6", "Derived facts stay in the generator (vqa:).", "accepted", ""),
]
sheet("Decisions", ["Id", "Decision", "State", "Notes"], DEC, [8, 100, 16, 40], edit_cols=("State", "Notes"))

wb.calculation.fullCalcOnLoad = True  # no LibreOffice here: Excel computes the COUNTIFs on open
wb.save(OUT)
print("wrote", OUT, "schemas:", len(S))
