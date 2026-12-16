"""
toolpath.py - turn a FreeCAD-style job (metric moves) into a Haas program.

WHAT THIS FILE DOES
    FreeCAD's CAM workbench describes a toolpath as a list of commands,
    each a name plus numbers, always in MILLIMETRES and mm PER SECOND:

        ("G0", {"Z": 15.0})
        ("G1", {"X": 50.8, "F": 12.7})          # 12.7 mm/s = 30 IPM
        ("G2", {"X": 9.5, "Y": 25.4, "I": 15.9, "J": 0.0, "F": 12.7})

    post_job() takes a whole job as a list of plain "steps" (tool changes,
    work offsets, and operations full of those commands), converts the
    units to inches and inches per minute, and drives ProgramWriter. The
    writer then applies every classic-Haas safety rule as usual.

    Besides plain moves it understands what FreeCAD 1.1's Drilling and
    Tapping operations produce (G98/G99, G81/G82/G83/G73, G84, G80) and
    cutter comp commands (G41/G42 with D, G40).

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
    * Holding commands back to look at the next one: FreeCAD puts a rapid
      between drilled holes; the post holds it until it sees the next
      hole, then drops it if the canned cycle does that move anyway.
"""

from dataclasses import dataclass

from . import arcfit
from .formatting import format_number
from .machine import VF3, coolant_codes, work_offset_code
from .writer import ProgramError, ProgramWriter

# FreeCAD stores every length in millimetres, whatever units you see on
# screen. 25.4 mm = 1 in exactly (by definition since 1959).
MM_PER_INCH = 25.4

# FreeCAD stores feed rates in mm per SECOND. A Haas in G20 reads F in
# inches per MINUTE. Multiply by 60 (seconds -> minutes), divide by 25.4.
SECONDS_PER_MINUTE = 60

# Commands that only restate what the post has already set up, so they
# are safe to skip. SAFE_START (writer.py) already puts the control in G17
# (XY plane), G49 (no tool length yet) and G90 (absolute). G40 and G80
# are NOT here any more: they now switch off cutter comp and canned cycles.
ALREADY_SET = {"G17", "G49", "G90"}

# Commands we refuse on purpose, with the reason the operator should see.
# Refusing is safer than guessing: a skipped G91 would move the tool
# somewhere other than where FreeCAD showed it.
NOT_SUPPORTED_YET = {
    "G18": "arcs in the XZ plane (G18) are not supported; only XY (G17) arcs",
    "G19": "arcs in the YZ plane (G19) are not supported; only XY (G17) arcs",
    "G91": "incremental moves (G91) are not supported; the post works in G90",
    "G74": "left-hand tapping (G74) is not supported; the post runs the spindle forward only",
    "G85": "boring cycles (G85, FreeCAD's 'feed retract') are not in the post yet",
    "G86": "boring cycles are not in the post yet",
}

# The drilling cycle codes FreeCAD 1.1 writes, all posted as they are.
DRILLING = ("G81", "G82", "G83", "G73")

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
    Select a work offset (FreeCAD calls these "fixtures"), e.g. "G55".

    Any of G54-G59 or G154 P1-P99; anything else (FreeCAD's G59.1 and up)
    is refused rather than silently cut in the wrong place. The offset
    applies from the next operation on. Changing offset mid-tool retracts
    to machine Z home first (see ProgramWriter.set_work_offset).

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
        coolant  -- FreeCAD's CoolantMode: "None", "Flood" or "Mist"
                    (Haas M7, shower coolant), or "Through" / "Air" from
                    our own front end. Must be fitted on the machine.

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

    RAPIDS BETWEEN DRILLED HOLES
        FreeCAD's Drilling operation writes "G0 X.. Y.." before every hole,
        even while the canned cycle is on. On the control that rapid would
        end the cycle, so each hole would need its whole cycle line again.
        But the cycle line itself already moves to the hole at the safe
        height. So while a cycle is on, rapids are held; if the next hole
        is exactly where they lead, they are dropped and the hole costs one
        short "X.. Y.." line. If anything else comes next, the held rapids
        are written after all (with G80 first), so nothing is ever lost.
    """

    def __init__(self, writer):
        self.writer = writer
        self.held_z = []  # Z-only rapids waiting for a known XY, inches
        self.held_rapids = []  # G0 params (mm) held while a cycle is on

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
        if self.writer.cycle is not None:
            if name == "G0":
                self.held_rapids.append(params)  # see the class docstring
                return
            if name not in DRILLING and name != "G84":
                self.flush()

        if name == "G0":
            self._rapid(params)
        elif name in DRILLING:
            self._drill(name, params)
        elif name == "G84":
            self._tap(params)
        elif name == "G80":
            self.writer.cancel_cycle()
        elif name in ("G98", "G99"):
            self.writer.set_return_plane(name)
        elif name in ("G41", "G42"):
            self._comp(name, params)
        elif name == "G40":
            self.writer.cancel_comp()
        elif name in ("G54", "G55", "G56", "G57", "G58", "G59"):
            # A work offset inside a toolpath (FreeCAD's fixtures come as
            # WorkOffset steps instead). Same rules either way.
            self.writer.set_work_offset(name)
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

    def flush(self):
        """Write any rapids held during a canned cycle (G80 comes first)."""
        held, self.held_rapids = self.held_rapids, []
        for params in held:
            self._rapid(params)

    def end_operation(self):
        """Finish an operation: write held rapids and end any canned cycle.

        FreeCAD ends its drilling paths with G80 anyway; this makes sure
        the next operation's comment never lands inside a running cycle.
        """
        self.flush()
        self.writer.cancel_cycle()

    def _skip_held_rapids(self, x, y):
        """Drop held rapids if they only lead to this hole (inches)."""
        if not self.held_rapids:
            return
        # Where the held rapids would end up: the last value of each axis.
        target = {}
        for params in self.held_rapids:
            for axis, value in zip("XYZ", self._xyz(params)):
                if value is not None:
                    target[axis] = value
        lands_at = {"X": x, "Y": y, "Z": self.writer.position["Z"]}
        if all(lands_at[axis] is not None and
               format_number(value) == format_number(lands_at[axis])
               for axis, value in target.items()):
            self.held_rapids = []  # the cycle makes this move itself
        else:
            self.flush()  # they go somewhere else: write them (and G80)

    def _hole_params(self, name, params):
        """Read X, Y, Z, R (inches) from a cycle command, refusing L repeats."""
        if params.get("L", 1) != 1:
            # Haas repeats the hole L times; in G90 that drills the same
            # spot again. FreeCAD only writes L for repeats, never needed.
            raise ProgramError(f"{name} with a repeat count L is not supported.")
        x, y, z = self._xyz(params)
        if z is None or params.get("R") is None:
            raise ProgramError(f"{name} needs both a Z (hole bottom) and an R plane.")
        return x, y, z, mm_to_inch(params["R"])

    def _drill(self, name, params):
        """G81/G82/G83/G73 from FreeCAD's Drilling operation.

        FreeCAD gives Q (peck) in mm, P (dwell) in seconds and F in mm/s,
        exactly as for moves, so only the lengths and feed are converted.
        """
        x, y, z, r = self._hole_params(name, params)
        self._skip_held_rapids(x if x is not None else self.writer.position["X"],
                               y if y is not None else self.writer.position["Y"])
        self.writer.drill(x, y, z=z, r=r, feed=self._feed(params), cycle=name,
                          peck=mm_to_inch(params.get("Q")), dwell=params.get("P"))

    def _tap(self, params):
        """G84 from FreeCAD's Tapping operation.

        WATCH OUT: IN FreeCAD'S G84, F IS THE THREAD PITCH
            FreeCAD 1.1's tapping generator puts the tap's PITCH (mm per
            turn) in F and the spindle speed in S, and, unlike every other
            move, does not replace F with a feed rate. So here F is read as
            a pitch in mm, and the writer works out the IPM itself from the
            tool's RPM. A future FreeCAD that put a real feed in F would
            give an absurd pitch, which the writer's MAX_TAP_PITCH refuses.
        """
        x, y, z, r = self._hole_params("G84", params)
        if params.get("P"):
            raise ProgramError("G84 with a dwell P is not supported; Haas G84 has no dwell.")
        if "F" not in params:
            raise ProgramError("G84 needs the thread pitch, which FreeCAD puts in F.")
        rpm = params.get("S")
        if rpm is not None and round(rpm) != round(self.writer.rpm or 0):
            raise ProgramError(
                f"G84 asks for S{round(rpm)} but the tool runs at S{round(self.writer.rpm or 0)}; "
                f"set the tapping speed on the tool controller."
            )
        self._skip_held_rapids(x if x is not None else self.writer.position["X"],
                               y if y is not None else self.writer.position["Y"])
        self.writer.tap(x, y, z=z, r=r, pitch=mm_to_inch(params["F"]))

    def _comp(self, name, params):
        """G41/G42 [D#]: cutter comp on, from the next straight XY move."""
        if any(axis in params for axis in "XYZIJ"):
            # Keep the rules simple and visible: comp on its own line in
            # the toolpath, the lead-in move right after it.
            raise ProgramError(f"Put {name} on its own, before the lead-in move.")
        d = params.get("D")
        self.writer.cutter_comp(name, d=None if d is None else d)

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

def coolant_mode(mode, label="", machine=VF3):
    """
    Check an operation's coolant setting; return it, or None for no coolant.

    Only options fitted on the machine pass (machine.coolant). On the VF-3
    that is Flood alone until William confirms the others, so "Mist" is
    refused rather than quietly swapped for flood: the operator decides.

    Worked example:
        >>> coolant_mode("Flood"), coolant_mode("None")
        ('Flood', None)
    """
    try:
        codes = coolant_codes(mode, machine)
    except ValueError as error:
        raise ProgramError(f"Operation {label!r}: {error}") from None
    return None if codes is None else mode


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
    pending_offset = None  # WorkOffset waiting for the next operation
    tool_coolant = None  # coolant mode of the tool now loaded ("Flood", None...)
    tool_loaded = False

    for step in steps:
        if isinstance(step, WorkOffset):
            # Checked now, so a bad offset is reported against its step;
            # applied at the next operation, after any tool change, so an
            # offset change and a tool change share one retract.
            try:
                work_offset_code(step.code)
            except ValueError as error:
                raise ProgramError(str(error)) from None
            pending_offset = step.code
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
            coolant = coolant_mode(step.coolant, step.label, machine)
            if pending_tool is not None:
                writer.tool_change(pending_tool.tool, rpm=pending_tool.rpm,
                                   description=pending_tool.description,
                                   coolant=coolant)
                moves.held_z = []  # the spindle is at Z home again
                tool_coolant = coolant
                tool_loaded = True
                pending_tool = None
            elif tool_loaded and coolant != tool_coolant:
                raise ProgramError(
                    f"Operation {step.label!r} wants coolant {step.coolant!r}, but the "
                    f"other operations on this tool do not. Give every operation on "
                    f"one tool the same coolant setting."
                )
            if pending_offset is not None:
                writer.set_work_offset(pending_offset)
                moves.held_z = []  # XY is unknown in the new offset
                pending_offset = None
            writer.comment(step.label)
            for name, params in _fitted(step.commands, arc_tolerance):
                moves.command(name, params)
            moves.end_operation()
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
