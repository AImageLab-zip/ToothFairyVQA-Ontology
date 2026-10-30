#!/usr/bin/env python3
"""Parse ToothFairy4 CBCT segmentation masks into one mouth graph (Turtle) per case.

    python parser/mask_parser.py DATA OUT [--limit N]

DATA is the ToothFairy4 folder or one case folder in it. Each <case>/mask/mask.nii.gz is paired with
<case>/cbct/volume.nii.gz and written to OUT/<case>.ttl; cases without a mask (the A series) are left out.
Only the image header is read; voxel data comes from the mask. Labels follow
data/ToothFairy4/dataset.json. Design: docs/superpowers/specs/2026-10-16-mask-parser-design.md.

Restorations (bridge, crown, implant) share one label each, so each label is split into
connected components and every component is tied to teeth by the labels it touches. Neighbouring crowns
fuse into one component where they touch: eroding it breaks those contacts first, so a crown component
is split into as many crowns as it has cores over most erosion depths.
  implant  replaces the absent tooth slot nearest to it, estimated from the present teeth and the implants
           already placed (an implant next to a placed one is reached in a later round). A tooth sitting on
           an implant is its crown labelled as the tooth: the implant replaces that tooth, with a warning
  crown    sits on the implant it touches, else on every tooth whose surface it covers enough (crowns too
           broadly fused to split), else replaces the absent slot it stands in (a pontic labelled as a crown;
           in the upper jaw of the CUT_MAXILLA series it sits on the tooth of that slot instead, whose roots
           the scan leaves out), else sits on the tooth it touches most
  bridge   is supported by the teeth it touches and the teeth or implants under the crowns
           it touches, and replaces every absent slot between its outermost supports, plus the
           absent slot nearest to it (the pontic of a cantilever bridge)
A restoration whose tooth cannot be found is about its jawbone instead, with a warning on
stderr; shapes.ttl flags it too (:RestorationToothShape).
Each segmented lower tooth also gets its distance to the alveolar canal on its side, when that canal is segmented
(:ToothCanalDistance, docs/geometric-findings.md).
"""
import argparse
import sys
from collections import Counter
from decimal import Decimal
from itertools import product
from pathlib import Path

import nibabel as nib
import numpy as np
from rdflib import RDF, Graph, Literal, Namespace
from scipy import ndimage

TF = Namespace("https://ditto.ing.unimore.it/toothfairy/ontology#")
DATA = "https://ditto.ing.unimore.it/toothfairy/data/"  # instance namespace: an open decision (README)

# Calibrated on the ToothFairy3 masks, now the ToothFairy4 F/P/S masks (0.3 mm voxels); counts are voxels of the one-voxel shell around a component.
MIN_VOXELS = 100          # smaller restoration components are annotation specks (5-6 voxels seen)
MIN_IMPLANT_CONTACT = 50  # a crown touching an implant this much sits on it (160-390 seen)
MIN_COVER = 0.08          # a crown covering this share of a tooth's surface sits on it: capped teeth 10-25%, a
                          # neighbour or an opposing tooth it only touches under 5% (2026-10-21, 469 contacts)
MAX_GAP = 8               # a crown or bridge touching nothing looks this far for a tooth (gaps of 3-7 seen)
MAX_ON_MM = 3.0           # a tooth an implant touches, centred this close to it (R-A plane), sits on it (0.7 mm
                          # seen in F045, the only one; a neighbour touching an implant: 5.6 mm)
MAX_SLOT_MM = 9.0         # an implant or pontic this far from every expected absent slot (R-A plane) is unresolved:
                          # implants at 6-9 mm match the reports' positions (2026-10-21, 85 cases with implants)
CUT_MAXILLA = {"P"}       # series whose scans often cut the maxilla above the crowns: an upper crown capping no
                          # segmented tooth and on no implant sits on a tooth whose roots are out of the scan (P322)
SPLIT_DEPTHS = range(2, 9)  # 6-connected erosions tried to split fused crowns (0.6-2.4 mm): F047's front crowns
MIN_CORE = 500              # give 5 cores at every depth from 3 to 8; smaller cores are bumps of one crown
K26 = np.ones((3, 3, 3), bool)
K6 = ndimage.generate_binary_structure(3, 1)

TEETH = [q * 10 + d for q in (1, 2, 3, 4) for d in range(1, 9)]
WIDTH = {"upper": [8.5, 6.5, 7.5, 7.0, 6.5, 10.0, 9.0, 8.5],  # typical mesio-distal crown widths (mm), central incisor
         "lower": [5.0, 5.5, 7.0, 7.0, 7.0, 11.0, 10.5, 10.0]}  # to third molar: a molar slot is wider than a premolar one


def jaw_of(fdi):
    return "upper" if fdi // 10 in (1, 2) else "lower"


def side_of(fdi):
    return "right" if fdi // 10 in (1, 4) else "left"


def arch(fdi):
    """Position of the tooth's centre along the arch from the patient's right to left, in typical crown widths (mm):
    11 -> -4.25, 21 -> 4.25, 26 -> 41.75; 41 -> -2.5, 31 -> 2.5, 36 -> 37.0."""
    w = WIDTH[jaw_of(fdi)][:fdi % 10]
    return (sum(w) - w[-1] / 2) * (-1 if side_of(fdi) == "right" else 1)


# label -> (class, local name, side, jaw)
STRUCTURES = {
    1: (TF.Jawbone, "jawboneLower", None, "lower"),
    2: (TF.Jawbone, "jawboneUpper", None, "upper"),
    3: (TF.AlveolarCanal, "alveolarCanalLeft", "left", "lower"),
    4: (TF.AlveolarCanal, "alveolarCanalRight", "right", "lower"),
    5: (TF.MaxillarySinus, "maxillarySinusLeft", "left", "upper"),
    6: (TF.MaxillarySinus, "maxillarySinusRight", "right", "upper"),
    103: (TF.IncisiveCanal, "incisiveCanalLeft", "left", "lower"),
    104: (TF.IncisiveCanal, "incisiveCanalRight", "right", "lower"),
    105: (TF.LingualCanal, "lingualCanal", "midline", "lower"),
    "condyleLeft": (TF.MandibularCondyle, "mandibularCondyleLeft", "left", "lower"),  # no mask label: from reports only
    "condyleRight": (TF.MandibularCondyle, "mandibularCondyleRight", "right", "lower"),
    **{f: (TF.Tooth, f"tooth{f}", side_of(f), jaw_of(f)) for f in TEETH},
    **{f + 100: (TF.Pulp, f"pulp{f}", side_of(f), jaw_of(f)) for f in TEETH},
}
RESTORATIONS = {10: (TF.Implant, "implant"), 9: (TF.Crown, "crown"), 8: (TF.Bridge, "bridge")}  # resolved in this order
SKIPPED = {7}  # pharynx: no class in the ontology
TOOTH_LABELS = {*TEETH, *(f + 100 for f in TEETH)}  # a pulp counts for its tooth
SITS_ON = {9: TOOTH_LABELS | {10}, 8: TOOTH_LABELS | {9}}  # what a crown / bridge rests on


def add_structure(g, N, label):
    """Adds the structure of a mask label (STRUCTURES) to the patient N.patient of case namespace N, with its position.
    Other parsers use it too: node names are the join key when the graphs of a case are merged."""
    cls, name, side, jaw = STRUCTURES[label]
    s = N[name]
    tooth_like = cls in (TF.Tooth, TF.Pulp)
    pos = N[f"position{label % 100}"] if tooth_like else N[f"{name}Position"]  # a pulp shares its tooth's
    g.add((N.patient, TF.hasStructure, s))
    g.add((s, RDF.type, cls))
    g.add((s, TF.hasPosition, pos))
    if cls != TF.Pulp:
        g.add((pos, RDF.type, TF.ToothPosition if tooth_like else TF.JawPosition if cls == TF.Jawbone else TF.SidePosition))
        g.add((pos, TF.jaw, Literal(jaw)))
        if side:
            g.add((pos, TF.side, Literal(side)))
        if cls == TF.Tooth:
            g.add((pos, TF.fdiNumber, Literal(label)))
    return s


def expected_slots(teeth_xy, jaw):
    """{absent fdi: expected R-A location} for one jaw: interpolated between the nearest present
    teeth on either side along the arch, or extrapolated from the two nearest on one side."""
    present = sorted((arch(f), xy) for f, xy in teeth_xy.items() if jaw_of(f) == jaw)
    if len(present) < 2:
        return {}
    out = {}
    for f in TEETH:
        if jaw_of(f) != jaw or f in teeth_xy:
            continue
        p = arch(f)
        lo, hi = [t for t in present if t[0] < p], [t for t in present if t[0] > p]
        (pa, a), (pb, b) = (lo[-1], hi[0]) if lo and hi else (lo[-1], lo[-2]) if lo else (hi[0], hi[1])
        out[f] = a + (b - a) * (p - pa) / (pb - pa)  # ponytail: straight line between teeth, the arch curves
    return out


def place_in_slots(things, teeth_xy):
    """{key: fdi} for things standing where teeth are missing (implants, pontic crowns), things = {key: (jaw,
    R-A location)}: closest (thing, expected absent slot) pairs first, each slot once. A placed thing then
    stands in for its tooth and the slots are estimated again, which reaches a thing next to it that the
    present teeth alone place too far off; rounds until one places nothing."""
    slot_of = {}
    while True:
        anchors = {**teeth_xy, **{f: things[k][1] for k, f in slot_of.items()}}
        pairs = sorted((float(np.linalg.norm(xy - at)), k, f) for k, (jaw, at) in things.items() if k not in slot_of
                       for f, xy in expected_slots(anchors, jaw).items())
        placed = len(slot_of)
        for d, k, f in pairs:
            if d <= MAX_SLOT_MM and k not in slot_of and f not in slot_of.values():
                slot_of[k] = f
        if len(slot_of) == placed:
            return slot_of


def crown_parts(blob):
    """The crowns of a crown component (boolean crop): one per core left by the erosion depth whose number of
    cores persists over most SPLIT_DEPTHS that leave any (the shallowest such depth, for the biggest cores), each
    voxel going to its nearest core. A component that never splits into 2+ cores is one crown."""
    levels, er = [], blob
    for d in range(1, max(SPLIT_DEPTHS) + 1):
        er = ndimage.binary_erosion(er, K6)
        if d in SPLIT_DEPTHS:
            lab, n = ndimage.label(er, K26)
            sizes = np.bincount(lab.ravel(), minlength=n + 1)
            levels.append((lab, [k for k in range(1, n + 1) if sizes[k] >= MIN_CORE]))
    counts = [len(keep) for _, keep in levels if keep]  # thin crowns erode away before the deepest depths
    best = max(set(counts), key=lambda c: (counts.count(c), -c), default=0)
    if best < 2:
        return [blob]
    lab, keep = next(level for level in levels if len(level[1]) == best)
    cores = np.where(np.isin(lab, keep), lab, 0)
    nearest = cores[tuple(ndimage.distance_transform_edt(cores == 0, return_distances=False, return_indices=True))]
    return [blob & (nearest == k) for k in keep]


def split_crowns(comps):
    """Crown components relabelled one crown per part (crown_parts)."""
    out, n = np.zeros_like(comps), 0
    for i, sl in enumerate(ndimage.find_objects(comps), 1):
        if sl is None:
            continue
        blob = comps[sl] == i
        for part in crown_parts(blob) if blob.sum() >= MIN_VOXELS else [blob]:
            n += 1
            out[sl][part] = n
    return out


def parse(case_dir, warn=lambda msg: print(msg, file=sys.stderr)):
    """Mouth graph of one case folder."""
    case = case_dir.name
    mask, image = nib.load(case_dir / "mask/mask.nii.gz"), nib.load(case_dir / "cbct/volume.nii.gz")
    if mask.shape != image.shape or not np.allclose(mask.affine, image.affine, atol=1e-4):
        raise ValueError("image and mask differ in shape or affine")
    a = np.asarray(mask.dataobj)
    zooms = image.header.get_zooms()[:3]
    voxel_mm3 = float(np.prod(zooms))
    world = lambda ijk: nib.affines.apply_affine(mask.affine, ijk)  # RAS+ mm: right-left, anterior, superior

    N = Namespace(f"{DATA}{case}#")
    g = Graph()
    g.bind("", TF)
    g.bind("case", N)
    patient, cbct, meta, src = N.patient, N.cbct, N.metadata, N.mask
    rot = image.affine[:3, :3] / zooms  # direction cosines: the affine without spacing
    for t in [
        (patient, RDF.type, TF.Patient), (patient, TF.hasModality, cbct),
        (cbct, RDF.type, TF.CBCT), (cbct, TF.hasMetadata, meta),
        (meta, RDF.type, TF.Metadata),
        (meta, TF.spacing, Literal(" ".join(f"{z:g}" for z in zooms))),
        (meta, TF.orientationName, Literal("".join(nib.aff2axcodes(image.affine)))),
        (meta, TF.orientationMatrix, Literal(" ".join(f"{round(float(v), 6) + 0:g}" for v in rot.ravel()))),
        (src, RDF.type, TF.SegmentationMask), (src, TF.filename, Literal(f"{case}/mask/mask.nii.gz")), (src, TF.ofModality, cbct),
    ]:
        g.add(t)

    nodes = {}

    def structure(label):
        if label not in nodes:
            nodes[label] = add_structure(g, N, label)
        return nodes[label]

    def finding(node, cls, sub, sl, label):
        """Typed finding from the mask with the geometry of sub (a boolean crop at slices sl).
        Returns its centroid in world mm and the height range of its bounding box."""
        idx = np.nonzero(sub)
        lo = [int(i.min()) + s.start for i, s in zip(idx, sl)]
        hi = [int(i.max()) + s.start for i, s in zip(idx, sl)]
        c = [float(i.mean()) + s.start for i, s in zip(idx, sl)]
        for t in [
            (node, RDF.type, cls), (node, TF.fromSource, src),
            (node, TF.boundingBox, Literal(" ".join(map(str, lo + hi)))),
            (node, TF.centroid, Literal(" ".join(f"{v:.1f}" for v in c))),
            (node, TF.volume, Literal(Decimal(f"{len(idx[0]) * voxel_mm3:.3f}"))),
        ]:
            g.add(t)
        if cls != TF.SegmentedStructure:
            g.add((node, TF.segmentationLabel, Literal(label)))  # on structures it goes on the structure
        heights = world(np.array(list(product(*zip(lo, hi)))))[:, 2]  # bounding box corners
        return world(c), (heights.min(), heights.max())

    # every patient has 32 tooth slots, present or not, and both jaws
    for label in [*TEETH, 1, 2]:
        structure(label)

    counts = np.bincount(a.ravel(), minlength=256)
    objects = ndimage.find_objects(a)
    teeth_xy, heights = {}, {}
    for label in np.flatnonzero(counts[1:]) + 1:
        label = int(label)
        if label in SKIPPED or label in RESTORATIONS:
            continue
        if label not in STRUCTURES:
            warn(f"{case}: unknown label {label}, skipped")
            continue
        s = structure(label)
        g.add((s, TF.segmentationLabel, Literal(label)))
        f = N[f"{STRUCTURES[label][1]}Segment"]
        g.add((f, TF.aboutStructure, s))
        w, heights[label] = finding(f, TF.SegmentedStructure, a[objects[label - 1]] == label, objects[label - 1], label)
        if label in TEETH:
            teeth_xy[label] = w[:2]

    # each lower tooth's distance to the canal on its side: one distance transform of the canal over the box holding
    # it and those teeth, which holds the canal voxel nearest each tooth
    for canal, side in ((3, "left"), (4, "right")):
        teeth = [f for f in teeth_xy if jaw_of(f) == "lower" and side_of(f) == side]
        if not teeth or canal not in nodes:
            continue
        sls = [objects[v - 1] for v in (canal, *teeth, *(f + 100 for f in teeth)) if v <= len(objects) and objects[v - 1]]
        box = tuple(slice(min(s[d].start for s in sls), max(s[d].stop for s in sls)) for d in range(3))
        dist = ndimage.distance_transform_edt(a[box] != canal, sampling=zooms)
        for f in teeth:
            node = N[f"canalDistance{f}"]
            for t in [(node, RDF.type, TF.ToothCanalDistance), (node, TF.fromSource, src),
                      (node, TF.aboutStructure, nodes[f]), (node, TF.aboutStructure, nodes[canal]),
                      (node, TF.distance, Literal(Decimal(f"{dist[np.isin(a[box], (f, f + 100))].min():.2f}")))]:
                g.add(t)

    # occlusal plane: between the top of the lower teeth and the bottom of the upper ones, or at the one
    # jaw's teeth (not the jawbones: the mandible reaches up to the condyles)
    def level(jaw, end):
        ks = [f for f in TEETH if jaw_of(f) == jaw and f in heights]
        return [(max if end else min)(heights[k][end] for k in ks)] if ks else []
    levels = level("lower", 1) + level("upper", 0)
    occlusal = sum(levels) / len(levels) if levels else None

    # restorations: components, each with what the shell around it touches
    comps = {v: ndimage.label(a == v, K26, output=np.uint16)[0] for v in RESTORATIONS}
    comps[9] = split_crowns(comps[9])
    info = {}  # (label, component id) -> dict
    for v, (cls, kind) in RESTORATIONS.items():
        kept = 0
        for i, sl in enumerate(ndimage.find_objects(comps[v]), 1):
            sub = comps[v][sl] == i
            if sub.sum() < MIN_VOXELS:
                continue
            kept += 1
            node = N[f"{kind}{kept}"]
            w, _ = finding(node, cls, sub, sl, v)
            for gap in range(1, MAX_GAP + 1):  # widen the shell while a crown or bridge reaches nothing it can sit on
                pad = tuple(slice(max(s.start - gap, 0), s.stop + gap) for s in sl)
                sub = comps[v][pad] == i
                shell = ndimage.binary_dilation(sub, K26, iterations=gap) & ~sub
                touch = Counter(a[pad][shell].tolist())
                if gap == 1:
                    fused = Counter(comps[9][pad][shell].tolist())  # crowns in direct contact (its fused neighbours)
                    direct = touch
                if v == 10 or any(k in SITS_ON[v] for k in touch):
                    break
            info[v, i] = {
                "node": node, "xy": w[:2], "height": w[2],
                "teeth": Counter({f: touch[f] + touch[f + 100] for f in TEETH if touch[f] + touch[f + 100]}),  # pulp counts for its tooth
                "jaws": Counter(),
                "touch": {u: Counter(comps[u][pad][shell].tolist()) for u in (10, 9)},
                "fused": fused,
            }
            for k, n in (direct if v == 9 else touch).items():  # structures it touches vote for its jaw; a crown's only
                # those in direct contact: a wider shell reaches the opposing jaw's teeth, scanned in a closed bite
                if k in STRUCTURES:
                    info[v, i]["jaws"][STRUCTURES[k][3]] += n
    alive = lambda v, j: j and (v, j) in info  # component id 0 is background; small ones were dropped
    changed = True  # a crown touching only crowns (out of reach of teeth and bone) takes the jaw of those in direct
    while changed:  # contact, along the chain; not of crowns it only nears: the opposing jaw's, in a closed bite
        changed = False
        for (v, i), r in info.items():
            if v == 9 and not r["jaws"]:
                for j, n in r["fused"].items():
                    if alive(9, j) and info[9, j]["jaws"]:
                        r["jaws"][info[9, j]["jaws"].most_common(1)[0][0]] += n
                        changed = True

    def surface(f):
        """Voxels in the one-voxel shell around tooth f with its pulp: what a crown on it covers part of."""
        sls = [objects[v - 1] for v in (f, f + 100) if v <= len(objects) and objects[v - 1]]
        sl = tuple(slice(max(min(s[d].start for s in sls) - 1, 0), max(s[d].stop for s in sls) + 1) for d in range(3))
        tooth = np.isin(a[sl], (f, f + 100))
        return int((ndimage.binary_dilation(tooth, K26) & ~tooth).sum())

    def jaw_for(r):
        """Jaw of a restoration: from what it touches, else above or below the occlusal plane (a jaw
        with no segmented teeth or bone leaves its restorations touching nothing). None without teeth."""
        if r["jaws"]:
            return r["jaws"].most_common(1)[0][0]
        return None if occlusal is None else "upper" if r["height"] > occlusal else "lower"

    def fallback(r, what):
        jaw, name = jaw_for(r), r["node"].split("#")[1]
        if jaw is None:
            warn(f"{case}: {name} {what} and the mask has no teeth or jaw to place it, dropped")
            g.remove((r["node"], None, None))
            return
        warn(f"{case}: {name} {what}, about the {jaw} jawbone instead{'' if r['jaws'] else ' (jaw from its height)'}")
        g.add((r["node"], TF.aboutStructure, nodes[2 if jaw == "upper" else 1]))

    implants = [k for k in info if k[0] == 10]
    carried = {k: f for k in implants for f in info[k]["teeth"]  # a tooth on an implant: really its crown
               if f in teeth_xy and np.linalg.norm(teeth_xy[f] - info[k]["xy"]) <= MAX_ON_MM}
    for k, f in carried.items():
        warn(f"{case}: {info[k]['node'].split('#')[1]} carries tooth {f}, but a tooth cannot sit on an implant: "
             f"label {f} is probably the implant's crown")
    slot_of = carried | place_in_slots({k: (jaw, info[k]["xy"]) for k in implants if k not in carried and (jaw := jaw_for(info[k]))}, teeth_xy)
    for k in implants:
        if k in slot_of:
            g.add((info[k]["node"], TF.replacesTooth, nodes[slot_of[k]]))
        else:
            fallback(info[k], "replaces no tooth slot found near it")

    # crowns: on the implants they touch, else on the teeth they cap, else in the absent slot they stand in (a
    # pontic of a fused bridge, labelled as a crown), else on the tooth they touch most
    stands_for, loose = {}, {}  # crown id -> fdi numbers under it: its teeth, its implants' slots or its slot
    for (v, i), r in info.items():
        if v != 9:
            continue
        on = [j for j, n in r["touch"][10].items() if alive(10, j) and n >= MIN_IMPLANT_CONTACT]
        if on:
            for j in on:
                g.add((r["node"], TF.aboutImplant, info[10, j]["node"]))
            stands_for[i] = [slot_of[10, j] for j in on if (10, j) in slot_of]
            for f in stands_for[i]:
                g.add((r["node"], TF.replacesTooth, nodes[f]))
            if not stands_for[i]:
                fallback(r, "sits on an implant whose slot was not found")
            continue
        capped = [f for f, n in r["teeth"].items() if n >= MIN_COVER * surface(f)]
        if len({jaw_of(f) for f in capped}) > 1 and occlusal is not None:  # fused with the teeth it bites on
            r["jaw"] = "upper" if r["height"] > occlusal else "lower"
        else:
            r["jaw"] = jaw_for(r)
        if r["jaw"]:  # teeth of the other jaw are the ones it bites on
            capped = [f for f in capped if jaw_of(f) == r["jaw"]]
        if capped:
            stands_for[i] = capped
            for f in capped:
                g.add((r["node"], TF.aboutStructure, nodes[f]))
        elif r["jaw"]:
            loose[i] = (r["jaw"], r["xy"])
    hidden = {}  # fdi -> R-A location: teeth taken to be under crowns in a cut maxilla, present but not segmented
    for i, f in place_in_slots(loose, {**teeth_xy, **{f: info[k]["xy"] for k, f in slot_of.items()}}).items():
        stands_for[i] = [f]
        if case[0] in CUT_MAXILLA and jaw_of(f) == "upper":
            hidden[f] = info[9, i]["xy"]
            g.add((info[9, i]["node"], TF.aboutStructure, nodes[f]))
        else:
            g.add((info[9, i]["node"], TF.replacesTooth, nodes[f]))
    present = {**teeth_xy, **hidden}
    for (v, i), r in info.items():
        if v != 9 or i in stands_for:
            continue
        mine = Counter({f: n for f, n in r["teeth"].items() if jaw_of(f) == r["jaw"] or not r["jaw"]})
        if mine:
            stands_for[i] = [mine.most_common(1)[0][0]]
            g.add((r["node"], TF.aboutStructure, nodes[stands_for[i][0]]))
        else:
            fallback(r, "sits on no tooth")

    # bridges: supported by the teeth they touch and by what stands under the crowns they touch;
    # replace the absent slots between their outermost supports, and the absent slot nearest them
    for (v, i), r in info.items():
        if v != 8:
            continue
        weight = Counter(r["teeth"])  # a pontic touches only its supports (bonded wings: ~10 voxels)
        for j, n in r["touch"][9].items():
            if alive(9, j):
                for f in stands_for.get(j, []):
                    weight[f] += n
                if info[9, j]["jaws"]:  # a pontic often touches only crowns: theirs is its jaw
                    r["jaws"][info[9, j]["jaws"].most_common(1)[0][0]] += n
        jaw = max(("upper", "lower"), key=lambda j: sum(n for f, n in weight.items() if jaw_of(f) == j)) if weight else jaw_for(r)
        if jaw is None:
            fallback(r, "touches no tooth or crown")
            continue
        teeth = [f for f in weight if jaw_of(f) == jaw and f in present]
        ends = [arch(f) for f in weight if jaw_of(f) == jaw]
        slots = {f for f in TEETH if jaw_of(f) == jaw and f not in present and ends and min(ends) <= arch(f) <= max(ends)}
        near = min(((float(np.linalg.norm(xy - r["xy"])), f) for f, xy in expected_slots(present, jaw).items()), default=None)
        if near and near[0] <= MAX_SLOT_MM:
            slots.add(near[1])  # the slot under the pontic: also the pontic of a cantilever bridge
        for f in teeth:
            g.add((r["node"], TF.supportTooth, nodes[f]))
        for f in slots:
            g.add((r["node"], TF.replacesTooth, nodes[f]))
        if not teeth and not slots:
            fallback(r, "has no support or pontic slot found")
    return g


def cases(data):
    """Case folders with a mask, sorted: DATA itself if it is one."""
    if (data / "mask").is_dir():
        return [data]
    return sorted(m.parent.parent for m in data.glob("*/mask/mask.nii.gz"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data", type=Path, help="ToothFairy4 folder or one case folder")
    ap.add_argument("out", type=Path, help="output folder for <case>.ttl")
    ap.add_argument("--limit", type=int, help="parse only the first N cases, for testing")
    a = ap.parse_args(argv)
    if a.limit is not None and a.limit < 1:
        ap.error("--limit must be at least 1")
    dirs = cases(a.data)[:a.limit]
    if not dirs:
        ap.error(f"no <case>/mask/mask.nii.gz under {a.data}")
    a.out.mkdir(parents=True, exist_ok=True)
    skipped = 0
    for n, d in enumerate(dirs, 1):
        try:
            parse(d).serialize(a.out / f"{d.name}.ttl", format="turtle")
            print(f"[{n}/{len(dirs)}] {d.name}", flush=True)
        except Exception as e:  # one bad case must not stop the others
            skipped += 1
            print(f"{d.name}: skipped: {e}", file=sys.stderr)
    return 1 if skipped else 0


if __name__ == "__main__":
    sys.exit(main())
