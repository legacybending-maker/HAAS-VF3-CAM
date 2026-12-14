"""
machine.py - what the Haas VF-3 can physically reach, and the check for it.

WHAT THIS FILE DOES
    Describes the VF-3's axis travel (40 x 20 x 25 in) and provides
    check_travel(), which refuses a program whose moves span more than the
    machine can travel.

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
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class MachineLimits:
    """
    Axis travel of a machine, in inches.

    Fields:
        name     -- a label used in error messages.
        x_travel -- total X travel, inches.
        y_travel -- total Y travel, inches.
        z_travel -- total Z travel, inches.

    Worked example:
        >>> VF3.x_travel
        40.0
    """

    name: str
    x_travel: float
    y_travel: float
    z_travel: float


# Haas VF-3 published travel: X 40 in, Y 20 in, Z 25 in.
VF3 = MachineLimits(name="Haas VF-3", x_travel=40.0, y_travel=20.0, z_travel=25.0)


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
