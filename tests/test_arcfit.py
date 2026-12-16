"""
test_arcfit.py - prove arc fitting makes programs smaller WITHOUT moving the tool.

WHAT THIS FILE DOES
    Arc fitting changes the path the tool takes, so "it runs" is not good
    enough. These tests measure two things:

      1. ACCURACY. Every point FreeCAD computed must lie within the
         tolerance of the fitted path, and the fitted path must stay close
         to FreeCAD's original chords. We check this on the fitter's own
         output AND on the finished G-code, read back line by line, so the
         rounding to 0.0001 in is included.
      2. SIZE. A circle, an adaptive-style trochoidal path and a long
         straight line must come out with far fewer lines and bytes.

    Plus the safety rules: sharp corners stay sharp, ramps and feed changes
    are left alone, and nothing fits when the tolerance is too tight.

WHERE IT FITS
    Runs with `python -m pytest`. Tests haas_post/arcfit.py, its use in
    toolpath.post_job(), and haas_post/program_size.py.

READ BEFORE THIS
    haas_post/arcfit.py, haas_post/program_size.py, test_toolpath.py.

NEW CONCEPTS IN THIS FILE
    * Path generators for tests: small functions that make the kind of
      point lists CAM produces (circles, trochoids), with a known true
      shape, so we can measure error against the truth.
    * Reading our own output back: read_moves() is a tiny G-code reader.
      Checking the final text, not just the Python objects, catches
      mistakes in formatting and rounding too.
    * pytest.mark.parametrize runs one test with several inputs.
      https://docs.pytest.org/en/stable/how-to/parametrize.html
"""

import math
import re

import pytest

from haas_post import Operation, ToolChange, post_job
from haas_post.arcfit import DEFAULT_TOLERANCE_IN, fit_arcs
from haas_post.program_size import compact_program, size_report

MM = 25.4  # mm per inch, for building FreeCAD-style (mm) test paths
TOL = DEFAULT_TOLERANCE_IN  # 0.0005 in


# ----------------------------------------------------------------------
# Test paths, in inches. Each is a list of (x, y) points.
# ----------------------------------------------------------------------

def chord_step(radius, sag):
    """Angle step (radians) so each chord sags `sag` inside the circle."""
    return 2 * math.acos(1 - sag / radius)


def circle_points(cx, cy, radius, start_angle, sweep, sag=0.0001):
    """Points on a circle, as a CAM system would chop it into chords."""
    steps = max(1, math.ceil(abs(sweep) / chord_step(radius, sag)))
    return [(cx + radius * math.cos(start_angle + sweep * k / steps),
             cy + radius * math.sin(start_angle + sweep * k / steps))
            for k in range(steps + 1)]


def trochoid_points(loops=20, loop_radius=0.2, advance=0.05, sag=0.0001):
    """An adaptive-clearing style path: circles that creep along X."""
    points = []
    for loop in range(loops):
        circle = circle_points(loop * advance, 0.0, loop_radius, -math.pi / 2, 2 * math.pi, sag)
        points.extend(circle if not points else circle[1:])
    return points


def spiral_points(turns=3, start_radius=0.1, pitch=0.1, sag=0.0001):
    """An Archimedean spiral: smooth, but NOT made of true arcs."""
    points = []
    angle = 0.0
    while angle < turns * 2 * math.pi:
        r = start_radius + pitch * angle / (2 * math.pi)
        points.append((r * math.cos(angle), r * math.sin(angle)))
        angle += chord_step(r, sag)
    return points


def as_commands(points, z=-0.1, feed=30.0, scale=1.0):
    """
    Points -> FreeCAD-style commands: rapid above the start, plunge to z,
    then one G1 per point. Lengths are multiplied by scale (MM for mm).
    """
    x0, y0 = points[0]
    commands = [("G0", {"X": x0 * scale, "Y": y0 * scale, "Z": 0.1 * scale}),
                ("G1", {"Z": z * scale, "F": feed})]
    for x, y in points[1:]:
        commands.append(("G1", {"X": x * scale, "Y": y * scale, "Z": z * scale, "F": feed}))
    return commands


# ----------------------------------------------------------------------
# Measuring a fitted path
# ----------------------------------------------------------------------

def pieces_of(commands):
    """
    Turn motion commands into a list of drawable pieces, starting at the
    first command's point: ("line", start, end) or ("arc", start, end,
    centre, ccw). Rapids are included as lines (they are part of the path).
    """
    pieces = []
    here = None
    for name, params in commands:
        x = params.get("X", here[0] if here else None)
        y = params.get("Y", here[1] if here else None)
        if here is not None and name in ("G1", "G0"):
            pieces.append(("line", here, (x, y)))
        elif name in ("G2", "G3"):
            centre = (here[0] + params["I"], here[1] + params["J"])
            pieces.append(("arc", here, (x, y), centre, name == "G3"))
        here = (x, y)
    return pieces


def distance_to_piece(p, piece):
    """Shortest distance from point p to one line or arc piece."""
    if piece[0] == "line":
        (ax, ay), (bx, by) = piece[1], piece[2]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / length2))
        return math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy)
    _, start, end, centre, ccw = piece
    radius = math.hypot(start[0] - centre[0], start[1] - centre[1])
    a_start = math.atan2(start[1] - centre[1], start[0] - centre[0])
    a_end = math.atan2(end[1] - centre[1], end[0] - centre[0])
    a_p = math.atan2(p[1] - centre[1], p[0] - centre[0])
    if not ccw:  # walk the clockwise arc as a counter-clockwise one, backwards
        a_start, a_end = a_end, a_start
    sweep = (a_end - a_start) % (2 * math.pi)
    if (a_p - a_start) % (2 * math.pi) <= sweep:
        return abs(math.hypot(p[0] - centre[0], p[1] - centre[1]) - radius)
    return min(math.hypot(p[0] - start[0], p[1] - start[1]),
               math.hypot(p[0] - end[0], p[1] - end[1]))


def sample(piece, n=20):
    """n+1 points evenly along a piece."""
    if piece[0] == "line":
        (ax, ay), (bx, by) = piece[1], piece[2]
        return [(ax + (bx - ax) * k / n, ay + (by - ay) * k / n) for k in range(n + 1)]
    _, start, end, centre, ccw = piece
    radius = math.hypot(start[0] - centre[0], start[1] - centre[1])
    a0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
    a1 = math.atan2(end[1] - centre[1], end[0] - centre[0])
    sweep = (a1 - a0) % (2 * math.pi) if ccw else -((a0 - a1) % (2 * math.pi))
    return [(centre[0] + radius * math.cos(a0 + sweep * k / n),
             centre[1] + radius * math.sin(a0 + sweep * k / n)) for k in range(n + 1)]


def worst_point_error(points, pieces):
    """Largest distance from any original point to the fitted path."""
    return max(min(distance_to_piece(p, piece) for piece in pieces) for p in points)


def worst_path_error(points, pieces):
    """Largest distance from the fitted path to the original chords."""
    chords = [("line", a, b) for a, b in zip(points, points[1:])]
    return max(min(distance_to_piece(s, c) for c in chords)
               for piece in pieces for s in sample(piece))


def read_moves(program):
    """
    Read our own G-code back into (name, params) commands, in inches.

    Only what this post writes: G0-G3 with X Y Z I J F words, modal motion
    codes, comments in brackets. Everything else is skipped.
    """
    commands = []
    motion = None
    for line in program.splitlines():
        line = re.sub(r"\(.*?\)", "", line)
        if line.startswith("G53"):
            continue  # machine-coordinate moves are not part of the cut
        for code in re.findall(r"G(\d+)", line):
            if code in ("0", "1", "2", "3"):
                motion = "G" + code
        words = dict(re.findall(r"([XYZIJF])(-?[\d.]+)", line))
        if motion and any(axis in words for axis in "XY"):
            commands.append((motion, {k: float(v) for k, v in words.items() if k in "XYZIJ"}))
    return commands


# ----------------------------------------------------------------------
# Accuracy
# ----------------------------------------------------------------------

PATHS = {
    "circle": circle_points(0, 0, 1.0, 0, 2 * math.pi),
    "small circle": circle_points(0, 0, 0.1, 0, 2 * math.pi),
    "trochoid": trochoid_points(),
    "spiral": spiral_points(),
}


@pytest.mark.parametrize("name", PATHS)
def test_every_original_point_is_within_tolerance(name):
    points = PATHS[name]
    fitted = fit_arcs(as_commands(points), TOL, 5.0)
    assert worst_point_error(points, pieces_of(fitted)) <= TOL + 1e-9


@pytest.mark.parametrize("name", PATHS)
def test_fitted_path_stays_close_to_the_original_chords(name):
    # The other direction: every point along the NEW path is within the
    # tolerance of FreeCAD's chords (sampled, so allow a hair extra).
    points = PATHS[name]
    fitted = fit_arcs(as_commands(points), TOL, 5.0)
    assert worst_path_error(points, pieces_of(fitted)) <= TOL + 0.00001


@pytest.mark.parametrize("name", PATHS)
def test_posted_gcode_is_within_tolerance_after_rounding(name):
    # The real test: post in FreeCAD units (mm), read the G-code back, and
    # measure in inches. Rounding to 0.0001 in may add up to about
    # 0.0001 in to the error, so allow for it.
    points = PATHS[name]
    op = Operation("Fit", tuple(as_commands(points, scale=MM, feed=10.0)), coolant="None")
    program = post_job([ToolChange(1, 5000), op], 1, "fit")
    moves = read_moves(program)
    assert worst_point_error(points, pieces_of(moves)) <= TOL + 0.00015


def test_a_full_circle_is_split_into_half_circles_at_most():
    # 222 chords become two half circles, plus the one chord left over
    # because each arc stops at the last point before 180 degrees.
    fitted = fit_arcs(as_commands(PATHS["circle"]), TOL, 5.0)
    names = [name for name, _ in fitted]
    assert names == ["G0", "G1", "G3", "G3", "G1"]  # rapid, plunge, circle


def test_sharp_corners_stay_sharp():
    # A square traced with many points per side: each side must become one
    # straight G1 ending exactly on the corner, never an arc round it.
    side = [k / 20 for k in range(21)]
    square = ([(s, 0.0) for s in side] + [(1.0, s) for s in side[1:]] +
              [(1 - s, 1.0) for s in side[1:]] + [(0.0, 1 - s) for s in side[1:]])
    fitted = fit_arcs(as_commands(square), TOL, 5.0)
    ends = [(p["X"], p["Y"]) for name, p in fitted[2:]]
    assert [name for name, _ in fitted[2:]] == ["G1"] * 4
    assert ends == [(1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]


def test_a_long_chord_across_a_corner_is_not_turned_into_a_bulge():
    # Three long straight moves around a hexagon's corners lie exactly on a
    # circle, but each chord sags far more than the guard allows.
    hexagon = [(math.cos(k * math.pi / 3), math.sin(k * math.pi / 3)) for k in range(4)]
    fitted = fit_arcs(as_commands(hexagon), TOL, 5.0)
    assert [name for name, _ in fitted] == ["G0", "G1", "G1", "G1", "G1"]


def test_a_noisy_path_is_still_held_to_the_tolerance():
    # Points jittered by 0.001 in, twice the tolerance: long arcs can't
    # fit, little is saved, and every point is still within 0.0005 in.
    points = [(x + 0.001 * (-1) ** k, y)
              for k, (x, y) in enumerate(circle_points(0, 0, 1.0, 0, math.pi / 2))]
    fitted = fit_arcs(as_commands(points), TOL, 5.0)
    assert len(fitted) > len(points) / 4
    assert worst_point_error(points, pieces_of(fitted)) <= TOL + 1e-9
    assert worst_path_error(points, pieces_of(fitted)) <= TOL + 0.00001


def test_radius_limit():
    # A 10 in radius arc is over the 5 in limit: it stays lines.
    points = circle_points(0, 0, 10.0, 0, 0.2)
    fitted = fit_arcs(as_commands(points), TOL, 5.0)
    assert not any(name in ("G2", "G3") for name, _ in fitted)


# ----------------------------------------------------------------------
# What must never change
# ----------------------------------------------------------------------

def test_ramps_rapids_and_existing_arcs_pass_through_unchanged():
    commands = [
        ("G0", {"X": 0.0, "Y": 0.0, "Z": 1.0}),
        ("G1", {"X": 1.0, "Y": 0.0, "Z": 0.5, "F": 5.0}),  # ramp
        ("G1", {"X": 2.0, "Y": 0.0, "Z": 0.0, "F": 5.0}),  # ramp
        ("G2", {"X": 3.0, "Y": 0.0, "I": 0.5, "J": 0.0, "F": 5.0}),
        ("(a comment)", {}),
        ("G0", {"Z": 1.0}),
    ]
    assert fit_arcs(commands, TOL, 5.0) == commands


def test_feed_changes_stay_on_the_same_move():
    # Five collinear moves; the feed changes on the third. The two halves
    # merge separately, and the new feed still starts at X2.
    commands = [("G0", {"X": 0.0, "Y": 0.0, "Z": 0.0})] + [
        ("G1", {"X": float(x), "Y": 0.0, "F": 5.0 if x <= 2 else 9.0}) for x in range(1, 6)]
    assert fit_arcs(commands, TOL, 5.0) == [
        ("G0", {"X": 0.0, "Y": 0.0, "Z": 0.0}),
        ("G1", {"X": 2.0, "Y": 0.0, "F": 5.0}),
        ("G1", {"X": 5.0, "Y": 0.0, "F": 9.0}),
    ]


def test_a_move_without_f_keeps_the_feed_already_in_force():
    # The run starts with no F (feed 5 still in force), then states F9:
    # that is a feed change, so the F9 move must not be merged backwards.
    commands = [
        ("G0", {"X": 0.0, "Y": 0.0, "Z": 0.0}),
        ("G1", {"Z": -1.0, "F": 5.0}),
        ("G1", {"X": 1.0, "Y": 0.0}),
        ("G1", {"X": 2.0, "Y": 0.0}),
        ("G1", {"X": 3.0, "Y": 0.0, "F": 9.0}),
    ]
    fitted = fit_arcs(commands, TOL, 5.0)
    assert fitted[-2:] == [("G1", {"X": 2.0, "Y": 0.0}), ("G1", {"X": 3.0, "Y": 0.0, "F": 9.0})]


@pytest.mark.parametrize("comp", ["G41", "G42", "G40"])
def test_cutter_comp_lead_in_is_never_merged_with_the_wall(comp):
    # G41/G42/G40 act over the next straight XY move. If the short lead-in
    # were merged with the collinear wall after it, comp would ramp on
    # along the whole wall. The lead-in must pass through as written.
    commands = [
        ("G0", {"X": 0.0, "Y": -0.5, "Z": 0.0}),
        (comp, {"D": 4} if comp != "G40" else {}),
        ("G1", {"X": 0.0, "Y": -0.25, "F": 5.0}),  # lead-in
        ("G1", {"X": 0.0, "Y": 1.0, "F": 5.0}),  # wall, collinear
        ("G1", {"X": 0.0, "Y": 2.25, "F": 5.0}),
    ]
    assert fit_arcs(commands, TOL, 5.0) == [
        commands[0], commands[1], commands[2],
        ("G1", {"X": 0.0, "Y": 2.25, "F": 5.0}),  # the wall alone may merge
    ]


def test_a_canned_cycle_moves_the_start_point_and_forgets_z():
    # After G81 X2 Y2 the tool is over the hole at (2, 2), at R or the
    # initial height, not at the old XY or at the cycle's Z (the bottom).
    # Moves after it must not be fitted from the old start point; they
    # pass through until a move states Z again.
    commands = [
        ("G0", {"X": 0.0, "Y": 0.0, "Z": 0.2}),
        ("G81", {"X": 2.0, "Y": 2.0, "Z": -0.5, "R": 0.1, "F": 3.0}),
        ("G80", {}),
        ("G1", {"X": 2.5, "Y": 2.0, "F": 5.0}),
        ("G1", {"X": 3.0, "Y": 2.0, "F": 5.0}),
        ("G1", {"X": 3.5, "Y": 2.0, "F": 5.0}),
    ]
    assert fit_arcs(commands, TOL, 5.0) == commands
    # Once Z is stated again, fitting starts from the hole's XY.
    restated = commands[:3] + [("G1", {"Z": 0.0, "F": 5.0})] + commands[3:]
    assert fit_arcs(restated, TOL, 5.0)[-1] == ("G1", {"X": 3.5, "Y": 2.0, "F": 5.0})
    assert len(fit_arcs(restated, TOL, 5.0)) == 5


def test_nothing_fits_before_the_position_is_known():
    commands = [("G1", {"X": float(x), "Y": 0.0, "F": 5.0}) for x in range(1, 5)]
    assert fit_arcs(commands, TOL, 5.0) == commands


def test_tolerance_must_be_positive():
    with pytest.raises(ValueError):
        fit_arcs([], 0, 5.0)


# ----------------------------------------------------------------------
# Size
# ----------------------------------------------------------------------

def post(points, arc_tolerance):
    op = Operation("Fit", tuple(as_commands(points, scale=MM, feed=10.0)), coolant="None")
    return post_job([ToolChange(1, 5000), op], 1, "fit", arc_tolerance=arc_tolerance)


@pytest.mark.parametrize("name, at_least", [
    ("circle", 0.95),  # 222 chords -> 2 arcs
    ("trochoid", 0.90),  # adaptive-style loops
    ("spiral", 0.80),  # not true arcs, still mostly fitted
])
def test_arc_fitting_shrinks_programs(name, at_least):
    before = size_report(post(PATHS[name], None))
    after = size_report(post(PATHS[name], TOL))
    # Count only the cutting moves: the header and footer (about 15 lines)
    # are the same in both programs.
    fixed = size_report(post(PATHS[name][:2], None))
    saved = 1 - (after["lines"] - fixed["lines"]) / (before["lines"] - fixed["lines"])
    assert saved >= at_least
    assert after["bytes"] < before["bytes"]


def test_arc_fitting_is_on_by_default_and_can_be_turned_off():
    points = PATHS["circle"]
    op = Operation("Fit", tuple(as_commands(points, scale=MM, feed=10.0)), coolant="None")
    default = post_job([ToolChange(1, 5000), op], 1, "fit")
    assert default == post(points, TOL)
    assert "G3" not in post(points, None)


def test_compact_program_saves_space_and_keeps_comments():
    program = post(PATHS["spiral"], None)
    compact = compact_program(program)
    # Mostly "X.1234 Y.5678" lines: one space in 14 characters, about 7%.
    assert size_report(compact)["bytes"] < 0.95 * size_report(program)["bytes"]
    assert "(T1)" in compact and "(FIT)" in compact
    # Same words in the same order: only the spaces went.
    assert compact.replace(" ", "") == program.replace(" ", "")
    assert " " not in compact.replace("(", "\n(").split("\n(")[0]


def test_compact_program_keeps_spaces_inside_comments():
    assert compact_program("(1/2 FLAT ENDMILL) G0 X1.\n") == "(1/2 FLAT ENDMILL)G0X1.\n"


def test_large_adaptive_path_fits_quickly():
    # 400 trochoid loops, ~70,000 chords: must finish in a few seconds.
    import time
    points = trochoid_points(loops=400)
    started = time.perf_counter()
    fitted = fit_arcs(as_commands(points), TOL, 5.0)
    assert time.perf_counter() - started < 10
    assert len(fitted) < len(points) / 20
