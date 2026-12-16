# LEARNING.md: reading the code, in order

This project is also a programming course. Every file is written to be read
from top to bottom, and this guide tells you which file to open next, what
it teaches, and a small exercise to try before moving on.

Each phase of the build adds a layer:

| Phase | What we build | What it teaches |
| --- | --- | --- |
| 1. Post | `haas_post/`: turns moves into classic-Haas G-code | Python basics, G-code, testing |
| 2. Add-on (started) | `freecad_addon/`: William's Mastercam-style features | Classes, FreeCAD's API, 2D geometry |
| 3. Verification | More tests, comparisons with proven programs | Testing strategy |

## Before you start

You need Python 3.10 or newer and pytest.

```
python --version
python -m pip install pytest
```

From the top folder of the repository, check everything works:

```
python -m pytest
```

You should see a line ending in `passed`. Then run the demo:

```
python examples/square_demo.py
```

That prints a whole G-code program. Keep it open while you read; every
line in it is produced by code you are about to read.

## Phase 1: the post

### Step 1. `haas_post/formatting.py`

**Teaches:** functions, arguments with default values, f-strings, `if`
statements, raising errors. **G-code fact:** why every number needs a
decimal point on a Haas, and why we strip zeros.

Read `format_number` slowly. It is ten lines and it encodes the rule that
prevents the most common G-code crash.

**Exercises**

1. In a Python prompt (`python`, then `from haas_post.formatting import *`),
   try `format_number(3)`, `format_number(-0.5)`, `format_number(1/3)`.
   Predict each answer before you press Enter.
2. Call `format_number(1/3, decimals=2)`. What would happen on the machine
   if the post always used 2 decimals?
3. Delete the line `text = text.rstrip("0")`, run `python -m pytest`, and
   read which tests fail and why. Then put it back (`git checkout .`).

### Step 2. `haas_post/machine.py`

**Teaches:** a dataclass (a class that just holds values), your own
exception type, looping over a dictionary. **Machining fact:** why the post
can check how far moves *span* but not where they *are*, because it never
knows the G54 offset.

**Exercises**

1. Make a pretend smaller machine:
   `MachineLimits("Mini", 12.0, 8.0, 10.0)` and pass it to `check_travel`
   with `{"X": (0, 13)}`. Read the error message.
2. Try `VF3.x_travel = 50`. Why does Python refuse? (Look up `frozen=True`.)

### Step 3. `haas_post/writer.py`

**Teaches:** classes and `self`, keeping state between calls, internal
helper methods, `math.hypot`. **G-code facts:** modal codes, the safe-start
line, G53 retracts before tool changes, G43 tool length on the first Z
move, and why arcs (G2/G3) beat strings of short lines on the classic
control.

This is the longest file. Read the class docstring, then `tool_change`,
then `rapid` and `feed_to`, and save `_move` for last, since it does the
real work.

**Exercises**

1. In `examples/square_demo.py` change `RADIUS` to `0.5` and run it. Which
   lines changed? Then run `python -m pytest` and read the failing test's
   diff. That is a golden-file test doing its job. Put `RADIUS` back.
2. Change `FEED_DECIMALS` in `writer.py` from 2 to 4 and run the demo. The
   file gets longer but cuts no differently. Put it back.
3. Replace one `w.arc(...)` call in the demo with four `w.feed_to(...)`
   calls that approximate the corner. Count the lines. Now imagine a
   pocket with 2,000 corners on a control with very little memory.
4. Write a new test in `tests/test_writer.py` that checks the program
   refuses Z moves spanning more than 25 in.

### Step 3b. Canned cycles, cutter comp and work offsets (still `writer.py`)

**Teaches:** a small "state machine" (the writer remembers whether a cycle
or comp is on, and what must happen before anything else), tuples as a
quick way to compare several settings at once (`settings != self.cycle`),
`@property`. **G-code facts:** what a canned cycle is and why it saves so
much memory, G98 vs G99, why G80 comes before the next move, why G41/G42
only turn on along a straight line, how rigid tapping's F = RPM x pitch,
and why each work offset gets its own retract and its own travel check.

Read the sections "Work offsets", "Cutter compensation" and "Canned
cycles" in `writer.py`, then run `python examples/drill_tap_demo.py` and
read its output next to `examples/drill_tap_demo.py`.

**Exercises**

1. In `drill_tap_demo.py` change the tap's RPM from 600 to 450 (both
   places). Predict the new F word on the G84 line before you run it.
2. Add a fifth hole at the same X and Y as the first. What does the
   writer print for it, and why not nothing? (Read `_cycle_hole`.)
3. Move `PROFILE`'s `("G41", {"D": 4.0})` one line later, after the
   lead-in. Run the demo: where does `G41 D4` land now, and why would the
   first wall come out the wrong size? Then put a `("G41", {})` just before
   the helix's G2 in `examples/freecad_job_demo.py` and read the refusal.
4. In `haas_post/machine.py`, add `"Through"` to the VF-3's coolant, and
   in the demo set the profile's coolant to `"Through"`. Which M-codes
   appear, and where? Put it back (`git checkout .`).

### Step 4. `haas_post/toolpath.py`

**Teaches:** dataclasses as a "contract" between two parts of a program,
`isinstance`, dictionaries with `.get()`, converting units at the
boundary. **Machining facts:** FreeCAD always stores millimetres and mm per
second; why a new tool moves XY first and only then comes down in Z; what a
helix entry is.

Read the three step classes (`ToolChange`, `WorkOffset`, `Operation`), then
`post_job` at the bottom, then `MoveTranslator`. Run
`python examples/freecad_job_demo.py` and read its output next to the
steps in `examples/freecad_job_demo.py`.

**Exercises**

1. In the demo, change the face cut's feed from `20.0` to `25.4`. Predict
   the F word before you run it (hint: 25.4 mm/s is 1 in/s).
2. Swap the two lines `("G0", {"Z": CLEAR})` and `("G0", {"X": -7.0, ...})`
   in `FACE`. Does the output change? Why not? (Read `_rapid`.)
3. Add `("G81", {"Z": -5.0, "R": 2.0})` to an operation and run the demo.
   Read the message (no feed yet!), then add `"F": 3.0` and run it again.
   Where does the G80 come from? Now try `("G85", {...})` and find where
   its refusal message comes from.
5. Read `_skip_held_rapids` and the class docstring of `MoveTranslator`.
   Why does the post throw away FreeCAD's rapid between two holes, and
   when does it keep it?
4. Set the helix op's `coolant="None"`. Which two lines disappear?

### Step 4b. `haas_post/arcfit.py` and `haas_post/program_size.py`

**Teaches:** geometry in code (the circle through three points, distance
from a point to a segment, `math.atan2`), tolerance-based fitting, greedy
algorithms, inner functions with `nonlocal`. **Machining facts:** why
hundreds of tiny G1 moves fill the classic control's memory and starve its
look-ahead, what G187 smoothing does, and why the post resets it at the
end.

Read `circle_through`, `line_fits` and `arc_fit` first (small pure
functions), then `fit_points` (the greedy loop), then `fit_arcs` (commands
in, commands out). Then `program_size.py`, which is short. Finally see
where `toolpath.post_job` calls `_fitted`, and `ProgramWriter.smoothing`.

Run `python examples/arcfit_demo.py`. It posts 2,000 short chords of an
adaptive-style path and prints lines and bytes at several tolerances.

**Exercises**

1. **Change the arc tolerance and see what happens to file size.** Add
   `0.0001` and `0.00005` to `TOLERANCES` in `examples/arcfit_demo.py`
   and run it. Why does almost nothing fit below 0.0001 in? (Hint:
   `CHORD_SAG` in the demo, and "WHY CHECK CHORD MIDDLES TOO" in
   `arc_fit`.)
2. In the demo's table, 0.002 in gives a slightly *bigger* file than
   0.001 in. Run with `--show` and a tolerance of 0.002 (edit `main`).
   What did the greedy fitter choose differently? A greedy algorithm takes
   the longest piece it can *now*, which is not always best overall.
3. Change `MAX_SWEEP` in `arcfit.py` to `2 * math.pi` and run
   `python -m pytest tests/test_arcfit.py`. Read the failure. Why is a
   nearly full circle risky once numbers are rounded to 0.0001 in?
4. Delete the chord-middle check in `arc_fit` and run the tests. Which
   accuracy test catches it, and on which path?
5. In a Python prompt, compare `size_report(p)` and
   `size_report(compact_program(p))` for the output of
   `examples/square_demo.py`. How many bytes do the spaces cost?

### Step 5. `freecad_addon/haas_vf3_post.py`

**Teaches:** duck typing, `hasattr`/`getattr`, importing inside a
function, `argparse`, catching exceptions to report them. **FreeCAD facts:**
how FreeCAD finds a post processor (a file named `<name>_post.py`), what it
passes to `export()`, tool controllers, dressups and their `.Base`.

Read `export()` first, then `job_steps()`. Then `install_post.py`, which
writes a Python file that imports another Python file.

**Exercises**

1. Run `python -m pytest tests/test_haas_vf3_post.py -v` and read
   `make_job()`. Those stand-in objects are all the post knows of FreeCAD.
2. If you have FreeCAD 1.1, run `freecadcmd examples/freecad_smoke_test.py`
   from the repository folder. It builds a real part and job and posts it.
   Change `HorizFeed` in the script and watch the F words change.
3. In FreeCAD, open a CAM job, select an operation and in the Python
   console type `for c in obj.Path.Commands[:5]: print(c.Name, c.Parameters)`
   (after `obj = Gui.Selection.getSelection()[0]`). Compare with `FACE`
   in the demo.

### Step 6. `tests/`

**Teaches:** pytest, parametrized tests, checking that errors are raised,
golden files, stand-in objects, measuring accuracy against a known
shape. Read `test_formatting.py`, then `test_writer.py`,
`test_toolpath.py`, `test_arcfit.py`, `test_smoothing.py` and
`test_haas_vf3_post.py`. `test_arcfit.py` reads the post's own G-code
back in (`read_moves`) so the accuracy check includes rounding.

The `>>>` examples in each docstring are tests too: pytest runs them
(see `pyproject.toml`), so the documentation cannot drift away from what
the code really does.

### Step 7. `.github/workflows/tests.yml`

**Teaches:** continuous integration. GitHub runs the tests on every push
and pull request, so a broken post can never sneak into `main`.

## Phase 2: the add-on

The add-on's files keep their rules in plain Python and touch FreeCAD only
in a few functions, so you can read and test most of them like the post.
To see them work, you need FreeCAD 1.1: run `freecad_addon/install_addon.py`
once (see `freecad_addon/README.md`) and restart FreeCAD.

### Step 8. `freecad_addon/lead_presets.py`

**Teaches:** a dataclass inside a dataclass, `None` as "use the default",
translating between two vocabularies in one function, `math.hypot` and
direction vectors (cross and dot products). **Machining facts:** why a
finish pass arcs onto the wall, what an exit overlap is for, why the lead
goes in the middle of a straight side and not in a corner.

Read `LeadMove` and `LeadPreset`, then `dressup_settings` and
`_move_settings`. Then `longest_line_midpoint` and `_same_direction`.
Save `apply_preset` (the FreeCAD side) for last.

**Exercises**

1. In Python: `from freecad_addon.lead_presets import *`, then
   `dressup_settings(PRESETS["Finish wall"], 25.4)`. Predict `RadiusIn`
   for a 1 in tool before you press Enter.
2. Make a preset with `arc_sweep_deg=200.0` and pass it to
   `dressup_settings`. Read the message, then find the line that wrote it.
3. In `_same_direction`, print `cross` and `dot` for `(1, 0)` and `(0, 1)`,
   then `(1, 0)` and `(-1, 0)`. Which one tells "parallel", which one
   "same way"?
4. In FreeCAD: put "Leads: Finish wall" on a Profile, post it, and find
   the `G3` that rolls onto the wall and the short `G1` overlap before the
   exit arc. Then change the tool's diameter and watch the leads resize.

### Step 9. `freecad_addon/machining_lines.py`

**Teaches:** FreeCAD documents, objects, labels vs. names, Placement,
adding a property to an existing object, `re.fullmatch`. **CAM fact:** why
helper geometry stays out of the part model and out of the job's Model
folder (the stock is sized from Model).

**Exercises**

1. `next_line_label(["Machining line 9", "Machining line 10"])`: predict,
   then run. Why would sorting the labels as text give the wrong answer?
2. In FreeCAD, make a machining line, draw a line across the part, use
   "Cut along line", and look at the Engrave's Start Depth. Where did it
   come from?

### Step 10. `freecad_addon/commands.py` and `install_addon.py`

**Teaches:** FreeCAD's command pattern (three methods), one class with
many instances (one per preset), undo transactions, try/except, and a
FreeCAD "workbench manipulator". `install_addon.py` repeats the
"code that writes code" idea from `install_post.py`.

**Exercises**

1. Add a third preset to `PRESETS` in `lead_presets.py` (say "Light
   finish": arc 30 %, no line). Run `python -m pytest`: which test fails,
   and why is that a good thing? Restart FreeCAD and find your new button.
2. Follow `job_of()` by hand for a sketch in a machining-lines group:
   which objects does it visit, in what order?
3. Read `docs/feature_recognition.md` and write down one feature William
   machines often that the table in section 4 does not cover.

### Step 11. `examples/freecad_addon_smoke_test.py`

**Teaches:** checking a program inside the real application with
`assert`. It also explains a real trap: FreeCAD's CAM package is called
`Path`, the same as `pathlib.Path`.

## What comes next

* **Post, next step:** RS-232 drip-feed notes, metric (G21) if needed,
  boring and left-hand tapping if William uses them.
* **Check against reality:** compare our output with one of William's
  proven Mastercam programs, line by line.
* **Phase 2, next:** William's own lead defaults, then feature
  recognition, holes first (`docs/feature_recognition.md`).

## Where the to-do list lives

Anything a person must do (merge a PR, try a G-code on the VF-3, answer a
question) is a GitHub issue with the `owner-action` label. Open the
repository's **Issues** tab and filter by `label:for-jeff` or
`label:for-william` to see what's waiting on you. Closing an issue with
the answer written on it is how the code finds out what the machine does.

**Exercise:** pick a `machine-check` issue, find the line of `haas_post/`
it's about (search for the G-code, e.g. `G154`), and read the comment that
explains why the post writes it that way.

## How to read the history

Commit messages in this repository explain *why* each change was made.
Run `git log` and read them oldest first; together they are a log of the
decisions behind the code.
