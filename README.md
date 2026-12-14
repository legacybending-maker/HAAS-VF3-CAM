# HAAS-VF3-CAM

Milling CAM for our Haas VF-3 (classic, pre-NGC control), built on top of
FreeCAD 1.1's CAM workbench:

* **`haas_post/`**: a post processor that writes G-code the classic Haas
  control runs safely (4-digit O numbers, G53 tool-change retracts,
  trailing decimal points, arcs instead of short lines, travel checks for
  the VF-3's 40 x 20 x 25 in).
* **`freecad_addon/`**: the `haas_vf3` post FreeCAD 1.1 runs (see
  [freecad_addon/README.md](freecad_addon/README.md) to install it), and in
  phase 2 the Mastercam-style features William uses daily.

The code is heavily annotated and written to be read. **Start with
[LEARNING.md](LEARNING.md).** To add to the program (people or AI agents),
read [ARCHITECTURE.md](ARCHITECTURE.md) first.

## Folder layout

```
haas_post/            the post processor (plain Python, no FreeCAD needed)
    formatting.py       numbers and comments -> G-code words
    machine.py          VF-3 travel limits and the travel check
    writer.py           builds a complete program
    toolpath.py         FreeCAD-style job (mm) -> program (inches)
examples/
    square_demo.py      a small program you can run and read
    freecad_job_demo.py a FreeCAD-style job, posted without FreeCAD
tests/                automated checks (python -m pytest)
freecad_addon/        the FreeCAD side: the haas_vf3 post and its installer
LEARNING.md           reading order and exercises
ARCHITECTURE.md       design, safety rules, how to add a feature
CLAUDE.md, AGENTS.md  entry points for AI agents
```

## Quick start

```
python -m pip install pytest
python -m pytest                  # run every test
python examples/square_demo.py    # print a sample program
python examples/freecad_job_demo.py  # a FreeCAD-style job, posted
```

## Safety

This is new software. Until a program has been compared with one of
William's proven programs and dry-run on the machine (single block, rapid
override low, Z offset raised), treat its output as untested.

## Rules for code in this repository

* Every file opens with a header: what it does, where it fits, what to read first.
* Comments explain *why*, including the machining or G-code fact behind a choice.
* Every function has a docstring with inputs, outputs, units and a worked example.
* New programming concepts are flagged where they first appear, with a docs link.
* Commit messages explain what changed and why.
