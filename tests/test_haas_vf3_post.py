"""
test_haas_vf3_post.py - checks the FreeCAD post script without FreeCAD.

WHAT THIS FILE DOES
    freecad_addon/haas_vf3_post.py reads FreeCAD objects. These tests hand
    it stand-in objects shaped like FreeCAD's (same attribute names), and
    check it finds tools, operations, offsets and settings in the right
    places, reports refusals instead of crashing FreeCAD, and that the
    installer's loader really loads it.

WHERE IT FITS
    Runs with `python -m pytest`. The G-code rules themselves are tested in
    test_writer.py and test_toolpath.py; here we test only the FreeCAD side.

READ BEFORE THIS
    freecad_addon/haas_vf3_post.py, freecad_addon/install_post.py.

NEW CONCEPTS IN THIS FILE
    * Stand-in ("fake") objects: types.SimpleNamespace(a=1) makes an object
      with an attribute a. Because the post uses duck typing, a stand-in
      with the right attributes is as good as the real FreeCAD object.
      https://docs.python.org/3/library/types.html#types.SimpleNamespace
    * pytest fixtures tmp_path and capsys: a fresh temporary folder, and
      the text a test printed. https://docs.pytest.org/en/stable/how-to/fixtures.html
    * runpy.run_path: run a Python file the way FreeCAD loads a post.
      https://docs.python.org/3/library/runpy.html
"""

import runpy
import sys
from types import SimpleNamespace as Obj

from freecad_addon import install_post
from freecad_addon.haas_vf3_post import export, job_steps
from haas_post import Operation, ToolChange, WorkOffset


def cmd(name, **params):
    """A stand-in for FreeCAD's Path.Command."""
    return Obj(Name=name, Parameters=params)


def make_job(coolant="Flood", active=True):
    """A stand-in for the list FreeCAD 1.1 passes to export()."""
    job = Obj(Label="Bracket", Operations=[], Stock=None)
    fixture = Obj(Name="Fixture", Label="Fixture", InList=[job],
                  Path=Obj(Commands=[cmd("G54")]))
    tool_controller = Obj(Name="ToolController", Label="TC: 1/2 flat endmill",
                          ToolNumber=3, SpindleSpeed=4500.0, SpindleDir="Forward",
                          Tool=Obj(Label="Endmill"))
    profile = Obj(Name="Profile", Label="Profile outside", Active=active,
                  CoolantMode=coolant, Path=Obj(Commands=[
                      cmd("(Profile outside)"),
                      cmd("G0", Z=15.0),
                      cmd("G0", X=0.0, Y=0.0),
                      cmd("G1", Z=-2.54, F=12.7),
                      cmd("G1", X=50.8, F=12.7),
                      cmd("G0", Z=15.0),
                  ]))
    return [fixture, tool_controller, profile]


def test_freecad_objects_become_job_steps():
    steps = job_steps(make_job())
    assert steps[0] == WorkOffset("G54")
    assert steps[1] == ToolChange(3, 4500.0, "1/2 flat endmill", "Forward")
    assert isinstance(steps[2], Operation)
    assert steps[2].label == "Profile outside"
    assert steps[2].coolant == "Flood"
    assert steps[2].commands[1] == ("G0", {"Z": 15.0})


def test_second_fixture_posts_with_one_retract_between_parts():
    # FreeCAD gives each later fixture "G55" plus a G0 Z to clearance. The
    # rapid is dropped: the writer lifts to G53 Z0. between offsets anyway.
    first = make_job()
    job = first[0].InList[0]
    second_fixture = Obj(Name="Fixture", Label="Fixture", InList=[job],
                         Path=Obj(Commands=[cmd("G55"), cmd("G0", Z=25.0)]))
    steps = job_steps(first + [second_fixture, first[2]])
    assert steps[3] == WorkOffset("G55")
    assert isinstance(steps[4], Operation) and steps[4].label == "Profile outside"
    lines = export(first + [second_fixture, first[2]], "-", "").splitlines()
    assert "G0 G55 X0. Y0." in lines


def test_inactive_operations_are_skipped():
    steps = job_steps(make_job(active=False))
    assert not any(isinstance(s, Operation) for s in steps)


def test_dressup_settings_come_from_its_base_operation():
    dressup = Obj(Name="Ramp", Label="Ramp", Path=Obj(Commands=[]),
                  Base=Obj(Active=True, CoolantMode="Flood"))
    assert job_steps([dressup])[0].coolant == "Flood"


def test_export_returns_a_haas_program():
    lines = export(make_job(), "-", "--number 2001").splitlines()
    assert lines[1] == "O2001 (BRACKET)"  # title from the job's name
    assert "(T3 1/2 FLAT ENDMILL)" in lines
    assert "(PROFILE OUTSIDE)" in lines
    assert "G1 Z-.1 F30." in lines
    assert "X2." in lines


def test_export_writes_the_file_when_given_a_name(tmp_path):
    # FreeCAD 1.0 style: the post writes the file itself.
    target = tmp_path / "O2001.nc"
    program = export(make_job(), str(target), "")
    assert target.read_text() == program


def test_a_refusal_returns_none_and_says_why(capsys):
    assert export(make_job(coolant="Mist"), "-", "") is None
    assert "Mist" in capsys.readouterr().out


def test_bad_arguments_are_reported_not_ignored(capsys):
    assert export(make_job(), "-", "--nmber 5") is None
    assert "--nmber" in capsys.readouterr().out


def test_installed_loader_gives_freecad_a_working_post(tmp_path):
    loader = install_post.install(tmp_path)
    assert loader.name == "haas_vf3_post.py"  # FreeCAD lists it as "haas_vf3"

    # The loader re-imports haas_post fresh (so a `git pull` takes effect).
    # Keep this test's copy separate, then put the original modules back,
    # or later tests would see two different ProgramError classes.
    ours = ("haas_post", "freecad_addon")
    saved = {k: v for k, v in sys.modules.items() if k.split(".")[0] in ours}
    try:
        module = runpy.run_path(str(loader))
        assert module["UNITS"] == "G20"
        assert module["export"](make_job(), "-", "").startswith("%\nO1000 ")
    finally:
        for name in [k for k in sys.modules if k.split(".")[0] in ours]:
            del sys.modules[name]
        sys.modules.update(saved)


def test_compact_argument_removes_spaces():
    program = export(make_job(), "-", "--compact")
    assert "G1Z-.1F30." in program.splitlines()
    assert "(PROFILE OUTSIDE)" in program  # spaces inside comments stay


def test_arc_tolerance_zero_turns_arc_fitting_off():
    # A run of 4 collinear moves: merged into one by default, kept at 0.
    job = make_job()
    job[2].Path.Commands[4:5] = [cmd("G1", X=x, F=12.7) for x in (12.7, 25.4, 38.1, 50.8)]
    assert export(job, "-", "").count("\nX") == 1  # just "X2."
    assert export(job, "-", "--arc-tolerance 0").count("\nX") == 4


def test_negative_arc_tolerance_is_refused(capsys):
    assert export(make_job(), "-", "--arc-tolerance -1") is None
    assert "arc-tolerance" in capsys.readouterr().out


def test_smoothing_argument_writes_g187_and_resets_it():
    lines = export(make_job(), "-", "--smoothing finish").splitlines()
    assert lines[3] == "G187 P3"  # right after the safe-start line
    assert lines[-4] == "G187"  # reset before G53 G0 Y0. and M30


def test_unknown_smoothing_level_is_refused(capsys):
    assert export(make_job(), "-", "--smoothing fastest") is None
    assert "smoothing" in capsys.readouterr().out
