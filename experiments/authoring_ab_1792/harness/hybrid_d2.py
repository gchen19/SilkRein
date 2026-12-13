"""SR-1810 arm D2 — the agent's own placement, autorouted, with the agent's own zones restored.

usage: hybrid_d2.py <A_dir> <out_dir> <name>
Copies A's schematic + project and A's `<name>_placed.kicad_pcb`, routes it through
route_serial.py (engine="best"), then inserts every top-level zone from A's FINAL board
(fill stripped) and refills. SR-1798 found an autorouted board without pours loses on the
pour alone; this arm isolates routing from copper-pour authoring.
"""
import os, re, shutil, subprocess, sys

a_dir, out, name = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]), sys.argv[3]
os.makedirs(out, exist_ok=True)
for ext in (".kicad_sch", ".kicad_pro"):
    shutil.copy(f"{a_dir}/{name}{ext}", f"{out}/{name}{ext}")
for f in os.listdir(a_dir):          # sub-sheets, if A drew a hierarchy
    if f.endswith(".kicad_sch") and f != f"{name}.kicad_sch":
        shutil.copy(f"{a_dir}/{f}", f"{out}/{f}")
shutil.copy(f"{a_dir}/{name}_placed.kicad_pcb", f"{out}/{name}.kicad_pcb")
here = os.path.dirname(os.path.abspath(__file__))
r = subprocess.run([sys.executable, f"{here}/route_serial.py", f"{out}/{name}.kicad_pcb", f"{out}/{name}.kicad_pcb", "best"],
                   capture_output=True, text=True)
open(f"{out}/route.log", "w").write(r.stdout + r.stderr)


def blocks(t, head):
    res, i = [], 0
    pat = re.compile(r"^\t\(" + head + r"\b", re.M)
    while True:
        m = pat.search(t, i)
        if not m:
            return res
        depth = 0
        for k in range(m.start() + 1, len(t)):
            if t[k] == "(":
                depth += 1
            elif t[k] == ")":
                depth -= 1
                if depth == 0:
                    break
        res.append(t[m.start():k + 1]); i = k + 1


src = open(f"{a_dir}/{name}.kicad_pcb").read()
zones = [re.sub(r"\n\t\t\(filled_polygon.*?\n\t\t\)", "", z, flags=re.S) for z in blocks(src, "zone")]
d = open(f"{out}/{name}.kicad_pcb").read()
for z in blocks(d, "zone"):          # drop any zone the placed file carried; A's final set replaces it
    d = d.replace(z, "")
k = d.rstrip().rfind(")")
open(f"{out}/{name}.kicad_pcb", "w").write(d[:k].rstrip() + "\n" + "\n".join(zones) + "\n)\n")
subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--save-board", "--format", "json", "-o", os.devnull,
                f"{out}/{name}.kicad_pcb"], capture_output=True)
print(f"D2 {name}: {len(zones)} zones restored; route: {r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-300:]}")
