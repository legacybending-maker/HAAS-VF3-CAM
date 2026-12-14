"""
freecad_smoke_test.py - post a real FreeCAD 1.1 CAM job, no clicking needed.

WHAT THIS FILE DOES
    Runs INSIDE FreeCAD (not plain Python). It models a 2 x 1 x 0.5 in
    block with a 3/4 in hole, makes a CAM job with a Profile and a Helix
    operation, installs the haas_vf3 post, posts the job, and prints the
    program. It proves the whole chain works with FreeCAD's real objects,
    not just with the stand-ins in tests/test_haas_vf3_post.py.

    Then it posts the job again with the spindle speed left at 0, to show
    that a refusal comes back as a message and no program.

WHERE IT FITS
    A manual check, run after changing freecad_addon/ or upgrading
    FreeCAD. pytest does not run it (CI has no FreeCAD).

READ BEFORE THIS
    freecad_addon/haas_vf3_post.py, freecad_addon/install_post.py.

HOW TO RUN (from the repository's top folder)
    freecadcmd examples/freecad_smoke_test.py
    (On Windows: "C:\\Program Files\\FreeCAD 1.1\\bin\\freecadcmd.exe" ...)
    It installs the loader into your FreeCAD macro folder, exactly as
    install_post.py does, and creates a throw-away document.

NEW CONCEPTS IN THIS FILE
    * Scripting FreeCAD: every button in the CAM workbench is Python
      underneath, so a script can build a part and a job the same way.
      https://wiki.freecad.org/CAM_scripting
    * Part::Cut: a boolean "box minus cylinder" solid.
      https://wiki.freecad.org/Part_Cut
"""

import runpy
from pathlib import Path

import FreeCAD

REPO = Path(__file__).resolve().parent.parent
INCH = 25.4  # FreeCAD models in mm

# 1. Install the loader so FreeCAD can find the "haas_vf3" post.
runpy.run_path(str(REPO / "freecad_addon" / "install_post.py"), run_name="__main__")

# 2. A block with a hole through it.
doc = FreeCAD.newDocument("HaasSmokeTest")
block = doc.addObject("Part::Box", "Block")
block.Length, block.Width, block.Height = 2 * INCH, 1 * INCH, 0.5 * INCH
hole = doc.addObject("Part::Cylinder", "Hole")
hole.Radius, hole.Height = 0.375 * INCH, 1 * INCH
hole.Placement.Base = FreeCAD.Vector(1 * INCH, 0.5 * INCH, -0.25 * INCH)
part = doc.addObject("Part::Cut", "Part")
part.Base, part.Tool = block, hole
doc.recompute()

# 3. A CAM job with two operations on FreeCAD's default 5 mm endmill.
from Path.Main import Job  # noqa: E402  (FreeCAD's CAM modules, imported after FreeCAD)
import Path.Op.Helix  # noqa: E402
import Path.Op.Profile  # noqa: E402
from Path.Post.Processor import PostProcessorFactory  # noqa: E402

job = Job.Create("Job", [part])
job.Label = "Smoke test"
job.PostProcessor = "haas_vf3"
job.PostProcessorArgs = "--number 9001"
tool_controller = job.Tools.Group[0]
tool_controller.HorizFeed = "10 mm/s"  # 23.62 IPM
tool_controller.VertFeed = "5 mm/s"  # 11.81 IPM
for make in (Path.Op.Profile.Create, Path.Op.Helix.Create):
    op = make(make.__module__.split(".")[-1])  # "Profile", "Helix"
    op.ToolController = tool_controller
    op.CoolantMode = "Flood"


def post(rpm):
    """Set the spindle speed, recompute, post the job, return the G-code (or None)."""
    tool_controller.SpindleSpeed = rpm
    doc.recompute()
    processor = PostProcessorFactory.get_post_processor(job, "haas_vf3")
    [(_, gcode)] = processor.export()  # one section: the whole job
    return gcode


# 4. Post it. Expect a full program.
print(post(6000))

# 5. Spindle speed 0: expect the post's refusal, and None instead of a program.
print("With 0 RPM the post returned:", post(0))
FreeCAD.closeDocument(doc.Name)
