"""The stored bq25622 ground-truth recipe board, and the June via put back.

``design/ground_truth_rubrics_2026-06-08/bq_board/recipe/bq.kicad_pcb`` is the
output of ``run_bq_end_to_end.py``. The set stored in June held a 0.6 mm SW via
centred on U1 pad 16 (0.2 mm wide, 0.4 mm pitch) whose ring met pad 17 (PMID)
and pad 15 (GND) at 0 mm (SR-3419); the set regenerated on 2026-12-10 does not.
Tests that need that contact — what KiCad names with and without
``--all-track-errors``, what the audits see — build it from the stored board
with :func:`with_june_via`, so no tracked board carries a short.
"""
from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb.sexpr_emit import _deterministic_uuid

REPO = Path(__file__).resolve().parents[3]
BOARD = REPO / "design/ground_truth_rubrics_2026-06-08/bq_board/recipe/bq.kicad_pcb"
VIA_MM = 0.6


def pad_rects(pcb: Path) -> list[tuple]:
    """``(x0, y0, x1, y1, net, "REF.PAD")`` of every pad on a board, read off the
    file here rather than through the guard under test. Quarter-turn pads only,
    which is all the bq board has."""
    out = []
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        ref = next(str(c[2]).strip('"') for c in fp
                   if isinstance(c, list) and sexpr.tag_of(c) == "property"
                   and str(c[1]).strip('"') == "Reference")
        at = next(c for c in fp if isinstance(c, list) and sexpr.tag_of(c) == "at")
        fx, fy = float(at[1]), float(at[2])
        frot = float(at[3]) if len(at) > 3 else 0.0
        a = math.radians(-frot)
        for pad in fp:
            if not (isinstance(pad, list) and sexpr.tag_of(pad) == "pad"):
                continue
            pat = next(c for c in pad if isinstance(c, list) and sexpr.tag_of(c) == "at")
            px, py = float(pat[1]), float(pat[2])
            prot = float(pat[3]) if len(pat) > 3 else 0.0
            size = next(c for c in pad if isinstance(c, list) and sexpr.tag_of(c) == "size")
            w, h = float(size[1]), float(size[2])
            assert prot % 90.0 == 0.0
            if prot % 180.0:          # the file's pad angle is absolute (SR-3424)
                w, h = h, w
            cx = fx + px * math.cos(a) - py * math.sin(a)
            cy = fy + px * math.sin(a) + py * math.cos(a)
            net = next((str(c[-1]).strip('"') for c in pad
                        if isinstance(c, list) and sexpr.tag_of(c) == "net"), None)
            out.append((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, net,
                        f"{ref}.{str(pad[1]).strip(chr(34))}"))
    return out


def pad_centre(pcb: Path, name: str) -> tuple[float, float]:
    r = next(r for r in pad_rects(pcb) if r[5] == name)
    return (round((r[0] + r[2]) / 2, 4), round((r[1] + r[3]) / 2, 4))


def net_names(pcb: Path) -> dict[str, str]:
    """``{id: name}`` from the pads of a board our emitter wrote."""
    return dict(re.findall(r'\(net (\d+) "([^"]+)"\)', pcb.read_text()))


def with_via(src: Path, dst: Path, net: str, at) -> Path:
    """A copy of ``src`` (with its project and rules) holding one more 0.6 mm
    through via of ``net`` at ``at``."""
    nid = next(k for k, v in net_names(src).items() if v == net)
    text = src.read_text().rstrip()
    assert text.endswith(")")
    dst.write_text(text[:-1] + f"""\t(via
\t\t(at {at[0]:.4f} {at[1]:.4f})
\t\t(size {VIA_MM})
\t\t(drill 0.3)
\t\t(layers "F.Cu" "B.Cu")
\t\t(net {nid})
\t\t(uuid "{_deterministic_uuid(f'test/3419/{net}/{at}')}")
\t)
)
""")
    for ext in (".kicad_pro", ".kicad_dru"):
        if src.with_suffix(ext).is_file():
            shutil.copy(src.with_suffix(ext), dst.with_suffix(ext))
    return dst


def with_june_via(dst: Path) -> Path:
    """The stored board with the June SW via back on U1 pad 16."""
    return with_via(BOARD, dst, "SW", pad_centre(BOARD, "U1.16"))
