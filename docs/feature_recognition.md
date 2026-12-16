# Feature recognition: design sketch

Status: **design only, nothing built yet.** Written Dec 2026 so William can
shape it before any code exists. Everything here is meant to change once
his list of everyday Mastercam features arrives.

## 1. What William gets

In Mastercam, William picks a solid and the software finds its holes and
pockets, then proposes toolpaths for them. He reviews the list, unticks
what he doesn't want, and gets ordinary toolpaths he can still edit.

Our version, in the CAM workbench:

1. Select the job and click **Find features**.
2. A panel lists what was found, grouped like this:

   | Feature | Size | Depth | Count | Template | Use |
   | --- | --- | --- | --- | --- | --- |
   | Through hole | 0.266 in | 0.50 in | 4 | "Drill 17/64 thru" | yes |
   | Tapped hole (from model thread) | 1/4-20 | 0.50 in | 2 | "Tap 1/4-20" | yes |
   | Pocket, 0.25 in corner radius | 2.0 x 1.5 in | 0.375 in | 1 | "Pocket rough + finish" | yes |
   | Slot | 0.50 in wide | 0.25 in | 1 | "Slot, 3/8 endmill" | yes |
   | Boss | 1.0 in dia | 0.25 in | 1 | (none matched) | no |

3. William changes a template or unticks a row, then clicks **Create**.
4. The add-on makes ordinary FreeCAD operations (Drilling, Pocket, Profile,
   Helix, Engrave) with the template's tools, feeds and leads, ordered to
   keep tool changes down. From then on they are normal operations: edit,
   simulate and post as usual.

The table lets William check the add-on's work before any toolpath
exists. That matters more than speed: a wrongly recognised feature that
nobody reviews becomes a scrapped part.

## 2. How it fits the architecture

```
"Find features" panel (freecad_addon/, needs FreeCAD)
   |  reads the job's model solid
   v
recognise(shape) -> [Feature, ...]        freecad_addon/features.py
   |  FreeCAD geometry in, plain dataclasses out
   v
match(features, templates) -> [Plan, ...] freecad_addon/feature_templates.py
   |  plain Python, no FreeCAD: tested like haas_post
   v
create_operations(job, plans)             ordinary FreeCAD CAM operations
   v
haas_vf3 post (unchanged)
```

The same rule as the rest of the add-on (ARCHITECTURE.md, section 7): the
recogniser only makes standard FreeCAD operations. It never writes G-code
and never talks to the post, so every safety check still applies.

The split into three steps keeps most of the logic testable without
FreeCAD. Only `recognise()` touches FreeCAD geometry; it returns plain
values that the tests can also build by hand.

## 3. The plain data

```python
@dataclass(frozen=True)
class Feature:
    kind: str            # "hole", "pocket", "slot", "boss", "face"
    size: tuple          # hole: (diameter,); pocket: (length, width, corner radius)
    depth: float         # inches, from the feature's top face
    top_z: float         # inches, model coordinates
    through: bool        # hole or pocket open at the bottom
    positions: tuple     # (x, y) of each identical copy, inches
    faces: tuple         # FreeCAD face names, e.g. ("Face12",), to build ops from

@dataclass(frozen=True)
class Template:
    name: str                 # "Drill 17/64 thru"
    kind: str                 # which Feature.kind it applies to
    size_range: tuple         # (min, max) of the main size, inches
    steps: tuple              # e.g. (("spot", "T5"), ("drill", "T12", "peck 0.05")),
                              #      (("rough", "T3", "Rough"), ("finish", "T3", "Finish wall"))
```

Templates are saved as a plain text file (JSON) in the repository, one
per shop standard, so William can edit them and git keeps their history.
The lead presets in `lead_presets.py` are referred to by name from a
template's finish step.

## 4. Recognition rules (first version)

All in the job's Z-up frame, so only features machinable from the top
(the VF-3 is a 3-axis vertical) are looked for. Faces facing elsewhere are
listed as "needs another setup" instead of being ignored silently.

| Feature | Rule | FreeCAD tools |
| --- | --- | --- |
| Hole | Cylindrical face, axis parallel to Z, material outside it. Through if its bottom edge is on the part's bottom face. | FreeCAD's own `Path.Base.Drillable.getDrillableTargets` already finds these; reuse it. |
| Tapped hole | A hole whose diameter is a standard tap drill **and** the model marks a thread (PartDesign Hole with "Threaded"). Never guess a thread from diameter alone. | `PartDesign::Hole` properties |
| Pocket | Planar floor facing +Z, closed loop of walls rising to a higher face. Corner radius = smallest concave wall radius. | `Part` face adjacency, `Face.Surface` type |
| Slot | A pocket whose outline is two parallel lines joined by two half circles of the same radius. | Edge types of the floor's outer wire |
| Boss | Planar top facing +Z, walls falling to a lower floor, material inside the walls. | As pocket, reversed |

Copies of the same feature (same kind, size and depth) are grouped, so
four identical holes become one row and one operation with four points.

## 5. What it depends on

- **Drilling and tapping in the post.** The Drilling operation writes
  canned cycles (G81/G83/G84), which the post refuses today. A parallel
  thread is adding them to `haas_post/`; hole templates are useful only
  after that lands.
- **William's tool library**: templates name tools by number, so the job
  needs his real tools set up (FreeCAD 1.1 tool library).
- **William's feature list**: which features he actually machines every
  day decides the build order. Holes are the likely first step because
  FreeCAD already recognises them and they are the most common.

## 6. Build order (proposal)

1. Holes only: recognise, group, match templates, make Drilling ops.
   Review panel with the table above.
2. Pockets and slots, using the lead presets for finish passes.
3. Bosses and faces.
4. Templates editor (until then: edit the JSON file).

## 7. Open questions for William

- Which Mastercam feature-based machining options does he use, and which
  defaults does he rely on (spot drill depth, chamfer with the spot, peck
  amount)?
- Does he want one operation per feature, or one per tool covering every
  feature that tool cuts (fewer tool changes, harder to edit)?
- What should happen with a feature no template matches: skip, or a
  generic roughing pass?
