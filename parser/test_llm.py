"""Online: asks the configured LLM (report_parser.ask, so LLM_API_KEY is needed) to type phrases of real reports,
and checks its answers. Slow, and the model may vary: run on purpose, not with the offline tests.

    LLM_API_KEY=... python parser/test_llm.py
"""
import sys
from concurrent.futures import ThreadPoolExecutor

from report_parser import FINDING, TYPE_PROMPT, TYPE_SCHEMA, ask

# (phrase, the findings it must give: (type, its teeth or None for any, its jaw or "" for any, attributes it must
# have), the other types it may give)
CASES = [
    ("Root remnant of tooth 34.", [("RootResidue", {34}, "", set())], set()),
    ("Mesial root remnant at tooth 46 surrounded by an area of osseous rarefaction.",
     [("RootResidue", {46}, "", set())], {"PeriapicalLesion"}),
    ("Punctate radiopaque material at site 45–46, most likely compatible with residual endodontic material.", [],
     {"PathologicalLesion"}),
    ("Post-extraction socket of missing tooth 37.", [("PostExtractionSocket", {37}, "", set())], {"ToothAbsence"}),
    ("Radiolucency compatible with residual post-extraction socket of tooth 41.",
     [("PostExtractionSocket", {41}, "", {"radiolucent"})], {"ToothAbsence"}),
    ("Severe mandibular atrophy in the right parasymphysis, class 6 according to the Cawood and Howell classification.",
     [("JawAtrophy", None, "lower", {"severe", "class VI"})], set()),
    ("Mild atrophy of the alveolar process at 47.", [("JawAtrophy", {47}, "lower", {"mild"})], set()),
    ("Severe-grade atrophy of the mandibular alveolar ridge with marked bilateral deficiency of the vertical and "
     "transverse dimensions, greater on the right.", [("JawAtrophy", None, "lower", {"severe", "vertical", "horizontal"})], set()),
    ("Marked maxillary atrophy.", [("JawAtrophy", set(), "upper", {"severe"})], set()),
    ("Pericoronal bone resorption around tooth 38 of approximately 1–2 mm.",
     [("ToothDevelopmentPathology", {38}, "", {"pericoronal resorption"})], set()),
    ("Tooth 48 in disodontiasis, in semi-osseous inclusion, normoversed, impacting on the crown of tooth 47.",
     [("ToothDevelopmentPathology", {47, 48}, "", {"partial bony inclusion", "vertical"})], set()),
    ("Mesiolinguoversion of tooth 48.", [("ToothDevelopmentPathology", {48}, "", {"mesioangular", "lingual"})], set()),
    ("Impacted tooth 38 with open root apices, consistent with incomplete root formation.",
     [("ToothDevelopmentPathology", {38}, "", {"impacted", "open apex"})], set()),
    ("Early signs of pericoronitis around tooth 48.", [("ToothDevelopmentPathology", {48}, "", {"pericoronitis"})], set()),
    ("Advanced periodontal disease of tooth 47.", [("ToothDevelopmentPathology", {47}, "", {"severe"})], set()),
    ("Vertical pocket in relation to the mesial root of tooth 47.",
     [("ToothDevelopmentPathology", {47}, "", {"vertical defect"})], set()),
    ("Furcation exposure of tooth 46.", [("ToothDevelopmentPathology", {46}, "", {"furcation involvement"})], set()),
    ("Right mandibular canal in close relationship with impacted tooth 47.",
     [("MandibularCanalCourse", {47}, "", {"close"})], {"ToothDevelopmentPathology"}),
    ("Bone resorption around the implant in position 37.", [("Implant", {37}, "", {"peri-implant resorption"})], set()),
    ("Possible residual cyst in the 44–45 region.", [("PathologicalLesion", {44, 45}, "lower", {"residual cyst"})], set()),
    ("Follicular cyst involving the crown of tooth 48.", [("ToothDevelopmentPathology", {48}, "", {"follicular cyst"})], set()),
    ("Osteocondensation in the mandibular 35–36 region.", [("PathologicalLesion", {35, 36}, "lower", set())], set()),
    ("Erosion of the buccal cortical plate in the 44–45 region.",
     [("PathologicalLesion", {44, 45}, "lower", {"cortical erosion"})], set()),
    ("Thinning of the lingual mandibular cortical bone.", [("PathologicalLesion", set(), "lower", {"cortical thinning"})], set()),
    ("No definite osteolytic or osteocondensing lesions in the mandible.", [], set()),
    ("Radiolucent lesion in relation to the root apex of tooth 43, compatible with a granuloma.",
     [("PeriapicalLesion", {43}, "", {"granuloma", "radiolucent"})], set()),
    ("Superficialized course of the left mandibular canal due to alveolar ridge atrophy.",
     [("MandibularCanalCourse", None, "", {"superficial"})], {"JawAtrophy"}),
    ("Prosthetic crown on tooth 46.", [("Crown", {46}, "", set())], set()),
    ("Absence of tooth 36.", [("ToothAbsence", {36}, "", set())], set()),
]


def test_llm():
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda c: ask(FINDING.format(phrase=c[0], sentence=c[0]), TYPE_SCHEMA, TYPE_PROMPT)[0]["findings"], CASES))
    wrong = []
    for (phrase, expected, others), found in zip(CASES, answers):
        teeth = lambda f: set(f["about"] + f["supports"] + f["replaces"])
        missing = [e for e in expected if not any(
            f["type"] == e[0] and e[1] in (None, teeth(f)) and e[2] in ("", f["jaw"]) and e[3] <= set(f["attributes"]) for f in found)]
        extra = {f["type"] for f in found} - {e[0] for e in expected} - others
        if missing or extra:
            wrong.append(f"{phrase}\n  expected {expected}\n  got {found}")
    print("\n".join(wrong) or "ok", f"\n{len(CASES) - len(wrong)}/{len(CASES)} phrases typed as expected")
    assert not wrong


if __name__ == "__main__":
    try:
        test_llm()
    except AssertionError:
        sys.exit(1)
