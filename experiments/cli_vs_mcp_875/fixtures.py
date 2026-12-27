"""The four held-out task folders (the other eight are ../adversarial_review_2026-12-25/agent_ab's).

usage: fixtures.py REPO FX

six      the 5 V / 2 A buck with six faults of different kinds
changes  ./old and ./new of one board, six changes apart
repair   the MCU board with two tracks missing
build    nothing: the agent makes the project from a description"""
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "adversarial_review_2026-12-25" / "board"))
import mutate  # noqa: E402

repo, fx = Path(sys.argv[1]), Path(sys.argv[2])
seeds = repo / "evals/fixtures/planted_defects"
sys.argv = sys.argv[:1]


def copy(src, *where):
    d = fx.joinpath(*where)
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(seeds / src / "project", d)
    return next(d.glob("*.kicad_pcb"))


def edit(path, *steps):
    text = path.read_text()
    for step in steps:
        new = step(text)
        assert new != text, step
        text = new
    path.write_text(text)


def value(ref, old, new):
    """Change one symbol's value in the schematic."""
    def go(t):
        at = t.index(f'"Reference" "{ref}"')
        cut = t.index(f'"Value" "{old}"', at)
        return t[:cut] + t[cut:].replace(f'"Value" "{old}"', f'"Value" "{new}"', 1)
    return go


def segment(net, start, change):
    def go(t):
        s = next(s for s in mutate.items(t, "segment") if f'(net "{net}")' in s and start in s)
        return t.replace(s, change(s))
    return go


def small_via(t):
    v = mutate.items(t, "via")[0]
    w = re.sub(r"\(size [\d.]+\)", "(size 0.35)", re.sub(r"\(drill [\d.]+\)", "(drill 0.1)", v))
    return t.replace(v, w)


def rules(path, **values):
    d = json.loads(path.read_text())
    d["board"]["design_settings"]["rules"].update(values)
    path.write_text(json.dumps(d, indent=2))


# --- six
pcb = copy("buck_5v_2a", "six")
edit(pcb,
     lambda t: mutate.M["part_missing"](t, {"c": "C4"}),
     segment("FB", "(start 23.7317 20.0433)", lambda s: ""),
     segment("VOUT", "(start 27 34)", lambda s: s.replace("(width 0.8)", "(width 0.2)")),
     small_via,
     lambda t: mutate.M["mask_missing"](t, {"u": "U1"}))
edit(pcb.with_suffix(".kicad_sch"), value("R2", "24.9k", "49.9k"))
rules(pcb.with_suffix(".kicad_pro"), min_through_hole_diameter=0.1, min_via_diameter=0.2,
      min_via_annular_width=0.05, min_hole_to_hole=0.1)

# --- changes
copy("mcu_blink_swd", "changes", "old")
pcb = copy("mcu_blink_swd", "changes", "new")
edit(pcb,
     lambda t: mutate.M["swap_two_nets"](t, {"swap": ("SWDIO", "SWCLK")}),
     lambda t: mutate.M["part_missing"](t, {"c": "C5"}),
     lambda t: t.replace(mutate.seg(t, "LED_DRV"),
                         re.sub(r"\(width [^)]+\)", "(width 0.12)", mutate.seg(t, "LED_DRV"))),
     lambda t: mutate.M["via_del"](t, {}))
edit(pcb.with_suffix(".kicad_sch"), value("R1", "270", "27"))
rules(pcb.with_suffix(".kicad_pro"), min_clearance=0.05)

# --- repair
pcb = copy("mcu_blink_swd", "repair")
edit(pcb, segment("SWDIO", "(start 3.27 9.6644)", lambda s: ""),
     lambda t: mutate.M["seg_del"](t, {"net": "LED_DRV"}))

# --- build
shutil.rmtree(fx / "build", ignore_errors=True)
(fx / "build").mkdir()
