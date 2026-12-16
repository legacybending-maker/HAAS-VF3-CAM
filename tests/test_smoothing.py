"""
test_smoothing.py - checks G187 corner smoothing, from job step to G-code.

WHAT THIS FILE DOES
    Checks that a Smoothing step in a job writes the right G187 line where
    it was placed, that bad levels and tolerances are refused, and that a
    program which changed the smoothing puts it back (bare G187) before M30,
    so the next program on the control starts from the machine's default.

WHERE IT FITS
    Runs with `python -m pytest`. Tests ProgramWriter.smoothing (writer.py)
    and the Smoothing step (toolpath.py).

READ BEFORE THIS
    haas_post/writer.py (smoothing), haas_post/toolpath.py (Smoothing),
    test_toolpath.py.
"""

import pytest

from haas_post import Operation, ProgramWriter, Smoothing, ToolChange, post_job

CUT = Operation("Cut", (
    ("G0", {"X": 0.0, "Y": 0.0, "Z": 5.0}),
    ("G1", {"Z": -1.0, "F": 5.0}),
    ("G1", {"X": 25.4, "F": 10.0}),
), coolant="None")


def test_smoothing_step_writes_g187_before_its_operation():
    lines = post_job([ToolChange(1, 5000), Smoothing("rough", 0.254), CUT],
                     1, "x").splitlines()
    assert lines.index("G187 P1 E.01") < lines.index("(CUT)")


def test_program_resets_smoothing_before_it_ends():
    lines = post_job([ToolChange(1, 5000), Smoothing("finish"), CUT], 1, "x").splitlines()
    assert lines[-6:] == ["G53 G0 Z0.", "M5", "G187", "G53 G0 Y0.", "M30", "%"]


def test_no_smoothing_step_means_no_g187_at_all():
    assert "G187" not in post_job([ToolChange(1, 5000), CUT], 1, "x")


def test_smoothing_none_returns_to_the_machine_default():
    lines = post_job([ToolChange(1, 5000), Smoothing("rough"), CUT, Smoothing(None), CUT],
                     1, "x").splitlines()
    assert lines.count("G187") == 2  # once in the middle, once at the end


@pytest.mark.parametrize("level, tolerance", [
    ("fast", None),  # not a level
    ("finish", 0.0),  # zero tolerance
    ("finish", 0.1),  # 0.1 in: almost certainly a typo or a mm value
    (None, 0.001),  # a tolerance with no level
])
def test_bad_smoothing_is_refused(level, tolerance):
    with pytest.raises(ValueError):
        ProgramWriter(1, "x").smoothing(level, tolerance)
