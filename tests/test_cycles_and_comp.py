"""
test_cycles_and_comp.py - checks drilling, tapping, cutter comp, work
offsets and coolant options.

WHAT THIS FILE DOES
    1. A golden-file test: examples/drill_tap_demo.py must post exactly as
       tests/expected_drill_tap_demo.nc, which William reviews.
    2. Writer tests: the exact lines each canned cycle, G41/G42/G40 and
       work offset change produce.
    3. Refusal tests: every unsafe version must raise instead of posting.
    4. FreeCAD-style tests: the commands FreeCAD 1.1's Drilling and
       Tapping operations really produce (read from FreeCAD's source,
       Path/Op/Drilling.py and Path/Base/Generator/tapping.py) post as
       compact Haas cycles.

WHERE IT FITS
    Runs with `python -m pytest`. The older move rules are tested in
    test_writer.py and test_toolpath.py.

READ BEFORE THIS
    haas_post/writer.py (the "Work offsets", "Cutter compensation" and
    "Canned cycles" sections), then haas_post/toolpath.py (_drill, _tap).

NEW CONCEPT: pytest fixtures
    `writer_at_part` below is a fixture: pytest calls it and hands the
    result to every test that names it as an argument, so each test starts
    from the same fresh writer without repeating the set-up lines.
    https://docs.pytest.org/en/stable/how-to/fixtures.html
"""

from pathlib import Path

import pytest

from examples.drill_tap_demo import build_drill_tap_program
from haas_post import MachineLimits, Operation, ToolChange, WorkOffset, post_job
from haas_post.machine import TravelLimitError
from haas_post.writer import ProgramError, ProgramWriter

EXPECTED = Path(__file__).parent / "expected_drill_tap_demo.nc"


@pytest.fixture
def writer_at_part():
    """Tool 1 loaded, over X0 Y0, 1 in above the part (G43 written)."""
    w = ProgramWriter(1, "test")
    w.tool_change(1, rpm=2000)
    w.rapid(x=0, y=0)
    w.rapid(z=1)
    return w


def test_demo_matches_approved_program():
    assert build_drill_tap_program() == EXPECTED.read_text()


# ----------------------------------------------------------------------
# Drilling
# ----------------------------------------------------------------------

def test_later_holes_write_only_the_position(writer_at_part):
    w = writer_at_part
    w.drill(1, 1, z=-0.5, r=0.1, feed=10)
    w.drill(2, 1, z=-0.5, r=0.1, feed=10)
    w.drill(2, 3, z=-0.5, r=0.1, feed=10)
    assert w.lines[-3:] == ["G98 G81 X1. Y1. Z-.5 R.1 F10.", "X2.", "Y3."]


def test_a_changed_depth_restates_the_whole_cycle(writer_at_part):
    w = writer_at_part
    w.drill(1, 1, z=-0.5, r=0.1, feed=10)
    w.drill(2, 1, z=-0.75, r=0.1, feed=10)
    assert w.lines[-1] == "G98 G81 X2. Y1. Z-.75 R.1 F10."


def test_spot_drill_dwell_is_in_seconds_with_a_decimal_point(writer_at_part):
    writer_at_part.drill(1, 1, z=-0.1, r=0.1, feed=10, cycle="G82", dwell=0.5)
    assert writer_at_part.lines[-1] == "G98 G82 X1. Y1. Z-.1 R.1 P.5 F10."


def test_high_speed_peck(writer_at_part):
    writer_at_part.drill(1, 1, z=-0.3, r=0.1, feed=10, cycle="G73", peck=0.05)
    assert writer_at_part.lines[-1] == "G98 G73 X1. Y1. Z-.3 R.1 Q.05 F10."


def test_g99_returns_to_r_and_the_next_move_starts_from_there(writer_at_part):
    w = writer_at_part
    w.set_return_plane("G99")
    w.drill(1, 1, z=-0.5, r=0.1, feed=10)
    assert w.lines[-1].startswith("G99 G81")
    assert w.position["Z"] == 0.1


def test_any_ordinary_move_cancels_the_cycle_with_g80_first(writer_at_part):
    w = writer_at_part
    w.drill(1, 1, z=-0.5, r=0.1, feed=10)
    w.rapid(x=5, y=5)
    assert w.lines[-2:] == ["G80", "G0 X5. Y5."]


def test_tool_change_and_program_end_cancel_the_cycle(writer_at_part):
    w = writer_at_part
    w.drill(1, 1, z=-0.5, r=0.1, feed=10)
    lines = w.finish().splitlines()
    assert lines[lines.index("G98 G81 X1. Y1. Z-.5 R.1 F10.") + 1] == "G80"


def test_hole_depth_counts_in_the_travel_check():
    w = ProgramWriter(1, "t", machine=MachineLimits("Mini", 40.0, 20.0, 2.0))
    w.tool_change(1, rpm=2000)
    w.rapid(x=0, y=0)
    w.rapid(z=1)
    w.drill(0, 0, z=-1.5, r=0.1, feed=10)  # 1 in down to -1.5: 2.5 in of Z
    with pytest.raises(TravelLimitError):
        w.finish()


@pytest.mark.parametrize("kwargs, message", [
    (dict(cycle="G83"), "peck"),                          # G83 without Q
    (dict(cycle="G81", peck=0.1), "does not peck"),
    (dict(cycle="G82"), "dwell"),                         # G82 without P
    (dict(cycle="G81", dwell=0.5), "no dwell"),
    (dict(cycle="G85"), "Unknown drilling cycle"),
    (dict(feed=0), "more than 0"),
])
def test_bad_drilling_numbers_are_refused(writer_at_part, kwargs, message):
    args = dict(z=-0.5, r=0.1, feed=10) | kwargs
    with pytest.raises(ValueError, match=message):
        writer_at_part.drill(1, 1, **args)


def test_r_plane_must_be_above_the_hole_bottom(writer_at_part):
    with pytest.raises(ProgramError, match="above the hole bottom"):
        writer_at_part.drill(1, 1, z=0.1, r=0.1, feed=10)


def test_tool_must_start_at_or_above_r(writer_at_part):
    writer_at_part.rapid(z=0.05)
    with pytest.raises(ProgramError, match="below the R plane"):
        writer_at_part.drill(1, 1, z=-0.5, r=0.1, feed=10)


def test_no_cycle_before_tool_length_comp():
    w = ProgramWriter(1, "t")
    w.tool_change(1, rpm=2000)
    w.rapid(x=0, y=0)  # no Z move yet, so no G43 yet
    with pytest.raises(ProgramError, match="G43"):
        w.drill(1, 1, z=-0.5, r=0.1, feed=10)


# ----------------------------------------------------------------------
# Tapping
# ----------------------------------------------------------------------

def test_tap_feed_is_rpm_times_pitch_to_four_decimals():
    w = ProgramWriter(1, "t")
    w.tool_change(7, rpm=500)
    w.rapid(x=0, y=0)
    w.rapid(z=0.5)
    w.tap(0, 0, z=-0.7, r=0.1, pitch=1.75 / 25.4)  # M12 x 1.75
    assert w.lines[-1] == "G98 G84 X0. Y0. Z-.7 R.1 F34.4488"  # as Haas's own example


def test_after_tapping_the_next_cut_states_its_feed(writer_at_part):
    w = writer_at_part
    w.tap(1, 1, z=-0.5, r=0.1, pitch=0.05)  # 1/4-20 at 2000 RPM: F100.
    w.feed_to(z=0, feed=100)
    assert w.lines[-1] == "G1 Z0. F100."


def test_a_feed_mistaken_for_a_pitch_is_refused(writer_at_part):
    with pytest.raises(ValueError, match="pitch"):
        writer_at_part.tap(1, 1, z=-0.5, r=0.1, pitch=0.5)


# ----------------------------------------------------------------------
# Cutter compensation
# ----------------------------------------------------------------------

def test_comp_waits_for_the_first_straight_xy_move(writer_at_part):
    w = writer_at_part
    w.cutter_comp("G41", d=11)
    w.feed_to(z=-0.25, feed=10)          # Z only: comp not yet on
    w.feed_to(x=1, y=0)                  # the lead-in carries G41
    w.cancel_comp()
    w.feed_to(x=2, y=0)                  # the lead-out carries G40
    assert w.lines[-3:] == ["G1 Z-.25 F10.", "G41 D11 X1.", "G40 X2."]


def test_d_defaults_to_the_tool_number(writer_at_part):
    writer_at_part.cutter_comp("G42")
    writer_at_part.feed_to(x=1, feed=10)
    assert writer_at_part.lines[-1] == "G1 G42 D1 X1. F10."


def test_comp_cannot_start_on_an_arc(writer_at_part):
    writer_at_part.rapid(x=1, y=0)
    writer_at_part.cutter_comp("G41")
    with pytest.raises(ProgramError, match="not on an arc"):
        writer_at_part.arc(x=0, y=1, i=-1, j=0, clockwise=False, feed=10)


def test_comp_must_be_off_before_a_tool_change(writer_at_part):
    writer_at_part.cutter_comp("G41")
    writer_at_part.feed_to(x=1, feed=10)
    with pytest.raises(ProgramError, match="still on"):
        writer_at_part.tool_change(2, rpm=3000)


def test_comp_must_be_off_at_program_end(writer_at_part):
    writer_at_part.cutter_comp("G41")
    writer_at_part.feed_to(x=1, feed=10)
    with pytest.raises(ProgramError, match="still on"):
        writer_at_part.finish()


def test_switching_sides_without_g40_is_refused(writer_at_part):
    writer_at_part.cutter_comp("G41")
    writer_at_part.feed_to(x=1, feed=10)
    with pytest.raises(ProgramError, match="cancel it with G40"):
        writer_at_part.cutter_comp("G42")


def test_no_canned_cycle_with_comp_on(writer_at_part):
    writer_at_part.cutter_comp("G41")
    writer_at_part.feed_to(x=1, feed=10)
    with pytest.raises(ProgramError, match="canned cycle"):
        writer_at_part.drill(1, 1, z=-0.5, r=0.1, feed=10)


# ----------------------------------------------------------------------
# Work offsets
# ----------------------------------------------------------------------

def test_g154_offsets_are_written_in_full(writer_at_part):
    writer_at_part.set_work_offset("G154 P12")
    writer_at_part.rapid(x=1, y=1)
    assert writer_at_part.lines[-2:] == ["G53 G0 Z0.", "G0 G154 P12 X1. Y1."]


def test_each_tool_restates_its_work_offset():
    w = ProgramWriter(1, "t")
    w.set_work_offset("G56")  # before any tool: no retract needed
    w.tool_change(1, rpm=2000)
    w.rapid(x=0, y=0)
    w.tool_change(2, rpm=2000)
    w.rapid(x=0, y=0)
    assert w.lines.count("G0 G56 X0. Y0.") == 2
    assert w.lines.count("G53 G0 Z0.") == 2  # one per tool change, no extra


def test_travel_is_checked_per_offset(writer_at_part):
    # 30 in of X in G54 and 30 in in G55: each fits a 40 in machine,
    # even though the numbers together span 60 in.
    w = writer_at_part
    w.rapid(x=-15)
    w.rapid(x=15)
    w.set_work_offset("G55")
    w.rapid(x=30, y=0)
    w.rapid(x=0)
    w.finish()  # no TravelLimitError


@pytest.mark.parametrize("code", ["G59.1", "G154 P0", "G154 P100", "G53", "G110"])
def test_offsets_the_classic_control_lacks_are_refused(writer_at_part, code):
    with pytest.raises(ValueError, match="classic Haas"):
        writer_at_part.set_work_offset(code)


# ----------------------------------------------------------------------
# Coolant options
# ----------------------------------------------------------------------

def test_a_fitted_option_uses_its_own_codes():
    tsc = MachineLimits("VF-3 with TSC", 40.0, 20.0, 25.0, coolant=("Flood", "Through"))
    w = ProgramWriter(1, "t", machine=tsc)
    w.tool_change(1, rpm=2000, coolant="Through")
    w.rapid(x=0, y=0)
    w.rapid(z=1)
    lines = w.finish().splitlines()
    assert "G43 H1 Z1. M88" in lines
    assert lines[-5] == "M89"  # off after the retract, before M5


def test_an_option_the_machine_lacks_is_refused():
    with pytest.raises(ValueError, match="not fitted"):
        ProgramWriter(1, "t").tool_change(1, rpm=2000, coolant="Through")


# ----------------------------------------------------------------------
# FreeCAD 1.1-style toolpaths through post_job()
# ----------------------------------------------------------------------

# What FreeCAD 1.1's Drilling operation writes for two pecked holes,
# 25.4 mm apart (lengths in mm, feed in mm/s): clearance, G98, then per
# hole a rapid to XY (and to safe height for the first), then the cycle.
DRILLING = (
    ("(Begin Drilling)", {}),
    ("G90", {}),
    ("G0", {"Z": 25.4}),
    ("G98", {}),
    ("G0", {"X": 25.4, "Y": 25.4}),
    ("G0", {"Z": 12.7}),
    ("G83", {"X": 25.4, "Y": 25.4, "Z": -19.05, "R": 2.54, "Q": 3.81, "F": 3.3867}),
    ("G0", {"X": 50.8, "Y": 25.4}),
    ("G83", {"X": 50.8, "Y": 25.4, "Z": -19.05, "R": 2.54, "Q": 3.81, "F": 3.3867}),
    ("G80", {}),
)


def drill_job(*commands, tool=ToolChange(3, 2000, "Drill")):
    op = Operation("Drill", commands, coolant="Flood")
    return post_job([tool, op], 1, "t").splitlines()


def test_freecad_drilling_posts_as_a_compact_cycle():
    lines = drill_job(*DRILLING)
    start = lines.index("(DRILL)")
    assert lines[start + 1:start + 6] == [
        "G0 G54 X1. Y1.",
        "G43 H3 Z1. M8",
        "Z.5",                                    # initial point for G98
        "G98 G83 X1. Y1. Z-.75 R.1 Q.15 F8.",
        "X2.",                                    # FreeCAD's rapid dropped
    ]
    assert lines[start + 6] == "G80"


def test_a_held_rapid_that_goes_elsewhere_is_written_after_g80():
    lines = drill_job(*DRILLING[:-1], ("G0", {"Z": 25.4}), ("G1", {"Z": 20.0, "F": 5.0}))
    cancel = lines.index("G80")
    assert lines[cancel + 1:cancel + 3] == ["G0 Z1.", "G1 Z.7874 F11.81"]


def test_freecad_tapping_reads_the_pitch_from_f():
    # FreeCAD 1.1's tapping generator: F is the PITCH in mm, S the RPM.
    tapping = (
        ("G0", {"Z": 25.4}),
        ("G98", {}),
        ("G0", {"X": 25.4, "Y": 25.4, "Z": 5.08}),
        ("G84", {"X": 25.4, "Y": 25.4, "Z": -12.7, "R": 2.54, "S": 500.0, "F": 25.4 / 20}),
        ("G0", {"X": 50.8, "Y": 25.4, "Z": 5.08}),
        ("G84", {"X": 50.8, "Y": 25.4, "Z": -12.7, "R": 2.54, "S": 500.0, "F": 25.4 / 20}),
        ("G80", {}),
    )
    lines = drill_job(*tapping, tool=ToolChange(6, 500, "1/4-20 tap"))
    assert "G98 G84 X1. Y1. Z-.5 R.1 F25." in lines  # 500 RPM x 0.05 in
    assert lines[lines.index("G98 G84 X1. Y1. Z-.5 R.1 F25.") + 1] == "X2."


def test_tapping_speed_must_match_the_tool():
    tap = ("G84", {"X": 0.0, "Y": 0.0, "Z": -12.7, "R": 2.54, "S": 800.0, "F": 1.27})
    with pytest.raises(ProgramError, match="S800"):
        drill_job(("G0", {"X": 0.0, "Y": 0.0}), ("G0", {"Z": 5.0}), tap,
                  tool=ToolChange(6, 500))


def test_freecad_comp_commands():
    lines = drill_job(
        ("G0", {"X": -12.7, "Y": -12.7}),
        ("G0", {"Z": 5.0}),
        ("G1", {"Z": -2.54, "F": 5.0}),
        ("G41", {"D": 23.0}),
        ("G1", {"X": 0.0, "Y": 0.0}),
        ("G1", {"X": 25.4}),
        ("G40", {}),
        ("G1", {"X": 38.1, "Y": -12.7}),
    )
    assert "G41 D23 X0. Y0." in lines
    assert "G40 X1.5 Y-.5" in lines


def test_job_with_two_offsets_retracts_between_them():
    op = Operation("Face", (("G0", {"X": 0.0, "Y": 0.0}), ("G0", {"Z": 5.08})), coolant="Flood")
    lines = post_job([WorkOffset("G54"), ToolChange(1, 5000), op,
                      WorkOffset("G55"), op], 1, "t").splitlines()
    second = lines.index("(FACE)", lines.index("(FACE)") + 1)
    assert lines[second - 1:second + 3] == ["G53 G0 Z0.", "(FACE)", "G0 G55 X0. Y0.", "Z.2"]


def test_offset_change_with_tool_change_retracts_once():
    op = Operation("Face", (("G0", {"X": 0.0, "Y": 0.0}), ("G0", {"Z": 5.08})), coolant="Flood")
    lines = post_job([ToolChange(1, 5000), op, WorkOffset("G55"),
                      ToolChange(2, 5000), op], 1, "t").splitlines()
    assert lines.count("G53 G0 Z0.") == 3  # first change, second change, end
    assert "G0 G55 X0. Y0." in lines
