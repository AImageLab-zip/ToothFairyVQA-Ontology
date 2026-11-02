#!/usr/bin/env python3
"""Local 3D viewer for the ontology (OWL), its SHACL shapes and the parsed mouth graphs.

    python visualization/ontology_viz.py                   # ontology.ttl + shapes.ttl, cases from data/ttl_segmentation_report
    python visualization/ontology_viz.py a.ttl b.ttl --port 8765 --cases DIR
    python visualization/ontology_viz.py --cases sonnet=data/ttl_report opus=data/ttl_report_opus  # a case from either

Serves web/ on http://127.0.0.1:<port>/ (localhost only; all JavaScript is in the
local web/vendor.js bundle). The page polls /api/version and reloads its data
when a TTL file changes, so edits show up while you type.

Ontology tab:

Every term the files describe becomes a node: classes, properties, individuals,
node shapes, and blank-node property shapes or restrictions. Terms that are only
referenced become "Undeclared" nodes (typos, other vocabularies). A triple between
two nodes becomes a link named by its predicate; everything else (literals, XSD
datatypes, RDF/RDFS/OWL/SHACL vocabulary) becomes an attribute of its subject.

Case tab: one mouth graph (<case>.ttl from the cases folder) laid out anatomically from the
segmentation centroids, and validated against the TTL files above. With several cases folders (the same cases
parsed by different runs, say), the page picks the folder too.
"""
import argparse
import json
import re
import threading
import time
from collections import defaultdict
from functools import lru_cache, partial
from multiprocessing import get_context
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from pyshacl import validate
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SH, XSD

ROOT = Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent / "web"
VOCAB = tuple(str(ns) for ns in (RDF, RDFS, OWL, SH, XSD))
KINDS = [  # rdf:type -> kind, first match wins
    (SH.NodeShape, "Node shape"), (SH.PropertyShape, "Property shape"), (OWL.Restriction, "Restriction"),
    (OWL.Class, "Class"), (RDFS.Class, "Class"), (OWL.ObjectProperty, "Object property"),
    (OWL.DatatypeProperty, "Datatype property"), (OWL.AnnotationProperty, "Annotation property"),
    (RDF.Property, "Property"), (OWL.NamedIndividual, "Individual"),
]
SCALE = 2.0  # view units per mm in the case view's anatomical layout
AXIS_MM = 30  # length of the i, j, k arrows drawn from the image origin in the case view
FLAG_WORKERS = 16  # processes validating every case in the background for the case list's markers (~3 min for 527)
AXES = {"L": 0, "R": 0, "A": 1, "P": 1, "I": 2, "S": 2}  # orientation code -> left-right, anterior-posterior, inferior-superior
UPPER_ARCH = [18, 17, 16, 15, 14, 13, 12, 11, 21, 22, 23, 24, 25, 26, 27, 28]
LOWER_ARCH = [48, 47, 46, 45, 44, 43, 42, 41, 31, 32, 33, 34, 35, 36, 37, 38]
TOOTH_LINKS = ("aboutStructure", "supportTooth", "replacesTooth")  # finding -> the teeth it is about


def ontology_json(paths):
    """{"sources", "nodes", "links"} for the 3D viewer, from the given Turtle files."""
    g, files = Graph(), defaultdict(set)
    for p in paths:
        part = Graph().parse(p, format="turtle")
        for prefix, ns in part.namespaces():
            g.bind(prefix, ns, override=True)
        g += part
        for s in part.subjects():
            files[s].add(p.name)

    vocab = lambda t: isinstance(t, URIRef) and str(t).startswith(VOCAB)
    is_list = lambda t: isinstance(t, BNode) and (t, RDF.first, None) in g
    key = lambda t: str(t) if isinstance(t, URIRef) else f"_:{t}"
    qname = lambda t: t.n3(g.namespace_manager)
    local = lambda t: str(t).split("#")[-1].rsplit("/", 1)[-1] or str(t)

    header = set(g.subjects(RDF.type, OWL.Ontology))
    described = {s for s in g.subjects() if not vocab(s) and not is_list(s) and s not in header
                 and (s, SH.prefix, None) not in g}  # sh:declare entries are not terms
    undeclared = {o for o in g.objects() if isinstance(o, URIRef) and not vocab(o) and o not in described | header}
    terms = described | undeclared

    def name(t):
        if isinstance(t, URIRef):
            return local(t)
        if is_list(t):  # sequence path
            return "/".join(name(i) for i in g.items(t))
        if (t, SH.path, None) in g:
            lo = g.value(t, SH.minCount) or g.value(t, SH.qualifiedMinCount)
            hi = g.value(t, SH.maxCount) or g.value(t, SH.qualifiedMaxCount)
            return f"{name(g.value(t, SH.path))} [{lo or 0}..{'*' if hi is None else hi}]"
        if (t, SH.inversePath, None) in g:
            return "^" + name(g.value(t, SH.inversePath))
        if (t, OWL.onProperty, None) in g:
            return f"{name(g.value(t, OWL.onProperty))} restriction"
        if (t, SH.select, None) in g:
            return "SPARQL constraint"
        if (t, SH["in"], None) in g:
            return f"in ({len(list(g.items(g.value(t, SH['in']))))})"
        return "[]"

    def text(t):
        if isinstance(t, Literal):
            return str(t)
        if is_list(t):
            return "(" + " ".join(text(i) for i in g.items(t)) + ")"
        return qname(t) if isinstance(t, URIRef) else name(t)

    def kind(t):
        if t in undeclared:
            return "Undeclared"
        types = set(g.objects(t, RDF.type))
        for cls, k in KINDS:
            if cls in types:
                return k
        if (t, SH.path, None) in g:
            return "Property shape"
        if (t, SH.select, None) in g:
            return "SPARQL constraint"
        if any(not vocab(c) for c in types):
            return "Individual"
        return "Class" if (t, RDFS.subClassOf, None) in g else "Other"

    kinds = {t: kind(t) for t in terms}

    def root(c):
        seen = set()
        while c not in seen:
            seen.add(c)
            parents = sorted(o for o in g.objects(c, RDFS.subClassOf) if o in terms)
            if not parents:
                break
            c = parents[0]
        return name(c)

    def branch(t, seen=()):
        """Root class of the part of the ontology a term belongs to."""
        k = kinds[t]
        if k in ("Class", "Undeclared"):
            return root(t)
        anchor = {
            "Individual": lambda: next((c for c in g.objects(t, RDF.type) if c in terms), None),
            "Node shape": lambda: g.value(t, SH.targetClass) or (t if (t, RDF.type, OWL.Class) in g else None),
            "Property shape": lambda: next(iter(g.subjects(SH.property, t)), None),
            "SPARQL constraint": lambda: next(iter(g.subjects(SH.sparql, t)), None),
            "Restriction": lambda: next(iter(g.subjects(RDFS.subClassOf, t)), None),
        }.get(k, lambda: g.value(t, RDFS.domain) or g.value(t, RDFS.range))()
        if anchor not in terms or anchor in seen:
            return "(none)"
        return root(anchor) if anchor == t else branch(anchor, (*seen, t))

    nodes, links = {}, []
    for t in terms:
        q = qname(t) if isinstance(t, URIRef) else name(t)
        nodes[t] = {
            "id": key(t), "name": name(t), "qname": q, "rlabel": str(g.value(t, RDFS.label) or name(t)),
            "kind": kinds[t], "branch": branch(t), "files": sorted(files[t]),
            "ns": q.split(":")[0] + ":" if isinstance(t, URIRef) and not q.startswith("<") else "(none)",
            "comment": " ".join(str(c) for c in g.objects(t, RDFS.comment)), "attrs": defaultdict(list),
        }

    def add(s, p, o):
        if o in terms:
            links.append({"source": key(s), "target": key(o), "pred": qname(p)})
        elif is_list(o) and all(i in terms for i in g.items(o)):
            for i in g.items(o):
                add(s, p, i)
        else:
            nodes[s]["attrs"][qname(p)].append(text(o))

    for s, p, o in g:
        if s in terms and p not in (RDFS.label, RDFS.comment):
            add(s, p, o)
    for n in nodes.values():
        n["attrs"] = {k: sorted(v) for k, v in sorted(n["attrs"].items())}
    return {"sources": [p.name for p in paths], "nodes": list(nodes.values()), "links": links}


def arch_positions(known):
    """{fdi: xyz} for every slot of an arch with two or more known teeth (one gives no spacing): the known ones,
    the others interpolated between their nearest known neighbours in arch order. ponytail: straight-line
    extrapolation past the last known tooth, arch curvature ignored there."""
    out = dict(known)
    for arch in (UPPER_ARCH, LOWER_ARCH):
        idx = [i for i, f in enumerate(arch) if f in known]
        for i, f in enumerate(arch):
            if f in known or len(idx) < 2:
                continue
            lo, hi = [j for j in idx if j < i], [j for j in idx if j > i]
            a, b = (lo[-1], hi[0]) if lo and hi else (idx[-2], idx[-1]) if lo else (idx[0], idx[1])
            pa, pb = known[arch[a]], known[arch[b]]
            out[f] = [round(x + (y - x) * (i - a) / (b - a), 2) for x, y in zip(pa, pb)]
    return out


def case_json(case):
    """{"case", "sources", "nodes", "links"} of one mouth graph. Every IRI that is not a class is a node,
    its rdf:type the kind; triples between nodes become links, literals attributes. Predicates are matched
    by local name (centroid, aboutStructure, ...), so the namespace does not matter.

    Geometry: a segmented structure finding hands its centroid, bounding box and volume to the structure it
    is about; a restoration keeps its own. "xyz" is in view units (x = patient left, y = up, z = anterior),
    with the axis directions taken from the anatomy because image headers are not reliable. A tooth slot
    that is not in the mask is placed along the arch and marked "est".

    "frame": the image origin (voxel 0, 0, 0) and the tips of the i, j, k axes towards increasing index, in
    view units, with the orientation code of the header ("orientation") and the one the anatomy implies
    ("anatomy", "?" for an axis it cannot tell). The two differ when the header is wrong."""
    g = Graph().parse(case, format="turtle")
    local = lambda t: str(t).split("#")[-1]
    floats = lambda lit: [float(v) for v in str(lit).split()]
    classes = set(g.objects(None, RDF.type))
    terms = sorted({t for t in (*g.subjects(), *g.objects()) if isinstance(t, URIRef) and t not in classes})
    P = {t: defaultdict(list) for t in terms}  # node -> local predicate name -> objects
    links = []
    for s, p, o in g:
        if s in P:
            P[s][local(p)].append(o)
            if o in P and p != RDF.type:
                links.append({"source": local(s), "target": local(o), "pred": local(p)})
    one = lambda t, p: P.get(t, {}).get(p, [None])[0]
    kinds = {t: local(one(t, "type") or "(untyped)") for t in terms}

    def fdis(t):  # FDI number of a tooth, pulp or tooth position, or of the teeth a finding is about
        pos = t if one(t, "fdiNumber") is not None else one(t, "hasPosition")
        if one(pos, "fdiNumber") is not None:
            return [int(one(pos, "fdiNumber"))]
        return sorted({f for p in TOOTH_LINKS for o in P[t].get(p, ()) for f in fdis(o)})

    meta = next((P[t] for t in terms if "spacing" in P[t]), {})
    spacing = floats(meta["spacing"][0]) if meta else [1.0] * 3
    code = str(meta.get("orientationName", ["LPS"])[0])
    axes = [AXES[c] for c in code]

    def mm(ijk):  # voxel indices -> mm, reordered as (left-right, anterior-posterior, inferior-superior)
        out = [0.0] * 3
        for k, a in enumerate(axes):
            out[a] = ijk[k] * spacing[k]
        return out

    geo = {}
    for t in terms:
        if one(t, "centroid") is not None:
            box = floats(one(t, "boundingBox"))
            target = one(t, "aboutStructure") if kinds[t] == "SegmentedStructure" else t
            geo[target] = {"c": mm(floats(one(t, "centroid"))), "lo": mm([v - .5 for v in box[:3]]),
                           "hi": mm([v + .5 for v in box[3:]]), "vol": float(one(t, "volume"))}

    def mean(ts, axis):
        vs = [geo[t]["c"][axis] for t in ts if t in geo]
        return sum(vs) / len(vs) if vs else None

    def sign(a, b, axis):  # +1 when group a lies further along the axis than group b, None when either is unknown
        ma, mb = mean(a, axis), mean(b, axis)
        return None if ma is None or mb is None else -1.0 if ma < mb else 1.0

    teeth = {t: fdis(t)[0] for t in terms if kinds[t] == "Tooth" and fdis(t)}
    quad = lambda *qs: [t for t, f in teeth.items() if f // 10 in qs]
    unit = lambda *us: [t for t, f in teeth.items() if f % 10 in us]
    jaw = lambda j: [t for t in terms if kinds[t] == "Jawbone" and str(one(one(t, "hasPosition"), "jaw")) == j]
    signs = [sign(quad(2, 3), quad(1, 4), 0),  # x: towards the patient's left
             sign(unit(1, 2, 3), unit(6, 7, 8), 1),  # z: anterior, towards the camera
             sign(quad(1, 2) + jaw("upper"), quad(3, 4) + jaw("lower"), 2)]  # y: up
    sx, sz, sy = (s or 1.0 for s in signs)
    centre = [mean(geo, a) or 0.0 for a in range(3)]

    def view(p):
        return [round(SCALE * s * (p[a] - centre[a]), 2) for s, a in ((sx, 0), (sy, 2), (sz, 1))]

    present = {f: view(geo[t]["c"]) for t, f in teeth.items() if t in geo}
    anchors = dict(present)  # an implant stands where its missing tooth was
    for t in terms:
        if kinds[t] == "Implant" and t in geo:
            for r in P[t].get("replacesTooth", ()):
                if r in teeth:
                    anchors.setdefault(teeth[r], view(geo[t]["c"]))
    slots = arch_positions(anchors)

    nodes = {}
    for t in terms:
        f = fdis(t)
        n = nodes[t] = {
            "id": local(t), "iri": str(t), "kind": kinds[t], "finding": "fromSource" in P[t], "fdi": f,
            "quad": sorted({f"Q{x // 10}" for x in f}) or ["(none)"], "name": str(f[0]) if kinds[t] == "Tooth" and f else re.sub(r"(\D)(\d+)$", r"\1 \2", local(t)),  # a tooth: its FDI number
            "attrs": {p: [str(o) for o in os] for p, os in sorted(P[t].items()) if p != "type" and all(isinstance(o, Literal) for o in os)},
        }
        if t in geo:
            a, b = view(geo[t]["lo"]), view(geo[t]["hi"])
            n.update(xyz=view(geo[t]["c"]), vol=geo[t]["vol"], box=[*map(min, a, b), *map(max, a, b)])
        elif kinds[t] in ("Tooth", "ToothPosition") and f and f[0] in slots:
            n.update(xyz=slots[f[0]], est=f[0] not in present)
    for t, n in nodes.items():  # findings are named after the teeth (or else the structures) they are about
        if n["finding"]:
            where = ",".join(map(str, n["fdi"])) or ", ".join(nodes[o]["name"] for o in P[t].get("aboutStructure", ()) if o in nodes)
            n["name"] = f"{'segment' if n['kind'] == 'SegmentedStructure' else n['kind']} {where}".strip()
    frame = {"orientation": code, "origin": view(mm([0, 0, 0])),
             "anatomy": "".join("?" if signs[a] is None else "LAS"[a] if signs[a] > 0 else "RPI"[a] for a in axes),
             "axes": [{"name": "ijk"[k], "end": view(mm([AXIS_MM / spacing[k] if j == k else 0 for j in range(3)]))} for k in range(3)]}
    return {"case": case.stem, "sources": [case.name], "nodes": list(nodes.values()), "links": links, "frame": frame}


def case_issues(paths, case):
    """{focus node IRI: [{"severity", "message", "path"}]}: SHACL results of a case graph, validated against
    the other TTL files as both shapes and ontology (RDFS inference, as in the README's pyshacl command)."""
    ref = Graph()
    for p in paths:
        ref.parse(p, format="turtle")
    report = validate(Graph().parse(case, format="turtle"), shacl_graph=ref, ont_graph=ref, inference="rdfs")[1]
    issues = defaultdict(list)
    for r in report.subjects(RDF.type, SH.ValidationResult):
        path = report.value(r, SH.resultPath)
        issues[str(report.value(r, SH.focusNode))].append({
            "severity": str(report.value(r, SH.resultSeverity)).split("#")[-1],  # Violation, Warning or Info
            "message": str(report.value(r, SH.resultMessage) or report.value(r, SH.sourceConstraintComponent)),
            "path": path.n3(ref.namespace_manager) if isinstance(path, URIRef) else "",
        })
    return issues


def worst(paths, case):
    """Worst SHACL severity of a case graph: Violation, Warning, Info, ok, or Error when it cannot be validated."""
    try:
        found = {i["severity"] for issues in case_issues(paths, case).values() for i in issues}
    except Exception:  # e.g. a Turtle syntax error: the case view shows it
        return "Error"
    return next((s for s in ("Violation", "Warning", "Info") if s in found), "ok")


def update_flags(paths, cases, flags, done, imap=map):
    """One round of flags = {case name: worst(...)} over the cases folder. done = {case file: stamp it was
    validated at}; a case is redone when it or one of the TTL files changes."""
    ref = tuple(p.stat().st_mtime_ns for p in paths)
    files = sorted(cases.glob("*.ttl"))
    todo = {p: (ref, p.stat().st_mtime_ns) for p in files}
    todo = {p: stamp for p, stamp in todo.items() if done.get(p) != stamp}
    for p, severity in zip(todo, imap(partial(worst, paths), todo)):  # in order, as they finish
        flags[p.stem], done[p] = severity, todo[p]
    for name in set(flags) - {p.stem for p in files}:
        del flags[name]


def watch_flags(paths, sets, flags):
    """Keeps flags = {cases folder name: its flags} up to date in worker processes (SHACL takes seconds per case),
    checking every 3 s."""
    done = {}
    with get_context("spawn").Pool(FLAG_WORKERS) as pool:  # daemonic workers: they die with the server
        while True:
            for name, cases in sets.items():
                try:
                    update_flags(paths, cases, flags.setdefault(name, {}), done, pool.imap)
                except OSError as e:  # a case deleted mid-round: redone on the next one
                    print(f"case flags: {e}", flush=True)
            time.sleep(3)


@lru_cache(maxsize=8)
def cached_json(paths, _stamp, what, case=None):
    """what: "ontology", "case" or "shacl" (slow, a few seconds: served apart so the case shows first)."""
    data = ontology_json(paths) if what == "ontology" else case_json(case) if what == "case" else case_issues(paths, case)
    return json.dumps(data).encode()


class Handler(SimpleHTTPRequestHandler):
    """Static files from web/, plus /api/ontology built from the TTL files, /api/sets naming the cases folders,
    /api/cases listing the mouth graphs in one (?set=<name>, the first without one), /api/case and /api/shacl for
    one of them (?case=<name>), /api/flags with the worst SHACL severity of each case validated so far, and
    /api/version (with or without ?case=) for the page's live reload."""

    def __init__(self, *args, ttl, sets=None, flags=None, **kwargs):  # sets: {name: cases folder}
        self.ttl, self.sets, self.flags = tuple(ttl), sets or {}, flags if flags is not None else {}
        super().__init__(*args, directory=WEB, **kwargs)

    def folder(self, query):
        """(name, cases folder) of ?set=, the first without one, (None, None) without folders; KeyError for an unknown one."""
        name = parse_qs(query).get("set", [""])[0] or next(iter(self.sets), None)
        if name is None:
            return None, None
        if name not in self.sets:
            raise KeyError(f"no cases folder {name!r}")
        return name, self.sets[name]

    def case_path(self, query):
        """The cases-folder file named by ?case=, None without one; KeyError for anything else."""
        name = parse_qs(query).get("case", [""])[0]
        if not name:
            return None
        cases = self.folder(query)[1]
        p = (cases / f"{name}.ttl").resolve() if cases else None
        if p is None or p.parent != cases.resolve() or not p.is_file():  # no paths out of the folder
            raise KeyError(f"no case {name!r}")
        return p

    def do_GET(self):
        url = urlparse(self.path)
        what = url.path.removeprefix("/api/")
        if what not in ("ontology", "case", "shacl", "version", "sets", "cases", "flags"):
            return super().do_GET()
        try:
            if what == "sets":
                status, body = 200, json.dumps(list(self.sets)).encode()
            elif what == "cases":
                cases = self.folder(url.query)[1]
                names = sorted(p.stem for p in cases.glob("*.ttl")) if cases and cases.is_dir() else []
                status, body = 200, json.dumps(names).encode()
            elif what == "flags":
                flags = self.flags.get(self.folder(url.query)[0], {})
                status, body = 200, json.dumps(dict(flags)).encode()  # a copy: the watcher thread writes it
            else:
                case = None if what == "ontology" else self.case_path(url.query)
                if case is None and what in ("case", "shacl"):
                    raise KeyError("no case given")
                stamp = tuple(p.stat().st_mtime_ns for p in (*self.ttl, *([case] if case else [])))
                status, body = 200, json.dumps(stamp).encode() if what == "version" else cached_json(self.ttl, stamp, what, case)
        except KeyError as e:
            status, body = 404, json.dumps({"error": e.args[0]}).encode()
        except Exception as e:  # e.g. a Turtle syntax error while editing: shown in the page's status line
            status, body = 500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code="-", size="-"):
        if not self.path.startswith(("/api/version", "/api/flags")):  # the page polls them every 1.5 s
            super().log_request(code, size)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ttl", nargs="*", type=Path, default=[ROOT / "ontology/ontology.ttl", ROOT / "ontology/shapes.ttl"])
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--cases", nargs="+", default=[str(ROOT / "data/ttl_segmentation_report")], metavar="[NAME=]DIR",
                    help="folders of mouth graphs (<case>.ttl) to pick from, named NAME or after the folder")
    a = ap.parse_args()
    sets = {n or Path(d).name: Path(d).resolve() for n, _, d in (c.rpartition("=") for c in a.cases)}
    ttl, sets, flags = tuple(p.resolve() for p in a.ttl), {n: d for n, d in sets.items() if d.is_dir()}, {}
    if sets:
        threading.Thread(target=watch_flags, args=(ttl, sets, flags), daemon=True).start()
    handler = partial(Handler, ttl=ttl, sets=sets, flags=flags)
    server = ThreadingHTTPServer(("127.0.0.1", a.port), handler)  # localhost only
    print(f"Serving {', '.join(f.name for f in a.ttl)} at http://127.0.0.1:{server.server_port}/  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
