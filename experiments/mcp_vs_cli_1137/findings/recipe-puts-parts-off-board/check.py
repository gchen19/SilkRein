"""A buck converter that fits its board, built with the bundled datasheet recipe for its regulator."""
import math
import re

TITLE = "placer: use_library_recipes puts a buck's inductor and output capacitors off the board"
NEAR_MM = 12.0

def judge(run, recipes, name="b"):
    d = run.tmp / name  # 17 parts on 45 x 30 mm; an agent placed the same circuit by hand on that size with no DRC error
    r = run.tool("build_project", {"spec": run.spec("b1_buck"), "out_dir": str(d), "project_name": "b1_buck", "place_board": True,
                                   "schematic": False, "use_library_recipes": recipes})
    if not list(d.glob("*.kicad_pcb")):  # a refusal is no board
        return {"fixed": False, "measured": {"error": str(r.get("_error") or r.get("reason"))[:300]}, "want": "a board"}
    m = run.measure(d, "b1_buck")
    off, bad = m["geom"]["pads_off_board"], [t for t, _ in m["drc_error_items"]]
    at = m["geom"]["poses"]; far = round(math.dist(at["L1"][:2], at["U1"][:2]), 1)
    # The recipe seats the inductor at the regulator's switch pin: 6 mm between their centres, 21 without the recipe. A recipe
    # that is quietly ignored is no repair; one that is dropped, and said to be, is.
    said = any(re.search("recipe", s, re.IGNORECASE) and re.search(r"dropped|without|ignored|not (used|applied|followed|kept|held)", s)
               for s in [str(r.get("reason")), *map(str, r.get("warnings") or [])])
    return {"fixed": r.get("ok") is True and not off and not bad and (not recipes or far <= NEAR_MM or said),
            "measured": {"parts_with_pads_off_board": off, "drc_errors": bad, "ok": r.get("ok"), "inductor_to_regulator_mm": far,
                         "says_recipe_dropped": said, "recipe_used": (r.get("layout_recipes") or {}).get("matched_ics")},
            "want": f"every pad on the board, no DRC error, and the inductor within {NEAR_MM} mm of the regulator or a word that the recipe was dropped"}

def check(run):
    return judge(run, True)

def control(run):
    """The same call without the recipe."""
    return judge(run, False)
