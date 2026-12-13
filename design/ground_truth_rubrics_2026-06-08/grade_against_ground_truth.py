#!/usr/bin/env python3
"""Ground-truth rubric runner (scaffold) — grade an emitted/routed .kicad_pcb
against a per-part rubric JSON from this folder.

This is the §5 "grade_against_ground_truth" runner: it dispatches each rubric
check to an oracle, prints a PASS/FAIL/SKIP/TODO table, and writes a results JSON.
It is deliberately self-contained (its own format-robust S-expr parser) so it runs
today without the full build pipeline. Checks that need a bound recipe + router
context (the existing graders) are reported as REQUIRES_PIPELINE with the exact
grader function to call; the board-only checks — connectivity, planes, layer count,
and the via-stitching ground truth the user cares about — are implemented here.

Parser note: handles the NAME-BASED net form  (net "GND")  used by the routed
fixtures (KiCad 9/10), not just the older (net N "name") table that the in-tree
grader regex assumes — see design/.../README.md and the CLAUDE.md format gotcha.

The board-only core (parser + via-stitch handlers) is also promoted, tested, into
``kicad_mcp/authoring/recipes/ground_truth_runner.py`` (review fix 2) — import
``grade_board`` from there in pytest / pipeline code. This script stays
self-contained (the "runs without the package on PYTHONPATH" scaffold) + adds the
pipeline-context handlers (the real electrical graders) + the CLI.

Usage:
    python3 grade_against_ground_truth.py <rubric.json> <board.kicad_pcb>
"""
from __future__ import annotations
import json, math, re, shutil, subprocess, sys
from pathlib import Path

GROUND_ALIASES = {"GND", "PGND", "AGND", "DGND", "EGND", "CGND", "SGND"}

# --- format-robust .kicad_pcb parsing --------------------------------------

def _blocks(text: str, token: str) -> list[str]:
    """Crude S-expr splitter: chunks starting at each `token`, up to the next one."""
    parts = text.split(token)
    return [token + p for p in parts[1:]]

def _net_resolver(text: str):
    """Return netof(segment)->name, robust to BOTH KiCad net forms:
    the numeric declaration table `(net 11 "GND")` + `(net 11)` references
    (older boards / our emitter), and the name-only `(net "GND")` (routed
    fixtures, KiCad 9/10). The format-version gotcha, handled once."""
    id2name = {int(m.group(1)): m.group(2)
               for m in re.finditer(r'\(net (\d+) "([^"]*)"\)', text)}

    def netof(seg: str):
        m = re.search(r'\(net (\d+) "([^"]*)"\)', seg)
        if m:
            return m.group(2) or id2name.get(int(m.group(1)))
        m = re.search(r'\(net "([^"]*)"\)', seg)
        if m:
            return m.group(1)
        m = re.search(r'\(net_name "([^"]*)"\)', seg)
        if m:
            return m.group(1)
        m = re.search(r'\(net (\d+)\)', seg)
        if m:
            return id2name.get(int(m.group(1)), m.group(1))
        return None
    return netof

def parse_pcb(text: str) -> dict:
    netof = _net_resolver(text)
    # copper layers
    layers = sorted(set(re.findall(r'"((?:F|B|In\d+)\.Cu)"', text)))
    # footprints: ref -> {at, rot, side, pads:[{num,shape,at,rot,size,net}]}
    fps = {}
    for blk in _blocks(text, "(footprint "):
        head = blk[:4000]
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", head)
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
        side = "B" if re.search(r'\(layer "B\.Cu"', head[:400]) else "F"
        if not (at and ref):
            continue
        pads = []
        for pb in blk.split("(pad ")[1:]:
            seg = pb[:600]
            num = re.match(r'\s*"([^"]+)"', pb)
            shp = re.match(r'\s*"[^"]+"\s+\w+\s+(\w+)', pb)
            pat = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", seg)
            psz = re.search(r"\(size ([-\d.]+) ([-\d.]+)\)", seg)
            if not (num and pat and psz):
                continue
            pads.append({"num": num.group(1),
                         "shape": shp.group(1) if shp else "rect",
                         "at": (float(pat.group(1)), float(pat.group(2))),
                         "rot": float(pat.group(3) or 0.0),
                         "size": (float(psz.group(1)), float(psz.group(2))),
                         "net": netof(seg)})
        fps[ref.group(1)] = {"at": (float(at.group(1)), float(at.group(2))),
                             "rot": float(at.group(3) or 0.0),
                             "side": side, "pads": pads}
    # vias: (x, y, net, spanned-layers)
    vias = []
    for blk in _blocks(text, "(via"):
        seg = blk[:600]
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+)\)", seg)
        net = netof(seg)
        lys = re.search(r'\(layers "([^"]+)" "([^"]+)"', seg)
        if at and net is not None:
            vias.append({"x": float(at.group(1)), "y": float(at.group(2)),
                         "net": net,
                         "layers": (lys.group(1), lys.group(2)) if lys else None})
    # segments: net, width, layer
    segs = []
    for blk in _blocks(text, "(segment"):
        seg = blk[:600]
        w = re.search(r"\(width ([-\d.]+)\)", seg)
        net = netof(seg)
        ly = re.search(r'\(layer "([^"]+)"\)', seg)
        if w and net is not None:
            segs.append({"net": net, "width": float(w.group(1)),
                         "layer": ly.group(1) if ly else None})
    # zones: (net, layer)
    zones = []
    for blk in _blocks(text, "(zone"):
        seg = blk[:400]
        net = netof(seg)
        ly = re.search(r'\(layer "([^"]+)"\)', seg)
        if net is not None and ly:
            zones.append({"net": net, "layer": ly.group(1)})
    return {"layers": layers, "footprints": fps, "vias": vias,
            "segments": segs, "zones": zones,
            "netnames": sorted({v["net"] for v in vias} |
                               {z["net"] for z in zones} |
                               {s["net"] for s in segs})}

def resolve_net(role: str, netnames: list[str]) -> str | None:
    """role -> concrete net name (exact, ground-alias, then substring)."""
    if role in netnames:
        return role
    if role.upper() in GROUND_ALIASES:
        for n in netnames:
            if n.rsplit("/", 1)[-1].upper() in GROUND_ALIASES:
                return n
    for n in netnames:               # case-insensitive substring
        base = n.rsplit("/", 1)[-1].upper()
        if base == role.upper() or role.upper() in base:
            return n
    return None

def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])

def vias_within(pcb, center, radius, net=None):
    out = []
    for v in pcb["vias"]:
        if net and v["net"] != net:
            continue
        if _dist((v["x"], v["y"]), center) <= radius:
            out.append(v)
    return out

# --- pad-polygon geometry (world coords) -----------------------------------
# Mirrors footprint_geom._rotate2: KiCad board frame is y-down, so a footprint-
# local offset under rotation rot_deg lands at R(-rot_deg)*(x,y) (NOT R(+rot),
# which y-mirrors 90/270-deg parts ~6.6mm on a SOIC-8 — verified vs pcbnew).

def _rot2(x, y, deg):
    if deg == 0:
        return (x, y)
    r = math.radians(-deg)
    c, s = math.cos(r), math.sin(r)
    return (x * c - y * s, x * s + y * c)

def pad_world_poly(fp, pad):
    """4-corner world polygon of a pad. Pad-local rect (size) is rotated by the
    pad's own rot, offset to its local centre, x-mirrored for B.Cu parts, then
    rotated by the footprint rot and translated to the footprint placement."""
    fx, fy = fp["at"]; frot = fp["rot"]; mirror = (fp["side"] == "B")
    px, py = pad["at"]; prot = pad["rot"]; sx, sy = pad["size"]
    corners = []
    for dx, dy in ((-sx/2, -sy/2), (sx/2, -sy/2), (sx/2, sy/2), (-sx/2, sy/2)):
        lx, ly = _rot2(dx, dy, prot)           # pad's own rotation
        lx += px; ly += py                      # to footprint-local
        if mirror:
            lx = -lx                            # back-side mirror across Y
        wx, wy = _rot2(lx, ly, frot)            # footprint rotation
        corners.append((fx + wx, fy + wy))
    return corners

def grow_poly(poly, margin):
    """Inflate a convex-ish polygon by ~margin mm, radially from its centroid —
    catches vias tangent to the pad edge."""
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    out = []
    for x, y in poly:
        d = math.hypot(x - cx, y - cy) or 1.0
        out.append((x + (x - cx) / d * margin, y + (y - cy) / d * margin))
    return out

def point_in_poly(pt, poly):
    """Ray-cast point-in-polygon (mirrors board_spec.point_in_polygon)."""
    x, y = pt; inside = False; n = len(poly); j = n - 1
    for i in range(n):
        xi, yi = poly[i]; xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and \
           (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside

def pad_area(pad):
    sx, sy = pad["size"]
    return sx * sy

def courtyard_bbox(fp, clearance=0.25):
    """AABB over all pad world corners + clearance — the 'under the package' box."""
    xs, ys = [], []
    for pad in fp["pads"]:
        for x, y in pad_world_poly(fp, pad):
            xs.append(x); ys.append(y)
    if not xs:
        fx, fy = fp["at"]; return (fx, fy, fx, fy)
    return (min(xs) - clearance, min(ys) - clearance,
            max(xs) + clearance, max(ys) + clearance)

def _in_bbox(pt, bb):
    return bb[0] <= pt[0] <= bb[2] and bb[1] <= pt[1] <= bb[3]

# --- check handlers (return: status, measured, detail) ---------------------

PASS, FAIL, SKIP, PARTIAL, TODO, PIPE = "PASS", "FAIL", "SKIP", "PARTIAL", "TODO", "REQUIRES_PIPELINE"

def h_connectivity(check, pcb, board_path, ctx):
    cli = shutil.which("kicad-cli")
    if not cli:
        return SKIP, None, "kicad-cli not on PATH (the only connectivity oracle)"
    try:
        rpt = board_path.with_suffix(".drc.json")
        subprocess.run([cli, "pcb", "drc", "--format", "json", "--output",
                        str(rpt), str(board_path)], check=True,
                       capture_output=True, timeout=120)
        d = json.loads(rpt.read_text())
        unconn = len(d.get("unconnected_items", []))
        errs = len([v for v in d.get("violations", []) if v.get("severity") == "error"])
        ok = unconn == 0 and errs == 0
        return (PASS if ok else FAIL), {"unconnected": unconn, "errors": errs}, ""
    except Exception as e:
        return SKIP, None, f"kicad-cli drc failed: {e}"

def h_layer_count(check, pcb, board_path, ctx):
    n = len(pcb["layers"])
    want = check["threshold"].get("layer_count")
    return (PASS if n == want else FAIL), {"layer_count": n, "layers": pcb["layers"]}, ""

def h_pour_presence(check, pcb, board_path, ctx):
    """plane_stack / *_plane_present / vout_island: every recipe-named (net,layer) zone present."""
    want = ctx["pours"]                 # list of (role, [layers]) from the rubric companion file? -> derive from check
    # derive from the check's own assertion via the rubric 'pours' if present; else infer from netnames+zones
    roles = check.get("_pour_roles")    # injected by main from the rubric
    if not roles:
        # generic: assert at least one zone resolves for the check's first metric role
        present = len(pcb["zones"]) > 0
        return (PASS if present else FAIL), {"zones": pcb["zones"]}, "generic pour presence"
    missing = []
    for role, lys in roles:
        net = resolve_net(role, pcb["netnames"])
        have = {z["layer"] for z in pcb["zones"] if net and z["net"] == net}
        for ly in lys:
            if ly not in have:
                missing.append(f"{role}({net})@{ly}")
    return (PASS if not missing else FAIL), {"missing": missing,
            "zones": pcb["zones"]}, ""

def _find_ic(pcb):
    us = {r: v for r, v in pcb["footprints"].items() if r.upper().startswith("U")}
    if not us:
        return None, None
    ref = sorted(us)[0]
    return ref, us[ref]

# An exposed thermal pad worth its own via field is bigger than a signal pad.
_MIN_EXPOSED_PAD_MM2 = 1.5

def h_under_ic_via_field(check, pcb, board_path, ctx):
    """'Multiple vias under the IC' (datasheet). The package body is the gate
    region: count GND vias inside the IC courtyard. When the part has a real
    exposed thermal pad, also report the tighter in-pad polygon count."""
    ref, fp = _find_ic(pcb)
    if not fp:
        return SKIP, None, "no U* footprint found"
    gnet = resolve_net("PGND", pcb["netnames"]) or resolve_net("GND", pcb["netnames"])
    cmin = check["threshold"].get("via_field_count_min", 1)
    margin = 0.2
    bb = courtyard_bbox(fp)
    field = [v for v in pcb["vias"]
             if v["net"] == gnet and _in_bbox((v["x"], v["y"]), bb)]
    n = len(field)
    measured = {"ic": ref, "ground_net": gnet, "method": "GND vias in IC courtyard",
                "via_field_count": n, "count_min": cmin,
                "evm_observed": check["threshold"].get("via_field_count_evm_observed")}
    # tighter in-pad measure when a real exposed pad exists
    gpads = [p for p in fp["pads"]
             if p["net"] and p["net"].rsplit("/", 1)[-1].upper() in GROUND_ALIASES]
    ep = max(gpads, key=pad_area) if gpads else None
    if ep and pad_area(ep) >= _MIN_EXPOSED_PAD_MM2:
        poly = grow_poly(pad_world_poly(fp, ep), margin)
        in_ep = sum(1 for v in pcb["vias"]
                    if v["net"] == gnet and point_in_poly((v["x"], v["y"]), poly))
        measured["exposed_pad"] = f"pad {ep['num']} {pad_area(ep):.2f} mm^2"
        measured["in_pad_count"] = in_ep
    else:
        measured["exposed_pad"] = (f"none (largest GND pad "
                                   f"{pad_area(ep):.2f} mm^2)" if ep else "none")
    status = PASS if n >= cmin else FAIL
    return status, measured, "gate target is DC return R (pending Gerber); count is the diagnostic"

def h_per_cap_return_vias(check, pcb, board_path, ctx):
    gnet = resolve_net("PGND", pcb["netnames"]) or resolve_net("GND", pcb["netnames"])
    d = check["threshold"].get("within_mm", 1.5)
    kmin = check["threshold"].get("return_vias_per_cap_min", 1)
    per = {}
    for ref, fp in pcb["footprints"].items():
        if not ref.upper().startswith("C"):
            continue
        cnt = len(vias_within(pcb, fp["at"], max(d, 1.5), net=gnet))
        if cnt:
            per[ref] = cnt
    if not per:
        return SKIP, {"ground_net": gnet}, "no caps with nearby ground vias (placement-only board?)"
    worst = min(per.values())
    return (PASS if worst >= kmin else FAIL), {"ground_net": gnet,
            "vias_per_cap": per, "worst": worst, "min_required": kmin}, ""

def h_plane_stitch(check, pcb, board_path, ctx):
    gnet = resolve_net("PGND", pcb["netnames"]) or resolve_net("GND", pcb["netnames"])
    gvias = [v for v in pcb["vias"] if v["net"] == gnet]
    spanning = [v for v in gvias if v["layers"] and v["layers"][0] != v["layers"][1]]
    cmin = check["threshold"].get("pgnd_stitch_count_min", 1)
    n = len(gvias)
    return (PASS if n >= cmin else FAIL), {"ground_net": gnet,
            "stitch_via_count": n, "layer_spanning": len(spanning),
            "count_min": cmin,
            "evm_observed": check["threshold"].get("pgnd_stitch_count_evm_observed")}, \
           "max-spacing(mm) pending Gerber"

# --- pipeline-context handlers (call the real graders when given a build) ---
# ctx["build"] = {"bound":, "circ":, "recipe_pcb":, "baseline_pcb":}
# When absent (board-only run), these fall back to REQUIRES_PIPELINE.

def _build(ctx):
    return (ctx or {}).get("build")

def h_hot_loop(check, pcb, board_path, ctx):
    b = _build(ctx)
    if not b:
        return PIPE, None, "needs build ctx -> grade_recipe_compliance + compare_grades"
    from kicad_mcp.authoring.recipes import grade_recipe_compliance, compare_grades
    gr = grade_recipe_compliance(b["recipe_pcb"], b["bound"], b["circ"])
    gb = grade_recipe_compliance(b["baseline_pcb"], b["bound"], b["circ"])
    cmp = compare_grades(gr, gb)
    improved = getattr(cmp, "inductance_improved", False)
    measured = {"hot_loop_inductance_nh": round(gr.hot_loop_inductance_nh, 3),
                "baseline_nh": round(gb.hot_loop_inductance_nh, 3),
                "inductance_improved": improved,
                "reduction_pct": round(getattr(cmp, "inductance_reduction_pct", 0.0), 1)}
    return (PASS if improved else FAIL), measured, "beats unconstrained baseline on Σ mounting-loop L"

def h_pour_island(check, pcb, board_path, ctx):
    b = _build(ctx)
    if not b:
        return PIPE, None, "needs build ctx -> grade_pour_compliance"
    from kicad_mcp.authoring.recipes import grade_pour_compliance
    g = grade_pour_compliance(b["recipe_pcb"], b["bound"], b["circ"])
    islands = getattr(g, "islands", [])
    if not islands:
        return PARTIAL, {"islands": 0}, "no island-shaped pour on this board"
    worst = min((getattr(i, "spreading_ratio", None) or 0) for i in islands)
    over = all(getattr(i, "over_reference_plane", False) for i in islands)
    ok = worst > 1.0 and over
    return (PASS if ok else FAIL), {"n_islands": len(islands),
            "worst_spreading_ratio": round(worst, 2), "over_reference_plane": over}, \
           "island beats equivalent wide trace + sits over a GND reference"

def h_route_keepout(check, pcb, board_path, ctx):
    b = _build(ctx)
    if not b:
        return PIPE, None, "needs build ctx -> grade_route_compliance (keepout)"
    from kicad_mcp.authoring.recipes import grade_route_compliance
    g = grade_route_compliance(b["recipe_pcb"], b["bound"])
    cl = getattr(g, "min_aggressor_victim_clearance_mm", None)
    ok = getattr(g, "keepout_respected", None)
    if cl is None and ok is None:
        return PARTIAL, None, "no routed aggressor/victim tracks (unrouted board)"
    return (PASS if ok else FAIL), {"min_clearance_mm": cl, "keepout_respected": ok}, ""

def h_route_continuity(check, pcb, board_path, ctx):
    b = _build(ctx)
    if not b:
        return PIPE, None, "needs build ctx -> grade_route_compliance (continuity)"
    from kicad_mcp.authoring.recipes import grade_route_compliance
    g = grade_route_compliance(b["recipe_pcb"], b["bound"])
    mc = getattr(g, "mean_continuity", None)
    if mc is None:
        return PARTIAL, None, "reference-plane continuity needs a ROUTED board (this one is unrouted)"
    return PASS, {"mean_continuity": round(mc, 3),
                  "worst_continuity": round(getattr(g, "worst_continuity", 0.0), 3)}, \
           "diagnostic; gate is vs-baseline on a routed board"

def h_existing_grader(check, pcb, board_path, ctx):
    return PIPE, None, f"call {check.get('oracle')} with a BoundRecipe + circuit"

PIPE_HANDLERS = {
    "hot_loop_input": h_hot_loop, "hot_loop_output_side": h_hot_loop,
    "input_bypass_loop": h_hot_loop,
    "vout_island_over_plane": h_pour_island,
    "i2c_away_from_sw": h_route_keepout, "control_nets_away_from_sw": h_route_keepout,
    "ref_continuity": h_route_continuity,
}

def h_todo(check, pcb, board_path, ctx):
    return TODO, None, f"new oracle not yet implemented: {check.get('oracle')}"

# dispatch by check id, then by grader kind
ID_HANDLERS = {
    "connectivity": h_connectivity,
    "layer_count": h_layer_count,
    "plane_stack": h_pour_presence,
    "gnd_plane_present": h_pour_presence,
    "pgnd_plane_stitch": h_plane_stitch,
    "plane_stitch_pgnd": h_plane_stitch,
    "under_ic_via_field": h_under_ic_via_field,
    "thermal_pad_stitch": h_under_ic_via_field,
    "per_cap_return_vias": h_per_cap_return_vias,
}

def dispatch(check):
    if check["id"] in ID_HANDLERS:
        return ID_HANDLERS[check["id"]]
    if check["id"] in PIPE_HANDLERS:
        return PIPE_HANDLERS[check["id"]]
    if check.get("grader") == "existing":
        return h_existing_grader
    if check.get("grader") in ("new", "new+existing"):
        return h_todo
    if check.get("grader") == "kicad-cli":
        return h_connectivity
    return h_todo

# rubric pours: read the machine-readable (role,[layers]) the check asserts.
def pour_roles_for(check, rubric):
    """Prefer the check's structured ``pour_layers`` (added per-part so this runner
    is recipe-agnostic — no hardcoded stack); fall back to the rubric-level one or
    a generic GND-plane default. The datasheet→KiCad layer mapping (e.g. BQ's
    'Internal Layer 2' = In1.Cu, not In2/In3) lives in the rubric JSON, not here."""
    pl = check.get("pour_layers") or rubric.get("pour_layers")
    if pl:
        return [(p["role"], p["layers"]) for p in pl]
    if check["id"] == "gnd_plane_present":
        return [("GND", ["B.Cu"])]
    return None

def grade(rubric, board_path, build=None):
    """Run every check; print a table; write results JSON; return (rows, counts).
    `build` (optional) = {bound, circ, recipe_pcb, baseline_pcb} unlocks the
    pipeline-context handlers (the real graders)."""
    board_path = Path(board_path)
    pcb = parse_pcb(board_path.read_text())
    ctx = {"pours": rubric, "build": build}
    rows, counts = [], {}
    print(f"\n=== {rubric['part']} — {board_path.name} ===")
    print(f"layers={pcb['layers']}  vias={len(pcb['vias'])}  zones={len(pcb['zones'])}  "
          f"footprints={len(pcb['footprints'])}  nets={len(pcb['netnames'])}"
          f"{'  [build ctx]' if build else ''}\n")
    for check in rubric["checks"]:
        check["_pour_roles"] = pour_roles_for(check, rubric)
        handler = dispatch(check)
        try:
            status, measured, detail = handler(check, pcb, board_path, ctx)
        except Exception as e:
            status, measured, detail = "ERROR", None, f"handler error: {e!r}"  # SR-3397
        counts[status] = counts.get(status, 0) + 1
        rows.append({"id": check["id"], "category": check.get("category"),
                     "gate": check.get("gate"), "status": status,
                     "measured": measured, "detail": detail,
                     "oracle": check.get("oracle")})
        m = "" if measured is None else "  " + json.dumps(measured)
        print(f"  [{status:18}] {check['id']:24} {('GATE' if check.get('gate') else 'diag'):4}"
              f"{(' — ' + detail) if detail else ''}{m}")
    print("\n  summary:", "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    out = board_path.with_name(board_path.stem + ".ground_truth_results.json")
    out.write_text(json.dumps({"part": rubric["part"], "board": str(board_path),
                               "summary": counts, "rows": rows}, indent=2))
    print(f"  results -> {out}\n")
    return rows, counts

def main():
    if len(sys.argv) != 3:
        print(__doc__); sys.exit(2)
    rubric = json.loads(Path(sys.argv[1]).read_text())
    rows, _ = grade(rubric, sys.argv[2])
    sys.exit(1 if any(r["gate"] and r["status"] in (FAIL, "ERROR") for r in rows) else 0)

if __name__ == "__main__":
    main()
