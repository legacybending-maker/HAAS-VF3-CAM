"""
test_writer.py - checks whole programs from haas_post/writer.py.

WHAT THIS FILE DOES
    1. A "golden file" test: builds the square demo and compares it, line
       for line, with tests/expected_square_demo.nc, a program a person
       has read and approved.
    2. Safety tests: the post must refuse programs that are too big for the
       VF-3, arcs whose radius does not close, and cutting before a tool is
       loaded.

WHERE IT FITS
    Runs with every `python -m pytest`, and on GitHub for every push
    (see .github/workflows/tests.yml).

READ BEFORE THIS
    haas_post/writer.py, examples/square_demo.py, tests/test_formatting.py.

NEW CONCEPT: golden-file (snapshot) testing
    For output that is long but must be exact, keep one approved copy in a
    file and compare against it. When the post changes on purpose, update
    the file (`python examples/square_demo.py tests/expected_square_demo.nc`)
    and the diff in the pull request shows exactly which G-code lines
    changed, so a machinist can review the change without reading Python.
"""

from pathlib import Path

import pytest

from examples.square_demo import build_square_program
from haas_post import ProgramError, ProgramWriter, TravelLimitError

EXPECTED = Path(__file__).parent / "expected_square_demo.nc"


def test_square_demo_matches_approved_program():
    assert build_square_program() == EXPECTED.read_text()


def test_program_starts_and_ends_like_a_classic_haas_program():
    lines = build_square_program().splitlines()
    assert lines[0] == "%"
    assert lines[1].startswith("O1001 ")
    assert lines[-2:] == ["M30", "%"]
    # Every tool change is preceded by a G53 retract to machine Z home.
    for n, line in enumerate(lines):
        if line.endswith(" M6"):
            assert "G53 G0 Z0." in lines[n - 2:n]


def test_too_wide_for_the_vf3_is_refused():
    w = ProgramWriter(2, "too wide")
    w.tool_change(1, rpm=5000)
    w.rapid(x=-1, y=0)
    w.rapid(x=40, y=0)  # 41 in of X: one inch more than the VF-3 has
    with pytest.raises(TravelLimitError, match="X moves span 41"):
        w.finish()


def test_arc_bulge_counts_toward_travel():
    # A half circle of radius 10.5 in from (-10.5, 0) to (10.5, 0). Both end
    # points sit at Y0, so checking end points alone would see no Y travel
    # at all, yet the arc swings 10.5 in away from Y0. The post bounds an arc
    # by its full circle (a deliberately generous box), which spans 21 in of
    # Y: more than the VF-3's 20 in, so the program is refused.
    w = ProgramWriter(3, "bulge")
    w.tool_change(1, rpm=5000)
    w.rapid(x=-10.5, y=0)
    w.rapid(z=0)
    w.arc(x=10.5, y=0, i=10.5, j=0, clockwise=True, feed=20)
    with pytest.raises(TravelLimitError, match="Y moves span 21 in"):
        w.finish()


def test_arc_that_does_not_close_is_refused():
    w = ProgramWriter(4, "bad arc")
    w.tool_change(1, rpm=5000)
    w.rapid(x=1, y=0)
    w.rapid(z=0)
    with pytest.raises(ProgramError, match="radius mismatch"):
        w.arc(x=0, y=1.01, i=-1, j=0, clockwise=False, feed=20)


def test_moving_before_a_tool_change_is_refused():
    w = ProgramWriter(5, "no tool")
    with pytest.raises(ProgramError):
        w.rapid(x=0, y=0)


def test_cutting_before_tool_length_comp_is_refused():
    w = ProgramWriter(6, "no G43")
    w.tool_change(1, rpm=5000)
    w.rapid(x=0, y=0)
    with pytest.raises(ProgramError, match="must be rapids"):
        w.feed_to(z=-0.1, feed=10)


def test_unchanged_words_are_not_repeated():
    w = ProgramWriter(7, "modal")
    w.tool_change(1, rpm=5000)
    w.rapid(x=0, y=0)
    w.rapid(z=0.1)
    w.feed_to(z=-0.1, feed=10)
    w.feed_to(x=1, y=0, feed=10)  # Y and F unchanged: only X is written
    w.feed_to(x=1.00001)  # rounds to the same X: no line at all
    assert w.lines[-2:] == ["G1 Z-.1 F10.", "X1."]


def test_second_tool_change_stops_the_first_tool_safely():
    w = ProgramWriter(8, "two tools")
    w.tool_change(1, rpm=5000)
    w.rapid(x=0, y=0)
    w.rapid(z=0.1)
    w.tool_change(2, rpm=8000, coolant=False)
    w.rapid(x=1, y=1)
    w.rapid(z=0.1)
    lines = w.finish().splitlines()
    t2 = lines.index("T2 M6")
    # retract first, then coolant off, then spindle off, then the change
    assert lines[t2 - 4:t2 + 1] == ["G53 G0 Z0.", "M9", "M5", "(T2)", "T2 M6"]
    assert "G43 H2 Z.1" in lines  # tool 2 had coolant off, so no M8


def test_each_tool_must_state_its_own_feed():
    # A restart at T2 must not depend on a feed set while T1 was cutting.
    w = ProgramWriter(9, "feed per tool")
    w.tool_change(1, rpm=5000)
    w.rapid(x=0, y=0)
    w.rapid(z=0.1)
    w.feed_to(z=-0.1, feed=10)
    w.tool_change(2, rpm=8000)
    w.rapid(x=0, y=0)
    w.rapid(z=0.1)
    with pytest.raises(ProgramError, match="needs a feed rate"):
        w.feed_to(z=-0.1)


def test_helix_counts_its_z_travel():
    w = ProgramWriter(10, "helix")
    w.tool_change(1, rpm=5000)
    w.rapid(x=0, y=0)
    w.rapid(z=0.1)
    w.feed_to(z=0, feed=10)
    w.arc(x=0, y=0, i=0.5, j=0, z=-0.25, feed=20)
    assert w.lines[-1] == "G2 X0. Y0. Z-.25 I.5 J0. F20."
    assert w.extents["Z"] == (-0.25, 0.1)
