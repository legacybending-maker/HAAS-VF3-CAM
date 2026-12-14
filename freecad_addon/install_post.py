"""
install_post.py - make FreeCAD list "haas_vf3" as a post processor.

WHAT THIS FILE DOES
    Writes a tiny file called haas_vf3_post.py into your FreeCAD macro
    folder. FreeCAD looks there for posts. That small "loader" adds this
    repository to Python's search path and imports the real post
    (freecad_addon/haas_vf3_post.py), so after a `git pull` FreeCAD uses
    the new code the next time you post, with no copying.

WHERE IT FITS
    Run once per computer (again only if you move the repository folder).

READ BEFORE THIS
    haas_vf3_post.py.

HOW TO RUN IT (pick one)
    Inside FreeCAD: View > Panels > Python console, then paste (with your
    own path to the repository):
        import runpy; runpy.run_path(r"C:\\path\\to\\HAAS-VF3-CAM\\freecad_addon\\install_post.py", run_name="__main__")
    It asks FreeCAD where the macro folder is.

    From a terminal, naming the macro folder yourself (FreeCAD shows it in
    Edit > Preferences > Python > Macro > "Macro path"):
        python freecad_addon/install_post.py "C:\\Users\\you\\AppData\\Roaming\\FreeCAD\\Macro"

    Then in FreeCAD: select the job, Edit > Preferences > CAM > Job
    > Post processor, tick "haas_vf3" (or set it in the job's Output tab).

NEW CONCEPTS IN THIS FILE
    * Writing code that writes code: LOADER below is a template for a
      Python file. str.format() fills in the repository path.
      https://docs.python.org/3/library/stdtypes.html#str.format
    * sys.path: the list of folders Python searches on `import`.
      https://docs.python.org/3/library/sys.html#sys.path
    * Raw strings r"...": backslashes are kept as typed, which matters for
      Windows paths like C:\\Users. https://docs.python.org/3/reference/lexical_analysis.html#string-and-bytes-literals
"""

import sys
from pathlib import Path

# The repository's top folder: this file is <repo>/freecad_addon/install_post.py.
REPO = Path(__file__).resolve().parent.parent

# FreeCAD lists a post as the file name minus "_post.py": "haas_vf3".
LOADER_NAME = "haas_vf3_post.py"

LOADER = '''"""
haas_vf3_post.py - loader written by HAAS-VF3-CAM/freecad_addon/install_post.py.

FreeCAD finds post processors by file name in this folder. This file only
points FreeCAD at the real post in the repository below. Do not edit it
here; edit freecad_addon/haas_vf3_post.py in the repository instead.
"""
import sys

REPO = r"{repo}"
if REPO not in sys.path:
    sys.path.insert(0, REPO)

# Forget any copy imported earlier in this FreeCAD session, so code
# changed by a `git pull` is used the next time you post.
for _name in list(sys.modules):
    if _name.split(".")[0] in ("haas_post", "freecad_addon"):
        del sys.modules[_name]

from freecad_addon.haas_vf3_post import TOOLTIP, TOOLTIP_ARGS, UNITS, export  # noqa: E402,F401
'''


def freecad_macro_folder():
    """
    Ask FreeCAD for its macro folder (the same place its CAM code looks).

    Output:
        The folder as a Path. Raises ImportError outside FreeCAD.
    """
    import FreeCAD  # only importable inside FreeCAD

    group = FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Macro")
    return Path(group.GetString("MacroPath", FreeCAD.getUserMacroDir()))


def install(folder):
    """
    Write the loader into a folder and return its path.

    Inputs:
        folder -- the FreeCAD macro folder (str or Path). Must exist.
    Output:
        Path of the loader file written.

    Worked example (into a throw-away folder):
        >>> import tempfile
        >>> with tempfile.TemporaryDirectory() as tmp:
        ...     install(tmp).name
        'haas_vf3_post.py'
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Macro folder not found: {folder}")
    target = folder / LOADER_NAME
    target.write_text(LOADER.format(repo=REPO))
    return target


if __name__ == "__main__":
    # Ask FreeCAD first. Inside FreeCAD, sys.argv holds FreeCAD's own
    # start-up words (sometimes a file you opened), not a folder for us.
    try:
        macro_folder = freecad_macro_folder()
    except ImportError:
        if len(sys.argv) < 2:
            sys.exit("Outside FreeCAD, give the macro folder: "
                     "python freecad_addon/install_post.py <folder>")
        macro_folder = sys.argv[1]
    written = install(macro_folder)
    print(f"Installed {written}")
    print("Restart FreeCAD (or reopen the job) and choose the 'haas_vf3' post.")
