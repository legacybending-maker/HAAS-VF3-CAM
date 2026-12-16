"""
install_addon.py - put the add-on's buttons (and the post) into FreeCAD.

WHAT THIS FILE DOES
    FreeCAD loads add-ons from its "Mod" folder: at start-up it runs the
    InitGui.py file of every folder in there. This writes a small
    Mod/HaasVF3/InitGui.py that adds this repository to Python's search
    path and calls freecad_addon.commands.register(), which adds our
    buttons to the CAM workbench's toolbars.

    It also installs the haas_vf3 post (install_post.py), so one run sets
    up everything.

    Like the post's loader, the InitGui.py only POINTS at the repository:
    after a `git pull`, restart FreeCAD and the new code is used.

WHERE IT FITS
    Run once per computer (again only if you move the repository folder).

READ BEFORE THIS
    install_post.py (the same "code that writes code" idea), commands.py.

HOW TO RUN IT
    Inside FreeCAD: View > Panels > Python console, then paste (with your
    own path to the repository):
        import runpy; runpy.run_path(r"C:\\path\\to\\HAAS-VF3-CAM\\freecad_addon\\install_addon.py", run_name="__main__")
    Restart FreeCAD and open the CAM workbench: the new buttons are at the
    right-hand end of its toolbars (see commands.py, TOOLBAR_FOR).

    From a terminal, naming FreeCAD's user folder yourself (FreeCAD shows
    it in Help > About > Copy to clipboard, as "User data directory"):
        python freecad_addon/install_addon.py "C:\\Users\\you\\AppData\\Roaming\\FreeCAD\\v1-1"

NEW CONCEPTS IN THIS FILE
    * FreeCAD's Mod folder and InitGui.py: how FreeCAD finds add-ons.
      https://wiki.freecad.org/Workbench_creation
    * Path.mkdir(parents=True, exist_ok=True): make a folder and any missing
      parents, and don't complain if it is already there.
      https://docs.python.org/3/library/pathlib.html#pathlib.Path.mkdir
"""

import sys
from pathlib import Path

try:  # run as part of the package (pytest, FreeCAD) ...
    from freecad_addon import install_post
except ImportError:  # ... or as a plain script from a terminal
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from freecad_addon import install_post

REPO = install_post.REPO
ADDON_FOLDER = "HaasVF3"

INIT_GUI = '''"""
InitGui.py - loader written by HAAS-VF3-CAM/freecad_addon/install_addon.py.

FreeCAD runs this at start-up. It only points FreeCAD at the add-on in the
repository below. Do not edit it here; edit freecad_addon/ instead.
"""
import sys

REPO = r"{repo}"
if REPO not in sys.path:
    sys.path.insert(0, REPO)

try:
    from freecad_addon import commands
    commands.register()
except Exception as error:  # never stop FreeCAD from starting
    import FreeCAD
    FreeCAD.Console.PrintError(f"Haas VF-3 add-on did not load: {{error}}\\n")
'''


def freecad_user_folder():
    """Ask FreeCAD for its user data folder (needs FreeCAD)."""
    import FreeCAD

    return Path(FreeCAD.getUserAppDataDir())


def install(user_folder, macro_folder=None):
    """
    Write Mod/HaasVF3/InitGui.py (and the post's loader) and return its path.

    Inputs:
        user_folder  -- FreeCAD's user data folder (it holds Mod/ and Macro/).
        macro_folder -- where the post loader goes; default user_folder/Macro,
                        FreeCAD's default macro folder.
    Output:
        Path of the InitGui.py written.

    Worked example (into a throw-away folder):
        >>> import tempfile
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     install(tmp).relative_to(tmp).as_posix()
        'Mod/HaasVF3/InitGui.py'
    """
    user_folder = Path(user_folder)
    addon = user_folder / "Mod" / ADDON_FOLDER
    addon.mkdir(parents=True, exist_ok=True)
    target = addon / "InitGui.py"
    target.write_text(INIT_GUI.format(repo=REPO))

    macro_folder = Path(macro_folder) if macro_folder else user_folder / "Macro"
    macro_folder.mkdir(parents=True, exist_ok=True)
    install_post.install(macro_folder)
    return target


if __name__ == "__main__":
    try:  # inside FreeCAD: ask it where things go
        user = freecad_user_folder()
        macros = install_post.freecad_macro_folder()
    except ImportError:
        if len(sys.argv) < 2:
            sys.exit("Outside FreeCAD, give FreeCAD's user folder: "
                     "python freecad_addon/install_addon.py <folder>")
        user, macros = sys.argv[1], None
    written = install(user, macros)
    print(f"Installed {written}")
    print("Restart FreeCAD and open the CAM workbench: the new buttons are at the end of its toolbars.")
