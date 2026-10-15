"""Run: python ontology/test_shapes.py (or pytest)."""
from pathlib import Path

from pyshacl import validate
from rdflib import Graph

HERE = Path(__file__).parent
SHAPES = Graph().parse(HERE / "shapes.ttl")
ONTOLOGY = Graph().parse(HERE / "ontology.ttl")


def conforms(ttl):
    data = Graph().parse(data="@prefix : <https://ditto.ing.unimore.it/toothfairy/ontology#> .\n" + ttl, format="turtle")
    return validate(data, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs")[0]


VALID = [
    ':m a :Metadata .',  # every property is optional
    ':m a :Metadata ; :spacing "0.3 0.3 0.3" ; :orientationName "LPS" ; :orientationMatrix "-1 0 0 0 -1 0 0 0 1" .',
    ':m a :Metadata ; :spacing "0.30000001192092896 0.3 .3" ; :orientationName "SAL" .',
    ':m a :Metadata ; :spacing "0.1 0.1" ; :orientationMatrix "1 0 0 1" .',
    ':m a :Metadata ; :orientationMatrix "6.1e-17 -1 0 1 6.1e-17 0 0 0 1.0" .',
    ':r a :TextReport ; :filename "ToothFairy3F_001_0000.txt" .',
    ':s a :SegmentationMask ; :filename "ToothFairy3F_001.nii.gz" .',
    ':x a :Source .',  # filename is only required on reports and masks
    ':t a :Tooth ; :segmentationLabel 36 .',
    ':p a :Pulp ; :segmentationLabel 136 .',
    ':c a :AlveolarCanal .',  # label is optional: found only in a report
    ':p a :ToothPosition ; :fdiNumber 36 ; :side "left" ; :jaw "lower" .',
    ':p a :ToothPosition ; :fdiNumber 85 ; :side "right" ; :jaw "lower" .',  # deciduous
    ':p a :SidePosition ; :side "midline" ; :jaw "lower" .',  # lingual canal
    ':p a :JawPosition ; :jaw "upper" .',
    ':t a :Tooth ; :hasPosition [ a :ToothPosition ; :fdiNumber 11 ; :side "right" ; :jaw "upper" ] .',
]
INVALID = [
    ':m a :Metadata ; :spacing "0.3, 0.3, 0.3" .',          # commas
    ':m a :Metadata ; :spacing "0.3" .',                    # 1 value
    ':m a :Metadata ; :spacing "-0.3 0.3 0.3" .',           # negative
    ':m a :Metadata ; :spacing 0.3 .',                      # not a string
    ':m a :Metadata ; :spacing "0.3 0.3 0.3", "1 1 1" .',   # two values
    ':m a :Metadata ; :orientationName "LLS" .',            # L/R twice
    ':m a :Metadata ; :orientationName "ras" .',            # lowercase
    ':m a :Metadata ; :orientationName "RASI" .',           # 4 letters
    ':m a :Metadata ; :orientationName "SIL" .',            # S/I twice, no A/P
    ':m a :Metadata ; :orientationMatrix "1 0 0 0 1 0 0 0" .',  # 8 numbers
    ':m a :Metadata ; :orientationMatrix "1 0 0 0 1 0 0 0 x" .',
    ':m :spacing "0.3" .',  # untyped subject: rdfs:domain makes it :Metadata
    ':r a :TextReport .',                               # no filename
    ':s a :SegmentationMask ; :filename "" .',          # empty
    ':s a :SegmentationMask ; :filename "a.nii.gz", "b.nii.gz" .',
    ':t a :Tooth ; :segmentationLabel "36" .',          # not an integer
    ':t a :Tooth ; :segmentationLabel 0 .',             # background
    ':j a :Jawbone ; :segmentationLabel 1, 2 .',
    ':x :segmentationLabel 3.5 .',  # untyped subject: rdfs:domain makes it :AnatomicalStructure
    ':p a :JawPosition .',                                              # no jaw
    ':p a :JawPosition ; :jaw "Upper" .',
    ':p a :SidePosition ; :jaw "lower" .',                              # no side
    ':p a :ToothPosition ; :side "left" ; :jaw "lower" .',              # no FDI number
    ':p a :ToothPosition ; :fdiNumber 19 ; :side "right" ; :jaw "upper" .',  # no tooth 9
    ':p a :ToothPosition ; :fdiNumber 56 ; :side "right" ; :jaw "upper" .',  # deciduous stop at 5
    ':p a :ToothPosition ; :fdiNumber "36" ; :side "left" ; :jaw "lower" .',
    ':p a :ToothPosition ; :fdiNumber 11 ; :side "midline" ; :jaw "upper" .',
    ':t a :Tooth ; :hasPosition [ :jaw "middle" ] .',  # rdfs:range makes it a :StructurePosition
]


def test_shapes():
    for ttl in VALID:
        assert conforms(ttl), ttl
    for ttl in INVALID:
        assert not conforms(ttl), ttl


if __name__ == "__main__":
    test_shapes()
    print("ok")
