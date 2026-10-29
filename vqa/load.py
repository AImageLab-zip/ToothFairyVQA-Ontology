#!/usr/bin/env python3
"""Step 1 of question generation: load one mouth graph, ready to be queried.

    python vqa/load.py CASE.ttl [CASE2.ttl ...] [--ontology ONTOLOGY.ttl] [--shapes SHAPES.ttl] [--no-shacl]

load_case() returns a Case:
  graph   the case, the ontology and their RDFS closure (vqa/closure.py): templates query this, so a crown is
          also found as a :Restoration and a :Finding, and a :supportTooth link also as :aboutStructure (rule D5)
  why     {inferred triple: (rule, premises)}, to explain an answer
  issues  {node: [SHACL results]}, from the viewer's validation (visualization/ontology_viz.case_issues):
          a node with a warning or violation is not asked about (rule D4)
  provenance(finding)  where a finding comes from (rule D3)
The case file is never changed: inferred triples live only in memory.
"""
import argparse
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace

from closure import closure

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "visualization"))
from ontology_viz import case_issues  # noqa: E402  (the viewer's SHACL validation, reused as is)

TF = Namespace("https://ditto.ing.unimore.it/toothfairy/ontology#")
ONTOLOGY, SHAPES = ROOT / "ontology/ontology.ttl", ROOT / "ontology/shapes.ttl"
PREFIXES = {"": TF, "rdf": RDF, "rdfs": RDFS, "xsd": XSD}


@dataclass
class Case:
    name: str
    graph: Graph
    why: dict
    issues: dict = field(default_factory=dict)
    shacl: bool = False  # whether issues were computed

    def query(self, sparql, **bindings):
        """Rows of a SPARQL query on the closed graph; ":" is the ontology prefix. Keyword arguments bind
        variables, e.g. query("SELECT ?t WHERE { ?t :hasPosition/:fdiNumber ?fdi }", fdi=Literal(36))."""
        return list(self.graph.query(sparql, initNs=PREFIXES, initBindings=bindings))

    def most_specific(self, node):
        """Ontology classes of node that no other class of node specialises, e.g. {:Crown} for a crown that the
        closure also typed :ProstheticDevice, :Restoration and :Finding."""
        g = self.graph
        cls = {c for c in g.objects(node, RDF.type) if c.startswith(TF)}
        return {c for c in cls if not any(d != c and (d, RDFS.subClassOf, c) in g for d in cls)}

    def severities(self, node):
        """SHACL severities (Violation, Warning, Info) reported on node."""
        return {i["severity"] for i in self.issues.get(str(node), [])}

    def flagged(self, node):
        """True when SHACL reports a warning or violation on node (rule D4: it is not asked about)."""
        return bool(self.severities(node) & {"Violation", "Warning"})

    def violations(self):
        """Nodes with a SHACL violation. A case with any is left out of question generation (rule D4)."""
        return sorted(n for n, issues in self.issues.items() if any(i["severity"] == "Violation" for i in issues))

    def provenance(self, finding):
        """Where a finding comes from (rule D3): {"mask": bool, "reports": [file names], "probable": bool,
        "level": "A" (from a mask) | "B" (two or more sources agree) | "C" (one report) | None (no source)}.
        A finding that the merge made from a mask finding and report findings has the mask and the reports. A tooth
        absence never has level A: the merge gives the mask as a source of a report absence where the mask does not
        show the tooth (parser/merge.py), which confirms the report but is not an annotation of the absence: B."""
        g = self.graph
        mask = any((s, RDF.type, TF.SegmentationMask) in g for s in g.objects(finding, TF.fromSource))
        reports = sorted(str(g.value(s, TF.filename) or s.split("#")[-1])
                         for s in g.objects(finding, TF.fromSource) if (s, RDF.type, TF.TextReport) in g)
        if (finding, RDF.type, TF.ToothAbsence) in g:
            level = "B" if len(reports) + mask > 1 else "C" if reports else None
        else:
            level = "A" if mask else "B" if len(reports) > 1 else "C" if reports else None
        return {"mask": mask, "reports": reports, "probable": (finding, TF.probable, Literal(True)) in g,
                "level": level}


def load_case(paths, ontology=ONTOLOGY, shapes=SHAPES, shacl=True):
    """Case of the mouth graph at paths: one file, or several graphs of the same case (e.g. the mask parser's and
    the report parser's), which meet on the nodes the parsers name alike. shacl=False skips validation (a few
    seconds per case)."""
    paths = [Path(p) for p in ([paths] if isinstance(paths, (str, Path)) else paths)]
    g = Graph().parse(ontology)
    case = Graph()
    for p in paths:
        case.parse(p)
    g += case
    g.namespace_manager.bind("", TF, replace=True)
    why = closure(g)
    issues = {}
    if shacl:  # the viewer's validation reads one file: hand it the union of the case graphs
        with tempfile.TemporaryDirectory() as d:
            one = Path(d) / f"{paths[0].stem}.ttl"
            case.serialize(one, format="turtle")
            issues = case_issues([Path(ontology), Path(shapes)], one)
    return Case(paths[0].stem, g, why, issues, shacl)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("case", type=Path, nargs="+", help="graph(s) of one case, e.g. its mask and report graphs")
    ap.add_argument("--ontology", type=Path, default=ONTOLOGY)
    ap.add_argument("--shapes", type=Path, default=SHAPES)
    ap.add_argument("--no-shacl", action="store_true", help="skip SHACL validation")
    a = ap.parse_args()
    c = load_case(a.case, a.ontology, a.shapes, not a.no_shacl)
    print(f"{c.name}: {len(c.graph)} triples, {len(c.why)} of them inferred")
    findings = [r.f for r in c.query("SELECT ?f WHERE { ?f a :Finding }")]
    kinds = Counter(k.split("#")[-1] for f in findings for k in c.most_specific(f))
    print("findings by most specific class:", dict(kinds.most_common()))
    print("findings by evidence level:", dict(Counter(c.provenance(f)["level"] for f in findings)),
          "| probable:", sum(c.provenance(f)["probable"] for f in findings))
    if c.shacl:
        sev = Counter(i["severity"] for issues in c.issues.values() for i in issues)
        print("SHACL:", dict(sev) or "conforms", "| flagged nodes:", sum(c.flagged(n) for n in c.issues))


if __name__ == "__main__":
    main()
