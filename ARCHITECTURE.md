# ARCHITECTURE.md

How this program is put together, the rules every change must keep, and how
to add to it. Written for William, Jeff and any AI agent helping build it.

**Keep this file current.** A change that adds a module, moves a
responsibility, or adds or relaxes a rule must update this file in the same
pull request. If the code and this file disagree, treat it as a bug.

Last structural update: Dec 2026 (foundation, PR 1).

## 1. What we are building

Milling CAM for one machine: a **Haas VF-3 with the classic (pre-NGC)
control**, on top of **FreeCAD 1.1's CAM workbench**. Two parts:

| Part | Folder | Status |
| --- | --- | --- |
| Post processor: moves in, classic-Haas G-code out | `haas_post/` | Starter version |
| FreeCAD add-on: William's Mastercam-style features | `freecad_addon/` | Planned (phase 2) |

We extend FreeCAD rather than fork it or start from scratch. FreeCAD supplies
the solid kernel, toolpath math and simulation. We supply the post and the
features William needs. Everything we write sits outside FreeCAD's own code,
so FreeCAD updates don't break it.

## 2. Module map

```
haas_post/                 Post processor. Plain Python, never imports FreeCAD.
    __init__.py              Public names: ProgramWriter, VF3, MachineLimits,
                             ProgramError, TravelLimitError
    formatting.py            Lowest layer. Numbers/comments -> G-code words.
                             Depends on nothing.
    machine.py               MachineLimits, VF3, check_travel(), TravelLimitError.
                             Depends on nothing.
    writer.py                ProgramWriter: tracks modal state, writes blocks,
                             runs safety checks. Depends on formatting + machine.
examples/square_demo.py    A complete program; also the golden-file source.
tests/                     pytest suite. Also runs the >>> examples in haas_post.
    expected_square_demo.nc  Approved output. A diff here = G-code changed.
freecad_addon/             Phase 2. Only folder allowed to import FreeCAD.
.github/workflows/         CI: runs pytest on every push and pull request.
LEARNING.md                Reading order and exercises (teaching guide).
ARCHITECTURE.md            This file.
CLAUDE.md, AGENTS.md       Short entry points for AI agents; point here.
```

Dependencies only point **down**: `freecad_addon -> haas_post.writer ->
haas_post.formatting / haas_post.machine`. Nothing in `haas_post` may import
from `freecad_addon` or from FreeCAD.

## 3. Data flow

```
FreeCAD CAM job (part, stock, tools, operations)
        |  phase 2: freecad_addon reads the job's toolpath commands
        v
ProgramWriter calls, in machine order:
    tool_change(tool, rpm, description, coolant)
    rapid(x, y, z) / feed_to(x, y, z, feed) / arc(x, y, i, j, clockwise, feed)
        |  each call: safety checks -> drop unchanged words -> append one line
        v
finish():  check_travel(extents) -> end-of-program lines -> one string
        |
        v
O####.nc file  ->  control (USB / RS-232 drip-feed; method still to confirm)
```

Units throughout `haas_post`: **inches, inches per minute, RPM, work
coordinates (G54)** unless a name says otherwise. Arc `i`, `j` are
incremental from the arc's start point.

## 4. Invariants: rules every change must keep

These exist because breaking them can crash the machine or fill its memory.
Each has a test; don't weaken one without William's sign-off, and record the
reason in the commit message and here.

1. **Every coordinate and feed has a decimal point.** `X2.` never `X2`
   (a Haas reads `X2` as X0.0002). All numbers go through
   `formatting.format_number`. Never build an axis word with `str()` or an
   f-string directly.
2. **4-digit program numbers**, O0001 to O9999.
3. **Comments can't contain `(` or `)`.** All comment text goes through
   `clean_comment`.
4. **`G53 G0 Z0.` before every tool change and at program end.** Retract
   happens before M9/M5.
5. **No cutting before tool length comp.** After `T# M6`, only rapids are
   allowed until a Z move has written `G43 H#`.
6. **Arcs, not short lines,** for curves. Arc radius must close within
   `ARC_RADIUS_TOLERANCE` (0.0005 in).
7. **Modal output.** A word is written only when its value changes; a move
   that changes nothing writes no line.
8. **Travel check** in `finish()`: span per axis must fit 40 x 20 x 25 in.
   Arcs count as their full circle's box (generous on purpose).
9. **`haas_post` never imports FreeCAD**, so the post can be tested anywhere.
10. **Output is deterministic.** The same calls always give byte-identical
    text, so the golden file is a reliable review tool.

Errors are raised, never silently fixed: `ProgramError` for unsafe call
order, `TravelLimitError` for too-large programs, `ValueError` for bad input.
The post refuses to write a program it doubts.

## 5. Conventions

Code here is also a programming course for Jeff (see the project brief and
LEARNING.md). Every change follows these:

- **File header** at the top of every file: WHAT THIS FILE DOES, WHERE IT
  FITS, READ BEFORE THIS, and NEW CONCEPTS IN THIS FILE (with doc links).
- **Why-comments**: explain the reason, the rejected alternative, and the
  machining or G-code fact behind it.
- **Docstrings** on every function and class: inputs, outputs, units, and a
  `>>>` worked example. pytest runs these, so they must stay true.
- **New concepts flagged** where first used, with a link to the docs.
- **Keep it small and readable** over clever or general. Plain functions and
  simple classes; standard library only in `haas_post`.
- **Commit messages tell the story**: what changed and why, including
  rejected options. Several focused commits beat one big one.
- **Work through pull requests**, never straight to `main`. CI must be green.
- Python 3.10+. Tests: `python -m pytest` from the top folder.

## 6. How to add a feature

1. **Read** this file, then the files you'll touch, top to bottom.
2. **Find the layer.** Number or text formatting -> `formatting.py`.
   Machine facts -> `machine.py`. A new G-code block or move type ->
   a method on `ProgramWriter` in `writer.py`. Anything that reads FreeCAD
   objects -> `freecad_addon/`.
3. **Check against real code first.** For new G-code, find how William's
   proven programs or the Haas manual do it; cite it in a comment.
4. **Write the test first** in `tests/`: the exact lines you expect, plus a
   test that the unsafe version is refused.
5. **Implement** with the conventions above. Route every number through
   `format_number`; keep modal state in `ProgramWriter`'s fields.
6. **If output changes on purpose**, regenerate the golden file
   (`python examples/square_demo.py tests/expected_square_demo.nc`) and
   explain the G-code diff in the PR so William can review it.
7. **Update docs**: this file (module map, invariants, roadmap) and
   LEARNING.md (where it fits in the reading order, an exercise).
8. **Open a PR** with a G-code sample and what William should check.

## 7. Roadmap and open questions

Next, in order:
- FreeCAD post wrapper in `freecad_addon/`: the file FreeCAD 1.1's CAM
  workbench loads as a post, translating its path commands to
  `ProgramWriter` calls.
- Canned drilling cycles (G81/G83), cutter compensation (G41/G42 with D#),
  G187 smoothing, metric (G21) if needed.
- Compare output with one of William's proven Mastercam programs.
- Phase 2 add-on: machining-line sketches, lead-in/out, feature recognition.

Open questions that may change the design:
- How programs reach the control (USB, RS-232, floppy) and free memory.
- Confirm `G53 G0 Y0.` presents the table at the front on our VF-3.
- Share of jobs needing true 3D surfacing (build vs. rent Fusion for 3D).
