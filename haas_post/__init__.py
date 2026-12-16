"""
haas_post - a classic-control Haas VF-3 post processor, in plain Python.

WHAT THIS PACKAGE DOES
    Turns a list of tool changes and moves into a G-code program the
    classic (pre-NGC) Haas control will run. It does not need FreeCAD, so
    it can be tested on any computer.

WHERE IT FITS
    This is the "post" half of the project. freecad_addon/haas_vf3_post.py
    reads a FreeCAD CAM job and hands it to post_job() as plain steps.

READ BEFORE THIS
    README.md, then LEARNING.md. Inside the package, read the files in
    this order: formatting.py, machine.py, writer.py, toolpath.py,
    arcfit.py, program_size.py.

NEW CONCEPT: a package
    A folder with an __init__.py file is a Python package. That lets other
    code write `from haas_post import ProgramWriter`. The lines below pick
    out the names other code is meant to use.
    https://docs.python.org/3/tutorial/modules.html#packages
"""

from .machine import VF3, MachineLimits, TravelLimitError
from .writer import ProgramError, ProgramWriter
from .toolpath import Operation, Smoothing, ToolChange, WorkOffset, post_job
