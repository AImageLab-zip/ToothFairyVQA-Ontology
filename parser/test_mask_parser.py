"""Run: python parser/test_mask_parser.py (or pytest)."""
import tempfile
from pathlib import Path

import nibabel as nib
import numpy as np
from pyshacl import validate
from rdflib import Graph, RDF

from mask_parser import TF, arch, main, parse, place_in_slots

ROOT = Path(__file__).resolve().parent.parent
SHAPES = Graph().parse(ROOT / "ontology/shapes.ttl")
ONTOLOGY = Graph().parse(ROOT / "ontology/ontology.ttl")
W = 12  # voxels per tooth slot along the (straight) synthetic arch


def x(fdi):
    """Voxel range of a tooth slot along x: slots touch, all W wide, 11/21 meet at x = 110."""
    c = 110 + round((fdi % 10 - 0.5) * (-1 if fdi // 10 in (1, 4) else 1) * W)
    return slice(c - W // 2, c + W // 2)


def synthetic_mask():
    """Lower jaw with teeth 33 34 36 37 44 45 47, pulp 36, crowns on 34 and 36 carrying a bridge
    pontic at 35, an implant at 46 with a crown that touches 45 and 47 more than the implant, a
    crown on bare bone where 41 is missing (it replaces 41), a cantilever pontic at 48 held by 47 alone, a
    crown of the unsegmented upper jaw touching nothing (jaw from its height) and a 5-voxel crown
    speck (noise)."""
    a = np.zeros((220, 24, 80), np.uint8)
    a[:, 2:22, 0:20] = 1                       # lower jawbone
    for f in (33, 34, 36, 37, 44, 45, 47):
        a[x(f), 4:20, 20:50] = f
    c36 = x(36).start + W // 2
    a[c36 - 1:c36 + 2, 10:14, 25:45] = 136     # pulp of 36
    for f in (34, 36):
        a[x(f), 4:20, 50:58] = 9               # abutment crowns
    a[x(35), 4:20, 50:58] = 8                  # pontic: touches only the crowns
    c46 = x(46).start + W // 2
    a[c46 - 4:c46 + 4, 8:16, 8:36] = 10        # implant at 46, in the bone
    a[x(46), 4:20, 36:48] = 9                  # crown on the implant, flush with 45 and 47
    a[100:120, 4:20, 20:28] = 9                # crown on bare bone between 44 and 33, nearest the slot of 41
    a[x(48), 4:20, 25:50] = 8                  # cantilever pontic, touching only 47
    a[x(14), 4:20, 66:74] = 9                  # upper crown, 16 voxels above 44
    a[0:5, 0, 79] = 9                          # noise
    return a


def write_case(folder, case, a, image=True, mask=True):
    """A ToothFairy4 case folder: <case>/cbct/volume.nii.gz and <case>/mask/mask.nii.gz."""
    affine = np.diag([0.3, 0.3, 0.3, 1.0])
    for sub, arr, ok in (("mask/mask", a, mask), ("cbct/volume", np.zeros(a.shape, np.int16), image)):
        if ok:
            (folder / case / sub).parent.mkdir(parents=True, exist_ok=True)
            nib.save(nib.Nifti1Image(arr, affine), folder / case / f"{sub}.nii.gz")


def test_mask_parser():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        data, out = tmp / "tf4", tmp / "ttl"
        mask = synthetic_mask()
        write_case(data, "case_A", mask)
        write_case(data, "case_B", mask)
        write_case(data, "case_C", mask, image=False)
        write_case(data, "case_D", mask, mask=False)  # an A-series case: no mask, left out

        assert main([str(data), str(out), "--limit", "1"]) == 0
        assert sorted(p.name for p in out.iterdir()) == ["case_A.ttl"]
        assert main([str(data), str(out)]) == 1  # case_C has no image: skipped
        assert sorted(p.name for p in out.iterdir()) == ["case_A.ttl", "case_B.ttl"]
        assert main([str(data / "case_B"), str(tmp / "one")]) == 0
        assert (tmp / "one" / "case_B.ttl").exists()

        g = Graph().parse(out / "case_A.ttl")
        ok, _, report = validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs", allow_warnings=True)
        assert ok, report
        assert not validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[0]  # the jawbone fallback warns

    N = lambda local: next(s for s in g.subjects() if str(s).endswith("#" + local))
    tooth = lambda f: N(f"tooth{f}")
    meta = N("metadata")
    assert str(g.value(N("mask"), TF.filename)) == "case_A/mask/mask.nii.gz"
    assert str(g.value(meta, TF.spacing)) == "0.3 0.3 0.3" and str(g.value(meta, TF.orientationName)) == "RAS"
    assert len(set(g.subjects(RDF.type, TF.Tooth))) == 32
    assert {int(v) for v in g.objects(None, TF.segmentationLabel)} == {1, 33, 34, 36, 37, 44, 45, 47, 136, 8, 9, 10}
    assert g.value(N("pulp36"), TF.hasPosition) == g.value(tooth(36), TF.hasPosition)

    crowns = set(g.subjects(RDF.type, TF.Crown))
    assert len(crowns) == 5  # the speck is dropped
    about = sorted(sorted(map(str, g.objects(c, TF.aboutStructure))) for c in crowns)
    assert about == sorted([[str(tooth(34))], [str(tooth(36))], [str(N("jawboneUpper"))], [], []])  # []: on the implant, in slot 41
    assert {tooth(41)} in [set(g.objects(c, TF.replacesTooth)) for c in crowns if not g.value(c, TF.aboutImplant)]

    (implant,) = g.subjects(RDF.type, TF.Implant)
    assert set(g.objects(implant, TF.replacesTooth)) == {tooth(46)}
    (on_implant,) = g.subjects(TF.aboutImplant, implant)
    assert set(g.objects(on_implant, TF.replacesTooth)) == {tooth(46)}  # not 45, which it touches more

    bridges = {frozenset(g.objects(b, TF.supportTooth)): set(g.objects(b, TF.replacesTooth)) for b in g.subjects(RDF.type, TF.Bridge)}
    assert bridges == {frozenset({tooth(34), tooth(36)}): {tooth(35)}, frozenset({tooth(47)}): {tooth(48)}}


def test_place_in_slots():
    """43 and 44 present 7 mm apart along x: slot 45 is expected at x = 14, the wider 46 at x = 23. A is 3 mm off
    slot 45; B is 10 mm off slot 46 (too far), but 3 mm off it once A stands in for 45; C is near nothing."""
    assert (arch(11), arch(31), arch(36)) == (-4.25, 2.5, 37.0)
    teeth = {43: np.array([0.0, 0]), 44: np.array([7.0, 0])}
    A, B, C = ("lower", np.array([15.0, -3])), ("lower", np.array([25.0, -10])), ("lower", np.array([100.0, 100]))
    assert place_in_slots({"A": A, "B": B, "C": C}, teeth) == {"A": 45, "B": 46}
    assert place_in_slots({"B": B}, teeth) == {}  # without A, B is too far from every slot


def test_tooth_on_implant():
    """Tooth 44 segmented on top of an implant (as in F045: the implant's crown, labelled as the tooth): the
    implant replaces 44, and both the parser and the shapes warn."""
    a = np.zeros((220, 24, 80), np.uint8)
    a[:, 2:22, 0:20] = 1                       # lower jawbone
    for f in (43, 44, 45):
        a[x(f), 4:20, 20:50] = f
    c = x(44).start + W // 2
    a[c - 3:c + 3, 8:16, 8:20] = 10            # implant in the bone, under 44
    with tempfile.TemporaryDirectory() as tmp:
        write_case(Path(tmp), "case", a)
        warnings = []
        g = parse(Path(tmp) / "case", warn=warnings.append)
    (implant,) = g.subjects(RDF.type, TF.Implant)
    assert [str(t).split("#")[1] for t in g.objects(implant, TF.replacesTooth)] == ["tooth44"]
    assert len(warnings) == 1 and "carries tooth 44" in warnings[0]
    ok, _, report = validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs", allow_warnings=True)
    assert ok and "tooth 44 is segmented on this implant" in report, report
    assert not validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[0]


def test_cut_maxilla():
    """Upper teeth 11, 12 and 17 segmented; crowns at 13 and 16 with no tooth under them (the scan cut off their
    roots), joined by a pontic over 14 and 15. In a P case the crowns sit on 13 and 16, which carry the bridge;
    in another series they are pontics standing in empty slots, and the bridge replaces 13 to 16."""
    a = np.zeros((220, 24, 80), np.uint8)
    for f in (11, 12, 17):
        a[x(f), 4:20, 40:70] = f                # upper teeth, crown end at the bottom
    a[74:85, 4:20, 40:48] = 9                  # crown at 13, a voxel clear of 12
    a[39:50, 4:20, 40:48] = 9                  # crown at 16, a voxel clear of 17
    a[50:74, 4:20, 40:48] = 8                  # pontic over 14 and 15, touching both crowns
    fdi = lambda g, s, p: sorted(int(str(t).split("#tooth")[1]) for t in g.objects(s, p))
    with tempfile.TemporaryDirectory() as tmp:
        for case in ("P900", "F900"):
            write_case(Path(tmp), case, a)
            g = parse(Path(tmp) / case, warn=lambda msg: None)
            crowns = sorted((fdi(g, c, TF.aboutStructure), fdi(g, c, TF.replacesTooth)) for c in g.subjects(RDF.type, TF.Crown))
            (bridge,) = g.subjects(RDF.type, TF.Bridge)
            if case == "P900":
                assert crowns == [([13], []), ([16], [])], crowns
                assert (fdi(g, bridge, TF.supportTooth), fdi(g, bridge, TF.replacesTooth)) == ([13, 16], [14, 15])
            else:
                assert crowns == [([], [13]), ([], [16])], crowns
                assert (fdi(g, bridge, TF.supportTooth), fdi(g, bridge, TF.replacesTooth)) == ([], [13, 14, 15, 16])


def test_fused_crowns():
    """One crown component capping 44 and 45 (splinted crowns), touching 43 at a contact point and pressed
    against 14 above it (the teeth are scanned closed): on 44 and 45 only."""
    a = np.zeros((220, 24, 80), np.uint8)
    a[:, 2:22, 0:20] = 1                       # lower jawbone
    c = {f: x(f).start + W // 2 for f in (43, 44, 45, 46)}
    a[c[45] - 5:c[44] + 5, 3:21, 35:58] = 9    # the crowns, fused, wrapping the top of 45 and 44
    a[c[44] - 4:c[44] + 4, 4:20, 58:75] = 14   # the upper tooth biting on them
    a[c[44] + 5:c[43] - 4, 10:12, 45:48] = 9   # contact point with 43
    for f in c:
        a[c[f] - 4:c[f] + 4, 4:20, 20:50] = f
    with tempfile.TemporaryDirectory() as tmp:
        write_case(Path(tmp), "case", a)
        g = parse(Path(tmp) / "case", warn=lambda m: None)
    (crown,) = g.subjects(RDF.type, TF.Crown)
    assert sorted(str(t).split("#")[1] for t in g.objects(crown, TF.aboutStructure)) == ["tooth44", "tooth45"]


def test_split_crowns():
    """Crowns on 44 and 46 and a pontic crown where 45 is missing, joined at contact points into one component:
    three crowns, on 44, in slot 45 and on 46. Teeth 6 mm wide, 9 mm apart: real crown size, so cores survive."""
    a = np.zeros((220, 24, 80), np.uint8)
    a[:, 2:22, 0:20] = 1                       # lower jawbone
    c = {43: 170, 44: 140, 45: 110, 46: 80, 47: 50}
    for f in (44, 46):
        a[c[f] - 12:c[f] + 12, 2:22, 40:62] = 9  # crowns wrapping the top of 44 and 46
    a[c[45] - 12:c[45] + 12, 2:22, 44:62] = 9  # the pontic crown, nothing under it
    for f in (44, 45):
        a[c[f + 1] + 12:c[f] - 12, 10:12, 55:57] = 9  # contact points
    for f in (43, 44, 46, 47):
        a[c[f] - 10:c[f] + 10, 4:20, 20:50] = f
    with tempfile.TemporaryDirectory() as tmp:
        write_case(Path(tmp), "case", a)
        g = parse(Path(tmp) / "case", warn=lambda m: None)
    links = sorted(str(t).split("#")[1] for c in g.subjects(RDF.type, TF.Crown) for t in g.objects(c, TF.aboutStructure | TF.replacesTooth))
    assert links == ["tooth44", "tooth45", "tooth46"], links


def test_crown_chain():
    """A crown on 44, then pontic crowns at 45 and 46 joined to it at contact points; 45 and 46 missing and no
    upper teeth. The crown at 46 reaches no tooth or bone and, with no upper teeth, sits above the only occlusal
    estimate: it takes its jaw from the crowns it touches, and its slot is found once 45 is placed. Upper crowns
    hovering just above it and above 43 (the opposing jaw, scanned closed) keep their own jaw: the upper jawbone,
    not 43, which only a wider shell reaches."""
    a = np.zeros((220, 24, 80), np.uint8)
    a[:, 2:22, 0:20] = 1                       # lower jawbone
    c = {43: 170, 44: 140, 45: 110, 46: 80}
    a[c[44] - 12:c[44] + 12, 2:22, 40:62] = 9  # crown wrapping the top of 44
    for f in (45, 46):
        a[c[f] - 12:c[f] + 12, 2:22, 44:62] = 9  # pontic crowns, nothing under them
    for f in (44, 45):
        a[c[f + 1] + 12:c[f] - 12, 10:12, 55:57] = 9  # contact points
    a[c[46] - 12:c[46] + 12, 2:22, 66:76] = 9  # upper crown, 4 voxels above the pontic at 46
    a[c[43] - 12:c[43] + 12, 2:22, 54:64] = 9  # upper crown, 4 voxels above 43
    for f in (43, 44):
        a[c[f] - 10:c[f] + 10, 4:20, 20:50] = f
    with tempfile.TemporaryDirectory() as tmp:
        write_case(Path(tmp), "case", a)
        g = parse(Path(tmp) / "case", warn=lambda m: None)
    links = sorted(str(t).split("#")[1] for c in g.subjects(RDF.type, TF.Crown) for t in g.objects(c, TF.aboutStructure | TF.replacesTooth))
    assert links == ["jawboneUpper", "jawboneUpper", "tooth44", "tooth45", "tooth46"], links


def test_canal_distance():
    """A lower tooth gets its distance to the canal on its side; one on a side without a canal and an upper one, none."""
    a = np.zeros((220, 24, 80), np.uint8)
    for f in (34, 36, 44):
        a[x(f), 4:20, 20:50] = f
    a[x(26), 4:20, 55:75] = 26
    a[x(36), 10:14, 10:12] = 3  # left canal, 9 voxels (2.7 mm) under 36
    with tempfile.TemporaryDirectory() as tmp:
        write_case(Path(tmp), "case", a)
        g = parse(Path(tmp) / "case", warn=lambda m: None)
    local = lambda n: str(n).split("#")[1]
    got = {tuple(sorted(map(local, g.objects(d, TF.aboutStructure)))): str(g.value(d, TF.distance))
           for d in g.subjects(RDF.type, TF.ToothCanalDistance)}
    assert got == {("alveolarCanalLeft", "tooth36"): "2.70", ("alveolarCanalLeft", "tooth34"): "4.74"}, got  # 34: 13 by 9 voxels
    assert validate(g, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[0]


if __name__ == "__main__":
    test_canal_distance()
    test_place_in_slots()
    test_crown_chain()
    test_split_crowns()
    test_fused_crowns()
    test_cut_maxilla()
    test_tooth_on_implant()
    test_mask_parser()
    print("ok")
