"""
test_machining_lines.py - the add-on's plain helpers, without FreeCAD.

WHAT THIS FILE DOES
    Checks the parts of machining_lines.py, commands.py and
    install_addon.py that don't need FreeCAD: naming new lines, finding
    the part's top, finding a sketch's job, placing buttons on the right
    toolbars, and the installer's InitGui.py loader.

WHERE IT FITS
    Runs with `python -m pytest`. The FreeCAD side is checked inside
    FreeCAD by examples/freecad_addon_smoke_test.py.

READ BEFORE THIS
    freecad_addon/machining_lines.py, freecad_addon/commands.py,
    freecad_addon/install_addon.py.

NEW CONCEPTS IN THIS FILE
    * Stand-in objects again (types.SimpleNamespace), this time linked to
      each other through InList, the way FreeCAD objects are.
    * compile(): checks a piece of Python text is valid code without
      running it. https://docs.python.org/3/library/functions.html#compile
"""

from types import SimpleNamespace as Obj

from freecad_addon import commands, install_addon
from freecad_addon.machining_lines import next_line_label, part_top_z


def test_line_numbers_are_never_reused():
    assert next_line_label(["Machining line 2"]) == "Machining line 3"
    assert next_line_label(["Machining line 2x", "Sketch"]) == "Machining line 1"


def test_part_top_is_the_highest_model():
    low = Obj(Shape=Obj(BoundBox=Obj(ZMax=5.0)))
    high = Obj(Shape=Obj(BoundBox=Obj(ZMax=20.0)))
    assert part_top_z(Obj(Model=Obj(Group=[low, high]))) == 20.0
    assert part_top_z(Obj(Model=Obj(Group=[]))) == 0.0


def make_job_tree():
    """job -> Operations group -> profile, and job -> lines group -> sketch."""
    job = Obj(Operations=None, Stock=None, MachiningLines=None, InList=[])
    operations = Obj(InList=[job])
    job.Operations = operations
    lines = Obj(InList=[job])
    job.MachiningLines = lines
    profile = Obj(Path="...", InList=[operations])
    sketch = Obj(InList=[lines])
    return job, profile, sketch


def test_job_is_found_from_an_operation_or_a_machining_line():
    job, profile, sketch = make_job_tree()
    assert commands.job_of(profile) is job
    assert commands.job_of(sketch) is job
    assert commands.job_of(job) is job
    assert commands.job_of(Obj(InList=[])) is None


def test_job_search_survives_loops():
    a = Obj(InList=[])
    b = Obj(InList=[a])
    a.InList.append(b)  # FreeCAD links can form cycles
    assert commands.job_of(a) is None


def test_every_button_lands_on_a_cam_toolbar():
    changes = commands.toolbar_changes(list(commands.all_commands()))
    placed = {c["append"]: c["toolBar"] for c in changes if c["append"] != "Separator"}
    assert placed == {
        "HaasVF3_Machining_line": "Project Setup",
        "HaasVF3_Cut_along_line": "New Operations",
        "HaasVF3_Leads_Finish_wall": "Path Modification",
        "HaasVF3_Leads_Rough": "Path Modification",
    }
    # One separator per toolbar, before our first button there.
    assert sum(c["append"] == "Separator" for c in changes) == 3


def test_buttons_describe_themselves():
    for command in commands.all_commands().values():
        resources = command.GetResources()
        assert resources["MenuText"] and resources["ToolTip"]


def test_installer_writes_a_loader_that_is_valid_python(tmp_path):
    init_gui = install_addon.install(tmp_path)
    text = init_gui.read_text()
    compile(text, str(init_gui), "exec")  # raises SyntaxError if broken
    assert str(install_addon.REPO) in text
    assert "commands.register()" in text
    # The post's loader is installed by the same run.
    assert (tmp_path / "Macro" / "haas_vf3_post.py").is_file()
