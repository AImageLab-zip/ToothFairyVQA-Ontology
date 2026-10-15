#!/usr/bin/env python3
"""Local 3D viewer for the ontology (OWL) and its SHACL shapes.

    python visualization/ontology_viz.py                   # ontology.ttl + shapes.ttl
    python visualization/ontology_viz.py a.ttl b.ttl --port 8765

Serves web/ on http://127.0.0.1:<port>/ (localhost only; all JavaScript is in the
local web/vendor.js bundle). The page polls /api/version and reloads /api/ontology
when a TTL file changes, so edits show up while you type.

Every term the files describe becomes a node: classes, properties, individuals,
node shapes, and blank-node property shapes or restrictions. Terms that are only
referenced become "Undeclared" nodes (typos, other vocabularies). A triple between
two nodes becomes a link named by its predicate; everything else (literals, XSD
datatypes, RDF/RDFS/OWL/SHACL vocabulary) becomes an attribute of its subject.
"""
import argparse
import json
from collections import defaultdict
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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


@lru_cache(maxsize=4)
def cached_json(paths, _stamp):
    return json.dumps(ontology_json(paths)).encode()


class Handler(SimpleHTTPRequestHandler):
    """Static files from web/, plus /api/ontology and /api/version built from the TTL files."""

    def __init__(self, *args, ttl, **kwargs):
        self.ttl = tuple(ttl)
        super().__init__(*args, directory=WEB, **kwargs)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path not in ("/api/ontology", "/api/version"):
            return super().do_GET()
        try:
            stamp = tuple(p.stat().st_mtime_ns for p in self.ttl)
            status, body = 200, json.dumps(stamp).encode() if path == "/api/version" else cached_json(self.ttl, stamp)
        except Exception as e:  # e.g. a Turtle syntax error while editing: shown in the page's status line
            status, body = 500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code="-", size="-"):
        if not self.path.startswith("/api/version"):  # the page polls it every 1.5 s
            super().log_request(code, size)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ttl", nargs="*", type=Path, default=[ROOT / "ontology/ontology.ttl", ROOT / "ontology/shapes.ttl"])
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), partial(Handler, ttl=[p.resolve() for p in a.ttl]))  # localhost only
    print(f"Serving {', '.join(f.name for f in a.ttl)} at http://127.0.0.1:{server.server_port}/  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
