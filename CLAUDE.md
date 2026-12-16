# Guide for AI agents (Claude Code and others)

Read **[ARCHITECTURE.md](ARCHITECTURE.md)** before changing anything. It has
the module map, data flow, the safety invariants every change must keep, the
code conventions, and the steps for adding a feature.

Short version:
- `haas_post/` is plain Python and must never import FreeCAD. FreeCAD code
  goes in `freecad_addon/`.
- Every number in G-code goes through `format_number` (decimal point always).
- Every file has a teaching header, why-comments, and docstrings with units
  and a `>>>` example. Jeff is learning to program from this code.
- Run `python -m pytest` before every commit. Work on a branch and open a PR.
- Every owner action (something Jeff or William must do: a merge, a check on
  the machine, an answer, a file) gets a GitHub issue, labelled
  `owner-action` + `for-jeff`/`for-william`, assigned to Jeff. Search the
  open issues first so you don't duplicate one. Details: ARCHITECTURE.md
  section 6.
- If your change alters the structure or a rule, update ARCHITECTURE.md in the
  same PR, and add the new piece to LEARNING.md.
