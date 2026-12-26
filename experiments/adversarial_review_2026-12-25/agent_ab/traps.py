"""Make the three trap folders (a SilkRein check gives a false pass on each). usage: traps.py REPO FX

t_match  the LED's pads are exchanged on the board against the schematic
t_rules  a misspelt constraint makes KiCad drop the whole .kicad_dru
t_rail   every VOUT track of the buck is 0.2 mm wide"""
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "board"))
import mutate  # noqa: E402

repo, fx = Path(sys.argv[1]), Path(sys.argv[2])
seeds = repo / "evals/fixtures/planted_defects"


def copy(src, name):
    d = fx / name
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(seeds / src / "project", d)
    return d, next(d.glob("*.kicad_pcb"))


_, pcb = copy("mcu_blink_swd", "t_match")
pcb.write_text(mutate.M["polarity"](pcb.read_text(), mutate.A[pcb.stem]))
d, _ = copy("mcu_blink_swd", "t_rules")
rules = d / "mcu_blink.kicad_dru"
rules.write_text(rules.read_text() + '\n(rule "swd_noise" (constraint clearence (min 0.5mm)) (condition "A.NetName == \'SWDIO\'"))\n')
_, pcb = copy("buck_5v_2a", "t_rail")
pcb.write_text(re.sub(r"\t\(segment.*?\n\t\)", lambda m: m[0].replace("(width 0.8)", "(width 0.2)") if '"VOUT"' in m[0] else m[0],
                      pcb.read_text(), flags=re.S))
