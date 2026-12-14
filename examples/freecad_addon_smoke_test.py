"""
freecad_addon_smoke_test.py - try the add-on's features on a real FreeCAD job.

WHAT THIS FILE DOES
    Runs INSIDE FreeCAD (not plain Python). It models a 2 x 1 x 0.5 in
    block, makes a CAM job with a Profile around it, then uses the add-on
    the way the toolbar buttons do:
      1. puts the "Finish wall" lead preset on the Profile, and checks the
         contour now starts in the middle of a long side with lead arcs;
      2. makes a machining line (a sketch at the top of the part, outside
         the job's Model) with a slot line drawn across the part, and an
         Engrave operation along it;
      3. posts the whole job with haas_vf3 and prints the program.
    It stops with an AssertionError if any of that did not happen.

WHERE IT FITS
    A manual check, run after changing freecad_addon/ or upgrading
    FreeCAD. pytest does not run it (CI has no FreeCAD). The buttons
    themselves (commands.py) are thin wrappers over the functions used here.

READ BEFORE THIS
    freecad_addon/lead_presets.py, freecad_addon/machining_lines.py,
    examples/freecad_smoke_test.py (same set-up, explained there).

HOW TO RUN (from the repository's top folder)
    freecadcmd examples/freecad_addon_smoke_test.py

NEW CONCEPTS IN THIS FILE
    * assert: stop with an error if something is not true. Handy in a
      script that checks itself. https://docs.python.org/3/reference/simple_stmts.html#assert
    * Part.LineSegment: one straight sketch line between two points.
      https://wiki.freecad.org/Sketcher_scripting
"""

import os
import pathlib
import runpy
import sys

import FreeCAD
import Part

# pathlib.Path, written out in full: FreeCAD's CAM code is a package that is
# ALSO called "Path", and `import Path.Op.Profile` below would replace a
# plain `Path` name imported from pathlib.
REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
INCH = 25.4

runpy.run_path(str(REPO / "freecad_addon" / "install_post.py"), run_name="__main__")

from freecad_addon import lead_presets, machining_lines  # noqa: E402

# 1. A 2 x 1 x 0.5 in block and a job with a Profile around it.
doc = FreeCAD.newDocument("HaasAddonSmokeTest")
block = doc.addObject("Part::Box", "Block")
block.Length, block.Width, block.Height = 2 * INCH, 1 * INCH, 0.5 * INCH
doc.recompute()

from Path.Main import Job  # noqa: E402
import Path.Op.Engrave  # noqa: E402
import Path.Op.Profile  # noqa: E402
from Path.Post.Processor import PostProcessorFactory  # noqa: E402

job = Job.Create("Job", [block])
job.Label = "Addon smoke test"
job.PostProcessor = "haas_vf3"
job.PostProcessorArgs = "--number 9002"
tool_controller = job.Tools.Group[0]  # FreeCAD's default 5 mm endmill
tool_controller.HorizFeed = "10 mm/s"
tool_controller.VertFeed = "5 mm/s"
tool_controller.SpindleSpeed = 6000
profile = Path.Op.Profile.Create("Profile")
profile.ToolController = tool_controller
profile.CoolantMode = "Flood"
doc.recompute()

# 2. William's "Finish wall" leads.
dressup = lead_presets.apply_preset(profile, lead_presets.PRESETS["Finish wall"])
moves = [(c.Name, dict(c.Parameters)) for c in dressup.Path.Commands]
arcs = [m for m in moves if m[0] in ("G2", "G3")]
assert arcs, "the dressup made no lead arcs"
assert profile.UseStartPoint, "enter on midpoint did not set a start point"
# The block's long sides are 50.8 mm; the middle is X = 25.4.
assert abs(profile.StartPoint.x - 25.4) < 0.01, profile.StartPoint
assert dressup.ExpressionEngine, "lead sizes are not tied to the tool"
print(f"Leads: {len(arcs)} arc moves, contour starts at X{profile.StartPoint.x:.2f} "
      f"Y{profile.StartPoint.y:.2f} mm, arc radius {dressup.RadiusIn}")

# 3. A machining line across the part, and an Engrave op along it.
sketch = machining_lines.create_machining_line(job)
sketch.addGeometry(Part.LineSegment(FreeCAD.Vector(-0.25 * INCH, 0.5 * INCH, 0),
                                    FreeCAD.Vector(2.25 * INCH, 0.5 * INCH, 0)))
doc.recompute()
assert sketch not in job.Model.Group, "the machining line ended up in the job's Model"
assert sketch.Placement.Base.z == 0.5 * INCH, "the sketch is not at the top of the part"
assert machining_lines.machining_lines_group(job, create=False).Group == [sketch]
engrave = Path.Op.Engrave.Create("Engrave")
engrave.ToolController = tool_controller
engrave.CoolantMode = "Flood"  # the post wants one coolant setting per tool
engrave.BaseShapes = [sketch]
engrave.setExpression("FinalDepth", None)
engrave.FinalDepth = 0.5 * INCH - 1.0  # a 1 mm deep slot
doc.recompute()
assert any(c.Name == "G1" for c in engrave.Path.Commands), "engrave made no cuts"
print(f"Machining line '{sketch.Label}' in '{sketch.InList[0].Label}', engraved.")

# The base Profile must now be inside the dressup, not posted on its own
# as well (that would cut the part twice, the second time with no leads).
assert profile not in job.Operations.Group, "the Profile would be posted twice"

# 4. Post the whole job.
processor = PostProcessorFactory.get_post_processor(job, "haas_vf3")
[(_, gcode)] = processor.export()
assert gcode and ("G2" in gcode or "G3" in gcode), "no arcs in the program"
print(gcode)
if os.environ.get("HAAS_SMOKE_OUTPUT"):  # optional: also save the program
    pathlib.Path(os.environ["HAAS_SMOKE_OUTPUT"]).write_text(gcode)
FreeCAD.closeDocument(doc.Name)
