"""Step 3 of question generation: programs, compiled to SPARQL and run on a case.

A program is a list of steps that walks the case graph, as in the Program column of vqa/catalog.xlsx:

  ("select", C)            the nodes of class C (the closure adds the nodes of its subclasses); C may be a tuple
                           of classes: the nodes of any of them
  ("filter", attr, value)  keep the current nodes whose attribute attr has this value
  ("relate", p)            go to the nodes the current ones point to by property p; ("relate", "^" + p) backwards
  ("query", attr)          read attribute attr of the current nodes

compile_program() turns a program into one SPARQL SELECT: ?x0 holds the selected nodes, ?x1, ?x2... the nodes each
relate reaches, and query(attr) binds ?attr. run() executes it on a case and returns the rows. What a schema does
with the rows (exist, count, unique, compare, and/or...) is in vqa/generate.py, with the three-valued (Kleene)
operators below: True, False, or None for unknown.
"""
from rdflib import RDF, RDFS, XSD, Literal

from derived import VQA
from load import TF

NS = {"": TF, "rdf": RDF, "rdfs": RDFS, "xsd": XSD, "vqa": VQA}

# attribute -> SPARQL pattern from node {x} to value {v}; {u} makes helper variables unique
GEOMETRY = "{{ {x} :{p} {v} }} UNION {{ ?seg{u} a :SegmentedStructure ; :aboutStructure {x} ; :{p} {v} }}"
ATTR = {
    "fdi": "{x} :hasPosition/:fdiNumber {v} .",
    "jaw": "{x} :hasPosition/:jaw {v} .",
    "side": "{x} :hasPosition/:side {v} .",
    "class": ("{x} a {v} . FILTER (STRSTARTS(STR({v}), STR(:)))\n"
              "  FILTER NOT EXISTS {{ {x} a ?sub{u} . ?sub{u} rdfs:subClassOf {v} . FILTER (?sub{u} != {v}) }}"),
    "a": "{x} a {v} .",
    # a finding by a tooth: any role (aboutStructure, by the closure), or one role
    "at": "{x} :aboutStructure/:hasPosition/:fdiNumber {v} .",
    "supportedBy": "{x} :supportTooth/:hasPosition/:fdiNumber {v} .",
    "replaces": "{x} :replacesTooth/:hasPosition/:fdiNumber {v} .",
    "onImplant": "BIND (EXISTS {{ {x} :aboutImplant ?i{u} }} AS {v})",
    "related": "{x} :relatedTooth/:hasPosition/:fdiNumber {v} .",
    "about": "{x} :aboutStructure {v} .",  # a finding about this structure node  # the tooth a mandibular canal is described against
    # attributes the reports give a finding (ontology of 2026-10-29)
    **{a: f"{{x}} :{a} {{v}} ." for a in ("treatmentQuality", "periImplantResorption", "radiodensity", "severity",
                                           "lesionKind", "canalPosition", "canalDepth", "canalToothContact",
                                           "regularCourse", "eruptionStatus", "boneInclusion", "toothOrientation",
                                           "atrophyDimension", "distance", "cawoodHowellClass", "lesionMargins",
                                           "periodontalFeature", "developmentFeature")},
    # geometry of a mask finding, or of the segment of a structure
    "box": GEOMETRY.replace("{p}", "boundingBox"),
    "volume": GEOMETRY.replace("{p}", "volume"),
    "centroidRAS": "{{ {x} vqa:centroidRAS {v} }} UNION {{ ?seg{u} a :SegmentedStructure ; :aboutStructure {x} ; "
                   "vqa:centroidRAS {v} }}",
    # derived facts (vqa/derived.py)
    **{a: f"{{x}} vqa:{a} {{v}} ." for a in ("quadrant", "toothType", "thirdMolar", "status", "cantilever",
                                              "pulpToothRatio", "inJaw", "freeEnd", "size")},
    "region": "{x} vqa:inRegion {v} .",
    "fromSlot": "{x} vqa:fromSlot/:hasPosition/:fdiNumber {v} .",
    "toSlot": "{x} vqa:toSlot/:hasPosition/:fdiNumber {v} .",
}


def term(value):
    """SPARQL term of a step's value: a prefixed name (":Crown", "vqa:mesial") as is, a node or literal in N3."""
    if isinstance(value, str) and (value.startswith(":") or value.startswith("vqa:")):
        return value
    return value.n3() if hasattr(value, "n3") else Literal(value).n3()


def compile_program(program):
    """SPARQL SELECT of a program."""
    where, out, cur, n = [], ["?x0"], "?x0", 0
    for i, step in enumerate(program):
        op = step[0]
        if op == "select" and isinstance(step[1], tuple):  # one of several classes
            where.append(f"VALUES ?c{i} {{ {' '.join(map(term, step[1]))} }} ?x0 a ?c{i} .")
        elif op == "select":
            where.append(f"?x0 a {term(step[1])} .")
        elif op == "filter" and step[1] == "a" and isinstance(step[2], tuple):
            where.append(f"VALUES ?c{i} {{ {' '.join(map(term, step[2]))} }} {cur} a ?c{i} .")
        elif op == "filter":
            where.append(ATTR[step[1]].format(x=cur, v=term(step[2]), u=i))
        elif op == "relate":
            n += 1
            p, nxt = step[1], f"?x{n}"
            where.append(f"{nxt} {p[1:]} {cur} ." if p.startswith("^") else f"{cur} {p} {nxt} .")
            out.append(nxt)
            cur = nxt
        elif op == "query":
            where.append(ATTR[step[1]].format(x=cur, v=f"?{step[1]}", u=i))
            out.append(f"?{step[1]}")
        else:
            raise ValueError(f"unknown step {step}")
    return f"SELECT DISTINCT {' '.join(out)} WHERE {{\n  " + "\n  ".join(where) + "\n}"


def run(case, program):
    """Rows of a program on a case, as dicts {variable: rdflib term}. Cached per case: schemas share programs."""
    cache = case.__dict__.setdefault("_programs", {})
    sparql = compile_program(program)
    if sparql not in cache:
        cache[sparql] = [r.asdict() for r in case.graph.query(sparql, initNs=NS)]
    return cache[sparql]


def render(program):
    """Program in the catalogue's notation, e.g. select(:Tooth) filter(fdi=46) query(status)."""
    def arg(v):
        if isinstance(v, tuple):
            return "|".join(map(arg, v))
        if isinstance(v, str) and not hasattr(v, "n3"):
            return v
        if str(v).startswith(str(TF)):
            return ":" + v.split("#")[-1]
        if str(v).startswith(str(VQA)):
            return "vqa:" + v.split("#")[-1]
        return str(v).split("#")[-1]
    return " ".join(f"{s[0]}({arg(s[1])})" if len(s) == 2 else f"{s[0]}({s[1]}={arg(s[2])})" for s in program)


def k_and(a, b):
    return False if a is False or b is False else True if a and b else None


def k_or(a, b):
    return True if a is True or b is True else False if a is False and b is False else None


def k_xor(a, b):
    return None if a is None or b is None else a != b


def k_nor(a, b):
    o = k_or(a, b)
    return None if o is None else not o

