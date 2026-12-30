"""17 parts (specs/b2_sensor.json) whose blocks are named with `subsystem`. The rule layout draws them on one A4 page
(result of 2026-12-29: `drawn_by: rule`, paper A4, 17 parts). The planner thinks they need four:
 * without a `sheet` it cuts the design into pages of 3, 5, 7 and 2 parts and the search engine draws them;
 * with one `sheet` it warns "overflows its paper budget", also when no schematic is drawn (`schematic=False`).
Both are built with their schematic, and the second also without: leaving the planner out of board-only builds is no repair.
"""
from concurrent.futures import ThreadPoolExecutor

TITLE = "auto_split: 17 parts that fit one A4 page are cut into 4 pages, or warned to overflow, once they carry subsystem names"
BLOCKS = {"host": "J1", "power": "U1 C1 C2 D1 R1", "level_shifter": "Q1 Q2 R2 R3 R4 R5", "bme280": "U2 C3 C4", "sht31": "U3 C5"}


CASES = {"no_sheet": ({}, True), "one_sheet": ({"sheet": "main"}, True), "one_sheet_board_only": ({"sheet": "main"}, False)}


def build(run, of, case):
    """(parts per page, schematic files or None, what was said about the paper) of one build"""
    more, draws = CASES[case]
    (run.tmp / case).mkdir()
    own = type(run)(run.tmp / case)  # its own numbered files: the builds run side by side
    s = run.spec("b2_sensor")
    s["parts"] = [{**p, **more, **({"subsystem": of[p["ref"]]} if of else {})} for p in s["parts"]]
    r = own.tool("build_project", {"spec": s, "out_dir": str(own.tmp / "p"), "project_name": "p", "schematic": draws, "place_board": True})
    split = r.get("auto_split")
    if not split:
        raise RuntimeError(f"no answer about the sheets: {str(r)[:800]}")
    pages = [p["part_count"] for p in split["pages"]] if split["applied"] else [len(s["parts"])]
    told = [w[:110] for w in [*split["warnings"], *(r.get("warnings") or [])] if "overflow" in w and "paper" in w]
    return pages, len(list((own.tmp / "p").glob("*.kicad_sch"))) if draws else None, told


def judge(run, blocks):
    of = {ref: name for name, refs in blocks.items() for ref in refs.split()}
    with ThreadPoolExecutor(3) as ex:
        rows = dict(zip(CASES, ex.map(lambda case: build(run, of, case), CASES)))
    return {"fixed": all(len(p) == 1 and f in (1, None) and not told for p, f, told in rows.values()),
            "measured": {"parts_per_page": {c: r[0] for c, r in rows.items()}, "schematic_files": {c: r[1] for c, r in rows.items()},
                         "overflow_warnings": {c: r[2] for c, r in rows.items()}},
            "want": "one page and no overflow warning: the rule layout draws these 17 parts on one A4 page"}


def check(run):
    return judge(run, BLOCKS)


def control(run):
    """The same 17 parts without subsystem names."""
    return judge(run, {})
