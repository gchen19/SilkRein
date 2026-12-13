"""Greenfield constructive-schematic measurement harness.

Disposable. Lives outside sch_gd product code. The loop's eyes + ruler.

Two jobs:
  1. measure(sch_path, fixture, out_dir, name) -> dict
     Diagnose ONE .kicad_sch with EVERY detector on (the honest superset, not
     the production lex) and render it to PNG. Returns {lex, defects, png}.
  2. CLI: `python harness.py <fixture> [label]`
     Measure the hand-ref gold AND the current sch_gd baseline for a fixture,
     side by side, into a dated render dir. This is the gap-to-beat baseline a
     constructive prototype must clear.

Run from the repo's kicad_mcp/ dir with its venv:
    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/harness.py four_sided_chip
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PKG = REPO / "kicad_mcp"
CORPUS = PKG / "tests" / "datasets" / "hand_authored_references"
RENDERS = Path(__file__).resolve().parent / "renders"


def _defect_table(violations) -> dict:
    """tier:kind -> count, from a diagnose() violations list."""
    out: dict[str, int] = {}
    for v in violations:
        k = f"{v['tier']}:{v['kind']}"
        out[k] = out.get(k, 0) + 1
    return out


def electrical(sch_path: Path, spec_dict: dict, out_dir: Path, name: str) -> dict:
    """ERC + netlist-equivalence gate — the connectivity check the geometric
    diag is blind to. Builds a .kicad_pro, runs `kicad-cli sch erc`, categorises
    violations, and compares the emitted netlist partition to the spec.

    Returns {erc, shorts, unconnected, offgrid, netlist_ok, netlist_diff}.
    `pin_not_connected` is reported but NOT counted as failure (floating pins are
    expected in isolated unit tests); shorts / unconnected wires / off-grid ARE.
    """
    import json as _json
    from collections import Counter
    from kicad_mcp.authoring.project_writer import build_pro
    from kicad_mcp.authoring.sch_gd.verification.netlist import (
        _sheet_uuid_from_sch, _run_cli_netlist, parse_kicad_netlist,
        spec_netlist, compare,
    )
    from kicad_mcp.cli import KiCadCli

    sch_path = Path(sch_path)
    uuid = _sheet_uuid_from_sch(sch_path.read_text()) or "0" * 8
    build_pro(sch_path.with_suffix(".kicad_pro"), sheet_uuid=uuid, project_name=name)

    import re as _re
    # spec net membership: (ref,pin) -> net name
    pin_net = {}
    for n in spec_dict.get("nets", []):
        for r, p in n["nodes"]:
            pin_net[(str(r), str(p))] = n["name"]

    KiCadCli().erc(sch_path)
    erc_json = sch_path.with_suffix(".erc.json")
    types: Counter = Counter()
    real_bridges = []   # pin_to_pin that joins two DIFFERENT-net real pins
    benign_p2p = 0      # pin_to_pin involving a PWR_FLAG or two same-net pins
    if erc_json.exists():
        rep = _json.loads(erc_json.read_text())
        for sh in rep.get("sheets", []):
            for v in sh.get("violations", []):
                t = v.get("type")
                types[t] += 1
                if t == "pin_to_pin":
                    # classify: parse (ref,pin) from each item description
                    rps = []
                    for it in v.get("items", []):
                        m = _re.search(r"Symbol\s+(\S+)\s+Pin\s+(\S+)", it.get("description", ""))
                        if m:
                            rps.append((m.group(1), m.group(2)))
                    real = [rp for rp in rps if not rp[0].startswith("#")]
                    nets = {pin_net.get(rp) for rp in real}
                    # real bridge = two real pins whose spec nets DIFFER (or unknown)
                    if len(real) >= 2 and (None in nets or len(nets) > 1):
                        real_bridges.append((rps, sorted(n for n in nets if n)))
                    else:
                        benign_p2p += 1

    net_text, _log, _rc = _run_cli_netlist(sch_path)
    emitted = parse_kicad_netlist(net_text)
    nl_ok, nl_diff = compare(emitted, spec_netlist(spec_dict))

    shorts = types.get("multiple_net_names", 0) + len(real_bridges)
    return {
        "erc": dict(types),
        "shorts": shorts,
        "real_bridges": real_bridges,
        "benign_pin_to_pin": benign_p2p,
        "unconnected": types.get("unconnected_wire_endpoint", 0),
        "offgrid": types.get("endpoint_off_grid", 0),
        "pin_not_connected": types.get("pin_not_connected", 0),
        "netlist_ok": nl_ok,
        "netlist_diff": nl_diff,
        # PASS = grid-connected (no off-grid / unconnected), no real bridge/merge,
        # netlist partition matches. Benign symbol-pin-type warnings + floating-pin
        # NC are reported, not failed.
        "ok": shorts == 0 and types.get("unconnected_wire_endpoint", 0) == 0
              and types.get("endpoint_off_grid", 0) == 0 and nl_ok,
    }


def measure(sch_path: Path, spec, out_dir: Path, name: str) -> dict:
    """Diagnose (ALL detectors) + render one emitted schematic."""
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.rendering import render_schematic

    out_dir.mkdir(parents=True, exist_ok=True)
    diag = diagnose(Path(sch_path), spec)
    defects = _defect_table(diag["violations"])
    (out_dir / f"{name}.diag.json").write_text(json.dumps(diag, indent=2) + "\n")

    png = out_dir / f"{name}.png"
    r = render_schematic(Path(sch_path), png, dpi=150)
    return {
        "name": name,
        "lex": tuple(diag["lex"]),
        "defects": defects,
        "n_defects": sum(defects.values()),
        "png": str(png) if r.get("ok") else None,
        "render_ok": bool(r.get("ok")),
        "sch": str(sch_path),
    }


def baseline(fixture: str, label: str | None = None) -> dict:
    """Measure gold (hand_wired) vs current sch_gd auto-select output."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification import golden

    label = label or datetime.now().strftime("%Y%m%d-%H%M%S")
    out = RENDERS / f"{label}-{fixture}-baseline"
    out.mkdir(parents=True, exist_ok=True)

    spec_dict = golden.load_spec(fixture)
    spec = parse_spec(spec_dict, strict=False)

    results = {}

    # Gold: the hand-authored reference.
    gold_src = CORPUS / fixture / "hand_wired.kicad_sch"
    gold_sch = out / "gold.kicad_sch"
    shutil.copyfile(gold_src, gold_sch)
    results["gold"] = measure(gold_sch, spec, out, "gold")

    # Baseline: what sch_gd ships today (fast fixed-combo = production byte-net).
    try:
        combo = json.loads(golden._combo_path(fixture).read_text()).get("combo", {})
        sch_text = golden.emit_fixed(fixture, combo)
    except Exception:
        sch_text = golden.emit_auto(fixture)
        combo = "auto"
    base_sch = out / "sch_gd.kicad_sch"
    base_sch.write_text(sch_text)
    results["sch_gd"] = measure(base_sch, spec, out, "sch_gd")
    results["sch_gd"]["combo"] = combo

    (out / "SUMMARY.json").write_text(json.dumps(results, indent=2, default=str) + "\n")

    print(f"\n=== {fixture}  ->  {out}")
    for key in ("gold", "sch_gd"):
        r = results[key]
        print(f"  {key:8s} lex={r['lex']} n_defects={r['n_defects']} "
              f"render={'OK' if r['render_ok'] else 'FAIL'}")
        for k, n in sorted(r["defects"].items()):
            print(f"             {k} x{n}")
    print(f"\n  PNGs to Read:\n    GOLD:   {results['gold']['png']}"
          f"\n    sch_gd: {results['sch_gd']['png']}")
    return results


if __name__ == "__main__":
    fx = sys.argv[1] if len(sys.argv) > 1 else "four_sided_chip"
    lbl = sys.argv[2] if len(sys.argv) > 2 else None
    baseline(fx, lbl)
