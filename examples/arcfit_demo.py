"""
arcfit_demo.py - see how arc fitting shrinks an adaptive-style program.

WHAT THIS FILE DOES
    Builds an adaptive-clearing style path (circles that creep along X,
    the "trochoidal" loops FreeCAD's Adaptive operation makes), chopped
    into short G1 chords the way CAM output arrives. Then it posts the
    same path several ways and prints a table:

        tolerance (in)   lines   bytes   RS-232 bytes   compact bytes

    so you can see what each setting buys. (What it costs in accuracy is
    measured in tests/test_arcfit.py: never more than the tolerance.)

WHERE IT FITS
    A user of haas_post/toolpath.py (post_job's arc_tolerance) and
    haas_post/program_size.py. tests/test_arcfit.py checks the same ideas
    with hard limits.

READ BEFORE THIS
    haas_post/arcfit.py, haas_post/program_size.py.

HOW TO RUN (from the repository's top folder)
    python examples/arcfit_demo.py           size table
    python examples/arcfit_demo.py --show    also print the fitted program
"""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from haas_post import Operation, ToolChange, post_job  # noqa: E402
from haas_post.program_size import compact_program, size_report  # noqa: E402

MM = 25.4  # FreeCAD works in mm; the post converts to inches
LOOPS = 20  # trochoid loops
LOOP_RADIUS = 0.2  # in
ADVANCE = 0.05  # in, how far each loop moves along X (the stepover)
CHORD_SAG = 0.0001  # in, how far each chord sags inside the true circle
DEPTH = -0.1  # in
FEED_MM_S = 10.0  # 10 mm/s = 23.62 IPM

# The tolerances to compare. None = arc fitting off.
TOLERANCES = [None, 0.0002, 0.0005, 0.001, 0.002]


def trochoid_commands():
    """
    The demo path as FreeCAD-style commands (mm, mm/s).

    Output:
        (points, commands): points in inches for measuring error, and the
        list of (name, params) commands in mm.

    Worked example:
        >>> points, commands = trochoid_commands()
        >>> len(points), commands[0][0]
        (2001, 'G0')
    """
    step = 2 * math.acos(1 - CHORD_SAG / LOOP_RADIUS)  # angle per chord
    per_loop = math.ceil(2 * math.pi / step)
    points = []
    for loop in range(LOOPS):
        for k in range(per_loop + 1):
            if points and k == 0:
                continue  # each loop starts where the last one ended
            angle = -math.pi / 2 + 2 * math.pi * k / per_loop
            points.append((loop * ADVANCE + LOOP_RADIUS * math.cos(angle),
                           LOOP_RADIUS * math.sin(angle)))
    x0, y0 = points[0]
    commands = [("G0", {"X": x0 * MM, "Y": y0 * MM, "Z": 5.0}),
                ("G1", {"Z": DEPTH * MM, "F": FEED_MM_S})]
    commands += [("G1", {"X": x * MM, "Y": y * MM, "F": FEED_MM_S}) for x, y in points[1:]]
    return points, commands


def post(commands, tolerance):
    """Post the path with one tool; tolerance in inches or None."""
    op = Operation("Adaptive demo", tuple(commands), coolant="Flood")
    return post_job([ToolChange(1, 8000, "3/8 flat endmill"), op], 1002,
                    "arc fit demo", arc_tolerance=tolerance)


def main():
    """Print the size table (and the fitted program with --show)."""
    points, commands = trochoid_commands()
    print(f"{len(points) - 1} chords, each sagging {CHORD_SAG} in from the true circle\n")
    print(f"{'tolerance (in)':>15} {'lines':>7} {'bytes':>7} {'RS-232':>7} {'compact':>8}")
    for tolerance in TOLERANCES:
        program = post(commands, tolerance)
        size = size_report(program)
        compact = size_report(compact_program(program))["bytes"]
        label = "off" if tolerance is None else f"{tolerance:.4f}"
        print(f"{label:>15} {size['lines']:>7} {size['bytes']:>7} "
              f"{size['rs232_bytes']:>7} {compact:>8}")
    if "--show" in sys.argv:
        print()
        print(post(commands, 0.0005))


if __name__ == "__main__":
    main()
