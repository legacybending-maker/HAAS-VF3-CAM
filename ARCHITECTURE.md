# ARCHITECTURE.md

How this program is put together, the rules every change must keep, and how
to add to it. Written for William, Jeff and any AI agent helping build it.

**Keep this file current.** A change that adds a module, moves a
responsibility, or adds or relaxes a rule must update this file in the same
pull request. If the code and this file disagree, treat it as a bug.

Last structural update: Dec 2026 (first Mastercam-style add-on features:
machining lines, lead presets, CAM toolbar buttons, PR 5; drilling,
tapping, cutter comp, work offsets and coolant options in the post, PR 4;
arc fitting, program size and G187 smoothing, PR 3).

## 1. What we are building

Milling CAM for one machine: a **Haas VF-3 with the classic (pre-NGC)
control**, on top of **FreeCAD 1.1's CAM workbench**. Two parts:

| Part | Folder | Status |
| --- | --- | --- |
| Post processor: moves in, classic-Haas G-code out | `haas_post/` | 2.5D: moves, drilling, tapping, comp, offsets |
| FreeCAD bridge: the `haas_vf3` post FreeCAD runs | `freecad_addon/haas_vf3_post.py` | Moves, Drilling and Tapping ops, fixtures |
| FreeCAD add-on: William's Mastercam-style features | `freecad_addon/` | Started: machining lines, lead presets, toolbar buttons. Feature recognition designed (`docs/feature_recognition.md`) |

We extend FreeCAD rather than fork it or start from scratch. FreeCAD supplies
the solid kernel, toolpath math and simulation. We supply the post and the
features William needs. Everything we write sits outside FreeCAD's own code,
so FreeCAD updates don't break it.

## 2. Module map

```
haas_post/                 Post processor. Plain Python, never imports FreeCAD.
    __init__.py              Public names: ProgramWriter, VF3, MachineLimits,
                             ProgramError, TravelLimitError, job steps, post_job
    formatting.py            Lowest layer. Numbers/comments -> G-code words.
                             Depends on nothing.
    machine.py               MachineLimits, VF3, check_travel(), TravelLimitError,
                             coolant_codes() (which coolant options are fitted)
                             and work_offset_code() (G54-G59, G154 P1-P99).
                             Depends on nothing.
    writer.py                ProgramWriter: tracks modal state, writes blocks
                             (incl. G187 smoothing), runs safety checks. Moves,
                             canned cycles (drill, tap, cancel_cycle), cutter
                             comp (cutter_comp, cancel_comp), set_work_offset.
                             Depends on formatting + machine.
    toolpath.py              Job steps (ToolChange, WorkOffset, Operation,
                             Smoothing) and post_job(): FreeCAD-style commands
                             in mm and mm/s -> ProgramWriter calls in inches.
                             Also reads FreeCAD 1.1's drilling/tapping cycles
                             and holds the rapids between holes. Depends on
                             writer and arcfit.
    arcfit.py                fit_arcs(): runs of short flat G1 moves -> one
                             G2/G3 or G1 within a tolerance. Pure geometry on
                             (name, params) commands, any unit. Depends on nothing.
    program_size.py          size_report() (lines, bytes, RS-232 bytes) and
                             compact_program() (drop spaces outside comments).
                             Works on finished text. Depends on nothing.
examples/square_demo.py    A complete program; also the golden-file source.
examples/freecad_job_demo.py  A FreeCAD-style job (mm), posted; golden source.
examples/drill_tap_demo.py  Spot, peck, tap, comp profile on G54 + G55; golden.
examples/arcfit_demo.py    Adaptive-style path posted at several arc
                           tolerances; prints a program-size table.
examples/freecad_smoke_test.py  Run with freecadcmd: real FreeCAD job -> post.
                           Manual check after changing freecad_addon/ or FreeCAD.
examples/freecad_holes_smoke_test.py  Same, for FreeCAD's Drilling and Tapping
                           ops; prints FreeCAD's raw cycle commands too.
tests/                     pytest suite. Also runs the >>> examples in
                           haas_post and freecad_addon.
    expected_square_demo.nc      Approved output. A diff here = G-code changed.
    expected_freecad_job_demo.nc Approved output of the FreeCAD-style demo.
    expected_drill_tap_demo.nc   Approved output of the hole-making demo.
freecad_addon/             Only folder allowed to import FreeCAD.
    haas_vf3_post.py         The post FreeCAD 1.1 runs: FreeCAD objects ->
                             job steps -> post_job(). Imports FreeCAD only
                             inside _report_error(), so it tests without it.
    install_post.py          Writes a loader into FreeCAD's macro folder.
    lead_presets.py          William's lead-in/out presets (percent of tool,
                             line + arc, overlap, enter on midpoint) ->
                             settings for FreeCAD's own Lead In/Out dressup.
                             apply_preset() is the FreeCAD side.
    machining_lines.py       One-click machining-line sketch, kept in a
                             "<job> machining lines" group linked to the job.
    commands.py              The buttons (FreeCAD commands) and where they go
                             on the CAM workbench's toolbars.
    install_addon.py         Writes Mod/HaasVF3/InitGui.py (loads commands.py
                             at FreeCAD start-up) and runs install_post.
examples/freecad_addon_smoke_test.py  Run with freecadcmd: leads + machining
                           line + post on a real FreeCAD job.
docs/feature_recognition.md  Design for finding holes/pockets/slots/bosses
                           and applying William's templates (not built yet).
.github/workflows/         CI: runs pytest on every push and pull request.
LEARNING.md                Reading order and exercises (teaching guide).
ARCHITECTURE.md            This file.
CLAUDE.md, AGENTS.md       Short entry points for AI agents; point here.
```

Inside `freecad_addon`, `commands.py` (buttons) uses `lead_presets.py` and
`machining_lines.py`; those never import `commands.py`.

Dependencies only point **down**: `freecad_addon -> haas_post.toolpath ->
haas_post.writer -> haas_post.formatting / haas_post.machine`, and
`haas_post.toolpath -> haas_post.arcfit`. `program_size` is a leaf the
FreeCAD bridge calls on finished text. Nothing in `haas_post` may import
from `freecad_addon` or from FreeCAD.

## 3. Data flow

```
FreeCAD CAM job (part, stock, tools, operations)
        |  "Post Process" with the haas_vf3 post selected. FreeCAD calls
        |  freecad_addon/haas_vf3_post.export(objectslist, "-", args)
        v
job_steps(): FreeCAD objects -> plain steps, still in mm and mm/s
    WorkOffset("G55") / ToolChange(tool, rpm, ...) / Operation(label, commands, coolant)
    (+ Smoothing(level) first, if the job asks for --smoothing)
        |
        v
toolpath.post_job(): per operation, arcfit.fit_arcs() first (still in mm,
                     tolerance converted from inches here), then
                     mm -> in, mm/s -> IPM, XY before Z after a tool change,
                     rapids between drilled holes dropped,
                     refuses commands it cannot write safely
        |
        v
ProgramWriter calls, in machine order:
    tool_change(tool, rpm, description, coolant)
    set_work_offset(code)                  (when the offset changes)
    comment(operation label)
    smoothing(level, tolerance)    (G187, from a Smoothing step)
    rapid(x, y, z) / feed_to(x, y, z, feed) / arc(x, y, i, j, clockwise, feed, z)
    set_return_plane("G98"|"G99") / drill(x, y, z, r, feed, cycle, peck, dwell)
        / tap(x, y, z, r, pitch) / cancel_cycle()
    cutter_comp("G41"|"G42", d) / cancel_comp()
        |  each call: safety checks -> drop unchanged words -> append one line
        v
finish():  check_travel(extents) -> end-of-program lines (bare G187 if
           smoothing was set) -> one string
        |
        v  (compact_program() if the job asks for --compact)
O####.nc file  ->  control (USB / RS-232 drip-feed; method still to confirm)
```

Units throughout `haas_post`: **inches, inches per minute, RPM, seconds
(dwell), work coordinates (the active offset, G54 unless changed)** unless a
name says otherwise. The one exception is the
input to `toolpath.py`, which takes FreeCAD's internal units (**mm and mm per
second**, whatever FreeCAD shows on screen) and converts them once, there. Arc `i`, `j` are
incremental from the arc's start point. One trap: in FreeCAD 1.1's G84
(tapping) the F word is the thread **pitch in mm**, not a feed; `toolpath._tap`
reads it that way and the writer computes F = RPM x pitch itself.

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
4. **`G53 G0 Z0.` before every tool change, every mid-tool work offset
   change, and at program end.** Retract happens before M9/M5.
5. **No cutting before tool length comp.** After `T# M6`, only rapids are
   allowed until a Z move has written `G43 H#`.
6. **Arcs, not short lines,** for curves. Arc radius must close within
   `ARC_RADIUS_TOLERANCE` (0.0005 in). Arc fitting is on by default
   (`arcfit.DEFAULT_TOLERANCE_IN`, 0.0005 in) and keeps **every point and
   every chord middle** of FreeCAD's path within that tolerance. It only
   touches runs of G1 moves that stay at one Z and one feed; ramps,
   rapids, existing arcs, feed changes, the first XY move after
   G40/G41/G42 (the comp lead-in/lead-out) and anything unknown pass
   through untouched. Fitted arcs: at most half a circle, radius at most
   `arcfit.MAX_RADIUS_IN` (5 in, so the full-circle travel check in rule 8
   can't refuse a good program). `tests/test_arcfit.py` reads the posted
   G-code back and measures the error.
7. **Modal output.** A word is written only when its value changes; a move
   that changes nothing writes no line.
8. **Travel check** in `finish()`: span per axis must fit 40 x 20 x 25 in,
   checked separately for each work offset (each has its own zero). Arcs
   count as their full circle's box (generous on purpose); a drilled hole
   counts from its bottom up to R or the initial point.
9. **`haas_post` never imports FreeCAD**, so the post can be tested anywhere.
10. **Output is deterministic.** The same calls always give byte-identical
    text, so the golden file is a reliable review tool.
11. **Units convert once, at the boundary.** FreeCAD's mm and mm/s become
    inches and IPM in `toolpath.py` only. Nothing else converts units.
12. **XY before Z after every tool change.** The new tool rapids XY at
    machine Z home, then comes down with `G43 H#` on that Z move. Z-only
    rapids that FreeCAD puts first are held until XY is known.
13. **Each tool states its own feed.** `tool_change` forgets the F word, so
    a restart at any tool change has a feed. Feeds compare as printed.
14. **Refuse what we can't post.** Any FreeCAD command not on the list
    (G0-G3, G81/G82/G83/G73, G84, G80, G98/G99, G41/G42/G40, G54-G59, and
    G17/G49/G90 which are already in force) raises `ProgramError` with the
    reason: G91, G18/G19, G74 left-hand tapping, G85/G86 boring, repeat
    counts (L), M-codes inside operations, offsets the control lacks
    (FreeCAD's G59.1+), coolant options not fitted on the machine, reverse
    spindle, zero RPM or feed, and operations on one tool that disagree
    about coolant.
15. **Canned cycles are fenced.** A cycle starts only after G43 is written,
    from a known Z at or above R (that height is the G98 initial point), with
    R above the hole bottom. G80 is written before any ordinary move, tool
    change, offset change or program end, so a later rapid can never become
    another hole. Later holes with the same settings write only X/Y. Peck
    cycles need Q > 0, G82 needs P > 0 seconds. The arc fitter passes cycle
    commands through untouched and forgets Z after one (the tool ends at R
    or the initial point, not at the cycle's Z word).
16. **Cutter comp turns on and off only on a straight XY move** (G0/G1 that
    changes X or Y), never on an arc. It must be off (and any pending G41/G42
    used) before a tool change, offset change, canned cycle or program end.
    D defaults to the tool number. Switching G41 <-> G42 needs a G40 first.
17. **Tapping F is computed, not copied:** F = tool RPM x pitch, printed to
    4 decimals (Haas's own G84 examples do the same). The G84's S must match
    the tool's RPM; a pitch over 0.25 in is refused as a likely feed mix-up.
18. **Coolant codes come from the machine.** `MachineLimits.coolant` lists the
    fitted options; `COOLANT_CODES` maps each to its on/off M-codes. The VF-3
    has Flood only until William confirms more.
19. **Smoothing never leaks.** A program that writes `G187 P#` writes a
    bare `G187` before `M30`, so the next program starts from the
    machine's default (Setting 191). G187 corner tolerance (E) must be
    more than 0 and at most 0.05 in.

Errors are raised, never silently fixed: `ProgramError` for unsafe call
order, `TravelLimitError` for too-large programs, `ValueError` for bad input.
The post refuses to write a program it doubts. Inside FreeCAD,
`haas_vf3_post.export` catches those three, shows the reason in a dialog and
the Report view, and returns `None` so FreeCAD writes no file.

### Rules for the add-on (`freecad_addon/`)

15. **Build on FreeCAD's own features, don't replace them.** An add-on
    feature sets up FreeCAD's existing operations and dressups (Lead
    In/Out, Engrave, Profile...) rather than drawing toolpaths itself, so
    FreeCAD's simulator and fixes keep applying. We write geometry only
    where FreeCAD has nothing.
16. **Keep the logic testable without FreeCAD.** Each add-on file keeps its
    rules in plain functions (tested by pytest) and imports FreeCAD only
    inside the few functions that create FreeCAD objects. Those are
    checked by `examples/freecad_addon_smoke_test.py` in real FreeCAD.
17. **Refuse what FreeCAD can't draw.** A preset FreeCAD's dressup would
    quietly change (e.g. an arc sweep over 180 degrees, or a perpendicular
    line before an arc) raises `ValueError` with the reason; the button
    shows it in a dialog and undoes the click.
18. **A wrapped operation leaves the job's Operations list.** When a
    dressup wraps an operation, `job.Proxy.addOperation(dressup, op,
    removeBefore=True)`; otherwise the bare operation is posted (cut) a
    second time. The smoke test checks this.
19. **Never change the part model or the job's Model folder.** Machining
    lines live in their own group; FreeCAD sizes the stock from Model.
20. **One click = one undo step.** Buttons run inside a document
    transaction (`commands._Undoable`).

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
   a method on `ProgramWriter` in `writer.py`. A new FreeCAD command or job
   setting the post should accept -> `toolpath.py` (and remove it from the
   refusals). Anything that reads FreeCAD objects -> `freecad_addon/`.
   A new add-on button: its rules in a plain-Python file in
   `freecad_addon/`, its button in `commands.py` (plus `TOOLBAR_FOR`),
   and a check in `examples/freecad_addon_smoke_test.py`.
3. **Check against real code first.** For new G-code, find how William's
   proven programs or the Haas manual do it; cite it in a comment.
4. **Write the test first** in `tests/`: the exact lines you expect, plus a
   test that the unsafe version is refused.
5. **Implement** with the conventions above. Route every number through
   `format_number`; keep modal state in `ProgramWriter`'s fields.
6. **If output changes on purpose**, regenerate the golden files
   (`python examples/square_demo.py tests/expected_square_demo.nc` and
   `python examples/freecad_job_demo.py tests/expected_freecad_job_demo.nc`
   and `python examples/drill_tap_demo.py tests/expected_drill_tap_demo.nc`)
   and explain the G-code diff in the PR so William can review it.
7. **Update docs**: this file (module map, invariants, roadmap) and
   LEARNING.md (where it fits in the reading order, an exercise).
8. **Open a PR** with a G-code sample and what William should check.
9. **File an issue for every owner action** (see below). Do this in the
   same session that finds the action, not later.

### Owner actions become GitHub issues

An *owner action* is anything a person has to do that an agent can't:
merge a PR, run a check on the VF-3, answer a question, send a file or a
number. Jeff's standing rule (Dec 2026): **every owner action gets a GitHub
issue** in this repository, so nothing lives only in a PR description or a
chat.

- **Check first.** List the open issues with the `owner-action` label and
  don't open a duplicate; add a comment to the existing one instead.
- **Labels:** always `owner-action`, plus `for-jeff` and/or `for-william`
  for who acts, and `machine-check` if it needs the machine or its control.
- **Assignee:** Jeff (`legacybending-maker`), who passes William's issues
  on to him.
- **Body:** where it came from (PR or doc), what to do, why it matters, and
  a "Done when" line. One check per issue, so each can be closed alone.
- **Link both ways.** A PR's "What William should check" list names the
  issue numbers. When the answer comes in, the PR that uses it says
  `Closes #N`; an answer that needs no code is written on the issue and the
  issue is closed.
- The open questions in section 8 below each have an issue; keep the two in
  step.

## 7. Where the Mastercam-style front end fits

William wants the add-on to look and work like Mastercam: an operations
manager tree, toolpath dialogs with the parameter pages he knows, his own
defaults. That is a **UI layer on top of FreeCAD's CAM objects**, and the
post must not care which UI made a toolpath. The layers are:

```
Mastercam-style UI (future, freecad_addon/)   dialogs, operations tree, templates
        |  creates and edits ordinary FreeCAD CAM operations and tool controllers
        v
FreeCAD 1.1 CAM job                            geometry, toolpaths, simulation
        |  haas_vf3_post.job_steps()
        v
haas_post job steps -> post_job() -> ProgramWriter -> G-code
```

Rules that keep this open:
- The UI writes **standard FreeCAD operations** (or our own operation
  classes that still produce a normal `Path` of G0-G3 commands), so the
  FreeCAD simulator, other posts and this post all keep working.
- The UI never writes G-code and never calls `ProgramWriter` directly. The
  only way into the post is the job steps in `toolpath.py`, so any front end
  gets the same safety checks.
- Mastercam-only settings the post needs later (for example a per-operation
  comment, or optional stop M1 between operations) get a field on a job
  step first, then a UI control that fills it.
- Cutter comp in "wear" mode (the usual Mastercam choice) is a UI concern:
  the add-on's operation emits the tool-centre path with a `G41`/`G42`
  command (and `D`) before the lead-in line and `G40` before the lead-out.
  FreeCAD's own Profile op never emits G41/G42, so this is the only way in.

What exists so far (Dec 2026), as buttons added to the CAM workbench's own
toolbars by a FreeCAD "workbench manipulator" (FreeCAD 1.1 can only add
buttons to toolbars that already exist, so there is no separate toolbar):

| Button | Toolbar | Mastercam workflow it mirrors |
| --- | --- | --- |
| Machining line | Project Setup | Draw wireframe on its own level |
| Cut along line | New Operations | Contour a chain with compensation off |
| Leads: Finish wall / Rough | Path Modification | Entry/Exit page, saved defaults |

The lead presets are plain data in `lead_presets.PRESETS`; a new preset
there becomes a new button with no other change. Their numbers are
placeholders until William sends his Mastercam defaults.

Next for the front end: feature recognition (`docs/feature_recognition.md`),
then an operations-manager style panel.

## 8. Roadmap and open questions

Next, in order:
- Try the `haas_vf3` post inside FreeCAD 1.1 on a real job, and compare its
  output with one of William's proven Mastercam programs.
- Metric (G21) if needed, boring (G85/G86) and left-hand tapping (G74) if
  William uses them.
- Per-operation G187 level (rough for clearing, finish for the last pass)
  from the add-on's operation dialogs; today `--smoothing` sets one level
  for the whole program.
- Exact arc bounds in the travel check would let `arcfit.MAX_RADIUS_IN`
  go up. RS-232 drip-feed notes once we know how programs reach the control.
- Phase 2 add-on: William's real lead defaults into `PRESETS`; feature
  recognition, holes first (`docs/feature_recognition.md`); the post
  accepts drilling and tapping cycles since PR 4.

Open questions that may change the design (each one is tracked as an
`owner-action` issue on GitHub; close the issue when it's answered):
- How programs reach the control (USB, RS-232, floppy) and free memory.
- William to confirm on our VF-3: G187 P#/E is accepted (later classic
  software has it), and a `--compact` program (no spaces) runs.
- Is FreeCAD's Adaptive path fine enough for 0.0005 in fitting? If its
  chords sag more than that, nothing fits; try `--arc-tolerance 0.001`.
- Confirm `G53 G0 Y0.` presents the table at the front on our VF-3.
- On our classic control, confirm: G154 P1-P99 exists (older software had
  only G110-G129), G82 `P.3` dwells 0.3 seconds, the rigid tapping option is
  on, and which coolant options are fitted (shower M7, TSC M88, air M83).
- Share of jobs needing true 3D surfacing (build vs. rent Fusion for 3D).
- William's everyday Mastercam features, which set the add-on's order.
