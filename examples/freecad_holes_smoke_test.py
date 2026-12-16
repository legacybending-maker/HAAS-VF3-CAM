"""
freecad_holes_smoke_test.py - post real FreeCAD 1.1 Drilling and Tapping
operations through the haas_vf3 post.

WHAT THIS FILE DOES
    Runs INSIDE FreeCAD (not plain Python). It models a 3 x 2 in plate with
    four 5/16 in holes, makes a CAM job with three hole operations, prints
    the raw commands FreeCAD made for each one, then posts the job:

        Peck   FreeCAD Drilling op, peck on        -> G83 ... Q
        Spot   FreeCAD Drilling op, dwell on       -> G82 ... P
        Tap    FreeCAD Tapping op, 3/8-16 tap bit   -> G84, F = RPM x pitch

    It is how we checked what FreeCAD 1.1 really sends the post: a rapid
    to every hole, G98 before the first, and in G84 the thread PITCH (mm)
    in the F word. tests/test_cycles_and_comp.py copies those commands.

WHERE IT FITS
    A manual check, like examples/freecad_smoke_test.py; run it after
    changing hole handling in haas_post/toolpath.py or upgrading FreeCAD.
    pytest does not run it (CI has no FreeCAD).

READ BEFORE THIS
    examples/freecad_smoke_test.py (same set-up steps, explained there).

HOW TO RUN (from the repository's top folder)
    freecadcmd examples/freecad_holes_smoke_test.py

NEW CONCEPTS IN THIS FILE
    * FreeCAD tool bits from a file: ToolBit.from_file() reads a .fctb tool
      description (JSON), and attach_to_doc() puts the bit in the document
      so a tool controller can use it. https://wiki.freecad.org/CAM_ToolBit
    * Part::MultiFuse: several solids joined into one (the four hole
      cylinders), so one Part::Cut removes them all.
      https://wiki.freecad.org/Part_Union
"""

import pathlib
import runpy

import FreeCAD

# Careful: FreeCAD's CAM package is ALSO called "Path" (import Path.Op...),
# so here we write pathlib.Path in full instead of `from pathlib import
# Path`, which the CAM import below would silently replace.
REPO = pathlib.Path(__file__).resolve().parent.parent
INCH = 25.4  # FreeCAD models in mm
HOLES = [(0.5, 0.5), (2.5, 0.5), (2.5, 1.5), (0.5, 1.5)]  # inches

# 1. Install the loader so FreeCAD can find the "haas_vf3" post.
runpy.run_path(str(REPO / "freecad_addon" / "install_post.py"), run_name="__main__")

# 2. A plate with four holes through it.
doc = FreeCAD.newDocument("HaasHolesTest")
plate = doc.addObject("Part::Box", "Plate")
plate.Length, plate.Width, plate.Height = 3 * INCH, 2 * INCH, 0.75 * INCH
cylinders = []
for n, (x, y) in enumerate(HOLES):
    cylinder = doc.addObject("Part::Cylinder", f"Hole{n}")
    cylinder.Radius, cylinder.Height = 0.3125 / 2 * INCH, 2 * INCH
    cylinder.Placement.Base = FreeCAD.Vector(x * INCH, y * INCH, -0.5 * INCH)
    cylinders.append(cylinder)
holes = doc.addObject("Part::MultiFuse", "Holes")
holes.Shapes = cylinders
part = doc.addObject("Part::Cut", "Part")
part.Base, part.Tool = plate, holes
doc.recompute()

# 3. The job. FreeCAD imports come after FreeCAD itself is loaded.
from Path.Main import Job  # noqa: E402
import Path.Op.Drilling  # noqa: E402
import Path.Op.Tapping  # noqa: E402
import Path.Tool.Controller as Controller  # noqa: E402
from Path.Tool.toolbit import ToolBit  # noqa: E402
from Path.Post.Processor import PostProcessorFactory  # noqa: E402

job = Job.Create("Job", [part])
job.Label = "Holes smoke test"
job.PostProcessor = "haas_vf3"
job.PostProcessorArgs = "--number 9002"
drill_tc = job.Tools.Group[0]  # FreeCAD's default tool, standing in for a drill
drill_tc.SpindleSpeed = 2000
drill_tc.VertFeed = "3 mm/s"  # 7.09 IPM

# The Drilling ops are made BEFORE the tap's tool controller exists: with
# two possible tools and no GUI, FreeCAD 1.1 cannot ask which one to use.
peck = Path.Op.Drilling.Create("Peck")
peck.PeckEnabled, peck.PeckDepth = True, "0.1 in"
spot = Path.Op.Drilling.Create("Spot")
spot.DwellEnabled, spot.DwellTime = True, 0.3  # seconds
for op in (peck, spot):
    op.ToolController, op.CoolantMode = drill_tc, "Flood"

# A 3/8-16 tap from FreeCAD's own tool library; its file leaves Pitch at 0.
tap_dir = pathlib.Path(Path.Op.Tapping.__file__).resolve().parents[2] / "Tools" / "Bit"
tap_bit = ToolBit.from_file(tap_dir / "375-16_Tap.fctb").attach_to_doc(doc=doc)
tap_bit.Pitch = "0.0625 in"  # 16 threads per inch
tap_tc = Controller.Create("TC: 3/8-16 tap", tool=tap_bit, toolNumber=3)
tap_tc.SpindleSpeed = 500
job.Proxy.addToolController(tap_tc)
tap = Path.Op.Tapping.Create("Tap")
tap.ToolController, tap.CoolantMode = tap_tc, "Flood"
doc.recompute()

# 4. What FreeCAD made (mm, mm/s; in G84, F is the pitch in mm).
for op in (peck, spot, tap):
    print(f"==== {op.Label}: FreeCAD's commands")
    for command in op.Path.Commands:
        print("   ", command.Name, {k: round(v, 4) for k, v in command.Parameters.items()})

# 5. Post it. Expect one short line per hole after the first, and
#    F31.25 on the G84 line (500 RPM x 1/16 in).
processor = PostProcessorFactory.get_post_processor(job, "haas_vf3")
[(_, gcode)] = processor.export()
print(gcode)
FreeCAD.closeDocument(doc.Name)
