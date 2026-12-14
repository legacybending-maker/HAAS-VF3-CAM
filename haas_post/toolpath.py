"""
toolpath.py - turn a FreeCAD-style job (metric moves) into a Haas program.

WHAT THIS FILE DOES
    FreeCAD's CAM workbench describes a toolpath as a list of commands,
    each a name plus numbers, always in MILLIMETRES and mm PER SECOND:

        ("G0", {"Z": 15.0})
        ("G1", {"X": 50.8, "F": 12.7})          # 12.7 mm/s = 30 IPM
        ("G2", {"X": 9.5, "Y": 25.4, "I": 15.9, "J": 0.0, "F": 12.7})

    post_job() takes a whole job as a list of plain "steps" (tool changes,
    the work offset, and operations full of those commands), converts the
    units to inches and inches per minute, and drives ProgramWriter. The
    writer then applies every classic-Haas safety rule as usual.

WHERE IT FITS
    FreeCAD CAM job
        -> freecad_addon/haas_vf3_post.py   reads FreeCAD objects (needs FreeCAD)
        -> toolpath.py   <- you are here    plain steps -> ProgramWriter calls
             (arcfit.py first simplifies each operation's moves)
        -> writer.py                        ProgramWriter -> G-code text

    This file deliberately knows nothing about FreeCAD objects. The steps
    are plain Python values, so every rule here is tested without FreeCAD
    installed, and a future Mastercam-style front end (or anything else)
    can feed the post the same way.

READ BEFORE THIS
    writer.py (the class this file drives).

NEW CONCEPTS IN THIS FILE
    * Unit conversion at the boundary: convert units ONCE, where data
      enters our code, so everything inside works in one system. Mixing mm
      and inches inside the post is how parts come out 25.4 times too big.
    * isinstance(): asks "what kind of object is this?", used here to tell
      the step types apart.
      https://docs.python.org/3/library/functions.html#isinstance
    * Tuples in a dataclass: `commands` is a tuple, not a list, because a
      frozen (read-only) dataclass should hold read-only data too.
      https://docs.python.org/3/library/dataclasses.html#frozen-instances
"""

from dataclasses import dataclass

from . import arcfit
from .machine import VF3
from .writer import ProgramError, ProgramWriter

# FreeCAD stores every length in millimetres, whatever units you see on
# screen. 25.4 mm = 1 in exactly (by definition since 1959).
MM_PER_INCH = 25.4

# FreeCAD stores feed rates in mm per SECOND. A Haas in G20 reads F in
# inches per MINUTE. Multiply by 60 (seconds -> minutes), divide by 25.4.
SECONDS_PER_MINUTE = 60

# Commands that only restate what the post has already set up, so they
# are safe to skip. SAFE_START (writer.py) already puts the control in G17
# (XY plane), G40 (no cutter comp), G49 (no tool length yet), G80 (no
# canned cycle) and G90 (absolute); the writer adds G54 on the first move.
ALREADY_SET = {"G17", "G40", "G49", "G80", "G90", "G54"}

# Commands we refuse on purpose, with the reason the operator should see.
# Refusing is safer than guessing: a skipped G41 or G91 would move the
# tool somewhere other than where FreeCAD showed it.
NOT_SUPPORTED_YET = {
    "G18": "arcs in the XZ plane (G18) are not supported; only XY (G17) arcs",
    "G19": "arcs in the YZ plane (G19) are not supported; only XY (G17) arcs",
    "G91": "incremental moves (G91) are not supported; the post works in G90",
    "G41": "cutter compensation (G41) is not in the post yet",
    "G42": "cutter compensation (G42) is not in the post yet",
    "G73": "drilling cycles are not in the post yet; use a helix or profile op",
    "G81": "drilling cycles are not in the post yet; use a helix or profile op",
    "G82": "drilling cycles are not in the post yet; use a helix or profile op",
    "G83": "drilling cycles are not in the post yet; use a helix or profile op",
    "G84": "tapping cycles are not in the post yet",
}

# "G00" and "G0" mean the same thing; FreeCAD can produce either spelling.
ALIASES = {"G00": "G0", "G01": "G1", "G02": "G2", "G03": "G3"}


# ----------------------------------------------------------------------
# The steps of a job. These are the post's whole "contract" with the
# outside world: anything that can produce these can produce a program.
# ----------------------------------------------------------------------

@dataclass(frozen=True)
class ToolChange:
    """
    Load a tool and start the spindle (a FreeCAD "tool controller").

    Fields:
        tool        -- tool (pocket) number, 1 or more.
        rpm         -- spindle speed, revolutions per minute.
        description -- text for the tool comment, e.g. "1/4 flat endmill".
        spindle     -- FreeCAD's SpindleDir: "Forward" (M3), "Reverse"
                       or "None". Only "Forward" is supported for now.

    Worked example:
        >>> ToolChange(2, 8000, "1/4 flat endmill").spindle
        'Forward'
    """

    tool: int
    rpm: float
    description: str = ""
    spindle: str = "Forward"


@dataclass(frozen=True)
class WorkOffset:
    """
    Select a work offset (FreeCAD calls these "fixtures"), e.g. "G54".

    The writer always works in G54 for now, so any other offset is refused
    rather than silently cut in the wrong place.

    Worked example:
        >>> WorkOffset("G54").code
        'G54'
    """

    code: str


@dataclass(frozen=True)
class Operation:
    """
    One machining operation (Profile, Pocket, Face...) and its moves.

    Fields:
        label    -- the operation's name; printed as one comment line.
        commands -- tuple of (name, params) pairs in FreeCAD units:
                    lengths in mm, feeds in mm/s. Example:
                    (("G0", {"Z": 15.0}), ("G1", {"Z": -1.0, "F": 5.0}))
        coolant  -- FreeCAD's CoolantMode: "None", "Flood" or "Mist".

    Worked example:
        >>> op = Operation("Face", (("G0", {"Z": 15.0}),), coolant="Flood")
        >>> op.label, len(op.commands)
        ('Face', 1)
    """

    label: str
    commands: tuple = ()
    coolant: str = "None"


@dataclass(frozen=True)
class Smoothing:
    """
    Set the control's corner smoothing (G187) for the operations after it.

    Fields:
        level     -- "rough" (P1), "medium" (P2), "finish" (P3), or None
                     to go back to the machine's default (Setting 191).
        tolerance -- optional corner tolerance (the E word) in MILLIMETRES,
                     like every other length FreeCAD hands the post.

    Put it in the step list before the operations it should affect, e.g.
    Smoothing("rough") before an adaptive clear and Smoothing("finish")
    before the final profile. See ProgramWriter.smoothing for what G187 does.

    Worked example:
        >>> Smoothing("finish", 0.0127).level
        'finish'
    """

    level: str = None
    tolerance: float = None


# ----------------------------------------------------------------------
# Unit conversion
# ----------------------------------------------------------------------

def mm_to_inch(value):
    """
    Convert a FreeCAD length (mm) to inches. None stays None ("no move").

    Worked example:
        >>> mm_to_inch(50.8)
        2.0
        >>> mm_to_inch(None) is None
        True
    """
    return None if value is None else value / MM_PER_INCH


def mm_per_sec_to_ipm(value):
    """
    Convert a FreeCAD feed (mm per second) to inches per minute.

    Worked example: 12.7 mm/s is half an inch a second, 30 IPM.
        >>> round(mm_per_sec_to_ipm(12.7), 6)
        30.0
    """
    return None if value is None else value * SECONDS_PER_MINUTE / MM_PER_INCH


# ----------------------------------------------------------------------
# Moves
# ----------------------------------------------------------------------

class MoveTranslator:
    """
    Feeds one FreeCAD command at a time into a ProgramWriter.

    Besides converting units, it does one reordering, for safety:

    XY FIRST, THEN Z, AFTER EVERY TOOL CHANGE
        A FreeCAD operation usually starts "G0 Z15." (go to clearance
        height) and only then "G0 X.. Y..". Straight after a tool change
        the spindle is at machine Z home (G53 G0 Z0.) and the post does not
        know where XY is, so a Z move first would bring the new tool down
        over whatever the table happens to have under it. The proven Haas
        pattern (and Mastercam's) is: rapid XY at the top, THEN come down
        in Z with G43 on that line. So until XY is known, Z-only rapids are
        held back and written straight after the first XY rapid, in the
        order FreeCAD gave them.

    Worked example (lengths in mm in, inches out):
        >>> w = ProgramWriter(1, "x")
        >>> w.tool_change(1, rpm=5000, coolant=False)
        >>> moves = MoveTranslator(w)
        >>> moves.command("G0", {"Z": 25.4})              # held back
        >>> moves.command("G0", {"X": 25.4, "Y": 12.7})
        >>> w.lines[-2:]
        ['G0 G54 X1. Y.5', 'G43 H1 Z1.']
    """

    def __init__(self, writer):
        self.writer = writer
        self.held_z = []  # Z-only rapids waiting for a known XY, inches

    def command(self, name, params):
        """
        Translate one FreeCAD command.

        Inputs:
            name   -- e.g. "G0", "G1", "G2", "G3", or "(a comment)".
            params -- dict of letters to numbers in mm and mm/s, e.g.
                      {"X": 10.0, "F": 5.0}. Missing axes do not move.
        Output:
            None. Writes through the ProgramWriter, or raises ProgramError
            for a command the post cannot write safely.

        Worked example: FreeCAD's own comments are skipped (they cost
        memory; the operation label is written once instead).
            >>> w = ProgramWriter(1, "x")
            >>> MoveTranslator(w).command("(Compensated Tool Path)", {})
            >>> len(w.lines)
            3
        """
        name = name.strip().upper()
        name = ALIASES.get(name, name)

        if name == "" or name.startswith("("):
            return  # FreeCAD comment or empty command
        if name in ALREADY_SET:
            return
        if name == "G0":
            self._rapid(params)
        elif name == "G1":
            x, y, z = self._xyz(params)
            self.writer.feed_to(x=x, y=y, z=z, feed=self._feed(params))
        elif name in ("G2", "G3"):
            self._arc(name, params)
        elif name in NOT_SUPPORTED_YET:
            raise ProgramError(f"{name}: {NOT_SUPPORTED_YET[name]}.")
        elif name.startswith("M"):
            # Spindle, coolant and tool changes come from the tool
            # controller and the operation's coolant setting, never from
            # inside a toolpath, so the post stays in charge of their order.
            raise ProgramError(
                f"{name} inside an operation is not supported; spindle, "
                f"coolant and tool changes come from the tool controller."
            )
        else:
            raise ProgramError(f"FreeCAD command {name} is not supported by the Haas post yet.")

    def _xyz(self, params):
        """Return (x, y, z) in inches from FreeCAD params; None = not given."""
        return (mm_to_inch(params.get("X")),
                mm_to_inch(params.get("Y")),
                mm_to_inch(params.get("Z")))

    def _feed(self, params):
        """Return the F word in IPM, or None to keep the current feed."""
        return mm_per_sec_to_ipm(params.get("F"))

    def _xy_known(self):
        """True once the writer knows where the tool is in X and Y."""
        position = self.writer.position
        return position["X"] is not None and position["Y"] is not None

    def _rapid(self, params):
        """G0, with the XY-first rule (see the class docstring)."""
        x, y, z = self._xyz(params)  # a rapid's F, if any, means nothing
        if self._xy_known():
            self.writer.rapid(x=x, y=y, z=z)
            return

        # XY unknown: only just after a tool change (or at the start).
        if x is not None or y is not None:
            self.writer.rapid(x=x, y=y)
        if z is not None:
            self.held_z.append(z)
        if self._xy_known():
            for held in self.held_z:
                self.writer.rapid(z=held)
            self.held_z = []

    def _arc(self, name, params):
        """G2/G3 in the XY plane, optionally helical (Z changes)."""
        x, y, z = self._xyz(params)
        position = self.writer.position
        # A missing X or Y on an arc means "ends at the same X (or Y)".
        x = position["X"] if x is None else x
        y = position["Y"] if y is None else y
        # FreeCAD's I and J are measured from the arc's start point, the
        # same as Haas's default, so they only need converting to inches.
        i = mm_to_inch(params.get("I", 0.0))
        j = mm_to_inch(params.get("J", 0.0))
        # K (the Z part of the centre) means nothing for an XY arc.
        self.writer.arc(x=x, y=y, i=i, j=j, clockwise=(name == "G2"),
                        feed=self._feed(params), z=z)


# ----------------------------------------------------------------------
# A whole job
# ----------------------------------------------------------------------

def coolant_on(mode, label=""):
    """
    Turn FreeCAD's CoolantMode text into True (flood, M8) or False.

    "Mist" (M7) is refused rather than quietly swapped for flood: we have
    not confirmed our VF-3 has mist, and the operator should decide.

    Worked example:
        >>> coolant_on("Flood"), coolant_on("None")
        (True, False)
    """
    if mode == "Flood":
        return True
    if mode in ("None", "", None):
        return False
    raise ProgramError(
        f"Operation {label!r} asks for {mode!r} coolant; the post knows only "
        f"Flood (M8) or None."
    )


def post_job(steps, number, title, machine=VF3,
             arc_tolerance=arcfit.DEFAULT_TOLERANCE_IN):
    """
    Build a complete program from a list of job steps.

    Inputs:
        steps   -- ToolChange, WorkOffset and Operation objects, in the
                   order FreeCAD's job lists them (a tool change comes
                   before the operations that use it).
        number  -- program number, 1 to 9999.
        title   -- program name shown on the control.
        machine -- MachineLimits for the travel check; defaults to the VF-3.
        arc_tolerance -- inches. Runs of short G1 moves that fit an arc or a
                   line within this distance are written as one G2/G3/G1
                   (see arcfit.py). Default 0.0005 in. None turns it off.
    Output:
        The program text (see ProgramWriter.finish). Raises ProgramError,
        TravelLimitError or ValueError instead of writing doubtful code.

    WHY THE TOOL CHANGE WAITS FOR THE NEXT OPERATION
        In FreeCAD, coolant belongs to each operation, but our writer
        switches coolant with the tool (M8 as the tool reaches the part,
        M9 before the next change). So a ToolChange is held until the
        first operation that uses it says which coolant it wants. Later
        operations on the same tool must agree, or we stop and say so.

    Worked example: a 1 in long cut, 0.1 in deep (2.54 mm), at 30 IPM.
        >>> face = Operation("Face", (
        ...     ("G0", {"Z": 5.0}),
        ...     ("G0", {"X": 0.0, "Y": 0.0}),
        ...     ("G1", {"Z": -2.54, "F": 12.7}),
        ...     ("G1", {"X": 25.4, "F": 12.7}),
        ... ), coolant="Flood")
        >>> program = post_job([ToolChange(1, 5000), face], 1001, "demo")
        >>> program.splitlines()[7:12]
        ['(FACE)', 'G0 G54 X0. Y0.', 'G43 H1 Z.1969 M8', 'G1 Z-.1 F30.', 'X1.']
    """
    writer = ProgramWriter(number, title, machine)
    moves = MoveTranslator(writer)
    pending_tool = None  # ToolChange waiting for its first operation
    tool_coolant = None  # coolant (True/False) of the tool now loaded

    for step in steps:
        if isinstance(step, WorkOffset):
            if step.code != "G54":
                raise ProgramError(
                    f"Work offset {step.code} is not supported yet; set the job to G54."
                )
        elif isinstance(step, ToolChange):
            if step.spindle != "Forward":
                raise ProgramError(
                    f"Tool {step.tool}: spindle direction {step.spindle!r} is not "
                    f"supported; the post only runs the spindle forward (M3)."
                )
            if step.rpm <= 0:
                raise ProgramError(f"Tool {step.tool}: spindle speed must be more than 0 RPM.")
            pending_tool = step
        elif isinstance(step, Operation):
            coolant = coolant_on(step.coolant, step.label)
            if pending_tool is not None:
                writer.tool_change(pending_tool.tool, rpm=pending_tool.rpm,
                                   description=pending_tool.description,
                                   coolant=coolant)
                moves.held_z = []  # the spindle is at Z home again
                tool_coolant = coolant
                pending_tool = None
            elif tool_coolant is not None and coolant != tool_coolant:
                raise ProgramError(
                    f"Operation {step.label!r} wants coolant {step.coolant!r}, but the "
                    f"other operations on this tool do not. Give every operation on "
                    f"one tool the same coolant setting."
                )
            writer.comment(step.label)
            for name, params in _fitted(step.commands, arc_tolerance):
                moves.command(name, params)
        elif isinstance(step, Smoothing):
            writer.smoothing(step.level, mm_to_inch(step.tolerance))
        else:
            raise TypeError(f"Unknown job step: {step!r}")

    return writer.finish()


def _fitted(commands, arc_tolerance):
    """
    Arc-fit one operation's commands, or return them unchanged.

    The tolerance and the radius limit arrive in INCHES but the commands
    are still in FreeCAD's millimetres, so they are converted here, in this
    file, the one place the post converts units (invariant 11).

    Worked example: a 3-move straight line, 0.001 mm off, becomes 1 move.
        >>> line = (("G0", {"X": 0.0, "Y": 0.0, "Z": 0.0}),
        ...         ("G1", {"X": 10.0, "Y": 0.001, "F": 5.0}),
        ...         ("G1", {"X": 20.0, "Y": 0.0, "F": 5.0}),
        ...         ("G1", {"X": 30.0, "Y": 0.0, "F": 5.0}))
        >>> [name for name, _ in _fitted(line, 0.0005)]
        ['G0', 'G1']
        >>> len(_fitted(line, None))
        4
    """
    if arc_tolerance is None:
        return commands
    return arcfit.fit_arcs(commands,
                           tolerance=arc_tolerance * MM_PER_INCH,
                           max_radius=arcfit.MAX_RADIUS_IN * MM_PER_INCH)
