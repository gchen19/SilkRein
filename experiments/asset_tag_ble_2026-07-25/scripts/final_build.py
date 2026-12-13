#!/usr/bin/env python
"""Final build: schematic via build_project, PCB re-emitted through build_pcb
with HARD placement anchors on the RF chain, then ERC + DRC + renders.

Why the two-step: build_project does not expose ``extra_constraints``, and the
RF geometry is not something a wirelength-driven placer may choose. Variant A
needs the module in a board CORNER (UBX-18009821 sec 3.2.1); variant B needs the
antenna -> pi-network -> ANT-pin chain in a straight short line at a board edge.
Everything else is left to the cascade placer.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_tags  # noqa: E402  (sets KICAD_SYMBOL_DIR / KICAD_FOOTPRINT_DIR)
from build_tags import SC  # noqa: E402

from kicad_mcp.authoring import pcb_writer  # noqa: E402
from kicad_mcp.authoring.pcb_writer import build_pcb  # noqa: E402
from kicad_mcp.constraints import Constraint, Constraints  # noqa: E402
from kicad_mcp.server import build_project, render_schematic, render_pcb  # noqa: E402

KCLI = "/home/user/.local/bin/kicad-cli"

# --- board sizes -----------------------------------------------------------
# The 20 mm coin cell (Keystone 3002 holder, 31.7 x 20.9 mm) sets the floor for
# both boards. Variant B additionally pays for the antenna + its ground
# clearance -- that extra width IS the area cost of a carrier PCB antenna.
import floorplan  # noqa: E402

SIZE = {"int": floorplan.BOARD_INT, "pcb": floorplan.BOARD_PCB}
PLACE = {"int": floorplan.PLACE_INT, "pcb": floorplan.PLACE_PCB}


def anchor_entries(variant: str) -> list[dict]:
    """Lock EVERY part to the checked floorplan, as .constraints.json entries.
    build_pcb loads this sidecar itself, so build_project honours it. Locking the
    whole board (not just the RF chain) means the emitted PCB is exactly the
    layout floorplan.py verified — no placer in the loop to re-break it."""
    probs = floorplan.check(PLACE[variant], SIZE[variant],
                            ant_keepout=floorplan.ANT_KEEPOUT_PCB if variant == "pcb" else None)
    if probs:
        raise SystemExit(f"floorplan[{variant}] is not sound:\n  " + "\n  ".join(probs))
    reasons = {
        "U1": ("internal antenna at a PCB corner (UBX-18009821 sec 3.2.1)" if variant == "int"
               else "ANT pad faces the antenna; keeps the 50 ohm run short"),
        "E1": "TI SWRA117D meander at the board edge, ground cleared around it",
        "C10": "pi shunt, module side", "L1": "pi series element",
        "C11": "pi shunt, antenna side",
        "BT1": "coin cell on the back, clear of the antenna near-field",
    }
    out = []
    for ref, (x, y, rot, layer) in PLACE[variant].items():
        out.append({"ref": ref, "x_mm": x, "y_mm": y, "rotation_deg": rot,
                    "layer": layer, "lock": True,
                    "reason": reasons.get(ref, "checked floorplan")})
    return out


def anchors(variant: str) -> Constraints:
    """Hard (locked) anchors for the RF-critical parts only."""
    fixed: dict[str, Constraint] = {}
    if variant == "int":
        # Module hard into the top-left corner so the in-SiP antenna is at the
        # board corner -- u-blox's first-choice placement.
        fixed["U1"] = Constraint(ref="U1", x_mm=5.6, y_mm=5.6, rotation_deg=0.0, lock=True,
                                 reason="ANNA-B112 internal antenna must sit at a PCB corner "
                                        "(UBX-18009821 sec 3.2.1 / Appendix B.1)")
    else:
        # ANT pin (module left edge, local -2.84,+0.70) feeds a straight
        # right-to-left chain: U1 -> C10 shunt -> L1 series -> C11 shunt -> E1.
        chain = [("U1", 34.0, 8.0), ("C10", 29.0, 8.7), ("L1", 26.0, 8.7),
                 ("C11", 23.0, 8.7), ("E1", 20.0, 8.7)]
        why = {"U1": "ANT pin faces the antenna; keeps the 50 ohm run short",
               "C10": "pi shunt, module side", "L1": "pi series element",
               "C11": "pi shunt, antenna side",
               "E1": "TI SWRA117D meander at the board edge, ground cleared around it"}
        for ref, x, y in chain:
            fixed[ref] = Constraint(ref=ref, x_mm=x, y_mm=y, rotation_deg=0.0,
                                    lock=True, reason=why[ref])
    return Constraints(version=1, path=None, fixed=fixed)


def spec_for(variant: str) -> dict:
    s = build_tags.spec_for(variant)
    w, h = SIZE[variant]
    s["board"]["size_mm"] = [w, h]
    s["board"]["mounting_holes"] = [{"at_mm": [w - 3.0, 3.0], "diameter_mm": 2.2}]
    # Hand pcb_at_mm seeds are superseded by the placer + anchors; drop them so
    # nothing stale leaks into the emitted board.
    for p in s["parts"]:
        p.pop("pcb_at_mm", None)
        p.pop("pcb_rotation_deg", None)
    return s


def erc(sch: Path, out: Path) -> dict:
    rpt = out / "erc.json"
    subprocess.run([KCLI, "sch", "erc", "--format", "json", "--severity-all",
                    "-o", str(rpt), str(sch)], capture_output=True, text=True, timeout=300)
    d = json.loads(rpt.read_text()) if rpt.exists() else {}
    counts, types = {}, {}
    for sheet in d.get("sheets", []):
        for v in sheet.get("violations", []):
            counts[v.get("severity")] = counts.get(v.get("severity"), 0) + 1
            types[v.get("type")] = types.get(v.get("type"), 0) + 1
    return {"counts": counts, "types": types}


def drc(pcb: Path, out: Path, tag: str = "drc") -> dict:
    rpt = out / f"{tag}.json"
    subprocess.run([KCLI, "pcb", "drc", "--format", "json", "--severity-all",
                    "--schematic-parity", "-o", str(rpt), str(pcb)],
                   capture_output=True, text=True, timeout=900)
    d = json.loads(rpt.read_text()) if rpt.exists() else {}
    out_d = {}
    for key in ("violations", "unconnected_items", "schematic_parity"):
        lst = d.get(key) or []
        sev, types = {}, {}
        for v in lst:
            sev[v.get("severity")] = sev.get(v.get("severity"), 0) + 1
            types[v.get("type")] = types.get(v.get("type"), 0) + 1
        out_d[key] = {"count": len(lst), "by_severity": sev, "by_type": types,
                      "sample": [(v.get("severity"), v.get("type"),
                                  (v.get("description") or "")[:120]) for v in lst[:10]]}
    return out_d


def main() -> int:
    from kicad_mcp.render_dir import category_render_dir
    summary = {}
    for variant, name in (("int", "tag_int_antenna"), ("pcb", "tag_pcb_antenna")):
        out = SC / "boards" / name
        out.mkdir(parents=True, exist_ok=True)
        spec = spec_for(variant)
        (out / f"{name}.spec.json").write_text(json.dumps(spec, indent=2))

        # Drop the RF anchors next to the project; build_pcb loads this sidecar
        # itself and turns coordinate-bearing entries into hard placement locks.
        (out / f"{name}.constraints.json").write_text(json.dumps(
            {"version": 1, "fixed": anchor_entries(variant)}, indent=2))

        # generate_pours: a real GND return plane on both layers. For variant B
        # the pour must NOT reach the antenna, hence the keep-out below.
        # pour_thermal=False is now forwardable (SR-495 / PR SR-506 merged), so the
        # GND return plane connects SOLID. Thermal spokes on 0402 GND pads cannot
        # meet KiCad's 2-spoke minimum and produced 6 starved_thermal errors that
        # fix_zones.py used to patch out after the fact.
        r = build_project(spec=spec, out_dir=str(out), project_name=name,
                          place_board=True, generate_pours=True,
                          pour_thermal=False,
                          generate_stitching=True, stitch_pitch_mm=5.0)
        sch = Path(r["files"]["sch"]); pcb = Path(r["files"]["pcb"])
        # NO flip workaround here any more. SR-491 is fixed in the product (PR SR-499,
        # merged), so emit_library_footprint already puts a B.Cu part's pads and
        # graphics on the back layers. Running flip_back.py on top of that flipped
        # BT1 TWICE — back onto F.Cu with mirrored front text — which showed up as
        # 18 shorting_items + 3 mirrored_text_on_front_layer. build/flip_back.py is
        # kept only as the record of the pre-fix workaround.
        pr = {"flipped": "n/a — SR-491 fixed upstream"}

        ko = None
        if variant == "pcb":
            from antenna_keepout import add_antenna_keepout, write_dru
            ko = add_antenna_keepout(pcb, floorplan.ANT_KEEPOUT_PCB)
            write_dru(pcb, ["RF_ANT"])

        # Solid (not thermal) pad-to-plane connection + prune vias that landed in
        # the antenna keep-out or on a mounting hole.
        from fix_zones import fix as fix_zones
        zf = fix_zones(pcb, keepout_rect=floorplan.ANT_KEEPOUT_PCB if variant == "pcb" else None)

        # Materialise the pours: generated zones ship as outlines only.
        from kicad_mcp.cli import KiCadCli
        try:
            KiCadCli().refill_zones(pcb)
        except Exception as e:
            print(f"  refill_zones failed: {type(e).__name__}: {e}")
        print(f"  zone/via fixes: {zf}")

        entry = {
            "ok": r.get("ok"), "sch": str(sch), "pcb": str(pcb),
            "board_mm": SIZE[variant],
            "sheets": [s["name"] for s in (r["files"].get("sub_sheets") or [])],
            "sch_defects": {
                "visual_short": (r.get("lethal_visual_short") or {}).get("total", 0),
                "wire_on_body": (r.get("lethal_wire_on_body") or {}).get("total", 0),
                "wire_on_pin": len(r.get("lethal_wire_on_pin") or []),
            },
            "warnings": r.get("warnings") or [],
            "flipped_to_back": (pr or {}).get("flipped"), "antenna_keepout": ko,
            "erc": erc(sch, out),
            "drc": drc(pcb, out),
        }
        # positions actually emitted, for the RF sanity check
        try:
            import re
            t = pcb.read_text()
            pos = dict(re.findall(r'\(footprint[^\n]*\n(?:[^\n]*\n)?\s*\(at ([-\d.]+) ([-\d.]+)', t))
            refs = re.findall(r'\(property "Reference" "([^"]+)"[\s\S]{0,200}?', t)
            entry["emitted_refs"] = sorted(set(refs))
        except Exception:
            pass

        for cat, fn, path_key in (("schematic", render_schematic, "sch"),
                                  ("pcb", render_pcb, "pcb")):
            try:
                rd = Path(category_render_dir(cat, f"asset_tag_{variant}"))
                png = rd / f"{name}_{cat}.png"
                fn(str(sch if cat == "schematic" else pcb), str(png))
                entry[f"{cat}_png"] = str(png)
            except Exception as e:
                entry[f"{cat}_png_error"] = f"{type(e).__name__}: {e}"

        summary[name] = entry
        d = entry["drc"]
        print(f"\n===== {name}  ({SIZE[variant][0]}x{SIZE[variant][1]} mm) =====")
        print(f"  sheets={entry['sheets']}")
        print(f"  ERC {entry['erc']['counts']}  types={entry['erc']['types']}")
        print(f"  DRC violations={d['violations']['count']} {d['violations']['by_severity']}")
        print(f"      by_type={d['violations']['by_type']}")
        print(f"  unconnected={d['unconnected_items']['count']}  parity={d['schematic_parity']['count']}")
        print(f"  sch defects={entry['sch_defects']}")
        for s in d["violations"]["sample"]:
            print(f"    DRC {s[0]:8s} {s[1]}: {s[2]}")
        for k in ("schematic_png", "pcb_png", "schematic_png_error", "pcb_png_error"):
            if entry.get(k):
                print(f"  {k}: {entry[k]}")

    (SC / "build_report.json").write_text(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
