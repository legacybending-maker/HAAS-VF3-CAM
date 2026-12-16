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

    It also writes the shop-floor extras most real jobs need:
        drill() and tap()         canned cycles G81/G82/G83/G73 and G84,
                                  one short line per hole, G80 to cancel
        cutter_comp()/cancel_comp()  G41/G42 with a D offset, and G40
        set_work_offset()         G54-G59 and G154 P1-P99

    The FreeCAD side (toolpath.py) reads a CAM job's toolpaths and makes
    these same calls. Keeping this file free of FreeCAD means we can test
    the G-code rules on any computer in a fraction of a second.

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
    * Canned cycle: one G-code line that makes the control do a whole
      little routine, e.g. "G83 X1. Y1. Z-.75 R.1 Q.15 F8." means "rapid to
      X1 Y1, rapid down to R, peck-drill to Z-.75 in .15 steps, come back
      up". While the cycle is on, a line with just "X2. Y1." drills the
      same hole again at the new spot. Haas mill manual, canned cycles:
      https://www.haascnc.com/service/online-operator-s-manuals/mill-operator-s-manual/mill---g-codes.html
    * Cutter compensation (G41/G42): the control shifts the tool sideways by
      the amount in its D offset, so the operator can open up or tighten a
      profile by typing a number at the machine instead of re-posting.
    * @property: a method that is read like a plain value (w.extents, no
      brackets). https://docs.python.org/3/library/functions.html#property
"""

import math

from .formatting import clean_comment, format_number, format_program_number
from .machine import VF3, TravelLimitError, check_travel, coolant_codes, work_offset_code

# The classic control alarms if an arc's start and end are not the same
# distance from its centre. Real CAM output is never exact, so we allow
# 0.0005 in of mismatch (5 steps of the control's 0.0001 in resolution)
# and refuse anything worse here, at the desk, instead of at the machine.
ARC_RADIUS_TOLERANCE = 0.0005

# Feeds print to 2 decimals (inches per minute). Finer than 0.01 IPM
# makes no difference to the cut and costs memory.
FEED_DECIMALS = 2

# ...except when tapping. In G84 the control locks Z to the spindle and
# reads the thread pitch as F / S, so F must be exact: 1/2-13 at 500 RPM is
# F38.4615, the way Haas's own tapping examples print it. Rounding to
# F38.46 would make the tap feed slightly short of the thread on every turn.
TAP_FEED_DECIMALS = 4

# Coarsest thread the post will tap: 0.25 in per turn (4 threads per inch,
# a 1-1/2 in coarse thread), far beyond what a VF-3 would rigid tap. A
# bigger "pitch" almost certainly means a feed rate was passed by mistake.
MAX_TAP_PITCH = 0.25

# Dwell (P) is in SECONDS when it has a decimal point. Every number we
# write has one (formatting.py), so "P.5" is half a second. Milliseconds
# are the finest step that means anything here.
DWELL_DECIMALS = 3

# The drilling cycles the post writes, and what each one does. The keys
# are exactly the codes FreeCAD 1.1's Drilling operation produces.
#   G81  drill straight down, rapid out              (plain drilling)
#   G82  like G81 but dwell P seconds at the bottom  (spot drill, counterbore)
#   G83  peck: feed down Q, rapid all the way out to R, repeat (deep holes)
#   G73  high-speed peck: feed down Q, back off a little (Setting 22) to
#        break the chip without leaving the hole (shallower holes, faster)
DRILL_CYCLES = {
    "G81": "drill",
    "G82": "drill with dwell",
    "G83": "peck drill",
    "G73": "high-speed peck drill",
}

# Where the tool goes between holes of a canned cycle.
#   G98  back to the INITIAL point: the Z height the tool was at when the
#        cycle started. Clears clamps between holes. Haas default; safest.
#   G99  only back up to the R plane. Faster, but only safe when nothing
#        between the holes sticks up above R.
RETURN_PLANES = ("G98", "G99")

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
        self.rpm = None  # spindle speed of the active tool (tapping needs it)
        self.coolant = None  # (on, off) M-codes of the active tool, or None
        self.work_offset = "G54"  # work offset the moves are measured from
        self.offset_pending = False  # work offset still to be written?
        self.setup_pending = False  # G43 (tool length) still to be written?
        self.smoothing_set = False  # has a G187 P# been written?

        # Canned cycle state. return_plane is set by set_return_plane();
        # cycle holds the active cycle's settings (see _cycle_hole), or
        # None when no cycle is on; initial_z is where the cycle started.
        self.return_plane = "G98"
        self.cycle = None
        self.initial_z = None

        # Cutter comp state. comp is the active "G41 D1"/"G42 D1", or None.
        # comp_next is what the next straight XY move must write: "G41 D1"
        # to turn comp on, "G40" to turn it off, or None for no change.
        self.comp = None
        self.comp_next = None

        # Lowest and highest position reached on each axis, kept separately
        # for each work offset (each offset has its own zero), for the
        # travel check in finish(). Example: {"G54": {"X": (-0.5, 12.0)}}.
        self.extents_by_offset = {}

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
            coolant     -- which coolant to turn on when the tool reaches
                           the part: "Flood" (M8), another option the
                           machine has (see machine.COOLANT_CODES), or None
                           for none. True and False still mean Flood and
                           None, as in the first version of the post.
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
        # Work out the coolant codes first, so a bad option is refused
        # before anything is written. True/False come from older callers.
        if coolant is True:
            coolant = "Flood"
        elif coolant is False:
            coolant = None
        codes = coolant_codes(coolant, self.machine)

        # Cutter comp must be off before the tool leaves the part: the D
        # offset belongs to this tool, and the control will not take a
        # tool change with comp still on.
        self._check_comp_off("a tool change")
        self.cancel_cycle()  # G80 before the retract, if a cycle is on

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
        self.rpm = rpm
        self.coolant = codes
        self.offset_pending = True  # restate the offset for each tool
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
            self.lines.append(self.coolant[1])  # e.g. M9 for flood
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
    # Work offsets
    # ------------------------------------------------------------------

    def set_work_offset(self, code):
        """
        Measure the following moves from another work offset (fixture).

        WHY A FULL RETRACT BETWEEN OFFSETS
            Each offset is its own part zero, often a second vise or a
            second part on the same table. The tool's height above the
            first part says nothing about the clamps on the second, so we
            go up to machine Z home (G53 G0 Z0.) before moving over, then
            come down again over the new part, XY first as after a tool
            change. Mastercam's Haas posts do the same between fixtures.

        Inputs:
            code -- "G54".."G59" or "G154 P1".."G154 P99" (see
                    machine.work_offset_code for the spellings accepted).
        Output:
            None. The offset is written on the next move. Mid-tool, adds
            the retract line first. Raises ValueError for an offset the
            control does not have, ProgramError if cutter comp is on.

        Worked example: two parts, one in G54 and one in G55.
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(1, rpm=5000)
            >>> w.rapid(x=0, y=0)
            >>> w.rapid(z=0.1)
            >>> w.set_work_offset("G55")
            >>> w.rapid(x=0, y=0)
            >>> w.rapid(z=0.1)
            >>> w.lines[-3:]
            ['G53 G0 Z0.', 'G0 G55 X0. Y0.', 'Z.1']
        """
        code = work_offset_code(code)
        if code == self.work_offset:
            return
        if self.tool is not None and not self.setup_pending:
            # The tool has been down at the part: lift it clear first.
            self._check_comp_off("a work offset change")
            self.cancel_cycle()
            self.lines.append(RETRACT_Z_HOME)
            # Positions in the old offset mean nothing in the new one.
            self.position = {"X": None, "Y": None, "Z": None}
            self.motion = None
        self.work_offset = code
        self.offset_pending = True

    # ------------------------------------------------------------------
    # Cutter compensation (G41 / G42 / G40)
    # ------------------------------------------------------------------

    def cutter_comp(self, side, d=None):
        """
        Turn cutter compensation on, starting with the next straight XY move.

        WHAT IT IS FOR
            Looking along the direction of travel, G41 shifts the tool to
            the LEFT of the path (climb milling an outside profile with a
            normal right-hand cutter) and G42 to the RIGHT. The amount is
            the number in the control's D offset. Most shops, William's
            included, post the tool-centre path and leave D at 0 (or a
            tiny "wear" amount), so the operator can make a part a few
            tenths bigger or smaller at the machine without a new program.

        WHY IT WAITS FOR A STRAIGHT XY MOVE
            The Haas control ramps the offset on during the first move
            after G41/G42, and it must be a straight line (G0 or G1) in X
            or Y; starting comp on an arc raises an alarm. So the G41 word
            is held and written on the next straight XY move, the lead-in.
            An arc before that is refused, and Z-only moves (coming down to
            depth) simply go first. The lead-in should be at least as long
            as the D offset, or the control cannot ramp it on in time.

        Inputs:
            side -- "G41" (tool left of the path) or "G42" (tool right).
            d    -- D offset number, 1 or more. Default: the tool number,
                    the usual Haas shop habit (T5 uses H5 and D5).
        Output:
            None. Raises ProgramError if no tool is at the part yet, or if
            comp is already on for the other side (cancel it first).

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(1, rpm=5000)
            >>> w.rapid(x=-0.5, y=-0.5)
            >>> w.rapid(z=0.1)
            >>> w.cutter_comp("G41")
            >>> w.feed_to(z=-0.25, feed=10)
            >>> w.feed_to(x=0, y=0, feed=20)
            >>> w.lines[-2:]
            ['G1 Z-.25 F10.', 'G41 D1 X0. Y0. F20.']
        """
        if side not in ("G41", "G42"):
            raise ValueError(f"Cutter comp side must be 'G41' or 'G42', got {side!r}.")
        if self.tool is None or self.setup_pending:
            raise ProgramError(
                "Turn cutter comp on only once the tool is at the part (after its G43 line)."
            )
        d = self.tool if d is None else d
        if d != int(d) or d < 1:
            raise ValueError(f"D offset must be a whole number, 1 or more, got {d}.")
        words = f"{side} D{int(d)}"

        if self.comp is None:
            self.comp_next = words  # written on the next straight XY move
        elif self.comp == words:
            self.comp_next = None  # already on (this also undoes a pending G40)
        else:
            raise ProgramError(
                f"Cutter comp is already on ({self.comp}); cancel it with G40 "
                f"before switching to {words}."
            )

    def cancel_comp(self):
        """
        Turn cutter compensation off (G40) on the next straight XY move.

        Like G41, G40 must be on a straight XY move, the lead-out, so the
        control can ramp the offset off. Calling this when comp is off does
        nothing, so the G40 FreeCAD puts in every toolpath is harmless.

        Worked example (continuing the cutter_comp example):
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(1, rpm=5000)
            >>> w.rapid(x=-0.5, y=-0.5)
            >>> w.rapid(z=0.1)
            >>> w.cutter_comp("G42", d=21)
            >>> w.feed_to(x=0, y=0, feed=20)
            >>> w.cancel_comp()
            >>> w.feed_to(x=-0.5, y=-0.5)
            >>> w.lines[-2:]
            ['G1 G42 D21 X0. Y0. F20.', 'G40 X-.5 Y-.5']
        """
        if self.comp is None:
            self.comp_next = None  # comp was asked for but never started
        else:
            self.comp_next = "G40"

    def _check_comp_off(self, what):
        """Refuse `what` (e.g. "a tool change") while cutter comp is on or pending."""
        if self.comp is not None:
            raise ProgramError(
                f"Cutter comp ({self.comp}) is still on at {what}; turn it off "
                f"with G40 on a straight XY move (a lead-out) first."
            )
        if self.comp_next is not None:
            raise ProgramError(
                f"{self.comp_next} was asked for but no straight XY move followed "
                f"to turn it on before {what}."
            )

    # ------------------------------------------------------------------
    # Canned cycles: drilling (G81/G82/G83/G73) and tapping (G84)
    # ------------------------------------------------------------------

    def set_return_plane(self, code):
        """
        Choose where the tool goes between holes: "G98" or "G99".

        G98 (the default here and on a Haas) returns to the initial point,
        the height the tool was at when the cycle began, so it clears
        clamps between holes. G99 returns only to the R plane. The choice
        is written on the next hole's cycle line.

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.set_return_plane("G99")
            >>> w.return_plane
            'G99'
        """
        if code not in RETURN_PLANES:
            raise ValueError(f"Return plane must be G98 or G99, got {code!r}.")
        self.return_plane = code

    def drill(self, x, y, z, r, feed, cycle="G81", peck=None, dwell=None):
        """
        Drill one hole with a canned cycle. Call once per hole.

        The first hole writes the whole cycle line; the next holes with the
        same settings write only the new position. That is the point of a
        canned cycle on a small-memory control: 50 holes cost 50 short
        lines, not 50 x (rapid, feed down, rapid out).

        Inputs (inches, inches per minute, seconds; work coordinates):
            x, y  -- hole centre. None keeps the current X or Y.
            z     -- hole bottom (the drill point reaches this depth).
            r     -- R plane: rapid down to here, then feed. Must be above z.
            feed  -- feed rate into the hole, IPM.
            cycle -- "G81", "G82", "G83" or "G73" (see DRILL_CYCLES).
            peck  -- Q, depth of each peck, inches. Needed for G83 and G73
                     only.
            dwell -- P, seconds to wait at the bottom. Needed for G82 only.
        Output:
            None. Raises ProgramError if the tool is not ready (no G43 yet,
            unknown height, below R, cutter comp on), ValueError for bad
            numbers.

        BEFORE THE FIRST HOLE the tool must be at a known height at or
        above R: that height is the cycle's INITIAL POINT, where G98
        brings it back between holes.

        Worked example: two 0.75 in deep holes, pecking 0.15 at a time.
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(4, rpm=2000)
            >>> w.rapid(x=1, y=1)
            >>> w.rapid(z=1)
            >>> w.drill(1, 1, z=-0.75, r=0.1, feed=8, cycle="G83", peck=0.15)
            >>> w.drill(3, 1, z=-0.75, r=0.1, feed=8, cycle="G83", peck=0.15)
            >>> w.cancel_cycle()
            >>> w.lines[-3:]
            ['G98 G83 X1. Y1. Z-.75 R.1 Q.15 F8.', 'X3.', 'G80']
        """
        if cycle not in DRILL_CYCLES:
            raise ValueError(f"Unknown drilling cycle {cycle!r}; use one of {', '.join(DRILL_CYCLES)}.")
        pecks = cycle in ("G83", "G73")
        if pecks and (peck is None or peck <= 0):
            raise ValueError(f"{cycle} ({DRILL_CYCLES[cycle]}) needs a peck depth Q above 0.")
        if not pecks and peck is not None:
            raise ValueError(f"{cycle} does not peck; leave peck out or use G83/G73.")
        dwells = cycle == "G82"
        if dwells and (dwell is None or dwell <= 0):
            raise ValueError("G82 needs a dwell P above 0 seconds; use G81 for no dwell.")
        if not dwells and dwell is not None:
            raise ValueError(f"{cycle} has no dwell; use G82 to dwell at the bottom.")
        if feed is None or feed <= 0:
            raise ValueError(f"Feed rate must be more than 0 IPM, got {feed}.")

        extra = []
        if pecks:
            extra.append("Q" + format_number(peck))
        if dwells:
            extra.append("P" + format_number(dwell, DWELL_DECIMALS))
        self._cycle_hole(cycle, x, y, z, r, extra, "F" + format_number(feed, FEED_DECIMALS))
        self.feed = feed

    def tap(self, x, y, z, r, pitch):
        """
        Rigid-tap one hole with G84 (right-hand thread). Call once per hole.

        HOW G84 WORKS ON A HAAS
            The control feeds in at F, reverses the spindle at Z, feeds
            back out to R and restarts the spindle forward. In rigid
            tapping Z is locked to the spindle, so F must equal RPM x pitch
            exactly: 1/2-13 at 500 RPM is 500 / 13 = F38.4615 IPM. The post
            works it out from the tool's RPM, so the two can never
            disagree. Feed and spindle overrides are ignored during G84.
            Rigid tapping is a Haas option (parameter 57); without it, use
            a floating tap holder and a feed slightly under RPM x pitch.

        Inputs (inches; work coordinates):
            x, y  -- hole centre. None keeps the current X or Y.
            z     -- depth of the tap's end.
            r     -- R plane, above z: the tap starts feeding from here.
            pitch -- thread pitch, inches per turn (1/13 for 1/2-13, or
                     1.75 / 25.4 for M12 x 1.75).
        Output:
            None. Same refusals as drill(), plus ValueError for a pitch
            outside 0 to MAX_TAP_PITCH.

        Worked example: a 1/2-13 hole at 500 RPM.
            >>> w = ProgramWriter(1, "x")
            >>> w.tool_change(6, rpm=500, description="1/2-13 tap")
            >>> w.rapid(x=2, y=1)
            >>> w.rapid(z=0.5)
            >>> w.tap(2, 1, z=-0.7, r=0.1, pitch=1/13)
            >>> w.lines[-1]
            'G98 G84 X2. Y1. Z-.7 R.1 F38.4615'
        """
        if not 0 < pitch <= MAX_TAP_PITCH:
            raise ValueError(
                f"Tap pitch must be above 0 and at most {MAX_TAP_PITCH} in "
                f"(4 threads per inch), got {pitch:g} in."
            )
        if self.rpm is None:
            raise ProgramError("Call tool_change() before tapping.")
        feed = self.rpm * pitch
        self._cycle_hole("G84", x, y, z, r, [], "F" + format_number(feed, TAP_FEED_DECIMALS))
        # The tap's F has 4 decimals; make the next ordinary cut state its
        # own F rather than trust a comparison at 2 decimals.
        self.feed = None

    def cancel_cycle(self):
        """
        End a canned cycle with G80. Does nothing if no cycle is on.

        The writer calls this itself before any ordinary move, tool change,
        offset change or the end of the program, so a forgotten G80 can
        never turn the next rapid into another hole. (On many controls a
        G0 or G1 cancels a cycle anyway, but writing G80 does not depend on
        that and reads clearly to the operator.)

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.cancel_cycle()       # nothing to cancel, nothing written
            >>> w.lines[-1]
            'G0 G17 G20 G40 G49 G80 G90'
        """
        if self.cycle is None:
            return
        self.lines.append("G80")
        self.cycle = None
        self.initial_z = None
        self.motion = None  # the next move restates G0 or G1

    def _cycle_hole(self, code, x, y, z, r, extra, feed_word):
        """Write one canned-cycle hole (shared by drill and tap).

        code      -- "G81", "G82", "G83", "G73" or "G84".
        x, y      -- hole centre, inches; None keeps the current X or Y.
        z, r      -- hole bottom and R plane, inches.
        extra     -- cycle words already formatted, e.g. ["Q.15"].
        feed_word -- the formatted F word, e.g. "F8.".
        """
        if self.tool is None:
            raise ProgramError("Call tool_change() before the first hole.")
        if self.setup_pending:
            raise ProgramError(
                "A canned cycle needs tool length comp on: rapid down to a "
                "clearance height (the G43 line) before the first hole."
            )
        self._check_comp_off("a canned cycle")

        x = self.position["X"] if x is None else x
        y = self.position["Y"] if y is None else y
        if x is None or y is None:
            raise ProgramError("A hole needs a known X and Y; move there or give both.")
        z_word, r_word = "Z" + format_number(z), "R" + format_number(r)
        if r <= z or z_word[1:] == r_word[1:]:
            raise ProgramError(f"The R plane ({r_word}) must be above the hole bottom ({z_word}).")

        if self.cycle is None:
            # First hole: where the tool is now becomes the initial point.
            here = self.position["Z"]
            if here is None:
                raise ProgramError("Rapid to a known Z height before the first hole.")
            if here < r and format_number(here) != format_number(r):
                raise ProgramError(
                    f"The tool is at Z{format_number(here)}, below the R plane "
                    f"({r_word}); rapid up to R or above before the first hole."
                )
            self.initial_z = here

        words = []
        if self.offset_pending:
            words.append(self.work_offset)
            self.offset_pending = False
        settings = (code, z_word, r_word, tuple(extra), feed_word, self.return_plane)
        if settings != self.cycle:
            # New cycle or new settings: write it all out.
            words += [self.return_plane, code, "X" + format_number(x),
                      "Y" + format_number(y), z_word, r_word, *extra, feed_word]
        else:
            # Same cycle: only the position words that changed.
            for axis, value in (("X", x), ("Y", y)):
                if format_number(value) != format_number(self.position[axis]):
                    words.append(axis + format_number(value))
            if not any(w[0] in "XY" for w in words):
                # Same spot again: say so in full rather than write nothing.
                words += ["X" + format_number(x), "Y" + format_number(y)]

        self.cycle = settings
        self.lines.append(" ".join(words))

        # After the hole the tool waits at the initial point (G98) or at R.
        back_at = self.initial_z if self.return_plane == "G98" else r
        self.position = {"X": x, "Y": y, "Z": back_at}
        self._record("X", x, x)
        self._record("Y", y, y)
        self._record("Z", z, max(r, self.initial_z))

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
        self._check_comp_off("the end of the program")
        self.cancel_cycle()

        # Each work offset has its own zero, so each is checked on its own.
        for offset, extents in self.extents_by_offset.items():
            try:
                check_travel(extents, self.machine)
            except TravelLimitError as error:
                if len(self.extents_by_offset) == 1:
                    raise
                raise TravelLimitError(f"In {offset}: {error}") from None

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
        if self.comp_next is not None and code in ("G2", "G3"):
            raise ProgramError(
                f"{self.comp_next} must take effect on a straight XY move (a "
                f"lead-in or lead-out line), not on an arc."
            )

        # An ordinary move ends any canned cycle; otherwise the control
        # would drill another hole at the new position.
        self.cancel_cycle()

        words = []
        if code != self.motion:
            words.append(code)
        if self.offset_pending:
            words.append(self.work_offset)  # select work offset on the first move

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

        # A pending G41/G42/G40 goes on the first move that changes X or Y,
        # straight after the G codes: "G1 G41 D1 X0. Y0. F20.".
        if self.comp_next is not None and any(w[0] in "XY" for w in words):
            first_axis = next(n for n, w in enumerate(words) if w[0] in "XYZ")
            # Insert before the first axis (or before G43, never after it).
            first_axis = next((n for n, w in enumerate(words) if w.startswith("G43")), first_axis)
            words[first_axis:first_axis] = self.comp_next.split()
            self.comp = None if self.comp_next == "G40" else self.comp_next
            self.comp_next = None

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
                words.append(self.coolant[0])  # coolant on as the tool arrives at the part
            self.setup_pending = False

        self.motion = code
        self.lines.append(" ".join(words))

    @property
    def extents(self):
        """The (lowest, highest) range of each axis in the current work offset.

        Worked example:
            >>> w = ProgramWriter(1, "x")
            >>> w.extents
            {}
        """
        return self.extents_by_offset.setdefault(self.work_offset, {})

    def _record(self, axis, low, high):
        """Widen the stored (lowest, highest) range for one axis."""
        if axis in self.extents:
            old_low, old_high = self.extents[axis]
            low, high = min(low, old_low), max(high, old_high)
        self.extents[axis] = (low, high)
