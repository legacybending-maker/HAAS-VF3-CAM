"""
square_demo.py - write a small, complete program with the starter post.

WHAT THIS FILE DOES
    Cuts the outline of a 2 x 2 in square with 0.25 in corner radii,
    0.1 in deep, with a 1/2 in endmill, and prints the G-code. It is the
    "hello world" of the post: run it, read the output line by line, and
    compare it with one of William's proven programs.

WHERE IT FITS
    A user of haas_post/writer.py. tests/test_writer.py checks this exact
    program, so if you change the post, the test tells you what moved.

READ BEFORE THIS
    haas_post/writer.py.

HOW TO RUN (from the repository's top folder)
    python examples/square_demo.py               prints the program
    python examples/square_demo.py O1001.nc      also saves it to a file

NEW CONCEPTS IN THIS FILE
    * if __name__ == "__main__": code under this line runs only when you
      start the file directly, not when a test imports it.
      https://docs.python.org/3/library/__main__.html
    * sys.argv: the words typed after the script name on the command line.
      https://docs.python.org/3/library/sys.html#sys.argv
"""

import sys
from pathlib import Path

# Let this script find the haas_post package when run as
# "python examples/square_demo.py" (Python only looks in examples/ by default).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from haas_post import ProgramWriter  # noqa: E402  (import after the path fix, on purpose)

SIZE = 2.0  # square side, inches
RADIUS = 0.25  # corner radius, inches
DEPTH = -0.1  # cut depth below the top of the part (Z0), inches
CLEARANCE = 0.1  # rapid height above the part, inches


def build_square_program():
    """
    Build the demo program and return it as a string.

    The square runs from X0 Y0 to X2 Y2 (part zero at the lower-left
    corner). The tool centre follows the outline itself (no cutter offset)
    to keep the demo simple. It cuts clockwise, which with a right-hand
    spindle (M3) is conventional milling on an outside profile; the
    add-on will choose climb or conventional for real jobs.

    Output:
        The program text, starting and ending with "%".

    Worked example:
        >>> build_square_program().splitlines()[1]
        'O1001 (SQUARE DEMO)'
    """
    r = RADIUS
    w = ProgramWriter(1001, "Square demo")
    w.tool_change(1, rpm=5000, description="1/2 flat endmill")

    w.rapid(x=0, y=r)  # start on the left edge, just above the corner arc
    w.rapid(z=CLEARANCE)
    w.feed_to(z=DEPTH, feed=10)  # plunge slowly

    # Left edge up, then each corner arc and edge, going clockwise.
    # i, j = centre of the arc measured from where the arc starts.
    w.feed_to(y=SIZE - r, feed=30)
    w.arc(x=r, y=SIZE, i=r, j=0, clockwise=True)  # top-left corner
    w.feed_to(x=SIZE - r)
    w.arc(x=SIZE, y=SIZE - r, i=0, j=-r, clockwise=True)  # top-right
    w.feed_to(y=r)
    w.arc(x=SIZE - r, y=0, i=-r, j=0, clockwise=True)  # bottom-right
    w.feed_to(x=r)
    w.arc(x=0, y=r, i=0, j=r, clockwise=True)  # bottom-left, back to start

    w.rapid(z=CLEARANCE)
    return w.finish()


if __name__ == "__main__":
    program = build_square_program()
    print(program, end="")
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(program)
