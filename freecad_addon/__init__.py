"""
freecad_addon - the FreeCAD side of the project.

WHAT THIS PACKAGE DOES
    Everything that talks to FreeCAD lives here, and only here. Today that
    is the post processor bridge (haas_vf3_post.py) and its installer
    (install_post.py). William's Mastercam-style features will join it.

WHERE IT FITS
    freecad_addon  ->  haas_post  (never the other way round). See
    ARCHITECTURE.md, "Module map".

READ BEFORE THIS
    haas_post/ (all of it), then README.md in this folder.
"""
