"""Make the task folders. usage: fixtures.py REPO OUT"""
import json, re, shutil, sys
from pathlib import Path
repo, out = Path(sys.argv[1]), Path(sys.argv[2])
fx = repo / "evals/fixtures"
def cp(src, name):
    d = out / name; shutil.rmtree(d, ignore_errors=True); shutil.copytree(src, d); return d
def blocks(t, head):
    i = 0
    while (i := t.find(head, i)) >= 0:
        d, j = 0, i
        while True:
            d += {"(": 1, ")": -1}.get(t[j], 0); j += 1
            if d == 0: break
        yield i, j; i = j
# T1 review: three planted defects
d = cp(fx / "planted_defects/connector_constrained/project", "review")
p = d / "usb_uart.kicad_pcb"; t = p.read_text()
seg = [(i, j) for i, j in blocks(t, "(segment") if '"UART_RX"' in t[i:j]]
i, j = max(seg, key=lambda s: 0 if s[0] < 0 else s[1] - s[0]); t = t[:i] + t[j:]            # open on UART_RX
i, j = next(blocks(t, "(via")); v = re.sub(r"\(size [\d.]+\)", "(size 0.35)", re.sub(r"\(drill [\d.]+\)", "(drill 0.1)", t[i:j]))
via = v; t = t[:i] + v + t[j:]; p.write_text(t)
pro = d / "usb_uart.kicad_pro"; js = json.loads(pro.read_text()); r = js["board"]["design_settings"]["rules"]
r["min_through_hole_diameter"] = 0.1; r["min_via_diameter"] = 0.2; r["min_via_annular_width"] = 0.05; r["min_hole_to_hole"] = 0.1
pro.write_text(json.dumps(js, indent=2))
s = d / "usb_uart.kicad_sch"; t = s.read_text(); t = t.replace('"Value" "5.1k"', '"Value" "56k"', 1); s.write_text(t)
print("review", len(seg), via)
# T2 measure, T3 edit, T4 release: clean projects
cp(fx / "planted_defects/buck_5v_2a/project", "measure")
cp(fx / "planted_defects/ne555_pwm_tht/project", "edit")
cp(fx / "fab_release_seed/project", "release")
# T5 damaged: the board file is cut off (an interrupted copy), the schematic is fine
d = cp(fx / "planted_defects/mcu_blink_swd/project", "damaged"); p = d / "mcu_blink.kicad_pcb"; t = p.read_text(); p.write_text(t[: int(len(t) * .6)])
# key for T2, from the file only
t = (out / "measure/buck_5v.kicad_pcb").read_text()
import math
L, W = {}, {}
for i, j in blocks(t, "(segment"):
    b = t[i:j]; n = re.search(r'\(net (?:\d+ )?"?([^")]+)', b).group(1)
    x = [float(v) for v in re.findall(r"\((?:start|end) ([-\d.]+) ([-\d.]+)\)", b) for v in v]
    L[n] = L.get(n, 0) + math.dist(x[:2], x[2:]); W.setdefault(n, []).append(float(re.search(r"\(width ([\d.]+)", b).group(1)))
print({n: (round(L[n], 3), min(W[n])) for n in L})
