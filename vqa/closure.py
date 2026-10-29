#!/usr/bin/env python3
"""RDFS closure of a graph, recording why each inferred triple holds.

    python vqa/closure.py CASE.ttl [--ontology ONTOLOGY.ttl] [--explain NODE]

The closure is the graph plus every triple its RDFS meaning entails. It is computed with the six RDFS
entailment rules that carry meaning (W3C RDF 1.1 Semantics, section 9.2.1):

  rdfs2   x p y,  p rdfs:domain C              =>  x rdf:type C
  rdfs3   x p y,  p rdfs:range C               =>  y rdf:type C          (y not a literal)
  rdfs5   p rdfs:subPropertyOf q,  q ... r     =>  p rdfs:subPropertyOf r
  rdfs7   x p y,  p rdfs:subPropertyOf q       =>  x q y
  rdfs9   x rdf:type C,  C rdfs:subClassOf D   =>  x rdf:type D
  rdfs11  C rdfs:subClassOf D,  D ... E        =>  C rdfs:subClassOf E

The other rules (rdfs1, 4, 6, 8, 10, 12, 13) and the axiomatic triples only add bookkeeping that holds for any
graph, such as "x is an rdfs:Resource" or "C is a subclass of itself", so they are left out.

Semi-naive forward chaining: round 0 takes every triple of the graph as new. In each round, a rule fires only when
at least one of its two premises is a triple that is new in that round; the other premise may be any triple. The
conclusions not yet in the graph are added and are the new triples of the next round. A round that adds nothing ends
it. This always ends, since rules only recombine terms already in the graph.
"""
import argparse
from pathlib import Path

from rdflib import RDF, RDFS, Graph, Literal

ROOT = Path(__file__).resolve().parent.parent
TYPE, DOMAIN, RANGE, SUBCLASS, SUBPROP = RDF.type, RDFS.domain, RDFS.range, RDFS.subClassOf, RDFS.subPropertyOf


def consequences(g, t):
    """(rule, conclusion, premises) for every rule application in which triple t is one of the two premises."""
    s, p, o = t
    # t as the data premise "x p y" of rdfs2, rdfs3 and rdfs7 (any triple can be one)
    for c in g.objects(p, DOMAIN):
        yield "rdfs2", (s, TYPE, c), (t, (p, DOMAIN, c))
    if not isinstance(o, Literal):
        for c in g.objects(p, RANGE):
            yield "rdfs3", (o, TYPE, c), (t, (p, RANGE, c))
    for q in g.objects(p, SUBPROP):
        yield "rdfs7", (s, q, o), (t, (p, SUBPROP, q))
    # t as the schema premise
    if p == DOMAIN:
        for x, y in g.subject_objects(s):
            yield "rdfs2", (x, TYPE, o), ((x, s, y), t)
    elif p == RANGE:
        for x, y in g.subject_objects(s):
            if not isinstance(y, Literal):
                yield "rdfs3", (y, TYPE, o), ((x, s, y), t)
    elif p == SUBPROP:
        for x, y in g.subject_objects(s):
            yield "rdfs7", (x, o, y), ((x, s, y), t)
        for r in g.objects(o, SUBPROP):
            yield "rdfs5", (s, SUBPROP, r), (t, (o, SUBPROP, r))
        for a in g.subjects(SUBPROP, s):
            yield "rdfs5", (a, SUBPROP, o), ((a, SUBPROP, s), t)
    elif p == SUBCLASS:
        for x in g.subjects(TYPE, s):
            yield "rdfs9", (x, TYPE, o), ((x, TYPE, s), t)
        for e in g.objects(o, SUBCLASS):
            yield "rdfs11", (s, SUBCLASS, e), (t, (o, SUBCLASS, e))
        for a in g.subjects(SUBCLASS, s):
            yield "rdfs11", (a, SUBCLASS, o), ((a, SUBCLASS, s), t)
    if p == TYPE:
        for d in g.objects(o, SUBCLASS):
            yield "rdfs9", (s, TYPE, d), (t, (o, SUBCLASS, d))


def closure(g):
    """Adds the RDFS closure to graph g, in place. Returns {inferred triple: (rule, premises)}, with the first
    derivation found for each: following premises back through this dict ends at triples of the original graph."""
    why, new = {}, set(g)
    while new:
        found = {}
        for t in new:
            for rule, c, premises in consequences(g, t):
                if c not in found and c not in g:
                    found[c] = (rule, premises)
        for c in found:
            g.add(c)
        why.update(found)
        new = set(found)
    return why


def explain(t, why, g, depth=0):
    """Lines of the derivation tree of triple t: its rule, then each premise, indented, down to stated triples."""
    line = "  " * depth + " ".join(x.n3(g.namespace_manager) for x in t)
    if t not in why:
        return [line + "   (stated)"]
    rule, premises = why[t]
    return [line + f"   [{rule}]"] + [l for p in premises for l in explain(p, why, g, depth + 1)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("case", type=Path)
    ap.add_argument("--ontology", type=Path, default=ROOT / "ontology/ontology.ttl")
    ap.add_argument("--explain", metavar="NODE", help="local name of a node of the case, e.g. crown1: show why each "
                    "triple inferred about it holds")
    a = ap.parse_args()
    g = Graph().parse(a.ontology).parse(a.case)
    stated = len(g)
    why = closure(g)
    rules = sorted({r for r, _ in why.values()})
    print(f"{stated} stated + {len(why)} inferred triples:",
          ", ".join(f"{r} {sum(1 for x, _ in why.values() if x == r)}" for r in rules))
    if a.explain:
        for t in sorted(t for t in why if str(t[0]).endswith("#" + a.explain)):
            print("\n".join(explain(t, why, g)) + "\n")


if __name__ == "__main__":
    main()
