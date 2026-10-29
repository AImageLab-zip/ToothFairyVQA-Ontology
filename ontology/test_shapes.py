"""Run: python ontology/test_shapes.py (or pytest)."""
from pathlib import Path

from pyshacl import validate
from rdflib import Graph
from rdflib.namespace import RDF, SH

HERE = Path(__file__).parent
SHAPES = Graph().parse(HERE / "shapes.ttl")
ONTOLOGY = Graph().parse(HERE / "ontology.ttl")


def conforms(ttl, allow_warnings=False, allow_infos=False, results=False):
    """Whether ttl conforms; results: the number of validation results instead."""
    data = Graph().parse(data="@prefix : <https://ditto.ing.unimore.it/toothfairy/ontology#> .\n" + ttl, format="turtle")
    ok, report, _ = validate(data, shacl_graph=SHAPES, ont_graph=ONTOLOGY, inference="rdfs",
                             allow_warnings=allow_warnings, allow_infos=allow_infos)
    return len(set(report.subjects(RDF.type, SH.ValidationResult))) if results else ok


def mouth(cls, *positions):
    """One patient with one structure of class cls per position (blank-node Turtle bodies)."""
    return ':pt a :Patient ; :hasStructure ' + ', '.join(f'[ a :{cls} ; :hasPosition [ {p} ] ]' for p in positions) + ' .'


def side(s, j):
    return f'a :SidePosition ; :side "{s}" ; :jaw "{j}"'


def jaw(j):
    return f'a :JawPosition ; :jaw "{j}"'


T36 = 'a :ToothPosition ; :fdiNumber 36 ; :side "left" ; :jaw "lower"'
P36 = f'[ {T36} ]'
POS36 = f':pos {T36} .'
TOOTH = ':pt a :Patient ; :hasStructure :t . :t a :Tooth ; :hasPosition :pos . ' + POS36  # valid tooth 36
PULP = TOOTH + ' :pt :hasStructure :p . :p a :Pulp ; :hasPosition :pos .'               # plus its pulp
SEG = TOOTH + ' :f a :SegmentedStructure ; :aboutStructure :t ; :fromSource :m . :m a :SegmentationMask ; :filename "a.nii.gz" .'
# slots 35, 36 (missing) and 37, and a mask
GAP = ':pt a :Patient ; :hasStructure :t35, :t36, :t37 . :m a :SegmentationMask ; :filename "a.nii.gz" . ' + ' '.join(
    f':t{n} a :Tooth ; :hasPosition [ a :ToothPosition ; :fdiNumber {n} ; :side "left" ; :jaw "lower" ] .' for n in (35, 36, 37))
# GAP with the mask tied to the patient's scan, and segments for the teeth in the arguments
MASKED = GAP + ' :pt :hasModality :cbct . :cbct a :CBCT . :m :ofModality :cbct .'
segs = lambda *ns: ' '.join(f':s{n} a :SegmentedStructure ; :aboutStructure :t{n} ; :fromSource :m .' for n in ns)
REPORT = ' :r a :TextReport ; :filename "a.txt" .'
CROWNS = ' :c35 a :Crown ; :aboutStructure :t35 ; :fromSource :m . :c37 a :Crown ; :aboutStructure :t37 ; :fromSource :m .'  # mask crowns on the abutments 35 and 37
SINUS = ':pt a :Patient ; :hasStructure :s . :s a :MaxillarySinus ; :hasPosition [ ' + side('left', 'upper') + ' ] . '  # the left sinus
CANAL = GAP + ' :pt :hasStructure :c . :c a :AlveolarCanal ; :hasPosition [ ' + side('left', 'lower') + ' ] .'  # left canal, teeth 35-37
CONDYLE = ':pt a :Patient ; :hasStructure :k . :k a :MandibularCondyle ; :hasPosition [ ' + side('left', 'lower') + ' ] . '
JAW = ':pt a :Patient ; :hasStructure :j . :j a :Jawbone ; :hasPosition [ ' + jaw('lower') + ' ] . :m a :SegmentationMask ; :filename "a.nii.gz" . '  # the mandible
OTHER = lambda n, s, j: f' :pt :hasStructure :t{n} . :t{n} a :Tooth ; :hasPosition [ a :ToothPosition ; :fdiNumber {n} ; :side "{s}" ; :jaw "{j}" ] .'

VALID = [
    ':m a :Metadata .',  # every property is optional
    ':m a :Metadata ; :spacing "0.3 0.3 0.3" ; :orientationName "LPS" ; :orientationMatrix "-1 0 0 0 -1 0 0 0 1" .',
    ':m a :Metadata ; :spacing "0.30000001192092896 0.3 .3" ; :orientationName "SAL" .',
    ':m a :Metadata ; :spacing "0.1 0.1" ; :orientationMatrix "1 0 0 1" .',
    ':m a :Metadata ; :orientationMatrix "6.1e-17 -1 0 1 6.1e-17 0 0 0 1.0" .',
    ':r a :TextReport ; :filename "ToothFairy3F_001_0000.txt" .',
    ':s a :SegmentationMask ; :filename "ToothFairy3F_001.nii.gz" .',
    ':x a :Source .',  # filename is only required on reports and masks
    ':p a :ToothPosition ; :fdiNumber 36 ; :side "left" ; :jaw "lower" .',
    ':p a :ToothPosition ; :fdiNumber 85 ; :side "right" ; :jaw "lower" .',  # deciduous
    ':p a :ToothPosition ; :fdiNumber 61 ; :side "left" ; :jaw "upper" .',   # deciduous upper left
    ':p a :SidePosition ; :side "midline" ; :jaw "lower" .',  # lingual canal
    ':p a :JawPosition ; :jaw "upper" .',
    # structures
    TOOTH,
    TOOTH + ' :t :segmentationLabel 36 .',
    PULP + ' :p :segmentationLabel 136 .',
    mouth('Tooth', 'a :ToothPosition ; :fdiNumber 11 ; :side "right" ; :jaw "upper"'),
    mouth('MaxillarySinus', side('left', 'upper'), side('right', 'upper')),
    mouth('AlveolarCanal', side('left', 'lower'), side('right', 'lower')),  # no label: found only in a report
    mouth('IncisiveCanal', side('left', 'lower'), side('right', 'lower')),
    mouth('LingualCanal', side('midline', 'lower'), side('midline', 'lower')),  # can be more than one
    mouth('Jawbone', jaw('upper'), jaw('lower')),
    # one per side is per class; structures may share a position individual
    ':pt a :Patient ; :hasStructure [ a :AlveolarCanal ; :hasPosition :l ], [ a :IncisiveCanal ; :hasPosition :l ] . :l ' + side('left', 'lower') + ' .',
    f':a a :Patient ; :hasStructure [ a :Tooth ; :hasPosition {P36} ] . :b a :Patient ; :hasStructure [ a :Tooth ; :hasPosition {P36} ] .',  # one 36 each
    # findings
    TOOTH + ' :f a :Finding ; :aboutStructure :t ; :fromSource :r . :r a :TextReport ; :filename "a.txt" .',
    PULP + ' :f a :Finding ; :aboutStructure :t, :p ; :fromSource :r, :s . :r a :TextReport ; :filename "a.txt" . :s a :SegmentationMask ; :filename "a.nii.gz" .',
    SEG,  # geometry is optional
    SEG + ' :f :boundingBox "120 98 40 150 130 95" ; :centroid "135.2 113.9 67.5" ; :volume 412.83 .',
    TOOTH + ' :a a :ToothAbsence ; :aboutStructure :t ; :fromSource :r ; :probable true .' + REPORT,
    SEG + ' :c a :Crown ; :aboutStructure :t ; :fromSource :m ; :segmentationLabel 9 ; :volume 120.5 ; :boundingBox "1 2 3 4 5 6" ; :centroid "2 3 4" .',
    TOOTH + ' :i a :Implant ; :aboutStructure :t ; :fromSource :r . :r a :TextReport ; :filename "a.txt" .',  # from a report
    # roles: sub-properties of aboutStructure satisfy "about at least one structure"
    GAP + CROWNS + ' :b a :Bridge ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :m .',
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :m . :c a :Crown ; :aboutImplant :i ; :replacesTooth :t36 ; :fromSource :m .',
    # tooth absence: absent and not segmented agree; replacing a slot needs no tooth in it
    GAP + ' :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    MASKED + segs(35, 37) + ' :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    MASKED + segs(35, 37) + CROWNS + ' :b a :Bridge ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :m .',
    MASKED + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :m . :c a :Crown ; :aboutImplant :i ; :replacesTooth :t36 ; :fromSource :m .',
    # a report crown or bridge meets a mask crown or bridge on one of its teeth, in any role
    MASKED + segs(35, 37) + ' :c a :Crown ; :aboutStructure :t35 ; :fromSource :m, :r .' + REPORT,  # merged: says the same in both
    MASKED + segs(35, 37) + ' :mc a :Crown ; :aboutStructure :t37 ; :fromSource :m . :b a :Bridge ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :r .' + REPORT,
    MASKED + segs(35, 37) + ' :c35 a :Crown ; :aboutStructure :t35 ; :fromSource :m . :mb a :Bridge ; :supportTooth :t35, :t37 ; :fromSource :m . :c a :Crown ; :aboutStructure :t37 ; :fromSource :r .' + REPORT,
    # other prosthetic devices and orthodontic appliances are not compared with the mask
    MASKED + segs(35, 37) + ' :p a :PostAndCore ; :aboutStructure :t35 ; :fromSource :r .' + REPORT,
    MASKED + segs(35, 37) + ' :o a :OrthodonticAppliance ; :aboutStructure :t35, :t37 ; :fromSource :r .' + REPORT,
    GAP + ' :d a :RemovableProsthesis ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :r .' + REPORT,  # partial
    ':pt a :Patient ; :hasStructure :j . :j a :Jawbone ; :hasPosition [ ' + jaw('lower') + ' ] . :d a :RemovableProsthesis ; :aboutStructure :j ; :fromSource :r .' + REPORT,  # complete denture
    GAP + ' :c a :Crown ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,  # no mask for this patient: nothing to check
    # findings no mask segments: one tooth or sinus each
    TOOTH + ' :f a :Filling ; :aboutStructure :t ; :fromSource :r .' + REPORT,
    TOOTH + ' :e a :EndodonticTreatment ; :aboutStructure :t ; :fromSource :r ; :treatmentQuality "underfilled" .' + REPORT,
    TOOTH + ' :c a :Caries ; :aboutStructure :t ; :fromSource :r . :l a :PeriapicalLesion ; :aboutStructure :t ; :fromSource :r .' + REPORT,
    SINUS + ':f a :SinusPathology ; :aboutStructure :s ; :fromSource :r .' + REPORT,
    # they need the natural tooth: a crown on it, a guessed absence or a pontic over its root do not contradict it
    TOOTH + ' :c a :Crown ; :aboutStructure :t ; :fromSource :r . :k a :Caries ; :aboutStructure :t ; :fromSource :r .' + REPORT,
    TOOTH + ' :a a :ToothAbsence ; :aboutStructure :t ; :fromSource :r ; :probable true . :f a :Filling ; :aboutStructure :t ; :fromSource :r .' + REPORT,
    GAP + ' :b a :Bridge ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :r . :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r . :e a :EndodonticTreatment ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    # mandibular canal and condyle findings: every field is optional
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r .' + REPORT,
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :regularCourse true ; :canalPosition "centrolingual" ; :canalDepth "superficial" ; :canalVariant "bifid", "anterior loop" .' + REPORT,
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :relatedTooth :t36, :t37 ; :canalToothContact "close" .' + REPORT,
    # no segmentation check: a canal related to a tooth the mask does not segment raises nothing
    CANAL + ' :pt :hasModality :cbct . :cbct a :CBCT . :m :ofModality :cbct . :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :relatedTooth :t36 ; :canalToothContact "contact" .' + REPORT,
    mouth('MandibularCondyle', side('left', 'lower'), side('right', 'lower')),
    CONDYLE + ':f a :MandibularCondyleFinding ; :aboutStructure :k ; :fromSource :r ; :condyleAlteration "flattening", "osteophyte" .' + REPORT,
    # attributes
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :r ; :treatmentQuality "inadequate" ; :periImplantResorption true .' + REPORT,
    GAP + ' :h a :HealingAbutment ; :replacesTooth :t36 ; :fromSource :r .' + REPORT,
    TOOTH + ' :k a :Caries ; :aboutStructure :t ; :fromSource :r ; :severity "severe" .' + REPORT,
    TOOTH + ' :l a :PeriapicalLesion ; :aboutStructure :t ; :fromSource :r ; :lesionKind "granuloma" ; :radiodensity "radiolucent" ; :lesionMargins "regular" .' + REPORT,
    SINUS + ':f a :SinusPathology ; :aboutStructure :s ; :fromSource :r ; :severity "mild" ; :radiodensity "radiopaque" .' + REPORT,
    # root residues and sockets are about one tooth slot; atrophies and lesions about a jawbone, located by teeth
    TOOTH + ' :x a :RootResidue ; :aboutStructure :t ; :fromSource :r .' + REPORT,
    TOOTH + ' :x a :PostExtractionSocket ; :aboutStructure :t ; :fromSource :r ; :radiodensity "radiolucent" .' + REPORT,
    MASKED + segs(35, 37) + ' :x a :PostExtractionSocket ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,  # its slot is empty: no info
    # a root can stay under a pontic, and a probable absence is only a guess
    GAP + ' :b a :Bridge ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :r . :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r . :x a :RootResidue ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    GAP + ' :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r ; :probable true . :x a :RootResidue ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    GAP + ' :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r . :c a :Crown ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,  # a pontic's crown
    JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :lesionMorphology "osteosclerosis", "cortical expansion" ; :radiodensity "radiopaque" .',
    # an atrophy with an empty slot in its region; a residual cyst by an empty slot
    MASKED + segs(35, 37) + JAW + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t35, :t36, :t37 .',
    MASKED + segs(35, 37) + JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t36 ; :lesionKind "residual cyst" .',
    JAW + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :severity "severe" ; :atrophyDimension "vertical", "horizontal" ; :cawoodHowellClass 5 .',
    JAW + GAP + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t35, :t36, :t37 .',
    JAW + GAP + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t37 ; :lesionKind "residual cyst" ; :radiodensity "radiolucent" ; :lesionMargins "regular" ; :lesionMorphology "cystic", "cortical erosion" .',
    # a tooth development pathology: every attribute, impacted against another tooth
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :eruptionStatus "impacted" ; :boneInclusion "partial" ; :toothOrientation "mesioangular", "lingual" ; :developmentFeature "open apex" ; :lesionKind "pericoronitis" ; :periodontalFeature "vertical defect", "pericoronal resorption" ; :severity "moderate" .',
    GAP + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t37 ; :fromSource :r ; :relatedTooth :t36 ; :eruptionStatus "impacted" .',
    # a catch-all raises no warning: not on a segmented tooth, a tooth stated absent or a slot an implant replaces
    SEG + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :eruptionStatus "impacted" .',
    GAP + REPORT + ' :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r . :x a :ToothDevelopmentPathology ; :aboutStructure :t36 ; :fromSource :r ; :periodontalFeature "horizontal bone loss" .',
    GAP + REPORT + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :r . :x a :ToothDevelopmentPathology ; :aboutStructure :t36 ; :fromSource :r ; :developmentFeature "deciduous" .',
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
    # positions
    ':p a :JawPosition .',                                              # no jaw
    ':p a :JawPosition ; :jaw "Upper" .',
    ':p a :SidePosition ; :jaw "lower" .',                              # no side
    ':p a :ToothPosition ; :side "left" ; :jaw "lower" .',              # no FDI number
    ':p a :ToothPosition ; :fdiNumber 19 ; :side "right" ; :jaw "upper" .',  # no tooth 9
    ':p a :ToothPosition ; :fdiNumber 56 ; :side "right" ; :jaw "upper" .',  # deciduous stop at 5
    ':p a :ToothPosition ; :fdiNumber "36" ; :side "left" ; :jaw "lower" .',
    ':p a :ToothPosition ; :fdiNumber 11 ; :side "midline" ; :jaw "upper" .',
    ':p a :StructurePosition ; :jaw "upper" .',                         # no concrete class
    ':p a :ToothPosition, :SidePosition ; :fdiNumber 36 ; :side "left" ; :jaw "lower" .',  # two classes
    # FDI quadrant vs side and jaw
    ':p a :ToothPosition ; :fdiNumber 36 ; :side "right" ; :jaw "lower" .',
    ':p a :ToothPosition ; :fdiNumber 16 ; :side "right" ; :jaw "lower" .',
    ':p a :ToothPosition ; :fdiNumber 85 ; :side "left" ; :jaw "lower" .',
    # segmentation label
    TOOTH + ' :t :segmentationLabel "36" .',  # not an integer
    TOOTH + ' :t :segmentationLabel 0 .',     # background
    TOOTH + ' :t :segmentationLabel 36, 37 .',
    ':x :segmentationLabel 3 .',                    # neither structure nor restoration
    SEG + ' :f :segmentationLabel 36 .',            # the label goes on the structure, not its finding
    SEG + ' :c a :Crown ; :aboutStructure :t ; :fromSource :m ; :segmentationLabel 0 .',
    # exactly one concrete class
    TOOTH + ' :t a :Pulp .',
    mouth('AnatomicalStructure', jaw('upper')),
    # exactly one patient
    ':t a :Tooth ; :hasPosition :pos . ' + POS36,
    TOOTH + ' :pt2 a :Patient ; :hasStructure :t .',
    # exactly one position, of the class's position kind
    ':pt a :Patient ; :hasStructure :t . :t a :Tooth .',
    TOOTH + ' :t :hasPosition [ a :ToothPosition ; :fdiNumber 11 ; :side "right" ; :jaw "upper" ] .',
    ':t a :Tooth ; :hasPosition [ :jaw "middle" ] .',  # rdfs:range makes it a :StructurePosition
    mouth('Tooth', jaw('lower')),
    mouth('Jawbone', side('left', 'lower')),
    mouth('MaxillarySinus', jaw('upper')),
    mouth('LingualCanal', jaw('lower')),
    # where each class can be
    mouth('MaxillarySinus', side('left', 'lower')),
    mouth('MaxillarySinus', side('midline', 'upper')),
    mouth('AlveolarCanal', side('left', 'upper')),
    mouth('IncisiveCanal', side('midline', 'lower')),
    mouth('LingualCanal', side('left', 'lower')),
    mouth('LingualCanal', side('midline', 'upper')),
    # one per FDI number, side or jaw per patient
    mouth('Tooth', T36, T36),
    PULP + ' :pt :hasStructure :p2 . :p2 a :Pulp ; :hasPosition :pos .',
    mouth('MaxillarySinus', side('left', 'upper'), side('left', 'upper')),
    mouth('AlveolarCanal', side('right', 'lower'), side('right', 'lower')),
    mouth('IncisiveCanal', side('left', 'lower'), side('left', 'lower')),
    mouth('Jawbone', jaw('upper'), jaw('upper')),
    # a pulp shares its tooth's position individual
    ':pt a :Patient ; :hasStructure :p . :p a :Pulp ; :hasPosition :pos . ' + POS36,  # no tooth
    f':pt a :Patient ; :hasStructure :t, :p . :t a :Tooth ; :hasPosition {P36} . :p a :Pulp ; :hasPosition {P36} .',  # equal values, other individual
    ':a a :Patient ; :hasStructure :t . :b a :Patient ; :hasStructure :p . :t a :Tooth ; :hasPosition :pos . :p a :Pulp ; :hasPosition :pos . ' + POS36,  # other patient's tooth
    # findings
    TOOTH + ' :f a :Finding ; :aboutStructure :t .',                                    # no source
    ':f a :Finding ; :fromSource :r . :r a :TextReport ; :filename "a.txt" .',          # no structure
    TOOTH + ' :f a :Finding ; :aboutStructure :x ; :fromSource :r . :r a :TextReport ; :filename "a.txt" .',  # :x is no proper structure
    TOOTH + ' :b a :Bridge ; :aboutStructure :t .',  # subclasses inherit the source rule
    # geometry
    SEG + ' :f :boundingBox "120 98 40 150 130" .',           # 5 numbers
    SEG + ' :f :boundingBox "120 98 40 150 130 95.5" .',      # not an index
    SEG + ' :f :boundingBox "120, 98, 40, 150, 130, 95" .',
    SEG + ' :f :centroid "135.2 113.9" .',
    SEG + ' :f :centroid "-1 113.9 67.5" .',
    SEG + ' :f :volume 0.0 .',
    SEG + ' :f :volume "412.83" .',                           # not a number
    SEG + ' :f :volume 412.83, 500.1 .',
    TOOTH + ' :a a :ToothAbsence ; :aboutStructure :t ; :fromSource :r ; :probable "yes" .' + REPORT,
    # a segmented structure comes from exactly one mask
    TOOTH + ' :f a :SegmentedStructure ; :aboutStructure :t ; :fromSource :r . :r a :TextReport ; :filename "a.txt" .',
    SEG + ' :f :fromSource :m2 . :m2 a :SegmentationMask ; :filename "b.nii.gz" .',
    # roles point to teeth, aboutImplant to an implant
    PULP + ' :b a :Bridge ; :supportTooth :p ; :fromSource :r . :r a :TextReport ; :filename "a.txt" .',  # a pulp
    GAP + ' :c a :Crown ; :aboutImplant :t36 ; :replacesTooth :t36 ; :fromSource :m .',  # a tooth slot
    # only a crown sits on an implant
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :m . :b a :Bridge ; :supportTooth :t35, :t37 ; :aboutImplant :i ; :fromSource :m .',
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :m . :j a :Implant ; :replacesTooth :t36 ; :aboutImplant :i ; :fromSource :m .',
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :m . :p a :PostAndCore ; :replacesTooth :t36 ; :aboutImplant :i ; :fromSource :m .',
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :m . :d a :RemovableProsthesis ; :replacesTooth :t36 ; :aboutImplant :i ; :fromSource :m .',
    # a tooth absence is about exactly one tooth
    GAP + ' :a a :ToothAbsence ; :aboutStructure :t35, :t36 ; :fromSource :r .' + REPORT,
    PULP + ' :a a :ToothAbsence ; :aboutStructure :p ; :fromSource :r .' + REPORT,
    # so are a filling, an endodontic treatment, caries and a periapical lesion; a sinus pathology about one sinus
    GAP + ' :c a :Caries ; :aboutStructure :t35, :t36 ; :fromSource :r .' + REPORT,
    TOOTH + ' :f a :SinusPathology ; :aboutStructure :t ; :fromSource :r .' + REPORT,
    TOOTH + ' :e a :EndodonticTreatment ; :aboutStructure :t ; :fromSource :r ; :treatmentQuality "bad" .' + REPORT,
    TOOTH + ' :e a :EndodonticTreatment ; :aboutStructure :t ; :fromSource :r ; :treatmentQuality "adequate", "underfilled" .' + REPORT,
    # a mandibular canal course is about one inferior alveolar canal, its teeth lower ones of its side
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    CANAL + ' :pt :hasStructure :c2 . :c2 a :AlveolarCanal ; :hasPosition [ ' + side('right', 'lower') + ' ] . :f a :MandibularCanalCourse ; :aboutStructure :c, :c2 ; :fromSource :r .' + REPORT,
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :relatedTooth :c .' + REPORT,  # not a tooth
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :canalToothContact "close" .' + REPORT,  # with which tooth?
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :relatedTooth :t36 ; :canalToothContact "near" .' + REPORT,
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :canalPosition "vestibular" .' + REPORT,
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :canalPosition "lingual", "central" .' + REPORT,
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :canalDepth "deep" .' + REPORT,
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :canalVariant "trifid" .' + REPORT,
    CANAL + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :regularCourse "yes" .' + REPORT,
    # a mandibular condyle finding is about one condyle, a condyle is lower left or right and one per side
    SINUS + ':f a :MandibularCondyleFinding ; :aboutStructure :s ; :fromSource :r .' + REPORT,
    CONDYLE + ':f a :MandibularCondyleFinding ; :aboutStructure :k ; :fromSource :r ; :condyleAlteration "fracture" .' + REPORT,
    mouth('MandibularCondyle', side('left', 'upper')),
    mouth('MandibularCondyle', side('midline', 'lower')),
    mouth('MandibularCondyle', jaw('lower')),
    mouth('MandibularCondyle', side('left', 'lower'), side('left', 'lower')),
    # attributes: their values, one each, on their classes only
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :r ; :treatmentQuality "underfilled" .' + REPORT,
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :r ; :treatmentQuality "adequate", "inadequate" .' + REPORT,
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :r ; :periImplantResorption "yes" .' + REPORT,
    TOOTH + ' :c a :Crown ; :aboutStructure :t ; :fromSource :r ; :treatmentQuality "adequate" .' + REPORT,
    TOOTH + ' :k a :Caries ; :aboutStructure :t ; :fromSource :r ; :severity "deep" .' + REPORT,
    TOOTH + ' :k a :Caries ; :aboutStructure :t ; :fromSource :r ; :severity "mild", "severe" .' + REPORT,
    TOOTH + ' :f a :Filling ; :aboutStructure :t ; :fromSource :r ; :severity "mild" .' + REPORT,
    TOOTH + ' :k a :Caries ; :aboutStructure :t ; :fromSource :r ; :radiodensity "radiolucent" .' + REPORT,
    TOOTH + ' :l a :PeriapicalLesion ; :aboutStructure :t ; :fromSource :r ; :radiodensity "dark" .' + REPORT,
    TOOTH + ' :l a :PeriapicalLesion ; :aboutStructure :t ; :fromSource :r ; :lesionKind "abscess" .' + REPORT,
    TOOTH + ' :l a :PeriapicalLesion ; :aboutStructure :t ; :fromSource :r ; :lesionMargins "smooth" .' + REPORT,
    TOOTH + ' :l a :PeriapicalLesion ; :aboutStructure :t ; :fromSource :r ; :lesionKind "residual cyst" .' + REPORT,  # a pathological lesion's kind
    TOOTH + ' :k a :Caries ; :aboutStructure :t ; :fromSource :r ; :lesionKind "granuloma" .' + REPORT,
    TOOTH + ' :k a :Caries ; :aboutStructure :t ; :fromSource :r ; :relatedTooth :t .' + REPORT,
    GAP + REPORT + ' :x a :RootResidue ; :aboutStructure :t35, :t36 ; :fromSource :r .',
    TOOTH + REPORT + ' :x a :JawAtrophy ; :aboutStructure :t ; :fromSource :r .',  # about the jawbone
    JAW + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :atrophyDimension "transverse" .',
    JAW + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :cawoodHowellClass 7 .',
    JAW + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :cawoodHowellClass "IV" .',
    JAW + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :radiodensity "radiolucent" .',
    JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :lesionKind "granuloma" .',
    JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :lesionKind "residual cyst", "cementoma" .',
    JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :lesionMorphology "lytic" .',
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :eruptionStatus "included" .',
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :eruptionStatus "impacted", "erupted" .',
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :boneInclusion "semi" .',
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :toothOrientation "mesioversed" .',
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :developmentFeature "ectopic" .',
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :periodontalFeature "pocket" .',
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :lesionKind "granuloma" .',
    TOOTH + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t ; :fromSource :r ; :lesionKind "follicular cyst" ; :lesionMargins "regular" .',
    GAP + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t37, :t36 ; :fromSource :r .',  # the second tooth: :relatedTooth
    JAW + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :j ; :fromSource :r .',
]
# a restoration about no tooth (the mask parser's jawbone fallback): only a warning
WARNING = [
    JAW + ':c a :Crown ; :aboutStructure :j ; :fromSource :m .',
    JAW + ':i a :Implant ; :aboutStructure :j ; :fromSource :m .',
    JAW + ':b a :Bridge ; :aboutStructure :j ; :fromSource :m .',
    JAW + ':p a :PostAndCore ; :aboutStructure :j ; :fromSource :m .',
    GAP + ' :i a :Implant ; :aboutStructure :j ; :fromSource :m . ' + JAW + ':c a :Crown ; :aboutImplant :i ; :aboutStructure :j ; :fromSource :m .',
    # an implant in the slot of a segmented tooth: the tooth sits on it, so it is really the crown
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :m . :f a :SegmentedStructure ; :aboutStructure :t36 ; :fromSource :m .',
    # absent, but the mask segments it
    SEG + ' :a a :ToothAbsence ; :aboutStructure :t ; :fromSource :r .' + REPORT,
    # a crown or bridge no mask crown or bridge meets on any of its teeth
    MASKED + segs(35, 37) + ' :c a :Crown ; :aboutStructure :t35 ; :fromSource :r .' + REPORT,
    MASKED + segs(35, 37) + ' :mc a :Crown ; :aboutStructure :t37 ; :fromSource :m . :c a :Crown ; :aboutStructure :t35 ; :fromSource :r .' + REPORT,
    MASKED + segs(35, 37) + ' :b a :Bridge ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :r .' + REPORT,
    MASKED + segs(35, 37) + ' :mp a :PostAndCore ; :aboutStructure :t35 ; :fromSource :m . :c a :Crown ; :aboutStructure :t35 ; :fromSource :r .' + REPORT,  # only crowns and bridges count
    # a mask bridge resting on a tooth no crown sits on: veneers or a splint labelled as a bridge?
    GAP + ' :c37 a :Crown ; :aboutStructure :t37 ; :fromSource :m . :b a :Bridge ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :m .',
    # findings of one class about one tooth from different sources, left apart by the merge: they disagree
    MASKED + segs(35, 37) + ' :mc a :Crown ; :aboutStructure :t35 ; :fromSource :m . :c a :Crown ; :aboutStructure :t35 ; :fromSource :r .' + REPORT,
    MASKED + segs(35, 37) + ' :mi a :Implant ; :replacesTooth :t36 ; :fromSource :m . :i a :Implant ; :replacesTooth :t36 ; :fromSource :r .' + REPORT,
    GAP + ' :c1 a :Crown ; :aboutStructure :t35 ; :fromSource :r . :c2 a :Crown ; :aboutStructure :t35 ; :fromSource :r2 .' + REPORT + ' :r2 a :TextReport ; :filename "b.txt" .',
    MASKED + segs(35, 37) + ' :c a :Crown ; :aboutStructure :t35 ; :fromSource :m, :r . :c2 a :Crown ; :aboutStructure :t35 ; :fromSource :r2 .' + REPORT + ' :r2 a :TextReport ; :filename "b.txt" .',
    # a filling, caries, endodontic treatment or periapical lesion where an implant stands, or on a tooth stated absent
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :r . :k a :Caries ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    GAP + ' :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r . :e a :EndodonticTreatment ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    # a canal related to a tooth of the other side or of the upper jaw
    CANAL + OTHER(46, 'right', 'lower') + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :relatedTooth :t46 .' + REPORT,
    CANAL + OTHER(26, 'left', 'upper') + ' :f a :MandibularCanalCourse ; :aboutStructure :c ; :fromSource :r ; :relatedTooth :t26 .' + REPORT,
    # a socket is an absence: of a tooth the mask segments, or with a filling or crown on its tooth
    SEG + ' :x a :PostExtractionSocket ; :aboutStructure :t ; :fromSource :r .' + REPORT,
    GAP + ' :x a :PostExtractionSocket ; :aboutStructure :t36 ; :fromSource :r . :f a :Filling ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    GAP + ' :x a :PostExtractionSocket ; :aboutStructure :t36 ; :fromSource :r . :c a :Crown ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    # a root residue where an implant stands, or on a tooth stated absent
    GAP + ' :i a :Implant ; :replacesTooth :t36 ; :fromSource :r . :x a :RootResidue ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    GAP + ' :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r . :x a :RootResidue ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    # an atrophy or lesion of the mandible located by an upper tooth
    JAW + OTHER(26, 'left', 'upper') + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t26 .',
    JAW + OTHER(26, 'left', 'upper') + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t26 .',
    # a lesion whose look contradicts its density
    JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :lesionMorphology "osteosclerosis" ; :radiodensity "radiolucent" .',
    JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :lesionMorphology "cystic" ; :radiodensity "radiopaque" .',
    # a residual cyst by a tooth the mask segments
    MASKED + segs(35, 37) + JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t37 ; :lesionKind "residual cyst" .',
]
# only an info: two endodontic treatments of a tooth judged differently (several canals?), and a finding about a
# present tooth the patient's mask does not segment
INFO = [
    GAP + ' :e1 a :EndodonticTreatment ; :aboutStructure :t35 ; :treatmentQuality "adequate" ; :fromSource :r . :e2 a :EndodonticTreatment ; :aboutStructure :t35 ; :treatmentQuality "inadequate" ; :fromSource :r2 .' + REPORT + ' :r2 a :TextReport ; :filename "b.txt" .',
    MASKED + segs(35, 37) + ' :p a :PostAndCore ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    MASKED + segs(37) + CROWNS + ' :b a :Bridge ; :supportTooth :t35, :t37 ; :replacesTooth :t36 ; :fromSource :m .',
    MASKED + segs(35, 37) + ' :c a :Caries ; :aboutStructure :t36 ; :fromSource :r .' + REPORT,
    # an atrophy whose region holds only segmented teeth; a jaw lesion by a tooth another source gives a periapical lesion
    MASKED + segs(35, 37) + JAW + REPORT + ' :x a :JawAtrophy ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t35, :t37 .',
    GAP + JAW + REPORT + ' :x a :PathologicalLesion ; :aboutStructure :j ; :fromSource :r ; :relatedTooth :t37 . :l a :PeriapicalLesion ; :aboutStructure :t37 ; :fromSource :r2 .' + ' :r2 a :TextReport ; :filename "b.txt" .',
    # the info every finding gets on a tooth the mask does not segment, a tooth development pathology too
    MASKED + segs(35, 37) + REPORT + ' :x a :ToothDevelopmentPathology ; :aboutStructure :t36 ; :fromSource :r ; :eruptionStatus "impacted" .',
]


def test_shapes():
    for ttl in VALID:
        assert conforms(ttl), ttl
    for ttl in INVALID:
        assert not conforms(ttl), ttl
    for ttl in WARNING:
        assert not conforms(ttl, allow_infos=True) and conforms(ttl, allow_warnings=True), ttl
    for ttl in INFO:
        assert not conforms(ttl) and conforms(ttl, allow_infos=True), ttl
    # a root residue explains the segment of a tooth stated absent and its endodontic treatment: the one warning left
    # is the residue against the absence
    assert conforms(SEG + ' :a a :ToothAbsence ; :aboutStructure :t ; :fromSource :r . :x a :RootResidue ; :aboutStructure :t ; :fromSource :r . :e a :EndodonticTreatment ; :aboutStructure :t ; :fromSource :r .' + REPORT, results=True) == 1
    assert conforms(GAP + ' :a a :ToothAbsence ; :aboutStructure :t36 ; :fromSource :r . :x a :RootResidue ; :aboutStructure :t36 ; :fromSource :r . :e a :EndodonticTreatment ; :aboutStructure :t36 ; :fromSource :r .' + REPORT, results=True) == 1


if __name__ == "__main__":
    test_shapes()
    print("ok")
