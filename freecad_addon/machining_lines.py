"""
machining_lines.py - draw tool paths in a sketch without touching the part.

WHAT THIS FILE DOES
    In Mastercam, William draws "wireframe" lines wherever he needs a
    toolpath (a chamfer path, a slot down the middle of a part, a line to
    trim a casting) and then chains them. The lines live on their own
    level, apart from the solid model, and the model is never edited.

    FreeCAD can do the same, but it takes many steps: make a sketch, pick
    its plane, set its height, keep it out of the model's body. This file
    does it in one click:

      create_machining_line(job)
          makes a new empty sketch, lying flat at the top of the part, and
          files it in a "<job> machining lines" group linked to the job.
          (Mastercam calls this group a level.) The part model, its body
          and the job's Model are left alone.

    Then the "Cut along line" button (commands.py) runs FreeCAD's own
    Engrave operation on the selected sketch: the tool centre follows the
    line, like a Mastercam contour with cutter compensation off. A closed
    shape can instead go to a Profile, which offsets it by the tool radius.

WHERE IT FITS
    commands.py ("Machining line" button)
        -> machining_lines.py  (you are here)
        -> an ordinary FreeCAD sketch
        -> FreeCAD's Engrave / Profile operation -> haas_vf3 post

    Only the functions marked "needs FreeCAD" import it, and only inside
    themselves, so the plain helpers are tested without FreeCAD
    (tests/test_machining_lines.py) and the whole file is checked inside
    FreeCAD by examples/freecad_addon_smoke_test.py.

READ BEFORE THIS
    freecad_addon/haas_vf3_post.py (duck typing, importing FreeCAD inside a
    function).

WHY NOT PUT THE SKETCH IN THE JOB'S "Model" FOLDER?
    FreeCAD sizes the stock and the operations' default heights from
    everything in Model, so a line drawn past the part edge (a lead-off
    line, for example) would quietly grow the stock. FreeCAD's job tree only shows its own folders (Model,
    Stock, Tools, Operations), so a separate group linked to the job is
    the cleanest place that changes nothing FreeCAD relies on.

WHY AT THE TOP OF THE PART?
    FreeCAD's Engrave takes its start depth from the height of the sketch.
    A sketch at the part's top face starts cutting at the top of the part
    with no setting to change, and it is drawn where William can see it.

NEW CONCEPTS IN THIS FILE
    * FreeCAD documents and objects: doc.addObject("Sketcher::SketchObject",
      name) creates an object; .Label is the name you see in the tree,
      .Name the fixed internal one. https://wiki.freecad.org/Scripted_objects
    * Placement: an object's position and rotation in 3D.
      https://wiki.freecad.org/Placement
    * Dynamic properties: obj.addProperty(type, name, group) gives any
      FreeCAD object a new saved setting; we add one to the job to remember
      its machining-lines group.
      https://wiki.freecad.org/FeaturePython_Custom_Properties
    * Regular expressions: re.fullmatch reads the number out of
      "Machining line 12". https://docs.python.org/3/library/re.html
"""

import re

# The job setting (a FreeCAD "dynamic property") that remembers the group.
GROUP_PROPERTY = "MachiningLines"
# Which section of the job's Property view the setting is listed under.
PROPERTY_SECTION = "Haas VF-3"

LINE_LABEL = "Machining line"


def group_label(job_label):
    """
    The tree name of a job's machining-lines group.

    Worked example:
        >>> group_label("Bracket op1")
        'Bracket op1 machining lines'
    """
    return f"{job_label} machining lines"


def next_line_label(existing_labels):
    """
    The name for a new machining line: one more than the highest so far.

    Inputs:
        existing_labels -- the labels already in the group (any strings).
    Output:
        "Machining line N". Numbers are never reused, so a line deleted
        and redrawn can't be confused with the old one in an operation's
        list of base geometry.

    Worked example:
        >>> next_line_label([])
        'Machining line 1'
        >>> next_line_label(["Machining line 1", "Machining line 3", "Notes"])
        'Machining line 4'
    """
    numbers = [0]
    for label in existing_labels:
        found = re.fullmatch(rf"{LINE_LABEL} (\d+)", label)
        if found:
            numbers.append(int(found.group(1)))
    return f"{LINE_LABEL} {max(numbers) + 1}"


def part_top_z(job):
    """
    Height of the top of the job's part, in mm (FreeCAD's unit).

    Inputs:
        job -- a FreeCAD CAM job. Read through duck typing: its .Model
               folder holds the part(s), each with a .Shape.BoundBox.
    Output:
        The highest Z of all the parts, or 0.0 if the job has none.

    Worked example (stand-in objects; see tests/test_haas_vf3_post.py):
        >>> from types import SimpleNamespace as Obj
        >>> part = Obj(Shape=Obj(BoundBox=Obj(ZMax=12.7)))
        >>> part_top_z(Obj(Model=Obj(Group=[part])))
        12.7
    """
    tops = [obj.Shape.BoundBox.ZMax for obj in job.Model.Group if hasattr(obj, "Shape")]
    return max(tops) if tops else 0.0


def machining_lines_group(job, create=True):
    """
    The job's machining-lines group, made on first use (needs FreeCAD).

    Inputs:
        job    -- a FreeCAD CAM job.
        create -- make the group if the job has none yet.
    Output:
        The App::DocumentObjectGroup, or None if there is none and
        create is False.
    """
    group = getattr(job, GROUP_PROPERTY, None)
    if group is not None or not create:
        return group
    if not hasattr(job, GROUP_PROPERTY):
        job.addProperty("App::PropertyLink", GROUP_PROPERTY, PROPERTY_SECTION,
                        "Sketches of machining lines for this job")
    group = job.Document.addObject("App::DocumentObjectGroup", "MachiningLines")
    group.Label = group_label(job.Label)
    setattr(job, GROUP_PROPERTY, group)
    return group


def create_machining_line(job):
    """
    Add a new, empty machining-line sketch to a job (needs FreeCAD).

    Inputs:
        job -- a FreeCAD CAM job.
    Output:
        The new Sketcher::SketchObject, lying in the XY plane at the top
        of the part, filed in the job's machining-lines group. The caller
        (commands.py) opens it for drawing.

    The sketch is in the XY plane because the post only writes G17 (XY
    plane) arcs: a line drawn in any other plane could not be posted.
    """
    import FreeCAD  # only available inside FreeCAD

    group = machining_lines_group(job)
    sketch = job.Document.addObject("Sketcher::SketchObject", "MachiningLine")
    sketch.Label = next_line_label([obj.Label for obj in group.Group])
    sketch.Placement = FreeCAD.Placement(FreeCAD.Vector(0, 0, part_top_z(job)),
                                         FreeCAD.Rotation())
    group.addObject(sketch)
    job.Document.recompute()
    return sketch
