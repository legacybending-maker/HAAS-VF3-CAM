"""
freecad_job_demo.py - post a small FreeCAD-style job without FreeCAD.

WHAT THIS FILE DOES
    Builds, by hand, the same kind of data FreeCAD's CAM workbench hands
    the post: a work offset, two tool controllers and two operations, with
    every length in MILLIMETRES and every feed in mm PER SECOND (FreeCAD's
    internal units). Then it posts the job and prints the Haas program.

        Tool 1, 1/2 flat endmill: face a 2 x 0.4 in strip, 0.01 in deep.
        Tool 2, 1/4 flat endmill: helix down 0.1 in around a 1.25 in
        circle, then one flat lap to clean up the floor.

    Read the output next to the steps below: you can see the unit
    conversion, the XY-first move after each tool change, G43 on the
    first Z move, and the helix as a single G2 line with a Z word.

WHERE IT FITS
    A user of haas_post/toolpath.py. tests/test_toolpath.py checks this
    exact program against tests/expected_freecad_job_demo.nc.

READ BEFORE THIS
    haas_post/toolpath.py, examples/square_demo.py.

HOW TO RUN (from the repository's top folder)
    python examples/freecad_job_demo.py             prints the program
    python examples/freecad_job_demo.py O1002.nc    also saves it
"""

import sys
from pathlib import Path

# Same path fix as square_demo.py, so "python examples/..." finds haas_post.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from haas_post import Operation, ToolChange, WorkOffset, post_job  # noqa: E402

CLEAR = 15.0  # clearance height, mm above part zero (about 0.59 in)
SAFE = 5.0  # safe height before feeding down, mm (about 0.2 in)

# A 1/4 in (6.35 mm) tool going around a circle of radius 15.875 mm
# (0.625 in) centred at X25.4 Y25.4 mm (1, 1 in). The tool starts on the
# circle's left-most point, so the centre is +15.875 mm away in X: I=15.875.
CX, CY, R = 25.4, 25.4, 15.875

FACE = Operation("Face", (
    ("(Face)", {}),  # FreeCAD's own comment: skipped by the post
    ("G0", {"Z": CLEAR}),  # FreeCAD's first move: Z only
    ("G0", {"X": -7.0, "Y": 0.0}),
    ("G0", {"Z": SAFE}),
    ("G1", {"Z": -0.254, "F": 5.0}),  # 5 mm/s = 11.81 IPM plunge
    ("G1", {"X": 57.8, "F": 20.0}),  # 20 mm/s = 47.24 IPM
    ("G1", {"Y": 10.16, "F": 20.0}),  # same feed: no F word repeated
    ("G1", {"X": -7.0, "F": 20.0}),
    ("G0", {"Z": CLEAR}),
), coolant="Flood")

HELIX = Operation("Helix bore", (
    ("G0", {"Z": CLEAR}),
    ("G0", {"X": CX - R, "Y": CY}),
    ("G0", {"Z": SAFE}),
    ("G1", {"Z": 0.0, "F": 5.0}),
    # One full turn, coming down 2.54 mm (0.1 in) as it goes round.
    ("G2", {"X": CX - R, "Y": CY, "Z": -2.54, "I": R, "J": 0.0, "K": 0.0, "F": 10.0}),
    # One flat turn at full depth to clean up the ramp left by the helix.
    ("G2", {"X": CX - R, "Y": CY, "I": R, "J": 0.0, "F": 10.0}),
    ("G0", {"Z": CLEAR}),
), coolant="Flood")

STEPS = [
    WorkOffset("G54"),
    ToolChange(1, 5000, "1/2 flat endmill"),
    FACE,
    ToolChange(2, 8000, "1/4 flat endmill"),
    HELIX,
]


def build_job_program():
    """
    Post the demo job and return the program text.

    Worked example:
        >>> build_job_program().splitlines()[1]
        'O1002 (FREECAD JOB DEMO)'
    """
    return post_job(STEPS, 1002, "FreeCAD job demo")


if __name__ == "__main__":
    program = build_job_program()
    print(program, end="")
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(program)
