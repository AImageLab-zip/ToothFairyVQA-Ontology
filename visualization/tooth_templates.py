#!/usr/bin/env python3
"""Canonical tooth shapes for the clinical view (web/clinic.html), taken from one segmented patient.

    python visualization/tooth_templates.py          # F009: all 32 teeth and pulps segmented, no restorations
    python visualization/tooth_templates.py S0006

Every tooth of the case's mask (with its pulp, so the surface is solid) and every pulp becomes a marching-cubes
surface, welded and Taubin-smoothed (voxel steps go, cusps and edges stay), with smooth vertex normals, in the case view's anatomical frame (ontology_viz.case_json: x patient left, y up,
z anterior), in mm, written to web/teeth.json. The clinical view draws each patient with these teeth.
Each jaw is levelled and the bite closed (level()). Per tooth it also stores the centroid, the long axis (towards the biting edge), the mesial and buccal
directions, the apex, crown-root boundary and biting-edge positions along the axis, and each vertex's height
up the crown (0 at the boundary, 1 at the biting edge) for the dentin-to-enamel shading.
The jawbones and the mandibular canals come along as coarser surfaces ("structures"), drawn see-through.
Needs scikit-image, for this script only.
"""
import argparse
import base64
import json
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage, sparse
from skimage.measure import marching_cubes

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ontology_viz import AXIS_MM, LOWER_ARCH, ROOT, SCALE, UPPER_ARCH, case_json  # noqa: E402

SIGMA = 0.6  # voxels of Gaussian blur on the mask before the surface is taken: anti-aliasing only, cusps and fissures stay
TAUBIN = (20, .5, -.53)  # steps, shrink and inflate factors of the Taubin smoothing that removes the voxel steps
Q = 100  # vertices are stored as int16 in 1/Q mm
STRUCTURES = {"jawboneUpper": (2, "upper", 3), "jawboneLower": (1, "lower", 3),  # named as the graphs' nodes: (mask label,
              "alveolarCanalLeft": (3, "lower", 1), "alveolarCanalRight": (4, "lower", 1),  # jaw, voxels per vertex)
              "incisiveCanalLeft": (103, "lower", 1), "incisiveCanalRight": (104, "lower", 1), "lingualCanal": (105, "lower", 1)}
CROWN_SHARE = {"upper": [.45, .41, .37, .38, .38, .375, .37, .37],  # crown / tooth length, central incisor to third
               "lower": [.42, .40, .41, .38, .36, .35, .35, .39]}  # molar (textbook means): places the crown-root boundary


def surface(mask, sl, labels, to_mm, step=None):
    """(vertices in mm, triangles) of the smoothed surface of the given labels in the slice region, triangles wound
    counter-clockwise seen from outside. A tooth or pulp: its largest blob only. With step (a bone or canal, drawn
    see-through): every blob, at one vertex per step voxels."""
    sl = tuple(slice(max(s.start - 4, 0), s.stop + 4) for s in sl)
    blob, n = ndimage.label(np.isin(mask[sl], labels))
    if n > 1 and not step:  # stray voxels of the same label elsewhere
        blob = blob == 1 + np.argmax(ndimage.sum_labels(blob > 0, blob, range(1, n + 1)))
    v, f, _, _ = marching_cubes(ndimage.gaussian_filter((blob > 0).astype(np.float32), SIGMA * (step or 1)), .5,
                                step_size=step or 1)
    v, weld = np.unique(v.round(4), axis=0, return_inverse=True)  # one vertex per position: a true indexed mesh
    f = weld.ravel()[f]
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 2] != f[:, 0])]
    v = taubin(to_mm(v + [s.start for s in sl]), f)
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    if np.einsum("ij,ij->", a, np.cross(b, c)) < 0:  # negative enclosed volume: wound inside out
        f = f[:, ::-1]
    return v, f


def taubin(v, f):
    """Taubin smoothing: each step pulls every vertex towards the mean of its neighbours, then pushes it back out a
    little further, so the voxel steps go and the volume and the sharp features (cusps, edges) stay."""
    steps, shrink, inflate = TAUBIN
    e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    A = sparse.coo_matrix((np.ones(2 * len(e)), np.concatenate([e, e[:, ::-1]]).T), shape=(len(v), len(v))).tocsr()
    A.data[:] = 1
    A = sparse.diags(1 / A.sum(1).A1) @ A  # row i: the mean of vertex i's neighbours
    for _ in range(steps):
        for k in (shrink, inflate):
            v = v + k * (A @ v - v)
    return v


def normals(v, f):
    """Smooth unit normal of each vertex: the area-weighted mean of its triangles' normals."""
    face = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    n = np.zeros_like(v)
    for k in range(3):
        np.add.at(n, f[:, k], face)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)


def level(teeth):
    """Turns each jaw so its biting plane is level (y up) and its incisors face +z, keeping the two arches' offset
    front to back, then closes the bite: the posterior cusps of both jaws meet at y = 0 (scans are often taken with
    the mouth open or the head tilted). Moves the surfaces and centroids in teeth in place, and returns
    {"upper", "lower"}: the same move for other points of each jaw."""
    moves = {}
    mean = lambda fs: np.mean([teeth[f]["c"] for f in fs if f in teeth], axis=0)
    ahead = mean([11, 21, 31, 41]) - mean([16, 26, 36, 46])
    ahead /= np.linalg.norm(ahead)
    o = mean(teeth)
    for arch, tips in ((UPPER_ARCH, np.min), (LOWER_ARCH, np.max)):
        fs = [f for f in arch if f in teeth]
        C = np.array([teeth[f]["c"] for f in fs])
        up = np.linalg.svd(C - C.mean(0))[2][2]
        up *= np.sign(up[1])
        z = ahead - (ahead @ up) * up
        R = np.stack([np.cross(up, z / np.linalg.norm(z)), up, z / np.linalg.norm(z)])
        shift = np.array([0, 0, (C.mean(0) - o) @ ahead])
        move = lambda v, c=C.mean(0), R=R, shift=shift: (v - c) @ R.T + shift
        for f in fs:
            T = teeth[f]
            T["mesh"] = (move(T["mesh"][0]), T["mesh"][1])
            if "pulp" in T:
                T["pulp"] = (move(T["pulp"][0]), T["pulp"][1])
        bite = tips([tips(teeth[f]["mesh"][0][:, 1]) for f in fs if f % 10 >= 4])  # posterior cusp tips
        for f in fs:
            T = teeth[f]
            T["mesh"][0][:, 1] -= bite
            if "pulp" in T:
                T["pulp"][0][:, 1] -= bite
            T["c"] = T["mesh"][0].mean(0)
        moves["upper" if arch is UPPER_ARCH else "lower"] = lambda v, move=move, bite=bite: move(v) - [0, bite, 0]
    return moves


def pack(v, f, height=None):
    """The mesh for teeth.json, base64: "v" int16 positions in 1/Q mm, "n" int8 unit normals x 127, "f" triangle
    indices, and with height (0..1 per vertex) "h" uint8 x 255."""
    b64 = lambda a: base64.b64encode(a.tobytes()).decode()
    idx = f.astype("<u2" if len(v) < 65536 else "<u4")
    out = {"v": b64(np.round(v * Q).astype("<i2")), "n": b64(np.round(normals(v, f) * 127).astype("i1")),
           "f": b64(idx), "f32": idx.dtype.itemsize == 4}
    if height is not None:
        out["h"] = b64(np.round(height * 255).astype("u1"))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("case", nargs="?", default="F009")
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "web/teeth.json")
    a = ap.parse_args()
    img = nib.load(ROOT / "data/ToothFairy4" / a.case / "mask/mask.nii.gz")
    mask = np.asarray(img.dataobj).astype(np.int16)
    frame = case_json(ROOT / "data/ttl_report" / f"{a.case}.ttl")["frame"]  # the case view's frame, in view units
    o, spacing = np.array(frame["origin"]), img.header.get_zooms()[:3]
    M = np.stack([(np.array(ax["end"]) - o) * sp / AXIS_MM for ax, sp in zip(frame["axes"], spacing)], axis=1) / SCALE
    to_mm = lambda ijk: ijk @ M.T + o / SCALE

    regions = ndimage.find_objects(mask)
    region = lambda label: regions[label - 1] if label <= len(regions) else None
    teeth = {}
    for fdi in UPPER_ARCH + LOWER_ARCH:
        if region(fdi) is None:
            print(f"{a.case}: no tooth {fdi}", file=sys.stderr)
            continue
        v, f = surface(mask, region(fdi), [fdi, fdi + 100], to_mm)
        teeth[fdi] = {"mesh": (v, f), "c": v.mean(0)}
        if region(fdi + 100) is not None:
            teeth[fdi]["pulp"] = surface(mask, region(fdi + 100), [fdi + 100], to_mm)

    moves = level(teeth)
    out = {"case": a.case, "q": Q, "teeth": {}, "structures": {}}
    for name, (label, jaw, step) in STRUCTURES.items():  # they move with the teeth of their jaw
        if region(label) is not None:
            v, f = surface(mask, region(label), [label], to_mm, step)
            out["structures"][name] = {**pack(moves[jaw](v), f), "jaw": jaw}
    for jaw, arch in (("upper", UPPER_ARCH), ("lower", LOWER_ARCH)):
        centre = np.mean([teeth[f]["c"] for f in arch if f in teeth], axis=0)
        for fdi in arch:
            if fdi not in teeth:
                continue
            T, (v, f) = teeth[fdi], teeth[fdi]["mesh"]
            c, X = T["c"], v - T["c"]
            axis = np.linalg.eigh(X.T @ X)[1][:, -1]
            axis *= np.sign(axis[1]) * (1 if jaw == "lower" else -1)  # towards the biting edge
            t = X @ axis
            u = fdi % 10
            mesial_fdi = fdi - 1 if u > 1 else {11: 21, 21: 11, 31: 41, 41: 31}[fdi]
            m = (teeth[mesial_fdi]["c"] if mesial_fdi in teeth else centre) - c
            m -= (m @ axis) * axis
            m /= np.linalg.norm(m)
            b = np.cross(axis, m)
            b *= np.sign(b @ (c - centre)) or 1  # away from the middle of the arch
            cej = t.max() - (t.max() - t.min()) * CROWN_SHARE[jaw][u - 1]
            height = np.clip((t - cej) / (t.max() - cej), 0, 1)  # 0 at the crown-root boundary and below, 1 at the biting edge
            out["teeth"][fdi] = {**pack(v, f, height), "c": c.round(3).tolist(), "axis": axis.round(4).tolist(),
                                 "mesial": m.round(4).tolist(), "buccal": b.round(4).tolist(),
                                 "t": [round(float(t.min()), 3), round(float(cej), 3), round(float(t.max()), 3)]}
            if "pulp" in T:
                out["teeth"][fdi]["pulp"] = pack(*T["pulp"])
    a.out.write_text(json.dumps(out, separators=(",", ":")))
    nv = sum(len(T["mesh"][0]) for T in teeth.values())
    print(f"{a.case}: {len(out['teeth'])} teeth, {nv} tooth vertices -> {a.out} ({a.out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
