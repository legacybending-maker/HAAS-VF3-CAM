# freecad_addon/

This folder will hold the FreeCAD 1.1 CAM add-on (phase 2 of the build).
It is empty on purpose: the post comes first, so every toolpath the add-on
makes has a trusted way to reach the machine.

## Why an add-on and not a fork

The add-on lives outside FreeCAD's own code and only uses FreeCAD's public
API. When FreeCAD releases an update, our code keeps working instead of
needing to be merged into a changed codebase.

## Planned contents, in build order

1. **FreeCAD post wrapper**: the small file FreeCAD's CAM workbench loads
   as a post processor. It reads the job's toolpaths and calls
   `haas_post.ProgramWriter`.
2. **Machining lines**: one-click sketch kept inside the CAM job, so
   William can draw tool paths without touching the part model.
3. **Lead-in / lead-out**: extend FreeCAD's dressup if the 1.1 retest shows
   it is still short.
4. **Feature recognition**: scan the solid for holes, pockets, slots and
   bosses, and apply William's machining templates.

What is built here, and in what order, will follow William's retest of
FreeCAD 1.1 and his list of the Mastercam features he uses every day.
