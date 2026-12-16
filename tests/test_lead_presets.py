"""
test_lead_presets.py - checks William's lead presets without FreeCAD.

WHAT THIS FILE DOES
    freecad_addon/lead_presets.py turns "Mastercam words" (percent of tool,
    line + arc, overlap in inches) into the property values of FreeCAD's
    Lead In/Out dressup. These tests pin that translation down, check that
    settings FreeCAD can't draw are refused with a reason, and check the
    "enter on midpoint" finder on a few toolpaths.

WHERE IT FITS
    Runs with `python -m pytest`. The FreeCAD side (apply_preset) is
    checked inside FreeCAD by examples/freecad_addon_smoke_test.py.

READ BEFORE THIS
    freecad_addon/lead_presets.py.

NEW CONCEPTS IN THIS FILE
    * pytest.approx: compare decimals "near enough", because 12.7 * 0.25
      in binary floating point is not exactly 3.175.
      https://docs.pytest.org/en/stable/reference/reference.html#pytest-approx
    * pytest.raises(..., match=...): the error must happen AND its message
      must say the right thing. https://docs.pytest.org/en/stable/how-to/assert.html
    * dataclasses.replace: a copy of a frozen dataclass with one field
      changed. https://docs.python.org/3/library/dataclasses.html#dataclasses.replace
"""

from dataclasses import replace

import pytest

from freecad_addon.lead_presets import (
    PRESETS,
    LeadMove,
    LeadPreset,
    dressup_settings,
    longest_line_midpoint,
    percent_expressions,
)

HALF_INCH_MM = 12.7  # a 1/2 in end mill


def test_finish_preset_is_line_plus_quarter_arc_with_overlap():
    s = dressup_settings(PRESETS["Finish wall"], HALF_INCH_MM)
    assert s["StyleIn"] == s["StyleOut"] == "Arc"
    assert s["RadiusIn"] == pytest.approx(6.35)  # 50 % of 12.7
    assert s["ExtendLeadIn"] == pytest.approx(3.175)  # 25 % line before the arc
    assert s["AngleIn"] == 90.0
    assert s["OffsetOut"] == pytest.approx(0.254)  # 0.010 in overlap
    assert s["RapidPlunge"] is False  # plunges are fed, never rapid


def test_exit_copies_entry_unless_given():
    preset = LeadPreset("A", entry=LeadMove("None", arc_radius_pct=40.0))
    s = dressup_settings(preset, 10.0)
    assert s["RadiusOut"] == s["RadiusIn"] == pytest.approx(4.0)

    own_exit = replace(preset, exit=LeadMove("Perpendicular", line_length_pct=100.0,
                                             arc_radius_pct=0.0))
    s = dressup_settings(own_exit, 10.0)
    assert s["StyleOut"] == "Perpendicular"
    assert s["RadiusOut"] == pytest.approx(10.0)  # FreeCAD keeps a line's length here


def test_line_only_and_no_lead():
    rough = dressup_settings(PRESETS["Rough"], HALF_INCH_MM)
    assert rough["StyleIn"] == "Perpendicular"
    assert rough["RadiusIn"] == pytest.approx(7.62)  # 60 %

    plunge = LeadPreset("Plunge", entry=LeadMove("None", arc_radius_pct=0.0))
    assert dressup_settings(plunge, HALF_INCH_MM)["StyleIn"] == "Vertical"


def test_a_named_line_style_of_none_adds_no_extension():
    preset = LeadPreset("A", entry=LeadMove("None", line_length_pct=50.0, arc_radius_pct=50.0))
    assert dressup_settings(preset, 10.0)["ExtendLeadIn"] == 0.0


@pytest.mark.parametrize("move, message", [
    (LeadMove(arc_sweep_deg=0.0), "1 to 180"),
    (LeadMove(arc_sweep_deg=181.0), "1 to 180"),
    (LeadMove("Perpendicular", line_length_pct=20.0), "perpendicular line before an arc"),
    (LeadMove("Tangent", line_length_pct=0.0, arc_radius_pct=0.0), "needs a length"),
    (LeadMove("Sideways"), "line must be one of"),
    (LeadMove(arc_radius_pct=-5.0), "negative"),
])
def test_settings_freecad_cannot_draw_are_refused(move, message):
    with pytest.raises(ValueError, match=message):
        dressup_settings(LeadPreset("Bad", entry=move), HALF_INCH_MM)


def test_bad_tool_or_overlap_is_refused():
    with pytest.raises(ValueError, match="diameter"):
        dressup_settings(PRESETS["Rough"], 0.0)
    with pytest.raises(ValueError, match="overlap"):
        dressup_settings(replace(PRESETS["Rough"], overlap_in=-0.01), HALF_INCH_MM)


def test_sizes_stay_tied_to_the_tool():
    e = percent_expressions(PRESETS["Rough"], "Profile001")
    assert e == {"RadiusIn": "Profile001.ToolController.Tool.Diameter.Value * 0.6",
                 "RadiusOut": "Profile001.ToolController.Tool.Diameter.Value * 0.6"}


def rectangle(width, height, z=-2.0):
    """A closed rectangle toolpath, FreeCAD-style, starting at the origin."""
    return [("G0", {"X": 0.0, "Y": 0.0}), ("G1", {"Z": z}),
            ("G1", {"X": width}), ("G1", {"Y": height}),
            ("G1", {"X": 0.0}), ("G1", {"Y": 0.0})]


def test_midpoint_is_on_the_longest_side():
    assert longest_line_midpoint(rectangle(10.0, 30.0)) == (10.0, 15.0)


def test_midpoint_ignores_rapids_and_plunges():
    path = [("G0", {"X": 0.0, "Y": 0.0, "Z": 5.0}),
            ("G0", {"X": 500.0}),  # long rapid: not a cut
            ("G1", {"Z": -100.0}),  # long plunge: not in XY
            ("G1", {"X": 510.0})]  # the only real cut
    assert longest_line_midpoint(path) == (505.0, 0.0)


def test_no_straight_cut_means_no_midpoint():
    circle = [("G0", {"X": 0.0, "Y": 0.0}), ("G1", {"Z": -1.0}),
              ("G2", {"X": 0.0, "Y": 0.0, "I": 5.0, "J": 0.0})]
    assert longest_line_midpoint(circle) is None
    assert longest_line_midpoint([]) is None


def test_a_side_split_into_two_moves_is_one_side():
    # FreeCAD writes the side a contour starts on as two moves. Together
    # they are still the longest side.
    path = rectangle(40.0, 30.0)
    split = path[:2] + [("G1", {"X": 25.0}), ("G1", {"X": 40.0})] + path[3:]
    assert longest_line_midpoint(split) == (20.0, 0.0)


def test_a_reversal_is_not_a_continuation():
    # Out and back along the same line is two cuts, not one long one.
    path = [("G0", {"X": 0.0, "Y": 0.0}), ("G1", {"Z": -1.0}),
            ("G1", {"X": 10.0}), ("G1", {"X": 4.0})]
    assert longest_line_midpoint(path) == (5.0, 0.0)
