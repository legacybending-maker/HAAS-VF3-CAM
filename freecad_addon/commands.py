"""
commands.py - the add-on's buttons in FreeCAD's CAM workbench.

WHAT THIS FILE DOES
    Turns the add-on's features into buttons William can click:

      Machining line   new sketch in the job's machining-lines group, opened
                       for drawing (machining_lines.py)
      Cut along line   FreeCAD's Engrave operation on the selected machining
                       line(s): tool centre on the line, like a Mastercam
                       contour with compensation off
      Leads: <preset>  FreeCAD's Lead In/Out dressup on the selected
                       toolpath(s), set from one of William's presets
                       (lead_presets.py). One button per preset.

    register() adds the buttons to the CAM workbench's toolbars, each next
    to its FreeCAD relatives (see TOOLBAR_FOR). Nothing in FreeCAD itself
    is changed.

WHERE IT FITS
    FreeCAD starts -> <FreeCAD user folder>/Mod/HaasVF3/InitGui.py (written
    by install_addon.py) -> commands.register()  (you are here)
    Each button calls into machining_lines.py or lead_presets.py, which
    make ordinary FreeCAD objects. The post never knows a button was used.

READ BEFORE THIS
    machining_lines.py, lead_presets.py.

THE FREECAD COMMAND PATTERN
    FreeCAD buttons are "commands": any class with three methods.
      GetResources() -> {"MenuText", "ToolTip", "Pixmap"}: how it looks.
      IsActive()     -> True when the button should be clickable.
      Activated()    -> what happens on click.
    FreeCADGui.addCommand("Name", instance) registers one.
    https://wiki.freecad.org/Command

NEW CONCEPTS IN THIS FILE
    * Classes with a shared shape (an "interface"): FreeCAD never checks the
      class, only that the three methods exist. Duck typing again.
    * A class that makes many objects: LeadPresetCommand is built once per
      preset, each instance remembering its own preset in self.preset.
    * Transactions: doc.openTransaction / commitTransaction group the
      changes of one click, so a single Ctrl+Z undoes all of them.
      https://wiki.freecad.org/Std_Undo
    * Workbench manipulators: FreeCAD (1.0 and newer) lets an add-on add
      buttons to another workbench's toolbars without editing it.
      https://wiki.freecad.org/Workbench_creation#Workbench_manipulators
    * try / except / finally: the "finally" part runs whether or not an
      error happened. https://docs.python.org/3/tutorial/errors.html
"""

from . import lead_presets, machining_lines

CAM_WORKBENCH = "CAMWorkbench"


def command_name(text):
    """
    A FreeCAD command name from a button's words.

    FreeCAD command names should be one word, and add-ons prefix theirs so
    two add-ons never claim the same name.

    Worked example:
        >>> command_name("Leads Finish wall")
        'HaasVF3_Leads_Finish_wall'
    """
    return "HaasVF3_" + "_".join(text.split())


def job_of(obj):
    """
    The CAM job something belongs to, or None.

    Works for operations and tool controllers (FreeCAD's own lookup) and
    for machining-line sketches (sketch -> its group -> the job linking
    that group).

    Worked example with stand-ins:
        >>> from types import SimpleNamespace as Obj
        >>> group = Obj(InList=[])
        >>> job = Obj(MachiningLines=group, InList=[])
        >>> group.InList.append(job)
        >>> sketch = Obj(InList=[group])
        >>> job_of(sketch) is job
        True
    """
    seen = set()
    todo = [obj]
    while todo:  # walk "who links to me" until a job turns up
        current = todo.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if hasattr(current, "Operations") and hasattr(current, "Stock"):
            return current  # a CAM job (same test as haas_vf3_post._job_label)
        if hasattr(current, machining_lines.GROUP_PROPERTY):
            return current
        todo.extend(getattr(current, "InList", []))
    return None


def _report(message):
    """Show a problem in a dialog and the Report view (needs FreeCAD)."""
    import FreeCAD
    from PySide import QtGui

    FreeCAD.Console.PrintError(f"Haas VF-3: {message}\n")
    QtGui.QMessageBox.warning(None, "Haas VF-3", message)


def _selected():
    """The objects selected in the tree or 3D view (needs FreeCAD)."""
    import FreeCADGui

    return FreeCADGui.Selection.getSelection()


def _current_job():
    """
    The job to work in: the one the selection belongs to, else the only
    job in the document. Returns None if that's ambiguous (needs FreeCAD).
    """
    from PathScripts import PathUtils

    for obj in _selected():
        job = job_of(obj)
        if job is not None:
            return job
    jobs = PathUtils.GetJobs()
    return jobs[0] if len(jobs) == 1 else None


class _Undoable:
    """
    Run a click's work as one undo step, and show errors instead of
    crashing. Subclasses write do(doc); Activated() wraps it.
    """

    undo_name = "Haas VF-3"

    def Activated(self):
        import FreeCAD

        doc = FreeCAD.ActiveDocument
        doc.openTransaction(self.undo_name)
        try:
            self.do(doc)
        except ValueError as error:  # our own "can't do that, because..."
            doc.abortTransaction()
            _report(str(error))
            return
        doc.commitTransaction()
        doc.recompute()

    def IsActive(self):
        import FreeCAD

        return FreeCAD.ActiveDocument is not None


class MachiningLineCommand(_Undoable):
    """Button: new machining-line sketch in the current job."""

    undo_name = "New machining line"

    def GetResources(self):
        return {"MenuText": "Machining line",
                "ToolTip": "New sketch at the top of the part, kept in the job's "
                           "machining-lines group. The part model is not changed.",
                "Pixmap": "Sketcher_NewSketch"}

    def do(self, doc):
        import FreeCADGui

        job = _current_job()
        if job is None:
            raise ValueError("Select the CAM job (or anything in it) first.")
        sketch = machining_lines.create_machining_line(job)
        FreeCADGui.ActiveDocument.setEdit(sketch.Name)  # start drawing at once


class CutAlongLineCommand(_Undoable):
    """Button: FreeCAD's Engrave operation along the selected machining lines."""

    undo_name = "Cut along line"

    def GetResources(self):
        return {"MenuText": "Cut along line",
                "ToolTip": "Engrave operation with the tool centre on the selected "
                           "machining line(s). Set its depths in the panel that opens.",
                "Pixmap": "CAM_Engrave"}

    def do(self, doc):
        from Path.Op.Gui import Base as OpGui
        from Path.Op.Gui import Engrave as EngraveGui

        sketches = [o for o in _selected() if o.isDerivedFrom("Sketcher::SketchObject")]
        if not sketches:
            raise ValueError("Select one or more machining lines first.")
        job = job_of(sketches[0])
        if job is None:
            raise ValueError("That sketch is not a machining line of a CAM job. "
                             "Make lines with the 'Machining line' button.")
        # FreeCAD's own Engrave button only accepts sketches that are in the
        # job's Model folder (see machining_lines.py for why ours are not).
        # So we build the operation the way that button does, give it our
        # sketches, and open FreeCAD's normal Engrave panel on it.
        resources = EngraveGui.Command.res
        resources.job = job
        op = resources.objFactory(resources.name, obj=None, parentJob=job)
        op.BaseShapes = sketches
        op.ViewObject.Proxy = OpGui.ViewProvider(op.ViewObject, resources)
        # A brand-new op's panel normally replaces its base geometry with
        # the current selection, filtered through the Model-folder rule
        # above, which would throw our sketches away. Tell it not to.
        # (Cancel then keeps the op; Ctrl+Z removes it.)
        op.ViewObject.Proxy.setDeleteObjectsOnReject(False)
        doc.recompute()
        op.ViewObject.Document.setEdit(op.ViewObject, 0)


class LeadPresetCommand(_Undoable):
    """Button: one of William's lead presets on the selected toolpaths."""

    def __init__(self, preset):
        self.preset = preset
        self.undo_name = f"Leads: {preset.name}"

    def GetResources(self):
        entry = self.preset.entry
        return {"MenuText": f"Leads: {self.preset.name}",
                "ToolTip": (f"Lead in/out on the selected toolpath(s): arc "
                            f"{entry.arc_radius_pct:g}% of tool, {entry.line} line "
                            f"{entry.line_length_pct:g}%, overlap {self.preset.overlap_in:g} in."),
                "Pixmap": "CAM_Dressup"}

    def do(self, doc):
        # A toolpath has a Path and belongs to a job; the job itself has a
        # Path too (the whole program), so skip anything with Operations.
        ops = [o for o in _selected()
               if hasattr(o, "Path") and not hasattr(o, "Operations")
               and job_of(o) is not None]
        if not ops:
            raise ValueError("Select one or more toolpaths (e.g. a Profile) first.")
        for op in ops:
            lead_presets.apply_preset(op, self.preset)


def all_commands():
    """
    Every button, as {command name: command object}.

    Worked example (no FreeCAD needed to build them):
        >>> sorted(all_commands())[:2]
        ['HaasVF3_Cut_along_line', 'HaasVF3_Leads_Finish_wall']
    """
    commands = {command_name("Machining line"): MachiningLineCommand(),
                command_name("Cut along line"): CutAlongLineCommand()}
    for preset in lead_presets.PRESETS.values():
        commands[command_name(f"Leads {preset.name}")] = LeadPresetCommand(preset)
    return commands


# Which of the CAM workbench's own toolbars each button joins (their
# internal, untranslated names in FreeCAD 1.1). We tried a toolbar of our
# own first, but FreeCAD 1.1's manipulator can only add buttons to a
# toolbar that already exists. Putting each button beside its FreeCAD
# relatives is also where William will look for it.
TOOLBAR_FOR = {
    "Machining line": "Project Setup",     # next to Job, Tool library...
    "Cut along line": "New Operations",    # next to Profile, Pocket, Engrave...
    "Leads": "Path Modification",          # next to Dressup Operations
}


def toolbar_changes(names):
    """
    The manipulator's list of toolbar changes for our command names.

    Inputs:
        names -- our command names, e.g. "HaasVF3_Leads_Rough".
    Output:
        FreeCAD's format: a list of {"append": command, "toolBar": name}.
        A "Separator" goes first on each toolbar we touch, so our buttons
        sit in their own group after FreeCAD's.

    Worked example:
        >>> toolbar_changes(["HaasVF3_Leads_Rough"])[1]
        {'append': 'HaasVF3_Leads_Rough', 'toolBar': 'Path Modification'}
    """
    changes = []
    touched = set()
    for name in names:
        words = name[len("HaasVF3_"):].replace("_", " ")
        toolbar = next(bar for start, bar in TOOLBAR_FOR.items() if words.startswith(start))
        if toolbar not in touched:
            changes.append({"append": "Separator", "toolBar": toolbar})
            touched.add(toolbar)
        changes.append({"append": name, "toolBar": toolbar})
    return changes


class ToolbarManipulator:
    """
    Adds our buttons to the CAM workbench's toolbars (FreeCAD's
    manipulator API, FreeCAD 1.0 and newer).

    FreeCAD asks every manipulator for changes whenever a workbench is
    set up; we answer only for the CAM workbench.
    """

    def __init__(self, names):
        self.names = names

    def modifyToolBars(self):
        import FreeCADGui

        # The workbench being set up is the active one. Its class name is
        # reliable at this moment; its .name() is not ready yet.
        if type(FreeCADGui.activeWorkbench()).__name__ != CAM_WORKBENCH:
            return []
        return toolbar_changes(self.names)


def register():
    """Register the buttons and the toolbar with FreeCAD (needs FreeCAD's GUI)."""
    import FreeCADGui

    commands = all_commands()
    for name, command in commands.items():
        FreeCADGui.addCommand(name, command)
    FreeCADGui.addWorkbenchManipulator(ToolbarManipulator(list(commands)))
