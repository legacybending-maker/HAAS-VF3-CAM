"""
haas_vf3_post.py - the post processor FreeCAD 1.1's CAM workbench runs.

WHAT THIS FILE DOES
    When you press "Post Process" on a CAM job with the "haas_vf3" post
    selected, FreeCAD calls export() below with the job's pieces in
    machine order: the work offset ("fixture"), tool controllers and
    operations. This file reads what it needs from those FreeCAD objects,
    turns them into plain steps (haas_post.toolpath), and returns the
    finished classic-Haas program for FreeCAD to save.

    It is deliberately thin. All G-code rules live in haas_post/, which is
    tested without FreeCAD. This file only answers "where in a FreeCAD
    object is the tool number / the speed / the moves?".

WHERE IT FITS
    FreeCAD CAM job  ->  haas_vf3_post.py  (you are here)
                     ->  haas_post.toolpath.post_job()
                     ->  haas_post.writer.ProgramWriter  ->  O####.nc

    FreeCAD finds post processors by file name: any "<name>_post.py" in
    its search folders. install_post.py (next to this file) puts a small
    loader called haas_vf3_post.py in your FreeCAD macro folder that
    imports this file from the repository, so `git pull` updates it.

READ BEFORE THIS
    haas_post/toolpath.py (the steps this file produces).

HOW FREECAD CALLS IT (FreeCAD 1.1, "script" style post processor)
    FreeCAD 1.1 has two kinds of post: newer classes, and older scripts
    with an export() function. It still runs scripts (through its
    WrapperPost class, Path/Post/Processor.py), and a script is far
    simpler, so we use that. It calls:
        export(objectslist, "-", job.PostProcessorArgs)
    and writes the returned text to the file named in the job.
    FreeCAD 1.0 passes a real file name instead of "-"; then we write it.

NEW CONCEPTS IN THIS FILE
    * Duck typing: we never check "is this a FreeCAD ToolController?". We
      check "does it have a ToolNumber?" (hasattr). If it walks like a
      duck... That also lets the tests use simple stand-in objects instead
      of a real FreeCAD. https://docs.python.org/3/glossary.html#term-duck-typing
    * Importing inside a function: FreeCAD is imported only inside the
      error-reporting function, so the rest of this file loads without
      FreeCAD installed.
    * argparse: reads options like "--number 1234" from a string.
      https://docs.python.org/3/library/argparse.html
    * FreeCAD's Path.Command: each toolpath step has .Name ("G1") and
      .Parameters ({"X": 10.0, "F": 5.0}), lengths in mm, feeds in mm/s.
      https://wiki.freecad.org/CAM_scripting
"""

import argparse
import shlex
from pathlib import Path

from haas_post import (Operation, Smoothing, ToolChange, TravelLimitError, WorkOffset,
                       post_job)
from haas_post.arcfit import DEFAULT_TOLERANCE_IN
from haas_post.program_size import compact_program
from haas_post.writer import ProgramError

# FreeCAD shows TOOLTIP when you pick a post processor in the job settings.
TOOLTIP = """Haas VF-3, classic (pre-NGC) control, inch (G20).
Arcs as G2/G3, G53 retracts, G43 on the first Z move, travel check.
Supports G0/G1/G2/G3 (helix too), drilling G81/G82/G83/G73, rigid
tapping G84, cutter comp G41/G42 D#, offsets G54-G59 and G154 P1-P99,
flood coolant (other options once fitted in haas_post/machine.py).
Refuses anything else with a message instead of guessing."""

# FreeCAD shows this under "Arguments". Set them in the job's
# Output > Post Processor Arguments box, e.g.:  --number 1234
TOOLTIP_ARGS = """--number N   program number O0001..O9999 (default 1000)
--title TEXT  program name on the control (default: the job's name)
--arc-tolerance IN  fit short G1 runs to arcs within this many inches
              (default 0.0005; 0 turns arc fitting off)
--compact     leave out the spaces between words (smaller file)
--smoothing LEVEL  write G187 rough, medium or finish at the start"""

# FreeCAD 1.1 reads UNITS to label the post as inch ("G20") or metric.
UNITS = "G20"

# Used when the job does not set --number. O1000 is just a starting point:
# give every real job its own number so it does not overwrite another
# program with the same number in the control's memory.
DEFAULT_PROGRAM_NUMBER = 1000


def parse_arguments(argstring):
    """
    Read the job's post processor arguments.

    Inputs:
        argstring -- text such as '--number 1234 --title "Bracket op1"'.
    Output:
        An object with .number (int), .title (str or None),
        .arc_tolerance (inches, float), .compact (True/False) and
        .smoothing ("rough", "medium", "finish" or None).
        Raises ValueError for anything it does not understand, so a typo
        is reported instead of being ignored.

    Worked example:
        >>> options = parse_arguments('--number 1234 --title "Bracket op1"')
        >>> options.number, options.title
        (1234, 'Bracket op1')
        >>> parse_arguments("").number
        1000
        >>> parse_arguments("--arc-tolerance 0.001 --compact").compact
        True
    """
    # exit_on_error=False: argparse normally ends the whole program on a
    # bad argument, which would take FreeCAD down with it.
    parser = argparse.ArgumentParser(prog="haas_vf3", add_help=False, exit_on_error=False)
    parser.add_argument("--number", type=int, default=DEFAULT_PROGRAM_NUMBER)
    parser.add_argument("--title", default=None)
    parser.add_argument("--arc-tolerance", type=float, default=DEFAULT_TOLERANCE_IN)
    # action="store_true": the flag takes no value; present means True.
    parser.add_argument("--compact", action="store_true")
    # One level for the whole program for now. Per-operation smoothing
    # (rough for clearing, finish for the last pass) needs a setting on
    # each operation, which comes with the add-on's operation dialogs.
    parser.add_argument("--smoothing", choices=["rough", "medium", "finish"], default=None)
    try:
        options, unknown = parser.parse_known_args(shlex.split(argstring or ""))
    except argparse.ArgumentError as error:
        raise ValueError(f"Post processor arguments: {error}") from None
    if unknown:
        raise ValueError(f"Unknown post processor arguments: {' '.join(unknown)}")
    if options.arc_tolerance < 0:
        raise ValueError("--arc-tolerance must be 0 (off) or more.")
    return options


def _op_property(obj, name, default=None):
    """
    Read a property from an operation, or from the operation it wraps.

    A FreeCAD "dressup" (e.g. a ramp entry) wraps another operation in its
    .Base, and settings like Active or CoolantMode live on that base.
    This mirrors FreeCAD's own Path.Base.Util.opProperty.

    Worked example (SimpleNamespace makes a quick stand-in object):
        >>> from types import SimpleNamespace as Obj
        >>> dressup = Obj(Base=Obj(CoolantMode="Flood"))
        >>> _op_property(dressup, "CoolantMode", "None")
        'Flood'
    """
    if hasattr(obj, name):
        return getattr(obj, name)
    if hasattr(obj, "Base"):
        return _op_property(obj.Base, name, default)
    return default


def _commands(obj):
    """Return an object's toolpath as plain (name, params) pairs (mm, mm/s)."""
    return tuple((c.Name, dict(c.Parameters)) for c in obj.Path.Commands)


def _tool_description(tool_controller):
    """
    The text for the tool comment, from the tool controller's name.

    FreeCAD names tool controllers "TC: <tool>", e.g. "TC: 5mm Endmill".
    That name includes the size, which the bare tool name ("Endmill")
    often does not, and the operator wants the size on screen. We drop
    the "TC:" part, which means nothing at the machine.

    Worked example:
        >>> from types import SimpleNamespace as Obj
        >>> _tool_description(Obj(Label="TC: 1/4 flat endmill"))
        '1/4 flat endmill'
    """
    label = tool_controller.Label
    if label.startswith("TC:"):
        label = label[len("TC:"):]
    return label.strip()


def job_steps(objectslist):
    """
    Turn FreeCAD's list of postable objects into haas_post job steps.

    Inputs:
        objectslist -- what FreeCAD passes to export(): fixture objects
                       (named "Fixture"), tool controllers and operations.
    Output:
        A list of WorkOffset, ToolChange and Operation steps.

    How each object is recognised (duck typing, see the file header):
        "Fixture" name     -> WorkOffset for each G54..G59 command it holds
                              (its clearance rapid is dropped, see below)
        has ToolNumber     -> ToolChange (a FreeCAD tool controller)
        anything with Path -> Operation (skipped if not Active)

    Worked example with stand-in objects:
        >>> from types import SimpleNamespace as Obj
        >>> tc = Obj(Name="TC", Label="TC: 1/4 flat endmill", ToolNumber=2,
        ...          SpindleSpeed=8000.0, SpindleDir="Forward")
        >>> [type(s).__name__ for s in job_steps([tc])]
        ['ToolChange']
    """
    steps = []
    for obj in objectslist:
        if getattr(obj, "Name", "") == "Fixture":
            # FreeCAD makes a stand-in object per work offset. Its path is
            # "G54" (and, for later offsets, a G0 Z to clearance). We drop
            # that rapid: the writer lifts to machine Z home (G53 G0 Z0.)
            # between offsets, which is higher and does not depend on
            # either part's zero.
            other = []
            for name, params in _commands(obj):
                if name.upper().startswith("G5"):
                    steps.append(WorkOffset(name.upper()))
                elif name.upper() not in ("G0", "G00"):
                    other.append((name, params))
            if other:
                steps.append(Operation("", tuple(other)))
        elif hasattr(obj, "ToolNumber"):
            steps.append(ToolChange(
                tool=int(obj.ToolNumber),
                rpm=float(obj.SpindleSpeed),
                description=_tool_description(obj),
                spindle=getattr(obj, "SpindleDir", "Forward"),
            ))
        elif getattr(obj, "Path", None) is not None:
            if not _op_property(obj, "Active", True):
                continue  # the operation is switched off in the job
            steps.append(Operation(
                label=obj.Label,
                commands=_commands(obj),
                coolant=_op_property(obj, "CoolantMode", "None"),
            ))
    return steps


def _job_label(objectslist):
    """Find the CAM job's name: the fixture object lists the job as a parent."""
    for obj in objectslist:
        for parent in getattr(obj, "InList", []):
            if hasattr(parent, "Operations") and hasattr(parent, "Stock"):
                return parent.Label
    return "FreeCAD job"


def _report_error(message):
    """Show an error where the user will see it: a dialog in FreeCAD, else print."""
    text = f"Haas VF-3 post: no program written.\n{message}\n"
    try:
        import FreeCAD  # only available inside FreeCAD
    except ImportError:
        print(text)
        return
    FreeCAD.Console.PrintError(text)  # the Report view
    if FreeCAD.GuiUp:
        from PySide import QtGui  # FreeCAD's bundled Qt for Python
        QtGui.QMessageBox.critical(None, "Haas VF-3 post", text)


def export(objectslist, filename, argstring):
    """
    FreeCAD's entry point: return the G-code for a job, or None on error.

    Inputs:
        objectslist -- the job's fixtures, tool controllers and operations.
        filename    -- "-" in FreeCAD 1.1 (FreeCAD saves the result itself);
                       a real path in FreeCAD 1.0, which we then write.
        argstring   -- the job's post processor arguments (see TOOLTIP_ARGS).
    Output:
        The program text. On any refusal from the post, None (FreeCAD then
        writes no file) and the reason is shown to the user.

    Worked example (stand-in objects; a real run gets FreeCAD's):
        >>> from types import SimpleNamespace as Obj
        >>> def cmd(name, **params): return Obj(Name=name, Parameters=params)
        >>> tc = Obj(Name="TC", Label="TC: 1/2 endmill", ToolNumber=1,
        ...          SpindleSpeed=5000.0, SpindleDir="Forward")
        >>> op = Obj(Name="Profile", Label="Profile", Active=True,
        ...          CoolantMode="Flood", Path=Obj(Commands=[
        ...              cmd("G0", Z=5.0), cmd("G0", X=0.0, Y=0.0)]))
        >>> export([tc, op], "-", "--number 42").splitlines()[1]
        'O0042 (FREECAD JOB)'
    """
    try:
        options = parse_arguments(argstring)
        title = options.title or _job_label(objectslist)
        steps = job_steps(objectslist)
        if options.smoothing:
            steps = [Smoothing(options.smoothing)] + steps
        program = post_job(steps, options.number, title,
                           arc_tolerance=options.arc_tolerance or None)
        if options.compact:
            program = compact_program(program)
    except (ProgramError, TravelLimitError, ValueError) as error:
        # These are the post refusing doubtful G-code. Show why, write nothing.
        _report_error(str(error))
        return None

    if filename and filename != "-":
        Path(filename).write_text(program)
    return program
