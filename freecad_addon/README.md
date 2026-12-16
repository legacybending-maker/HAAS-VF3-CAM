# freecad_addon/

Everything that talks to FreeCAD lives here. Today that is the **haas_vf3
post processor**, which lets FreeCAD 1.1's CAM workbench write programs
through our classic-Haas post. William's Mastercam-style features come next.

## Files

| File | What it does |
| --- | --- |
| `haas_vf3_post.py` | The post FreeCAD runs. Reads the job's tool controllers and operations and hands them to `haas_post.post_job()`. |
| `install_post.py` | Puts a small loader in FreeCAD's macro folder so FreeCAD lists "haas_vf3". |
| `__init__.py` | Makes this folder a Python package. |

## Install the post (once per computer)

1. Get the repository onto the computer that runs FreeCAD (`git clone`).
2. Open FreeCAD 1.1, then **View > Panels > Python console**, and paste,
   with your own path to the repository:

   ```
   import runpy; runpy.run_path(r"C:\path\to\HAAS-VF3-CAM\freecad_addon\install_post.py", run_name="__main__")
   ```

   It prints `Installed ...\Macro\haas_vf3_post.py`.
3. Restart FreeCAD.

After a `git pull`, nothing needs reinstalling: the loader imports the code
straight from the repository. Run the installer again only if you move the
repository folder.

## Post a job

1. In the CAM job, open the **Output** tab and choose **haas_vf3** as the
   post processor. (To make it the default for new jobs: Edit >
   Preferences > CAM > Job > Post processor.)
2. In **Arguments**, give the program a number: `--number 1234`.
   Optional: `--title "Bracket op1"` (default: the job's name). Without
   `--number` the program is O1000.
   For smaller programs (see `haas_post/arcfit.py`):
   - `--arc-tolerance 0.0005` (the default) fits runs of short straight
     moves to arcs within that many inches; `--arc-tolerance 0` turns it off.
   - `--compact` leaves out the spaces between words.
   - `--smoothing rough|medium|finish` writes `G187 P1/P2/P3` at the start
     and resets it at the end. Confirm G187 on the machine first.
3. Set each **tool controller's** spindle speed and feeds, and each
   operation's **coolant** (Flood or None).
4. Press **Post Process**. FreeCAD saves the program where the job's
   output file setting says.

It posts FreeCAD's **Drilling** operation (plain, dwell, peck and chip-break
peck become G81, G82, G83 and G73) and its **Tapping** operation (G84 rigid
tapping, F worked out from the tool's RPM and pitch), and work offsets
G54-G59 from the job's setup. Give the tap's tool bit its **Pitch**; FreeCAD
leaves it at 0 in its stock tap files.

If the post can't write a program safely, it shows a message saying why
and saves nothing. Things it refuses for now: left-hand tapping (G74),
boring with feed out (G85), FreeCAD's extra offsets G59.1 and up, coolant
options not fitted on the machine (Mist is off until we confirm the VF-3
has it), reverse spindle, 0 RPM or 0 feed, and operations on one tool that
disagree about coolant.

## Check it works without clicking

`freecadcmd examples/freecad_smoke_test.py` (from the repository folder)
models a block with a hole, makes a job with a Profile and a Helix, posts
it and prints the program. `freecadcmd examples/freecad_holes_smoke_test.py`
does the same for peck drilling, spot drilling with a dwell, and tapping.

## Why an add-on and not a fork

The add-on lives outside FreeCAD's own code and only uses FreeCAD's public
API. When FreeCAD releases an update, our code keeps working instead of
needing to be merged into a changed codebase.

## Planned contents, in build order

1. ~~FreeCAD post wrapper~~: done (`haas_vf3_post.py`).
2. **Machining lines**: one-click sketch kept inside the CAM job, so
   William can draw tool paths without touching the part model.
3. **Lead-in / lead-out**: extend FreeCAD's dressup if the 1.1 retest shows
   it is still short.
4. **Feature recognition**: scan the solid for holes, pockets, slots and
   bosses, and apply William's machining templates.
5. **Mastercam-style front end**: an operations manager and toolpath dialogs
   that feel like Mastercam, building ordinary FreeCAD operations
   underneath (see ARCHITECTURE.md, section 7).

What is built here, and in what order, will follow William's retest of
FreeCAD 1.1 and his list of the Mastercam features he uses every day.
