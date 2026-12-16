"""
drill_tap_demo.py - a hole-making job: spot, peck drill, tap, then a
profile with cutter comp on two parts (G54 and G55).

WHAT THIS FILE DOES
    Builds, by hand, the commands FreeCAD 1.1's Drilling, Tapping and
    Profile operations produce for a 3 x 2 in plate with four 1/4-20
    tapped holes, in FreeCAD's units (mm and mm/s), then posts the job:

        T1  90 deg spot drill   G82, dwell 0.3 s at the bottom
        T2  #7 drill (.201)     G83 peck, 0.1 in pecks, 0.6 in deep
        T3  1/4-20 tap          G84 rigid tap at 600 RPM (F30.)
        T4  1/2 flat endmill    outside profile, climb cut, G41 D4,
                                on the part in G54 and again in G55

    Read the output next to the steps below. Each hole after the first
    costs one short line; FreeCAD's rapids between holes are gone; G80
    ends every cycle; G41 and G40 sit on the straight lead-in and lead-out
    moves; and the move from G54 to G55 lifts to machine Z home first.

WHERE IT FITS
    A user of haas_post/toolpath.py. tests/test_cycles_and_comp.py checks
    this exact program against tests/expected_drill_tap_demo.nc. It is the
    file to show William: does it read like his proven programs?

READ BEFORE THIS
    examples/freecad_job_demo.py, then the "Canned cycles" and "Cutter
    compensation" sections of haas_post/writer.py.

HOW TO RUN (from the repository's top folder)
    python examples/drill_tap_demo.py             prints the program
    python examples/drill_tap_demo.py O1003.nc    also saves it
"""

import sys
from pathlib import Path

# Same path fix as square_demo.py, so "python examples/..." finds haas_post.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from haas_post import Operation, ToolChange, WorkOffset, post_job  # noqa: E402

IN = 25.4  # FreeCAD works in mm: write inch values as e.g. 0.5 * IN

CLEAR = 1.0 * IN  # clearance height
SAFE = 0.5 * IN  # safe height: the drilling cycles' initial point (G98)
R_PLANE = 0.1 * IN  # where each cycle starts feeding

# Hole centres on the 3 x 2 in plate (part zero at its lower-left corner),
# in the order FreeCAD would sort them: a short zig-zag.
HOLES = [(0.5, 0.5), (2.5, 0.5), (2.5, 1.5), (0.5, 1.5)]


def hole_cycle(code, depth, **words):
    """
    FreeCAD 1.1's Drilling operation, for every hole in HOLES.

    It writes: clearance, G98, then per hole "G0 X Y" (plus a rapid to safe
    height before the first), the cycle line, and G80 at the end.

    Inputs:
        code  -- "G81", "G82", "G83" or "G73".
        depth -- hole bottom, inches (negative).
        words -- extra cycle words in FreeCAD units, e.g. Q=2.54, F=3.0.
    Output:
        A tuple of (name, params) commands, mm and mm/s.

    Worked example:
        >>> hole_cycle("G81", -0.25, F=3.0)[4][0]
        'G0'
    """
    commands = [("(Begin Drilling)", {}), ("G90", {}), ("G0", {"Z": CLEAR}), ("G98", {})]
    for n, (x, y) in enumerate(HOLES):
        commands.append(("G0", {"X": x * IN, "Y": y * IN}))
        if n == 0:
            commands.append(("G0", {"Z": SAFE}))
        commands.append((code, {"X": x * IN, "Y": y * IN, "Z": depth * IN,
                                "R": R_PLANE, **words}))
    commands.append(("G80", {}))
    return tuple(commands)


def tapping(depth, pitch_mm, rpm):
    """
    FreeCAD 1.1's Tapping operation: like drilling, but each hole's rapid
    also comes down to the start height, and G84 carries the PITCH (mm per
    turn) in F and the spindle speed in S.

    Worked example:
        >>> tapping(-0.5, 1.27, 600)[3][1]["F"]
        1.27
    """
    commands = [("G0", {"Z": CLEAR}), ("G90", {}), ("G98", {})]
    for x, y in HOLES:
        commands.append(("G0", {"X": x * IN, "Y": y * IN, "Z": SAFE}))
        commands.append(("G84", {"X": x * IN, "Y": y * IN, "Z": depth * IN,
                                 "R": R_PLANE, "S": float(rpm), "F": pitch_mm}))
    commands.append(("G80", {}))
    return tuple(commands)


# The profile: the 1/2 in tool's CENTRE runs 0.25 in outside the 3 x 2
# plate, clockwise (a climb cut on an outside wall), with G41 so the
# operator can trim size with the D4 wear offset. The lead-in and
# lead-out are straight 0.5 in lines, where the control turns comp on/off.
LO, HI_X, HI_Y = -0.25, 3.25, 2.25
PROFILE = Operation("Profile outside", (
    ("G0", {"Z": CLEAR}),
    ("G0", {"X": LO * IN, "Y": -0.75 * IN}),
    ("G0", {"Z": SAFE}),
    ("G1", {"Z": -0.25 * IN, "F": 4.0}),
    ("G41", {"D": 4.0}),
    ("G1", {"X": LO * IN, "Y": LO * IN, "F": 12.0}),  # lead-in, comp on
    ("G1", {"Y": HI_Y * IN, "F": 12.0}),
    ("G1", {"X": HI_X * IN, "F": 12.0}),
    ("G1", {"Y": LO * IN, "F": 12.0}),
    ("G1", {"X": LO * IN, "F": 12.0}),
    ("G40", {}),
    ("G1", {"X": -0.75 * IN, "F": 12.0}),  # lead-out, comp off
    ("G0", {"Z": CLEAR}),
), coolant="Flood")

STEPS = [
    WorkOffset("G54"),
    ToolChange(1, 2500, "1/2 90 deg spot drill"),
    Operation("Spot drill", hole_cycle("G82", -0.13, P=0.3, F=2.0), coolant="Flood"),
    ToolChange(2, 2000, "#7 drill .201"),
    Operation("Peck drill", hole_cycle("G83", -0.6, Q=0.1 * IN, F=3.0), coolant="Flood"),
    ToolChange(3, 600, "1/4-20 tap"),
    Operation("Tap 1/4-20", tapping(-0.5, IN / 20, 600), coolant="Flood"),
    ToolChange(4, 4000, "1/2 flat endmill"),
    PROFILE,
    WorkOffset("G55"),  # the second part, same tool: lift, move over
    PROFILE,
]


def build_drill_tap_program():
    """
    Post the demo job and return the program text.

    Worked example:
        >>> build_drill_tap_program().splitlines()[1]
        'O1003 (DRILL AND TAP DEMO)'
    """
    return post_job(STEPS, 1003, "Drill and tap demo")


if __name__ == "__main__":
    program = build_drill_tap_program()
    print(program, end="")
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(program)
