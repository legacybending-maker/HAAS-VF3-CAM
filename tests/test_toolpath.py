"""
test_toolpath.py - checks haas_post/toolpath.py, the FreeCAD-to-Haas bridge.

WHAT THIS FILE DOES
    1. A golden-file test: the FreeCAD-style demo job must post exactly as
       tests/expected_freecad_job_demo.nc, which a person has approved.
    2. Unit tests for each rule the bridge adds: mm to inches, mm/s to
       IPM, XY before Z after a tool change, helixes, and every command or
       setting it must refuse rather than guess at.

WHERE IT FITS
    Runs with `python -m pytest`. The FreeCAD-object side is tested in
    test_haas_vf3_post.py.

READ BEFORE THIS
    haas_post/toolpath.py, examples/freecad_job_demo.py, test_writer.py.

NEW CONCEPT: helper functions in tests
    one_op() below builds a tiny job so each test shows only the commands
    it is about. Less repeated set-up means the point of each test stands
    out. https://docs.pytest.org/en/stable/how-to/assert.html
"""

from pathlib import Path

import pytest

from examples.freecad_job_demo import build_job_program
from haas_post import Operation, ToolChange, WorkOffset, post_job
from haas_post.writer import ProgramError

EXPECTED = Path(__file__).parent / "expected_freecad_job_demo.nc"

# A start every test can share: tool 1 at the part, 0.2 in (5.08 mm) above
# it, over X0 Y0, already cutting at 10 mm/s.
START = (
    ("G0", {"Z": 15.0}),
    ("G0", {"X": 0.0, "Y": 0.0}),
    ("G0", {"Z": 5.08}),
)


def one_op(*commands, coolant="Flood", tool=ToolChange(1, 5000)):
    """Post one tool and one operation; return the program as a list of lines."""
    op = Operation("Test op", START + commands, coolant=coolant)
    return post_job([tool, op], 1, "test").splitlines()


def test_demo_job_matches_approved_program():
    assert build_job_program() == EXPECTED.read_text()


def test_millimetres_and_mm_per_second_become_inches_and_ipm():
    lines = one_op(("G1", {"Z": -2.54, "F": 12.7}))  # 0.1 in deep at 30 IPM
    assert "G1 Z-.1 F30." in lines


def test_xy_is_written_before_z_after_a_tool_change():
    lines = one_op()
    first_move = lines.index("(TEST OP)") + 1
    assert lines[first_move:first_move + 3] == [
        "G0 G54 X0. Y0.",  # XY at the top of Z travel first
        "G43 H1 Z.5906 M8",  # then down to clearance, tool length on
        "Z.2",
    ]


def test_one_rapid_with_xyz_is_split_into_xy_then_z():
    op = Operation("Op", (("G0", {"X": 25.4, "Y": 25.4, "Z": 25.4}),))
    lines = post_job([ToolChange(1, 5000), op], 1, "t").splitlines()
    assert lines[lines.index("(OP)") + 1:][:2] == ["G0 G54 X1. Y1.", "G43 H1 Z1."]


def test_helix_is_one_arc_line_with_a_z_word():
    lines = one_op(
        ("G1", {"X": 0.0, "Y": 0.0, "Z": 0.0, "F": 5.0}),
        ("G2", {"X": 0.0, "Y": 0.0, "Z": -2.54, "I": 12.7, "J": 0.0, "F": 10.0}),
    )
    assert "G2 X0. Y0. Z-.1 I.5 J0. F23.62" in lines


def test_converted_feed_that_prints_the_same_is_not_repeated():
    # Two feeds a hair apart, as unit conversion and FreeCAD's own
    # rounding produce: 29.999999999999996 and 30.0000002 IPM. Both print
    # as F30., so the second line must not repeat the F word.
    lines = one_op(("G1", {"Z": -2.54, "F": 12.7}), ("G1", {"X": 25.4, "F": 12.7000001}))
    cut = lines.index("G1 Z-.1 F30.")
    assert lines[cut + 1] == "X1."


def test_each_tool_restates_its_feed():
    second = Operation("Second", START + (("G1", {"Z": 0.0, "F": 12.7}),), coolant="Flood")
    first = Operation("First", START + (("G1", {"Z": 0.0, "F": 12.7}),), coolant="Flood")
    lines = post_job([ToolChange(1, 5000), first, ToolChange(2, 6000), second],
                     1, "t").splitlines()
    assert lines.count("G1 Z0. F30.") == 2  # same feed, written again for T2


def test_freecad_comments_are_dropped_and_operation_label_kept():
    lines = one_op(("(Compensated Tool Path. Diameter: 6.35)", {}))
    assert "(TEST OP)" in lines
    assert not any("COMPENSATED" in line for line in lines)


# G81/G83 here have no Z or R, and G41 carries an X: each is refused for
# that reason. Fully formed cycles and comp are tested in test_cycles_and_comp.py.
@pytest.mark.parametrize("name", ["G81", "G83", "G91", "G18", "G41", "G74", "G85", "G59.1", "M8"])
def test_commands_the_post_cannot_write_safely_are_refused(name):
    with pytest.raises(ProgramError):
        one_op((name, {"X": 1.0}))


def test_mist_coolant_is_refused():
    with pytest.raises(ProgramError, match="Mist"):
        one_op(coolant="Mist")


def test_reverse_spindle_is_refused():
    with pytest.raises(ProgramError, match="Reverse"):
        one_op(tool=ToolChange(1, 5000, spindle="Reverse"))


def test_zero_rpm_is_refused():
    with pytest.raises(ProgramError, match="RPM"):
        one_op(tool=ToolChange(1, 0))


def test_zero_feed_is_refused():
    with pytest.raises(ValueError, match="more than 0"):
        one_op(("G1", {"Z": 0.0, "F": 0.0}))


def test_work_offsets_the_haas_does_not_have_are_refused():
    # G59.1 is a LinuxCNC offset FreeCAD offers; a classic Haas has none.
    with pytest.raises(ProgramError, match="G59.1"):
        post_job([WorkOffset("G59.1"), ToolChange(1, 5000), Operation("x")], 1, "t")


def test_operations_on_one_tool_must_agree_on_coolant():
    wet = Operation("Wet", START, coolant="Flood")
    dry = Operation("Dry", START, coolant="None")
    with pytest.raises(ProgramError, match="same coolant"):
        post_job([ToolChange(1, 5000), wet, dry], 1, "t")


def test_no_coolant_means_no_m8_or_m9():
    lines = one_op(coolant="None")
    assert "M8" not in " ".join(lines).split()
    assert "M9" not in lines


def test_an_oversize_freecad_job_is_refused():
    # 1100 mm is 43.3 in of X: more than the VF-3's 40 in.
    from haas_post import TravelLimitError
    with pytest.raises(TravelLimitError):
        one_op(("G1", {"Z": 0.0, "F": 5.0}), ("G1", {"X": 1100.0}))
