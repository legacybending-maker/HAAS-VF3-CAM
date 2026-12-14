"""
lead_presets.py - William's lead-in / lead-out settings, the Mastercam way.

WHAT THIS FILE DOES
    A "lead-in" is the short move that brings the cutter onto the part
    edge; a "lead-out" takes it off again. A good lead-in arcs onto the
    wall tangentially, so the tool never stops against the finished
    surface and leaves no dwell mark.

    FreeCAD 1.1 already has a capable Lead In/Out dressup (arc, line,
    perpendicular, tangent, helix and more, with angle, radius, extension
    and overtravel). What it does NOT have is the way William sets leads up
    in Mastercam:
      * sizes as a PERCENT OF THE TOOL DIAMETER, so one setting works for a
        1/8 in and a 1 in end mill (FreeCAD wants millimetres per job),
      * "line + arc" described as one entry, with the line Tangent or
        Perpendicular,
      * an exit that is "same as the entry" unless he says otherwise,
      * an exit OVERLAP, so the tool runs past its start point before
        leaving and blends away the witness mark,
      * "enter on the midpoint" of a straight edge of a closed contour,
        instead of in a corner,
      * and above all, saved defaults he applies in one click.

    This file holds those settings as plain values (a LeadPreset) and
    translates them into the property values of FreeCAD's own dressup. It
    does not draw any toolpath itself: FreeCAD's dressup does that, so we
    get its simulation, its bug fixes and its future improvements for free.

WHERE IT FITS
    commands.py ("Haas leads" button)
        -> lead_presets.py  (you are here; plain Python, no FreeCAD)
        -> FreeCAD 1.1's Lead In/Out dressup (Path/Dressup/Gui/LeadInOut.py)
        -> an ordinary toolpath of G0-G3 moves
        -> haas_vf3_post.py -> haas_post -> G-code

    Like haas_post, this file never imports FreeCAD, so every rule here is
    tested in plain Python (tests/test_lead_presets.py).

READ BEFORE THIS
    haas_post/toolpath.py (FreeCAD's command format and units),
    freecad_addon/haas_vf3_post.py (how FreeCAD objects are read).

NEW CONCEPTS IN THIS FILE
    * A dataclass holding another dataclass: LeadPreset has two LeadMove
      fields. Data can nest like boxes in boxes.
      https://docs.python.org/3/library/dataclasses.html
    * Optional values: `exit: LeadMove | None = None` means "may be empty".
      We use None to mean "same as the entry".
      https://docs.python.org/3/library/typing.html#typing.Optional
    * Translating between two vocabularies: one function maps "how William
      says it" to "how FreeCAD stores it". Keeping that in one place means
      a FreeCAD rename touches one function, not the whole add-on.
    * Geometry from a toolpath: math.hypot for a segment's length, and the
      midpoint of a line as the average of its ends.
      https://docs.python.org/3/library/math.html#math.hypot
"""

import math
from dataclasses import dataclass

from haas_post.toolpath import MM_PER_INCH

# The line part of an entry or exit. These are Mastercam's two choices:
#   Tangent       - the line continues in the direction the arc starts in.
#   Perpendicular - the line comes straight in, at 90 degrees to the wall.
#   None          - no line, only the arc (or a plain plunge if no arc).
LINE_STYLES = ("Tangent", "Perpendicular", "None")

# FreeCAD's dressup accepts sweep angles from 1 to 180 degrees and quietly
# changes anything else. We refuse instead, so the number William typed is
# the number he gets (same "refuse, don't guess" rule as the post).
MIN_SWEEP_DEG = 1.0
MAX_SWEEP_DEG = 180.0


@dataclass(frozen=True)
class LeadMove:
    """
    One entry or one exit, in Mastercam's terms.

    Fields (sizes are PERCENT OF TOOL DIAMETER, so 50.0 means half the
    diameter: 0.25 in on a 1/2 in end mill):
        line            -- "Tangent", "Perpendicular" or "None".
        line_length_pct -- length of the straight part, % of tool diameter.
        arc_radius_pct  -- radius of the arc, % of tool diameter. 0 = no arc.
        arc_sweep_deg   -- how far round the arc turns, 1 to 180 degrees.
                           90 is a quarter circle: the tool arrives exactly
                           tangent to the wall, moving along it.

    Worked example (line + arc, Mastercam's usual shape):
        >>> move = LeadMove("Tangent", line_length_pct=25.0, arc_radius_pct=50.0)
        >>> move.arc_sweep_deg
        90.0
    """

    line: str = "Tangent"
    line_length_pct: float = 0.0
    arc_radius_pct: float = 50.0
    arc_sweep_deg: float = 90.0


@dataclass(frozen=True)
class LeadPreset:
    """
    A named set of lead settings, applied to a toolpath in one click.

    Fields:
        name              -- shown on the button's menu, e.g. "Finish wall".
        entry             -- the LeadMove onto the part.
        exit              -- the LeadMove off the part, or None for "same as
                             entry" (Mastercam's arrow button that copies
                             the entry to the exit).
        overlap_in        -- INCHES the tool keeps cutting past its start
                             point before the exit move, on closed contours.
                             Removes the small mark where the cut began.
        enter_on_midpoint -- start a closed contour at the middle of its
                             longest straight edge, not wherever FreeCAD
                             chose (often a corner).

    Worked example:
        >>> preset = LeadPreset("Demo", entry=LeadMove())
        >>> preset.exit_move() == preset.entry
        True
    """

    name: str
    entry: LeadMove
    exit: LeadMove | None = None
    overlap_in: float = 0.0
    enter_on_midpoint: bool = True

    def exit_move(self):
        """
        The exit to use: the one given, or a copy of the entry.

        Worked example:
            >>> LeadPreset("A", entry=LeadMove(arc_radius_pct=30.0)).exit_move().arc_radius_pct
            30.0
        """
        return self.exit if self.exit is not None else self.entry


# Starting presets. THE NUMBERS ARE PLACEHOLDERS until William sends his
# Mastercam defaults: they are ordinary, safe shop values, not his.
# Why these shapes:
#   * Finish: a quarter-circle arc of half the tool diameter rolls the
#     cutter onto the wall without a mark. A short tangent line before it
#     lets the cutter reach full feed before it touches the part. A small
#     overlap blends the start and the end of the cut.
#   * Rough: no fussy arc needed, but still come in from the side so the
#     cutter is never plunged straight down next to the wall.
PRESETS = {
    "Finish wall": LeadPreset(
        name="Finish wall",
        entry=LeadMove("Tangent", line_length_pct=25.0, arc_radius_pct=50.0, arc_sweep_deg=90.0),
        overlap_in=0.010,
    ),
    "Rough": LeadPreset(
        name="Rough",
        entry=LeadMove("Perpendicular", line_length_pct=60.0, arc_radius_pct=0.0),
        enter_on_midpoint=False,
    ),
}


def _check_move(move, which):
    """
    Refuse settings FreeCAD's dressup cannot draw, with a reason.

    Inputs:
        move  -- a LeadMove.
        which -- "entry" or "exit", for the message.
    Output:
        None. Raises ValueError for a bad setting.

    Worked example:
        >>> _check_move(LeadMove(arc_sweep_deg=200.0), "entry")
        Traceback (most recent call last):
        ...
        ValueError: Lead entry: arc sweep must be 1 to 180 degrees, not 200.0.
    """
    if move.line not in LINE_STYLES:
        raise ValueError(f"Lead {which}: line must be one of {LINE_STYLES}, not {move.line!r}.")
    if move.line_length_pct < 0 or move.arc_radius_pct < 0:
        raise ValueError(f"Lead {which}: sizes can't be negative.")
    if move.arc_radius_pct > 0:
        if not MIN_SWEEP_DEG <= move.arc_sweep_deg <= MAX_SWEEP_DEG:
            raise ValueError(f"Lead {which}: arc sweep must be 1 to 180 degrees, "
                             f"not {move.arc_sweep_deg}.")
        if move.line == "Perpendicular" and move.line_length_pct > 0:
            # FreeCAD 1.1's dressup can put a straight line before an arc
            # only in the arc's own direction (its ExtendLeadIn setting).
            # Rather than draw something else, say so.
            raise ValueError(f"Lead {which}: a perpendicular line before an arc is not "
                             "available in FreeCAD 1.1. Use a Tangent line with the arc.")
    elif move.line != "None" and move.line_length_pct == 0:
        raise ValueError(f"Lead {which}: a {move.line} line needs a length above 0 %.")


def _move_settings(move, diameter_mm, suffix):
    """
    Translate one LeadMove into FreeCAD dressup property values.

    Inputs:
        move        -- a LeadMove (already checked).
        diameter_mm -- the tool's diameter in mm (FreeCAD's unit).
        suffix      -- "In" for the entry, "Out" for the exit, as in
                       FreeCAD's property names (StyleIn, RadiusOut...).
    Output:
        dict of FreeCAD property name -> value (lengths in mm).

    How FreeCAD 1.1 names things (read from its LeadInOut.py):
        Style   "Arc" / "Perpendicular" / "Tangent" / "Vertical"
        Radius  the arc radius, or for line styles the line LENGTH
        Angle   the arc sweep in degrees
        Extend  a straight line added before an "Arc" (tangent to it)

    Worked example: a 0.5 in (12.7 mm) end mill, arc 50 % = 6.35 mm.
        >>> s = _move_settings(LeadMove("None", arc_radius_pct=50.0), 12.7, "In")
        >>> s["StyleIn"], s["RadiusIn"], s["ExtendLeadIn"]
        ('Arc', 6.35, 0.0)
    """
    radius = diameter_mm * move.arc_radius_pct / 100.0
    line = diameter_mm * move.line_length_pct / 100.0
    settings = {f"Angle{suffix}": move.arc_sweep_deg, f"ExtendLead{suffix}": 0.0}
    if move.arc_radius_pct > 0:
        settings[f"Style{suffix}"] = "Arc"
        settings[f"Radius{suffix}"] = radius
        # FreeCAD's "extend" is always a line tangent to the arc's start.
        settings[f"ExtendLead{suffix}"] = line if move.line != "None" else 0.0
    elif move.line in ("Tangent", "Perpendicular"):
        # Line only. FreeCAD keeps a line's length in the Radius property.
        settings[f"Style{suffix}"] = move.line
        settings[f"Radius{suffix}"] = line
    else:
        # No arc, no line: straight down at the start point.
        settings[f"Style{suffix}"] = "Vertical"
        settings[f"Radius{suffix}"] = 1.0  # unused, but FreeCAD wants > 0
    return settings


def dressup_settings(preset, diameter_mm):
    """
    All FreeCAD Lead In/Out dressup property values for a preset.

    Inputs:
        preset      -- a LeadPreset.
        diameter_mm -- the tool's diameter in mm. FreeCAD stores lengths
                       in mm, whatever the screen shows, so the percent
                       sizes and the inch overlap become mm here, once.
    Output:
        dict of property name -> value, ready to set on the dressup
        object. Raises ValueError for a setting it can't honour.

    Worked example: the "Finish wall" preset on a 1/2 in end mill.
        >>> s = dressup_settings(PRESETS["Finish wall"], 12.7)
        >>> s["StyleIn"], s["RadiusIn"], s["ExtendLeadIn"], s["AngleIn"]
        ('Arc', 6.35, 3.175, 90.0)
        >>> round(s["OffsetOut"], 3)   # 0.010 in overlap
        0.254
    """
    if diameter_mm <= 0:
        raise ValueError("The tool needs a diameter above 0 to size the leads.")
    _check_move(preset.entry, "entry")
    _check_move(preset.exit_move(), "exit")
    if preset.overlap_in < 0:
        raise ValueError("Lead overlap can't be negative.")

    settings = {"LeadIn": True, "LeadOut": True,
                # Feed the plunge (G1), never rapid it: the plunge happens
                # off the part but close to it, and a rapid Z move ending
                # near stock is how a mis-set tool length becomes a crash.
                "RapidPlunge": False,
                # FreeCAD's "move start point" for the entry: we leave the
                # start where the contour (or enter_on_midpoint) put it.
                "OffsetIn": 0.0,
                # FreeCAD's OffsetOut > 0 means "travel further than the
                # end", which on a closed contour is exactly an overlap.
                "OffsetOut": preset.overlap_in * MM_PER_INCH}
    settings.update(_move_settings(preset.entry, diameter_mm, "In"))
    settings.update(_move_settings(preset.exit_move(), diameter_mm, "Out"))
    return settings


def _same_direction(a, b):
    """
    True if two XY steps point the same way (within a tiny tolerance).

    Inputs:
        a, b -- (dx, dy) steps in mm, each longer than zero.

    Worked example:
        >>> _same_direction((10.0, 0.0), (2.5, 0.0)), _same_direction((1.0, 0.0), (0.0, 1.0))
        (True, False)
    """
    cross = a[0] * b[1] - a[1] * b[0]  # 0 when parallel
    dot = a[0] * b[0] + a[1] * b[1]  # > 0 when not reversed
    return abs(cross) <= 1e-6 * math.hypot(*a) * math.hypot(*b) and dot > 0


def longest_line_midpoint(commands):
    """
    The middle of the longest straight cut in a toolpath, or None.

    Mastercam's "enter on midpoint" option, for closed contours: a lead-in
    in the middle of a long straight wall is the easiest place to blend
    the start and end of the cut. In a corner, the lead arc would either
    gouge the next wall or leave a mark exactly where it shows most.

    Inputs:
        commands -- FreeCAD-style (name, params) pairs, lengths in mm, as
                    in haas_post/toolpath.py. A missing X or Y means "not
                    changed", as in G-code.
    Output:
        (x, y) in mm, or None if there is no straight cut at a constant
        depth (e.g. a circular contour). The FreeCAD side gives this point
        to the operation's StartPoint; FreeCAD then starts the contour at
        the nearest point on it, which is this point.

    One subtlety: once a contour starts in the middle of an edge, FreeCAD
    writes that edge as two moves, the second half first and the first
    half last. Consecutive moves in the same direction are joined into
    one edge here, but the two halves at the ends of the loop are not.
    That is harmless: each half is shorter than the full edge, so running
    this again may pick a different edge, but always a real straight one.
    The tool always starts on the middle of a straight wall.

    Worked example: a 40 x 10 mm rectangle, cut at Z-2.
        >>> square = [("G0", {"X": 0.0, "Y": 0.0}), ("G1", {"Z": -2.0}),
        ...           ("G1", {"X": 40.0}), ("G1", {"Y": 10.0}),
        ...           ("G1", {"X": 0.0}), ("G1", {"Y": 0.0})]
        >>> longest_line_midpoint(square)
        (20.0, 0.0)

        The long side drawn as two moves still counts as one edge:
        >>> split = square[:2] + [("G1", {"X": 15.0}), ("G1", {"X": 40.0})] + square[3:]
        >>> longest_line_midpoint(split)
        (20.0, 0.0)
    """
    x = y = z = None
    best = None  # (length, midpoint) of the longest edge so far
    edge = None  # the straight edge being followed: [start_x, start_y, (dx, dy)]
    for name, params in commands:
        new_x = params.get("X", x)
        new_y = params.get("Y", y)
        new_z = params.get("Z", z)
        step = None
        if (name in ("G1", "G01") and None not in (x, y, new_x, new_y)
                and new_z == z and (new_x, new_y) != (x, y)):
            step = (new_x - x, new_y - y)
        if step is None:
            edge = None  # rapid, arc, plunge: the straight edge has ended
        else:
            if edge is None or not _same_direction(edge[2], step):
                edge = [x, y, step]  # a new edge starts here
            length = math.hypot(new_x - edge[0], new_y - edge[1])
            # Strictly longer: the first of two equal edges wins, so the
            # answer never depends on rounding noise between equal sides.
            if best is None or length > best[0] + 1e-9:
                best = (length, ((edge[0] + new_x) / 2, (edge[1] + new_y) / 2))
        if name in ("G0", "G00", "G1", "G01", "G2", "G02", "G3", "G03"):
            x, y, z = new_x, new_y, new_z
    return None if best is None else best[1]


# ----------------------------------------------------------------------
# The FreeCAD side (needs FreeCAD; imported only inside these functions)
# ----------------------------------------------------------------------

def _operation_with_tool(op):
    """
    Follow .Base links from a toolpath to the operation that has the tool.

    A dressup (like the lead dressup itself) wraps another toolpath in its
    .Base, and only the innermost operation has a ToolController. Same
    idea as _op_property in haas_vf3_post.py.

    Worked example:
        >>> from types import SimpleNamespace as Obj
        >>> profile = Obj(ToolController="TC")
        >>> _operation_with_tool(Obj(Base=profile)) is profile
        True
    """
    while not hasattr(op, "ToolController"):
        op = getattr(op, "Base", None)
        if op is None:
            raise ValueError("This toolpath has no tool controller to size the leads from.")
    return op


def apply_preset(op, preset):
    """
    Put FreeCAD's Lead In/Out dressup on a toolpath, set from a preset.

    Needs FreeCAD. Does in code what FreeCAD's own "Lead In/Out" button
    does, then fills in William's settings, so the dressup behaves (and
    can be edited afterwards) exactly like one made by hand.

    Inputs:
        op     -- a FreeCAD toolpath, usually a Profile (or a dressup on one).
        preset -- a LeadPreset.
    Output:
        The new dressup object. Raises ValueError (with a reason) for a
        preset the dressup cannot draw or a toolpath without a tool.

    Sizes stay tied to the tool: each size is a FreeCAD expression such as
    "Profile.ToolController.Tool.Diameter.Value * 0.5", so changing the
    tool resizes the leads, just as Mastercam's percent setting does.
    """
    import FreeCAD
    from Path.Dressup.Gui import LeadInOut  # FreeCAD 1.1's own dressup
    from PathScripts import PathUtils

    tool_op = _operation_with_tool(op)
    diameter_mm = float(tool_op.ToolController.Tool.Diameter.Value)
    settings = dressup_settings(preset, diameter_mm)  # refuses bad presets first

    # Mastercam's "enter on midpoint": move the start of a closed contour.
    # Only operations with a start-point setting (Profile, Pocket...) can.
    if preset.enter_on_midpoint and hasattr(tool_op, "UseStartPoint"):
        midpoint = longest_line_midpoint(
            [(c.Name, dict(c.Parameters)) for c in tool_op.Path.Commands])
        if midpoint is not None:
            tool_op.UseStartPoint = True
            tool_op.StartPoint = FreeCAD.Vector(midpoint[0], midpoint[1], 0)
            tool_op.recompute()

    doc = op.Document
    job = PathUtils.findParentJob(op)
    dressup = doc.addObject("Path::FeaturePython", "LeadInOutDressup")
    proxy = LeadInOut.ObjectDressup(dressup)
    dressup.Base = op
    # The dressup takes op's place in the job's list of operations, and op
    # moves inside it. removeBefore=True matters: without it the bare op
    # would stay in the list too and be posted (cut) a second time.
    job.Proxy.addOperation(dressup, op, removeBefore=True)
    proxy.setup(dressup)  # FreeCAD's defaults first, then ours on top
    for name, value in settings.items():
        dressup.setExpression(name, None)  # drop FreeCAD's default formula
        setattr(dressup, name, value)
    for name, formula in percent_expressions(preset, tool_op.Name).items():
        dressup.setExpression(name, formula)
    dressup.Label = f"{op.Label} - {preset.name} leads"

    if FreeCAD.GuiUp:
        dressup.ViewObject.Proxy = LeadInOut.ViewProviderDressup(dressup.ViewObject)
        op.ViewObject.Visibility = False  # show the dressed path, not both
    doc.recompute()
    return dressup


def percent_expressions(preset, tool_op_name):
    """
    FreeCAD expressions that keep the lead sizes a percent of the tool.

    Inputs:
        preset       -- a LeadPreset.
        tool_op_name -- the internal .Name of the operation with the tool.
    Output:
        dict of property name -> expression text. Only sizes that are a
        percent of the tool are listed; FreeCAD recalculates them when the
        tool changes.

    Worked example:
        >>> e = percent_expressions(PRESETS["Finish wall"], "Profile")
        >>> e["RadiusIn"]
        'Profile.ToolController.Tool.Diameter.Value * 0.5'
        >>> sorted(e)
        ['ExtendLeadIn', 'ExtendLeadOut', 'RadiusIn', 'RadiusOut']
    """
    diameter = f"{tool_op_name}.ToolController.Tool.Diameter.Value"
    formulas = {}
    for move, suffix in ((preset.entry, "In"), (preset.exit_move(), "Out")):
        if move.arc_radius_pct > 0:
            formulas[f"Radius{suffix}"] = f"{diameter} * {move.arc_radius_pct / 100:g}"
            if move.line != "None" and move.line_length_pct > 0:
                formulas[f"ExtendLead{suffix}"] = f"{diameter} * {move.line_length_pct / 100:g}"
        elif move.line != "None":
            formulas[f"Radius{suffix}"] = f"{diameter} * {move.line_length_pct / 100:g}"
    return formulas
