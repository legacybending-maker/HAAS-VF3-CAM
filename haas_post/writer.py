"""
writer.py - build a complete classic-Haas program, one move at a time.

WHAT THIS FILE DOES
    ProgramWriter is the starter post processor. You call tool_change(),
    rapid(), feed_to() and arc() in the order the machine should do them,
    then finish(), and it hands back the full program text, ready for the
    control:

        %
        O1001 (SQUARE DEMO)
        G0 G17 G20 G40 G49 G80 G90
        G53 G0 Z0.
        (T1 1/2 FLAT ENDMILL)
        T1 M6
        S5000 M3
        G0 G54 X0. Y0.
        G43 H1 Z.1 M8
        ...
        M30
        %

    Later, the FreeCAD side will read a CAM job's toolpaths and make these
    same calls. Keeping this file free of FreeCAD means we can test the
    G-code rules on any computer in a fraction of a second.

WHERE IT FITS
    haas_post/
        formatting.py   turns numbers into "X1.25"-style words
        machine.py      VF-3 travel and check_travel()
        writer.py       <- you are here (uses both of the above)
    examples/square_demo.py shows it in use.

READ BEFORE THIS
    formatting.py, then machine.py.

NEW CONCEPTS IN THIS FILE
    * Class and instance: ProgramWriter is a class (a blueprint). Each
      program you write is one instance of it, with its own lines, current
      position and active tool. `self` is how a method reaches that
      instance's data. https://docs.python.org/3/tutorial/classes.html
    * Modal G-code: most G-code words stay in effect until changed. After
      "G1 ... F20." the control keeps cutting at G1 F20 on every following
      line, so the post only writes a word when its value CHANGES. That is
      most of what this class tracks, and it is the single biggest saving of
      program memory. Haas mill manual, "Modal G-codes":
      https://www.haascnc.com/service/codes-settings.type=gcode.machine=mill.html
    * import: `from .formatting import ...` loads functions from a sibling
      file in the same package (the leading dot means "this package").
      https://docs.python.org/3/tutorial/modules.html#intra-package-references
"""

import math

from .formatting import clean_comment, format_number, format_program_number
from .machine import VF3, check_travel

# The classic control alarms if an arc's start and end are not the same
# distance from its centre. Real CAM output is never exact, so we allow
# 0.0005 in of mismatch (5 steps of the control's 0.0001 in resolution)
# and refuse anything worse here, at the desk, instead of at the machine.
ARC_RADIUS_TOLERANCE = 0.0005

# Feeds print to 2 decimals (inches per minute). Finer than 0.01 IPM
# makes no difference to the cut and costs memory.
FEED_DECIMALS = 2

# First line after the program number: put every modal group in a known
# state, whatever the last program left behind.
#   G0  rapid motion      G17 XY plane         G20 inch units
#   G40 cutter comp off   G49 tool length off  G80 canned cycles off
#   G90 absolute positions
SAFE_START = "G0 G17 G20 G40 G49 G80 G90"

# G53 means "this one line is in MACHINE coordinates". Machine Z0 is the
# top of Z travel on a Haas, so "G53 G0 Z0." lifts the spindle all the way
# up, wherever the part zero is. That makes it the safe move before every
# tool change, instead of a G28 return that depends on the active offsets.
RETRACT_Z_HOME = "G53 G0 Z0."

# Machine Y0 brings the table to the front, toward the operator, so the
# finished part is easy to reach. Confirm on our machine before first use.
PRESENT_PART = "G53 G0 Y0."

# G187 smoothing levels. P picks how hard the control rounds corners to
# keep the feed up: P1 rough (fastest, most rounding), P2 medium, P3
# finish (most accurate). Haas mill G-code reference, G187:
# https://www.haascnc.com/service/codes-settings.type=gcode.machine=mill.value=G187.html
SMOOTHING_LEVELS = {"rough": 1, "medium": 2, "finish": 3}

# Largest corner tolerance (E word) we accept, inches. Haas's own examples
# use about 0.0005 to 0.01 in; anything near 0.1 in is almost certainly
# a typo (or a millimetre value) and would visibly round every corner.
MAX_SMOOTHING_TOLERANCE = 0.05


class ProgramError(Exception):
    """Raised when calls are made in an order that would be unsafe G-code."""


class ProgramWriter:
    """
    Collects moves and writes a classic-Haas G-code program (inch mode).

    Inputs (to create one):
        number  -- program number, 1 to 9999 (printed as O0001..O9999).
        title   -- short name shown on the control's program list.
        machine -- a MachineLimits; defaults to the VF-3.

    Typical use (a worked example; all values in inches, IPM and RPM):
        >>> w = ProgramWriter(1001, "demo")
        >>> w.tool_change(1, rpm=5000, description="1/2 flat endmill")
        >>> w.rapid(x=0, y=0)
        >>> w.rapid(z=0.1)
        >>> w.feed_to(z=-0.05, feed=10)
        >>> w.feed_to(x=2, feed=30)
        >>> program = w.finish()
        >>> program.splitlines()[1]
        'O1001 (DEMO)'
    """

    def __init__(self, number, title, machine=VF3):
        self.machine = machine
        self.lines = []  # finished G-code lines, in order

        # Where the control thinks the tool is, in work coordinates.
        # None means "unknown", which forces the next move to print that
        # axis in full. Positions are unknown at the start and after every
        # tool change, because G53 moves are in machine coordinates.
        self.position = {"X": None, "Y": None, "Z": None}

        self.motion = None  # last motion code written (G0, G1, G2, G3)
        self.feed = None  # last F word written, in IPM
        self.tool = None  # active tool number, None before the first T
        self.coolant = False  # did the active tool turn coolant on?
        self.offset_pending = False  # G54 still to be written?
        self.setup_pending = False  # G43 (tool length) still to be written?
        self.smoothing_set = False  # has a G187 P# been written?

        # Lowest and highest position reached on each axis, for the
        # travel check in finish(). Example: {"X": (-0.5, 12.0)}.
        self.extents = {}

        self.lines.append("%")  # start-of-tape marker, needed for RS-232 transfer
        self.lines.append(f"{format_program_number(number)} ({clean_comment(title)})")
        self.lines.append(SAFE_START)

    # ------------------------------------------------------------------
    # Tool changes
    # ------------------------------------------------------------------

    def tool_change(self, tool, rpm, description="", coolant=True):
        """
        Retract, change to a new tool and start the spindle.

        Inputs:
            tool        -- tool (pocket) number, 1 or more.
            rpm         -- spindle speed, revolutions per minute.
            description -- text for the tool comment, e.g. "1/2 flat endmill".
            coolant     -- True to turn flood coolant on (M8) when the tool
                           reaches the part.
        Output:
            None. Adds lines such as:
                G53 G0 Z0.
                (T1 1/2 FLAT ENDMILL)
                T1 M6
                S5000 M3

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(3, rpm=8000, description="1/4 drill")
            >>> w.lines[-3:]
            ['(T3 1/4 DRILL)', 'T3 M6', 'S8000 M3']
        """
        if self.tool is not None:
            self._stop_tool()  # retract and stop the previous tool first
        else:
            self.lines.append(RETRACT_Z_HOME)

        label = f"T{tool} {clean_comment(description)}".strip()
        self.lines.append(f"({label})")
        self.lines.append(f"T{tool} M6")
        # S is a whole number of RPM; Haas does not need a decimal point
        # here because spindle speed has no "smallest unit" ambiguity.
        self.lines.append(f"S{int(round(rpm))} M3")

        self.tool = tool
        self.coolant = coolant
        self.offset_pending = True
        self.setup_pending = True
        # After G53 lines the work position is unknown, and we want the
        # first move to restate G0 so it reads clearly to the operator.
        self.position = {"X": None, "Y": None, "Z": None}
        self.motion = None
        # Forget the feed too, so each tool's first cut states its F word.
        # Operators often restart a program at a tool change; if F were
        # only set by an earlier tool, the restarted section would have
        # no feed (or a leftover one). Mastercam's Haas posts do the same.
        self.feed = None

    def _stop_tool(self):
        """Retract to machine Z home, then coolant and spindle off.

        Retract comes first so the tool is never sitting in the cut while
        the spindle stops. (A leading underscore marks a method as
        internal: other files should not need to call it.)
        """
        self.lines.append(RETRACT_Z_HOME)
        if self.coolant:
            self.lines.append("M9")
        self.lines.append("M5")
        self.motion = None

    # ------------------------------------------------------------------
    # Comments
    # ------------------------------------------------------------------

    def comment(self, text):
        """
        Add a comment line, e.g. the name of the operation about to run.

        WHY ONLY ONE COMMENT PER OPERATION
            The operator reads comments on the control screen to know
            where the program is ("(PROFILE OUTSIDE)"). But every character
            costs memory on the classic control, so the FreeCAD bridge
            writes one per operation, not FreeCAD's many internal notes.

        Inputs:
            text -- any text; brackets replace ( and ), and it is upper-cased.
        Output:
            None. Adds one line such as "(PROFILE OUTSIDE)". Empty text
            adds nothing.

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.comment("Profile (outside)")
            >>> w.lines[-1]
            '(PROFILE [OUTSIDE])'
        """
        text = clean_comment(text)
        if text:
            self.lines.append(f"({text})")

    # ------------------------------------------------------------------
    # Corner smoothing (G187)
    # ------------------------------------------------------------------

    def smoothing(self, level, tolerance=None):
        """
        Write a G187 line: how much the control may round corners.

        WHY THIS HELPS ON THE CLASSIC CONTROL
            With its short look-ahead, the control slows almost to a stop
            at every sharp change of direction. G187 lets it round each
            corner by up to a small tolerance and keep the feed up. Rough
            passes can round more (faster); finish passes round less
            (more accurate). Like Mastercam, we set it per operation.

        Inputs:
            level     -- "rough", "medium" or "finish"; None writes a bare
                         "G187", which returns to the machine's default
                         (Setting 191).
            tolerance -- optional corner tolerance in inches (the E word),
                         more than 0 and at most 0.05 in.
        Output:
            None. Adds one line such as "G187 P3 E.0005". If any level was
            set, finish() writes a bare "G187" at the end, so the next
            program does not inherit this one's smoothing.

        Check on the machine before relying on it: G187 is on later
        classic-control software, and very early classic controls may
        not have it. William should confirm on our VF-3.

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.smoothing("rough", 0.01)
            >>> w.smoothing("finish")
            >>> w.lines[-2:]
            ['G187 P1 E.01', 'G187 P3']
        """
        if level is None:
            if tolerance is not None:
                raise ValueError("A corner tolerance needs a smoothing level.")
            self.lines.append("G187")
            return
        if level not in SMOOTHING_LEVELS:
            raise ValueError(
                f"Smoothing level must be one of {sorted(SMOOTHING_LEVELS)} or None, got {level!r}."
            )
        words = ["G187", f"P{SMOOTHING_LEVELS[level]}"]
        if tolerance is not None:
            if not 0 < tolerance <= MAX_SMOOTHING_TOLERANCE:
                raise ValueError(
                    f"Smoothing tolerance must be more than 0 and at most "
                    f"{MAX_SMOOTHING_TOLERANCE} in, got {tolerance}."
                )
            words.append("E" + format_number(tolerance))
        self.lines.append(" ".join(words))
        self.smoothing_set = True

    # ------------------------------------------------------------------
    # Moves. All positions are in inches, work coordinates (G54).
    # ------------------------------------------------------------------

    def rapid(self, x=None, y=None, z=None):
        """
        Rapid (G0) move. Leave an axis as None to keep it where it is.

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(1, rpm=5000)
            >>> w.rapid(x=1, y=2)
            >>> w.lines[-1]
            'G0 G54 X1. Y2.'
        """
        self._move("G0", {"X": x, "Y": y, "Z": z})

    def feed_to(self, x=None, y=None, z=None, feed=None):
        """
        Straight cutting (G1) move at a feed rate in inches per minute.

        feed can be left out once a feed has been given; it stays in effect
        (it is modal) until changed.

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(1, rpm=5000)
            >>> w.rapid(x=0, y=0)
            >>> w.rapid(z=0.1)
            >>> w.feed_to(z=-0.1, feed=10)
            >>> w.feed_to(x=3)
            >>> w.lines[-2:]
            ['G1 Z-.1 F10.', 'X3.']
        """
        self._move("G1", {"X": x, "Y": y, "Z": z}, feed=feed)

    def arc(self, x, y, i, j, clockwise=True, feed=None, z=None):
        """
        Arc in the XY plane (G2 clockwise, G3 counter-clockwise).

        WHY ARCS MATTER ON THIS CONTROL
            A 1 in radius quarter circle is ONE G2 line. The same curve as
            short straight lines is dozens of lines, which eats the classic
            control's small memory and starves its short look-ahead, so the
            machine slows and stutters. The post should always prefer arcs.

        Inputs:
            x, y      -- arc end point, inches (work coordinates).
            i, j      -- arc CENTRE measured from the START point, inches.
                         Haas reads I and J as incremental by default.
            clockwise -- True for G2, False for G3 (looking down on XY).
            feed      -- inches per minute; optional once a feed is set.
            z         -- optional end height, inches. When it differs from
                         the start height the tool spirals down (or up)
                         while it circles: a HELIX. FreeCAD uses helixes to
                         ramp into pockets instead of plunging straight
                         down, which is much kinder to an endmill.

        Worked example: from (1, 0), a counter-clockwise quarter circle
        about (0, 0) ends at (0, 1). The centre is 1 in to the left of the
        start, so I=-1, J=0:
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(1, rpm=5000)
            >>> w.rapid(x=1, y=0)
            >>> w.rapid(z=0)
            >>> w.arc(x=0, y=1, i=-1, j=0, clockwise=False, feed=20)
            >>> w.lines[-1]
            'G3 X0. Y1. I-1. J0. F20.'

        The same arc, dropping 0.05 in as it turns (a helix). The Z word
        sits between Y and I, the order the Haas manual shows:
            >>> w.arc(x=-1, y=0, i=0, j=-1, clockwise=False, z=-0.05)
            >>> w.lines[-1]
            'X-1. Y0. Z-.05 I0. J-1.'
        """
        start_x, start_y = self.position["X"], self.position["Y"]
        if start_x is None or start_y is None:
            raise ProgramError("An arc needs a known X and Y start point; move there first.")

        # Both ends of an arc must be the same distance from its centre.
        centre_x, centre_y = start_x + i, start_y + j
        start_radius = math.hypot(i, j)  # hypot = sqrt(i*i + j*j)
        end_radius = math.hypot(x - centre_x, y - centre_y)
        if abs(start_radius - end_radius) > ARC_RADIUS_TOLERANCE:
            raise ProgramError(
                f"Arc radius mismatch: start {start_radius:.4f} in, end {end_radius:.4f} in."
            )

        code = "G2" if clockwise else "G3"
        # An arc always prints X and Y, even if unchanged: with both left
        # out, G2/G3 would mean a full circle, which is easy to misread.
        self._move(code, {"X": x, "Y": y, "Z": z}, feed=feed,
                   centre=(i, j), always_xy=True)

        # The arc can bulge past both end points. The full circle's box is
        # a simple, safe (slightly generous) bound for the travel check.
        self._record("X", centre_x - start_radius, centre_x + start_radius)
        self._record("Y", centre_y - start_radius, centre_y + start_radius)

    # ------------------------------------------------------------------
    # Finishing
    # ------------------------------------------------------------------

    def finish(self):
        """
        Check travel, write the end of the program and return all of it.

        Output:
            The whole program as one string, one block per line.
            Raises TravelLimitError if the moves do not fit the machine.

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(1, rpm=5000)
            >>> w.rapid(x=0, y=0)
            >>> w.finish().splitlines()[-6:]
            ['G53 G0 Z0.', 'M9', 'M5', 'G53 G0 Y0.', 'M30', '%']
        """
        if self.tool is None:
            raise ProgramError("The program has no tool change, so it has nothing to cut.")
        check_travel(self.extents, self.machine)

        self._stop_tool()
        if self.smoothing_set:
            self.lines.append("G187")  # back to the machine's default smoothing
        self.lines.append(PRESENT_PART)
        self.lines.append("M30")  # end of program, rewind to the top
        self.lines.append("%")  # end-of-tape marker
        return "\n".join(self.lines) + "\n"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _move(self, code, targets, feed=None, centre=None, always_xy=False):
        """Write one motion block, leaving out every word that has not changed.

        code    -- "G0", "G1", "G2" or "G3".
        targets -- {"X": value or None, "Y": ..., "Z": ...} in inches.
        feed    -- IPM for cutting moves, or None to keep the current feed.
        centre  -- (I, J) for arcs, else None.
        """
        if self.tool is None:
            raise ProgramError("Call tool_change() before the first move.")
        if self.setup_pending and code != "G0":
            # Until G43 has picked up the tool length, the control does not
            # know where the tool tip is. Only a rapid to clearance is safe.
            raise ProgramError("The first moves after a tool change must be rapids.")
        if code != "G0" and feed is None and self.feed is None:
            raise ProgramError(f"{code} needs a feed rate the first time it is used.")
        if code != "G0" and feed is not None and feed <= 0:
            # A zero feed usually means a FreeCAD tool controller whose
            # feed was never filled in. The control would alarm or sit
            # still; better to say so at the desk.
            raise ValueError(f"Feed rate must be more than 0 IPM, got {feed}.")

        words = []
        if code != self.motion:
            words.append(code)
        if self.offset_pending:
            words.append("G54")  # select work offset on the first move

        for axis in ("X", "Y", "Z"):
            value = targets[axis]
            if value is None:
                continue
            # Compare what would be PRINTED, so 1.00001 and 1.0 count as
            # the same position and we never write a move to nowhere.
            unchanged = (self.position[axis] is not None and
                         format_number(value) == format_number(self.position[axis]))
            if unchanged and not (always_xy and axis in "XY"):
                continue
            if axis == "Z" and self.setup_pending:
                # First Z move with a new tool: turn on tool length
                # compensation (G43, offset number H = tool number).
                words.append(f"G43 H{self.tool}")
            words.append(axis + format_number(value))
            self.position[axis] = value
            self._record(axis, value, value)

        if centre is not None:
            words.append("I" + format_number(centre[0]))
            words.append("J" + format_number(centre[1]))

        # Nothing but (maybe) a motion code left? Then it is a move to
        # where we already are: skip the line entirely.
        if not any(w[0] in "XYZ" for w in words):
            return

        # Like positions, feeds are compared as PRINTED. The FreeCAD bridge
        # converts mm/s to IPM, and 12.7 mm/s comes out as 29.999999...
        # IPM: the same "F30." on paper, so it must not be written twice.
        if code != "G0" and feed is not None and (
                self.feed is None or
                format_number(feed, FEED_DECIMALS) != format_number(self.feed, FEED_DECIMALS)):
            words.append("F" + format_number(feed, FEED_DECIMALS))
            self.feed = feed

        self.offset_pending = False  # G54 is on this line, so it is now active
        if self.setup_pending and any(w.startswith("G43") for w in words):
            if self.coolant:
                words.append("M8")  # coolant on as the tool arrives at the part
            self.setup_pending = False

        self.motion = code
        self.lines.append(" ".join(words))

    def _record(self, axis, low, high):
        """Widen the stored (lowest, highest) range for one axis."""
        if axis in self.extents:
            old_low, old_high = self.extents[axis]
            low, high = min(low, old_low), max(high, old_high)
        self.extents[axis] = (low, high)
