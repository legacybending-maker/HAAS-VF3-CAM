"""
machine.py - what the Haas VF-3 can physically reach, and the check for it.

WHAT THIS FILE DOES
    Describes the VF-3's axis travel (40 x 20 x 25 in) and provides
    check_travel(), which refuses a program whose moves span more than the
    machine can travel. It also lists the machine's other facts the post
    must respect: which work offsets the control has (work_offset_code)
    and which coolant options are fitted (coolant_codes).

WHERE IT FITS
    haas_post/
        formatting.py   number and text formatting
        machine.py      <- you are here
        writer.py       records every move, then calls check_travel()

READ BEFORE THIS
    formatting.py (for the style of docstrings and errors used here).

NEW CONCEPTS IN THIS FILE
    * dataclass: a short way to write a class that just holds named values.
      @dataclass(frozen=True) also makes it read-only, so nothing can
      change the machine's travel by accident halfway through a program.
      https://docs.python.org/3/library/dataclasses.html
    * Custom exception class: TravelLimitError is our own kind of error, so
      code (and tests) can tell "too big for the machine" apart from other
      problems. https://docs.python.org/3/tutorial/errors.html#user-defined-exceptions
    * Regular expression (re): a tiny pattern language for checking text.
      work_offset_code() uses one to read "G154 P5", "G154P05" and so on.
      https://docs.python.org/3/library/re.html
"""

import re
from dataclasses import dataclass

# Every coolant code a Haas mill knows, as (turn on, turn off).
#   Flood   M8 / M9    the normal coolant hose. Standard on every Haas.
#   Mist    M7 / M9    On a Haas, M7 is the SHOWER coolant option (a ring
#                      of nozzles), not true mist. FreeCAD's CoolantMode
#                      only offers None, Flood and Mist, so "Mist" is the
#                      one FreeCAD setting that can ask for M7.
#   Through M88 / M89  through-spindle coolant (TSC) option.
#   Air     M83 / M84  automatic air jet option.
# Only the options the machine actually has are switched on (see
# MachineLimits.coolant below). Sending M88 to a machine without TSC
# raises an alarm at best, so the post refuses it at the desk instead.
COOLANT_CODES = {
    "Flood": ("M8", "M9"),
    "Mist": ("M7", "M9"),
    "Through": ("M88", "M89"),
    "Air": ("M83", "M84"),
}


@dataclass(frozen=True)
class MachineLimits:
    """
    Axis travel of a machine, in inches.

    Fields:
        name     -- a label used in error messages.
        x_travel -- total X travel, inches.
        y_travel -- total Y travel, inches.
        z_travel -- total Z travel, inches.
        coolant  -- the coolant options fitted, names from COOLANT_CODES.
                    Defaults to flood only, the one every Haas has.

    Worked example:
        >>> VF3.x_travel
        40.0
        >>> VF3.coolant
        ('Flood',)
    """

    name: str
    x_travel: float
    y_travel: float
    z_travel: float
    # A tuple, not a list: a frozen dataclass should hold read-only values.
    coolant: tuple = ("Flood",)


# Haas VF-3 published travel: X 40 in, Y 20 in, Z 25 in.
# Coolant: flood only until William confirms which options our machine has.
# To switch one on, add its name, e.g. coolant=("Flood", "Through").
VF3 = MachineLimits(name="Haas VF-3", x_travel=40.0, y_travel=20.0, z_travel=25.0)


def coolant_codes(mode, machine=VF3):
    """
    Look up the M-codes that turn a coolant option on and off.

    Inputs:
        mode    -- "Flood", "Mist", "Through" or "Air"; None, "" or "None"
                   means no coolant.
        machine -- a MachineLimits; only its fitted options are allowed.
    Output:
        (on_code, off_code), e.g. ("M8", "M9"), or None for no coolant.
        Raises ValueError for an unknown option or one the machine lacks.

    Worked example:
        >>> coolant_codes("Flood")
        ('M8', 'M9')
        >>> coolant_codes("None") is None
        True
        >>> coolant_codes("Through")
        Traceback (most recent call last):
        ...
        ValueError: Coolant 'Through' (M88) is not fitted on the Haas VF-3; it has: Flood.
    """
    if mode in (None, "", "None"):
        return None
    if mode not in COOLANT_CODES:
        raise ValueError(
            f"Unknown coolant {mode!r}; the post knows {', '.join(COOLANT_CODES)} or None."
        )
    if mode not in machine.coolant:
        raise ValueError(
            f"Coolant {mode!r} ({COOLANT_CODES[mode][0]}) is not fitted on the "
            f"{machine.name}; it has: {', '.join(machine.coolant)}."
        )
    return COOLANT_CODES[mode]


# The classic Haas control has six standard work offsets, G54 to G59, and
# 99 more "additional" offsets called up as G154 P1 to G154 P99 (the same
# offsets older programs call G110 to G129). FreeCAD's own extra offsets,
# G59.1 to G59.9, come from LinuxCNC and do not exist on a Haas.
STANDARD_OFFSETS = ("G54", "G55", "G56", "G57", "G58", "G59")
EXTRA_OFFSET_COUNT = 99

# "G154", optional spaces, "P", then the number: matches "G154 P5",
# "g154p05" and "G154  P 12". The brackets ( ) capture the number.
_G154 = re.compile(r"G154\s*P\s*(\d+)")


def work_offset_code(text):
    """
    Check a work offset and return it the way the post writes it.

    Inputs:
        text -- e.g. "G54", "g55", "G154 P5" or "G154P05".
    Output:
        The tidy form: "G54".."G59" or "G154 P1".."G154 P99".
        Raises ValueError for anything the classic control does not have.

    Worked example:
        >>> work_offset_code("g55"), work_offset_code("G154P05")
        ('G55', 'G154 P5')
        >>> work_offset_code("G59.1")
        Traceback (most recent call last):
        ...
        ValueError: Work offset 'G59.1' does not exist on a classic Haas; use G54-G59 or G154 P1-P99.
    """
    code = text.strip().upper()
    if code in STANDARD_OFFSETS:
        return code
    match = _G154.fullmatch(code)
    if match and 1 <= int(match.group(1)) <= EXTRA_OFFSET_COUNT:
        return f"G154 P{int(match.group(1))}"  # int() drops leading zeros
    raise ValueError(
        f"Work offset {text!r} does not exist on a classic Haas; "
        f"use G54-G59 or G154 P1-P99."
    )


class TravelLimitError(Exception):
    """Raised when a program's moves need more travel than the machine has."""


def check_travel(extents, machine=VF3):
    """
    Refuse a program whose moves span more than the machine's travel.

    WHY A *SPAN* CHECK AND NOT A POSITION CHECK
        The program is written in work coordinates (G54): X0 Y0 is wherever
        William sets the part zero, and the post never learns where that is
        on the table. So the post cannot say "X12 is past the end of the
        table". What it CAN say for certain is: if the tool must travel from
        X-5 to X38, that is 43 in of X, and a 40 in machine cannot do it no
        matter where the vise sits. That catches the big mistakes (wrong
        units, a stray coordinate, a part model 10x too large). The
        operator's G54 setup still has to put the part where it fits.

        The Z span also ignores tool length, for the same reason: the post
        does not know the tool's stick-out. It is a sanity check, not a
        substitute for the machine's own overtravel alarms.

    Inputs:
        extents -- dict mapping axis letter to (lowest, highest) position
                   reached, in inches, e.g. {"X": (-1.0, 12.5), ...}.
                   An axis that never moved can be left out.
        machine -- a MachineLimits; defaults to the VF-3.
    Output:
        None if everything fits. Raises TravelLimitError otherwise.

    Worked example:
        >>> check_travel({"X": (0.0, 10.0), "Y": (0.0, 5.0)})   # fits, no error
        >>> check_travel({"Y": (-1.0, 20.5)})
        Traceback (most recent call last):
        ...
        haas_post.machine.TravelLimitError: Y moves span 21.5 in, but the Haas VF-3 has only 20 in of Y travel.
    """
    travel = {"X": machine.x_travel, "Y": machine.y_travel, "Z": machine.z_travel}

    # .items() gives us each (key, value) pair of the dict in turn.
    for axis, (lowest, highest) in extents.items():
        span = highest - lowest
        if span > travel[axis]:
            raise TravelLimitError(
                f"{axis} moves span {span:g} in, but the {machine.name} "
                f"has only {travel[axis]:g} in of {axis} travel."
            )
