# LEARNING.md: reading the code, in order

This project is also a programming course. Every file is written to be read
from top to bottom, and this guide tells you which file to open next, what
it teaches, and a small exercise to try before moving on.

Each phase of the build adds a layer:

| Phase | What we build | What it teaches |
| --- | --- | --- |
| 1. Post (now) | `haas_post/`: turns moves into classic-Haas G-code | Python basics, G-code, testing |
| 2. Add-on | `freecad_addon/`: William's Mastercam-style features | Classes, FreeCAD's API, 3D geometry |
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

### Step 4. `tests/`

**Teaches:** pytest, parametrized tests, checking that errors are raised,
golden files. Read `test_formatting.py`, then `test_writer.py`.

The `>>>` examples in each docstring are tests too: pytest runs them
(see `pyproject.toml`), so the documentation cannot drift away from what
the code really does.

### Step 5. `.github/workflows/tests.yml`

**Teaches:** continuous integration. GitHub runs the tests on every push
and pull request, so a broken post can never sneak into `main`.

## What comes next

* **Post, next step:** a thin FreeCAD wrapper so the FreeCAD CAM workbench
  can call `haas_post` directly, then canned drilling cycles (G81/G83),
  cutter compensation (G41/G42) and RS-232 drip-feed notes.
* **Check against reality:** compare our output with one of William's
  proven Mastercam programs, line by line.
* **Phase 2:** the FreeCAD add-on (see `freecad_addon/README.md`).

## How to read the history

Commit messages in this repository explain *why* each change was made.
Run `git log` and read them oldest first; together they are a log of the
decisions behind the code.
