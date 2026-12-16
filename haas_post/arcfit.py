"""
arcfit.py - replace runs of short straight cuts with arcs (G2/G3) and longer lines.

WHAT THIS FILE DOES
    FreeCAD's Adaptive clearing, 3D Surface and some profile paths describe
    curves as hundreds of tiny straight G1 moves. On the classic Haas
    control that hurts twice:

      * MEMORY. Every G1 is a line of text. A 1 in circle as 0.01 in
        chords is about 300 lines; as arcs it is 2 lines.
      * LOOK-AHEAD. The classic control plans only a few blocks ahead.
        Tiny blocks run out faster than it can read them, so the machine
        slows down and stutters ("data starving"), leaving witness marks.

    fit_arcs() reads a list of FreeCAD-style commands and returns a new
    list in which every run of short G1 moves that lies within a
    TOLERANCE of a circular arc becomes one G2/G3, and every run that lies
    within the tolerance of a straight line becomes one G1. Everything
    else (rapids, arcs FreeCAD already made, plunges, comments, anything
    the post may later refuse) passes through untouched, in order.

    ILLUSTRATION (tolerance 0.0005 in, points from a quarter circle):

        before:  G1 X1.     Y0.        after:  G3 X0. Y1. I-1. J0.
                 G1 X.9962  Y.0872
                 G1 X.9848  Y.1736
                 ... 15 more lines ...

WHERE IT FITS
    FreeCAD CAM job
        -> toolpath.post_job()  calls fit_arcs() on each operation's
                                commands, BEFORE converting mm to inches
        -> arcfit.py  <- you are here (pure geometry, no G-code text)
        -> toolpath.MoveTranslator -> writer.py -> G-code

    This file does not know about units. Coordinates and the tolerance
    just have to be in the same unit. toolpath.py, the only place units
    are converted, turns the inch tolerance into mm before calling here.

READ BEFORE THIS
    toolpath.py (what a "command" is), writer.py's arc() (what I and J mean).

NEW CONCEPTS IN THIS FILE
    * Tolerance-based fitting: we never ask "is this EXACTLY an arc?" (real
      CAM output never is). We ask "does every point lie within 0.0005 in
      of SOME arc?" The tolerance is the whole contract: the fitted path is
      never further than that from the path FreeCAD computed.
    * Circumcircle: exactly one circle passes through any three points
      that are not in a straight line. We put the circle through the run's
      first, middle and last points, then check all the others.
      https://en.wikipedia.org/wiki/Circumcircle#Cartesian_coordinates_2
    * Greedy algorithms: from each start point we take the LONGEST run
      that fits, then start again from where it ended. Simple, fast, and
      almost as good as a perfect search.
      https://en.wikipedia.org/wiki/Greedy_algorithm
    * math.atan2: the angle of a point around a centre, in radians, with
      the correct sign in every quadrant.
      https://docs.python.org/3/library/math.html#math.atan2
    * Inner functions and `nonlocal`: fit_arcs() defines flush() inside
      itself so it can share fit_arcs()'s variables; `nonlocal` lets the
      inner function assign to them.
      https://docs.python.org/3/reference/simple_stmts.html#the-nonlocal-statement
    * Generators are NOT used here on purpose: plain lists are easier to
      print and inspect while learning.
"""

import math

# The default fitting tolerance, in INCHES. 0.0005 in is 5 steps of the
# control's 0.0001 in resolution, the same allowance writer.py gives an
# arc's radius mismatch, and half of Mastercam's usual 0.001 in filter
# tolerance. Finer than this, a fitted arc would be lost in the control's
# own rounding; coarser, a finishing pass could show it on the part.
DEFAULT_TOLERANCE_IN = 0.0005

# Largest arc radius the fitter may write, in INCHES. Two reasons:
#   1. Nearly straight runs fit a huge circle (radius 500 in, say). That
#      is legal G-code but a straight G1 says the same thing more plainly.
#   2. writer.py's travel check counts an arc as its FULL circle's box
#      (generous on purpose, invariant 8). A 30 in radius arc would claim
#      60 in of Y travel and the VF-3 has 20, so a perfectly good program
#      would be refused. 5 in keeps any one arc's box to 10 x 10 in.
MAX_RADIUS_IN = 5.0

# Never sweep more than half a circle in one fitted arc. Near 360 degrees
# the start and end points almost meet, and one rounding step could turn
# "nearly a full circle" into "a tiny arc" or the other way round. Two
# half circles cost one extra line and remove that doubt entirely.
MAX_SWEEP = math.pi

# Replace a run with an arc only if it covers at least this many G1
# moves. Two chords are too few to be sure the shape is really an arc
# rather than a corner, and swapping 2 lines for 1 saves little.
MIN_ARC_MOVES = 3

# Cap on how many moves one fit may try to swallow. Each new point means
# re-checking every point in the run, so the work grows with the square
# of the run's length. 200 moves per fit keeps a 10,000-move adaptive
# path to well under a second, and a 200-move run is already a big win.
MAX_FIT_MOVES = 200

# Cutter compensation codes. On a Haas, G41/G42 (comp on) and G40 (comp
# off) take effect over the NEXT straight XY move: the lead-in or the
# lead-out. That move must stay exactly as FreeCAD wrote it. Merged with
# the wall after it, comp would ramp on along the whole wall instead of
# on the short lead-in, and the wall would be cut in the wrong place.
COMP_CODES = {"G40", "G41", "G42"}

# Two values closer than this are "the same" for Z heights and feeds
# (FreeCAD's floats can differ in the 12th decimal place).
SAME = 1e-9


# ----------------------------------------------------------------------
# Small geometry helpers. Points are (x, y) tuples.
# ----------------------------------------------------------------------

def circle_through(a, b, c):
    """
    The centre of the one circle through three points, or None if they
    lie on a straight line (a "circle" of infinite radius).

    Inputs:
        a, b, c -- (x, y) points, any length unit.
    Output:
        (x, y) of the centre, or None.

    Worked example: (1, 0), (0, 1) and (-1, 0) all lie on the unit circle.
        >>> circle_through((1, 0), (0, 1), (-1, 0))
        (0.0, 0.0)
        >>> circle_through((0, 0), (1, 1), (2, 2)) is None
        True
    """
    (ax, ay), (bx, by), (cx, cy) = a, b, c
    # d is twice the signed area of triangle a-b-c. Zero area means the
    # points are in a line and no circle goes through them.
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    return (ux + 0.0, uy + 0.0)  # + 0.0 turns -0.0 into 0.0 for tidy output


def distance_to_segment(p, a, b):
    """
    Shortest distance from point p to the straight segment a-b.

    Worked example: (1, 1) is 1 unit above the segment (0, 0)-(2, 0),
    and (3, 0) is 1 unit past its end.
        >>> distance_to_segment((1, 1), (0, 0), (2, 0))
        1.0
        >>> distance_to_segment((3, 0), (0, 0), (2, 0))
        1.0
    """
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return math.hypot(px - ax, py - ay)
    # t = how far along a->b the closest point is: 0 at a, 1 at b.
    # Clamping to 0..1 keeps the closest point ON the segment.
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _angle_step(centre, p, q):
    """Signed angle (radians) turned going from p to q around centre.

    Positive = counter-clockwise. Always between -pi and +pi.
    """
    a1 = math.atan2(p[1] - centre[1], p[0] - centre[0])
    a2 = math.atan2(q[1] - centre[1], q[0] - centre[0])
    step = a2 - a1
    # atan2 jumps from +pi to -pi on the negative X side; undo the jump.
    if step > math.pi:
        step -= 2 * math.pi
    elif step < -math.pi:
        step += 2 * math.pi
    return step


# ----------------------------------------------------------------------
# Does a run of points fit a line, or an arc?
# ----------------------------------------------------------------------

def line_fits(points, start, end, tolerance):
    """
    True if points[start..end] all lie within tolerance of the straight
    segment from points[start] to points[end], and go forward along it.

    "Forward" matters: a path that runs out and doubles back along the
    same line is NOT one straight move, even though every point is on it.

    Worked example: a slightly wobbly line (0.0002 off) fits at 0.0005.
        >>> pts = [(0, 0), (1, 0.0002), (2, 0), (3, -0.0002), (4, 0)]
        >>> line_fits(pts, 0, 4, 0.0005), line_fits(pts, 0, 4, 0.0001)
        (True, False)
    """
    a, b = points[start], points[end]
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length == 0:
        return False
    along_before = 0.0
    for k in range(start + 1, end):
        p = points[k]
        if distance_to_segment(p, a, b) > tolerance:
            return False
        along = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length
        if along < along_before - tolerance:
            return False  # went backwards along the line
        along_before = along
    return True


def arc_fit(points, start, end, tolerance, max_radius):
    """
    Try to fit one arc to points[start..end].

    Inputs:
        points     -- list of (x, y) points, the tool's path in order.
        start, end -- indexes of the run's first and last points.
        tolerance  -- largest allowed distance from the arc, same unit.
        max_radius -- refuse arcs bigger than this, same unit.
    Output:
        (centre, ccw) if every point AND the middle of every chord lies
        within tolerance of the arc, and the path turns steadily one way
        by no more than half a circle. Otherwise None. ccw is True for
        counter-clockwise (G3), False for clockwise (G2).

    WHY CHECK CHORD MIDDLES TOO
        The path FreeCAD asks for is the straight chords BETWEEN the
        points, not just the points. A chord is furthest from the arc at
        its middle, so checking points and chord middles keeps the whole
        new path within the tolerance of the whole old one. That is the
        promise to the machinist: the tool never goes more than 0.0005 in
        from where FreeCAD put it.

        We tried a looser rule first (let the arc bulge up to 10 x the
        tolerance from a chord, since FreeCAD's chords are themselves
        only an approximation of its curve). The accuracy tests caught it
        rounding the 0.05 in link between two adaptive loops into an arc
        0.002 in away from the straight move FreeCAD wanted. The strict
        rule has one cost: if FreeCAD's own chords sag more than the
        tolerance (a coarse path), nothing fits. Then raise the tolerance
        (--arc-tolerance) or make FreeCAD's path finer.

    Worked example: 41 points on a radius-1 circle, quarter turn CCW
    (each chord sags 0.0001 inside the circle, well within 0.0005).
        >>> pts = [(math.cos(k * math.pi / 80), math.sin(k * math.pi / 80))
        ...        for k in range(41)]
        >>> centre, ccw = arc_fit(pts, 0, 40, 0.0005, 5.0)
        >>> round(centre[0], 6) + 0.0, round(centre[1], 6) + 0.0, ccw
        (0.0, 0.0, True)
    """
    first, last = points[start], points[end]
    middle = points[(start + end) // 2]
    centre = circle_through(first, middle, last)
    if centre is None:
        return None
    radius = math.hypot(first[0] - centre[0], first[1] - centre[1])
    if radius > max_radius:
        return None

    sweep = 0.0
    for k in range(start, end):
        p, q = points[k], points[k + 1]
        if abs(math.hypot(q[0] - centre[0], q[1] - centre[1]) - radius) > tolerance:
            return None  # the point is off the circle
        chord_middle = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        if abs(math.hypot(chord_middle[0] - centre[0],
                          chord_middle[1] - centre[1]) - radius) > tolerance:
            return None  # the chord sags too far from the arc
        step = _angle_step(centre, p, q)
        # Every step must turn the same way as the ones before. A step
        # the other way means a wiggle (S-curve), not one arc.
        if sweep != 0.0 and step * sweep < 0:
            return None
        sweep += step
    if sweep == 0.0 or abs(sweep) > MAX_SWEEP + 1e-9:
        return None
    return centre, sweep > 0


def fit_points(points, tolerance, max_radius):
    """
    Cover a polyline with as few lines and arcs as possible (greedy).

    Inputs:
        points     -- [(x, y), ...]; the first is where the tool starts.
        tolerance  -- largest allowed distance from the original path.
        max_radius -- largest arc radius to write.
    Output:
        A list of pieces, each one of:
            ("line", end_point)
            ("arc", end_point, centre, ccw)
        Piece k starts where piece k-1 ended (the first starts at points[0]).

    HOW IT DECIDES
        From the current point, find the furthest point a straight line
        can reach within tolerance, and the furthest an arc can reach.
        Take whichever reaches further (a line on a tie: simpler G-code),
        then repeat from there.

    Worked example: a 4-segment straight line becomes one line.
        >>> fit_points([(0, 0), (1, 0), (2, 0), (3, 0), (4, 0)], 0.001, 5)
        [('line', (4, 0))]
    """
    pieces = []
    start = 0
    last = len(points) - 1
    while start < last:
        limit = min(last, start + MAX_FIT_MOVES)

        line_end = start + 1
        while line_end < limit and line_fits(points, start, line_end + 1, tolerance):
            line_end += 1

        arc_end, arc = None, None
        if start + MIN_ARC_MOVES <= limit:
            end = start + MIN_ARC_MOVES
            found = arc_fit(points, start, end, tolerance, max_radius)
            while found is not None:
                arc_end, arc = end, found
                if end == limit:
                    break
                end += 1
                found = arc_fit(points, start, end, tolerance, max_radius)

        if arc_end is not None and arc_end > line_end:
            centre, ccw = arc
            pieces.append(("arc", points[arc_end], centre, ccw))
            start = arc_end
        else:
            pieces.append(("line", points[line_end]))
            start = line_end
    return pieces


# ----------------------------------------------------------------------
# Commands in, commands out
# ----------------------------------------------------------------------

def _flat_cut(name, params, z):
    """True if this command is a G1 that moves in XY only, staying at height z."""
    if name.strip().upper() not in ("G1", "G01"):
        return False
    if "X" not in params and "Y" not in params:
        return False  # a pure Z plunge or a lone F: not part of a flat run
    if "Z" in params and abs(params["Z"] - z) > SAME:
        return False  # changes height: a ramp, keep it as it is
    return set(params) <= {"X", "Y", "Z", "F"}


def _same_feed(a, b):
    """True if two feeds (or two missing feeds, None) are the same."""
    if a is None or b is None:
        return a is b
    return abs(a - b) <= SAME


def fit_arcs(commands, tolerance, max_radius):
    """
    Return the commands with runs of flat G1 moves fitted to arcs and lines.

    Inputs:
        commands   -- sequence of (name, params) pairs, FreeCAD style,
                      e.g. ("G1", {"X": 1.0, "Y": 2.0, "F": 5.0}).
        tolerance  -- largest distance the new path may be from the old,
                      in the SAME unit as the coordinates. Must be > 0.
        max_radius -- largest arc radius to write, same unit.
    Output:
        A new list of (name, params) pairs. Fitted arcs are G2/G3 with I
        and J measured from the arc's start point (what writer.arc wants).
        The tool still starts and ends every run at exactly the same
        points, at the same height and feed; only the path between them
        is simplified, by no more than the tolerance.

    WHAT IS NEVER CHANGED
        Rapids, plunges and ramps (any Z change), existing arcs, comments,
        moves where the feed changes, the first XY move after G40/G41/G42
        (the cutter-comp lead-in or lead-out), and anything the fitter
        does not recognise. A run can only start once X, Y and Z are all known.

    Worked example: 40 chords of a quarter circle (radius 25.4 mm), CCW.
        >>> quarter = [("G0", {"X": 25.4, "Y": 0.0, "Z": -1.0})] + [
        ...     ("G1", {"X": 25.4 * math.cos(k * math.pi / 80),
        ...             "Y": 25.4 * math.sin(k * math.pi / 80), "F": 10.0})
        ...     for k in range(1, 41)]
        >>> fitted = fit_arcs(quarter, tolerance=0.0127, max_radius=127.0)
        >>> [name for name, _ in fitted]
        ['G0', 'G3']
        >>> {k: round(v, 4) + 0.0 for k, v in fitted[1][1].items()}
        {'X': 0.0, 'Y': 25.4, 'I': -25.4, 'J': 0.0, 'F': 10.0}
    """
    if tolerance <= 0:
        raise ValueError(f"Arc fitting tolerance must be more than 0, got {tolerance}.")

    result = []
    position = {"X": None, "Y": None, "Z": None}
    feed = None  # the feed in force (modal), from the last cutting move's F
    run = []  # (x, y) end points of the flat G1 moves collected so far
    run_start = None  # (x, y) where the run began
    run_feed = None  # the feed in force for the whole run
    run_has_f = False  # did any move in the run carry an F word?
    run_commands = []  # the original commands, used if nothing better fits
    comp_move_next = False  # True after G40/G41/G42 until the next XY move

    def flush():
        # Turn the collected run into fitted commands (or give it back).
        nonlocal run, run_start, run_feed, run_has_f, run_commands
        if len(run) < 2:
            result.extend(run_commands)  # 0 or 1 move: nothing to simplify
        else:
            points = [run_start] + run
            here = run_start
            for piece in fit_points(points, tolerance, max_radius):
                end = piece[1]
                params = {"X": end[0], "Y": end[1]}
                if piece[0] == "arc":
                    centre, ccw = piece[2], piece[3]
                    params["I"] = centre[0] - here[0]
                    params["J"] = centre[1] - here[1]
                    name = "G3" if ccw else "G2"
                else:
                    name = "G1"
                if run_has_f:
                    params["F"] = run_feed
                result.append((name, params))
                here = end
        run, run_start, run_feed, run_has_f, run_commands = [], None, None, False, []

    for name, params in commands:
        known = None not in position.values()
        # The feed this move would cut at: its own F, or the one in force.
        move_feed = params.get("F", feed)
        flat = known and _flat_cut(name, params, position["Z"]) and not comp_move_next
        if flat and run and not _same_feed(move_feed, run_feed):
            # The feed changes here. End the run so the new F word lands on
            # exactly the move FreeCAD put it on.
            flush()
        if flat:
            if not run:
                run_start = (position["X"], position["Y"])
                run_feed = move_feed
            run.append((params.get("X", position["X"]), params.get("Y", position["Y"])))
            run_has_f = run_has_f or "F" in params
            run_commands.append((name, params))
        else:
            flush()
            result.append((name, params))

        # Track where the tool is, whatever the command was, so the next
        # run knows its start point. Only motion commands move the tool,
        # and only cutting moves (G1/G2/G3) set the feed.
        code = name.strip().upper()
        if code in COMP_CODES:
            comp_move_next = True
        elif "X" in params or "Y" in params:
            comp_move_next = False  # that was the lead-in/out; it went through as is
        if code in ("G0", "G00", "G1", "G01", "G2", "G02", "G3", "G03"):
            for axis in ("X", "Y", "Z"):
                if axis in params:
                    position[axis] = params[axis]
            if code not in ("G0", "G00"):
                feed = move_feed
        elif any(axis in params for axis in ("X", "Y", "Z")):
            # Any other command with axis words is a canned cycle (G81,
            # G83, G84 ...): the tool drills at X/Y, so X and Y are now
            # those. Its Z word is the hole BOTTOM, but the tool ends the
            # cycle at R (G99) or at the initial height (G98), which this
            # function cannot know for sure. So Z becomes unknown, and no
            # run starts until a move states Z again. Why not just guess?
            # A wrong start point turns into a wrong arc centre (I/J).
            for axis in ("X", "Y"):
                if axis in params:
                    position[axis] = params[axis]
            position["Z"] = None
    flush()
    return result
