# Findings: one folder each

`check.py` in every folder answers one question on the code of this checkout, with no model call: **is the
fault still there?** It defines

    TITLE = "..."            # one line
    def check(run):          # returns {"fixed": bool, "measured": {...}, "want": "..."}

`run` is the helper of `backtest.py`: `run.tool(name, args)` calls a tool of the MCP server of this checkout and
returns its result as a dict (`{"_error": text}` when the tool refused), `run.spec(brief)` loads `specs/<brief>.json`,
`run.tmp` is an empty folder, `run.measure(project_dir, brief)` returns the row of `measure.py`,
`run.kicad(*args)` runs kicad-cli. A check that runs a script of its own with KiCad's `pcbnew` asks `measure.kpy()`
for the Python. Where there is none, that call and `run.measure` end the check, and it is reported as not run.

A check must be able to say both: `control(run)` returns the same dict
for an input that has no fault (for example a hand-made one), and must come out `fixed: True`.
