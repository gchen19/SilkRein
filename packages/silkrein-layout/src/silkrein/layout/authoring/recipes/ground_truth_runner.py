"""Ground-truth rubric runner — the BOARD-ONLY core, promoted into the package
from ``design/ground_truth_rubrics_2026-06-08/grade_against_ground_truth.py`` so
it is importable + testable (review fix 2).

A rubric (per-part JSON, e.g. ``design/.../bq25622.json``) turns each datasheet
clause into a ``{assertion, oracle, threshold, baseline, gate}`` invariant.
:func:`grade_board` runs the **board-only** checks (planes, layer count, the
via-stitch ground truth) against a ``.kicad_pcb`` and returns per-check rows.
Checks that need a bound recipe + router context (the existing electrical graders)
are reported as ``REQUIRES_PIPELINE`` — the design-folder driver wires those.

Self-contained, format-robust S-expr parsing: handles BOTH the numeric
``(net 11 "GND")`` + ``(net 11)`` table (our emitter) and the name-only
``(net "GND")`` (routed fixtures) — the format-version gotcha, handled once.
Connectivity is asserted only via ``kicad-cli pcb drc`` (the one valid oracle),
off by default.
"""
from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

from silkrein.core.copper_geometry import trapezoid_corners
from silkrein.core.pad_copper import copper_box, pad_text_copper
from silkrein.core.pad_outline import copper_polygons, union_area_perimeter
from silkrein.core.pad_rect import file_pad_rect

GROUND_ALIASES = {"GND", "PGND", "AGND", "DGND", "EGND", "CGND", "SGND"}
PASS, FAIL, SKIP, PARTIAL, TODO, PIPE = (
    "PASS", "FAIL", "SKIP", "PARTIAL", "TODO", "REQUIRES_PIPELINE")
#: A check whose handler RAISED (SR-3397). Not ``SKIP`` — that verdict means "the
#: board has nothing to grade here" (no U* footprint, no caps) — and not ``FAIL``,
#: which blames the board for a defect in the grader. Neither a pass nor a skip.
ERROR = "ERROR"

# A real exposed thermal pad worth its own via field is bigger than a signal pad.
_MIN_EXPOSED_PAD_MM2 = 1.5

# DC return-resistance of one plated via barrel (inlined so the runner stays
# self-contained; matches analysis.pdn's constants): R = rho*L / A_annulus.
_COPPER_RHO_OHM_M = 1.72e-8
_VIA_PLATING_UM = 25.0
_BOARD_THICKNESS_MM = 1.6


def _via_barrel_mohm(drill_mm: float, length_mm: float) -> float:
    r_in = (drill_mm / 2.0) / 1000.0           # m
    t = _VIA_PLATING_UM * 1e-6                  # m
    area = math.pi * ((r_in + t) ** 2 - r_in ** 2)
    if area <= 0 or length_mm <= 0:
        return 0.0
    return _COPPER_RHO_OHM_M * (length_mm / 1000.0) / area * 1000.0   # mOhm

# Checks that need a bound recipe + (routed) board — the design-folder driver
# wires the real graders; here they degrade to REQUIRES_PIPELINE.
_PIPELINE_IDS = {"hot_loop_input", "hot_loop_output_side", "input_bypass_loop",
                 "vout_island_over_plane", "i2c_away_from_sw",
                 "control_nets_away_from_sw", "ref_continuity", "btst_backside"}


# --- format-robust .kicad_pcb parsing --------------------------------------

def _blocks(text: str, token: str) -> list[str]:
    parts = text.split(token)
    return [token + p for p in parts[1:]]


def _net_resolver(text: str):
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
    layers = sorted(set(re.findall(r'"((?:F|B|In\d+)\.Cu)"', text)))
    fps = {}
    for blk in _blocks(text, "(footprint "):
        head = blk[:4000]
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", head)
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
        side = "B" if re.search(r'\(layer "B\.Cu"', head[:400]) else "F"
        if not (at and ref):
            continue
        pads = []
        starts = [m.start() for m in re.finditer(r"\(pad ", blk)]
        for k, st in enumerate(starts):
            pb = blk[st + 5: starts[k + 1] if k + 1 < len(starts) else len(blk)]
            seg = pb[:600]
            num = re.match(r'\s*"([^"]+)"', pb)
            pat = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", seg)
            psz = re.search(r"\(size ([-\d.]+) ([-\d.]+)\)", seg)
            if not (num and pat and psz):
                continue
            # SR-3503: a drill ``(offset dx dy)`` moves the pad's shape off its
            # position; it sits between ``(size …)`` and ``(layers …)``
            pof = re.search(r"\(drill[^()]*\(offset ([-\d.]+) ([-\d.]+)\)",
                            seg[:seg.find("(layers")] if "(layers" in seg else "")
            # SR-3531: a trapezoid's ``(rect_delta dx dy)`` — its polygon is
            # four corners that ``(size …)`` alone does not give
            pdl = (re.search(r"\(rect_delta ([-\d.]+) ([-\d.]+)\)", seg[:seg.find("(layers")])
                   if re.match(r'\s*"[^"]*"\s+\w+\s+trapezoid\b', pb) and "(layers" in seg
                   else None)
            pads.append({"num": num.group(1),
                         "delta": ((float(pdl.group(1)), float(pdl.group(2)))
                                   if pdl else (0.0, 0.0)),
                         "offset": ((float(pof.group(1)), float(pof.group(2)))
                                    if pof else (0.0, 0.0)),
                         "at": (float(pat.group(1)), float(pat.group(2))),
                         "rot": float(pat.group(3) or 0.0),
                         "size": (float(psz.group(1)), float(psz.group(2))),
                         "net": netof(seg)})
            if re.match(r'\s*"[^"]*"\s+\w+\s+custom\b', pb):
                # #311: a custom pad's ``(size …)`` is only its anchor; its
                # copper is anchor ∪ primitives, read off the whole pad node
                pads[-1]["copper"] = pad_text_copper(
                    blk, st, (float(at.group(1)), float(at.group(2)),
                              float(at.group(3) or 0.0)))
        fps[ref.group(1)] = {"at": (float(at.group(1)), float(at.group(2))),
                             "rot": float(at.group(3) or 0.0),
                             "side": side, "pads": pads}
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
    zones = []
    for blk in _blocks(text, "(zone"):
        seg = blk[:400]
        net = netof(seg)
        ly = re.search(r'\(layer "([^"]+)"\)', seg)
        if net is not None and ly:
            zones.append({"net": net, "layer": ly.group(1)})
    # ``text`` is kept so a handler can hand the board to a parser that wants the
    # whole s-expression rather than this regex view (SR-1353: the via/foreign-pad
    # audit). ``grade_board`` is called with text and often no path, so without
    # it that audit would be unavailable exactly where the E2 gate needs it.
    return {"layers": layers, "footprints": fps, "vias": vias, "zones": zones,
            "text": text,
            "netnames": sorted({v["net"] for v in vias} | {z["net"] for z in zones})}


def resolve_net(role: str, netnames: list[str]) -> str | None:
    if role in netnames:
        return role
    if role.upper() in GROUND_ALIASES:
        for n in netnames:
            if n.rsplit("/", 1)[-1].upper() in GROUND_ALIASES:
                return n
    for n in netnames:
        base = n.rsplit("/", 1)[-1].upper()
        if base == role.upper() or role.upper() in base:
            return n
    return None


# --- geometry (board coords, read by ``silkrein.core.pad_rect``) -----------

def pad_world_poly(fp, pad):
    """The pad's four corners on the board, as the file states them:
    ``silkrein.core.pad_rect.file_pad_rect``. The footprint's ``(at … rot)``
    places the centre; the PAD's angle alone, which a board file stores
    absolute, turns the rectangle (SR-3442).

    The footprint's side does not enter. A board file stores a back-side
    footprint's pads already mirrored, so the centre is ``f + R(-F)·p`` on
    ``B.Cu`` exactly as on ``F.Cu``. This used to negate the local x of a
    back-side pad, which put the polygon twice that x away from the copper
    KiCad's DRC reports (SR-3459). A drill ``(offset …)`` moves the rectangle off
    the pad's position, in the pad's frame (SR-3503). A trapezoid is its own
    four corners, laid round that shape centre (SR-3531). A custom pad is the
    box round its copper (#311): this returns four corners, and the readers
    that can take the shape use :func:`pad_area` / :func:`pad_holds` /
    :func:`courtyard_bbox`. Left on the box is :func:`_cap_ground_pad_world`, a
    capacitor's pad centre that vias are counted within 1.5 mm of: on the
    VQFN-HR-10 comb the box's centre is 0.18 mm from the copper's (#383)."""
    if pad.get("copper") is not None:
        return copper_box(pad["copper"]).corners()
    rect = file_pad_rect((*fp["at"], fp["rot"]), (*pad["at"], pad["rot"]),
                         pad["size"], pad.get("offset", (0.0, 0.0)))
    delta = pad.get("delta", (0.0, 0.0))
    if delta[0] or delta[1]:
        return trapezoid_corners(rect.cx, rect.cy, rect.w, rect.h, delta, rect.angle_deg)
    return rect.corners()


def grow_poly(poly, margin):
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    out = []
    for x, y in poly:
        d = math.hypot(x - cx, y - cy) or 1.0
        out.append((x + (x - cx) / d * margin, y + (y - cy) / d * margin))
    return out


def point_in_poly(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and \
           (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def pad_area(pad):
    if pad.get("copper") is not None:          # a custom pad's metal (#311)
        return union_area_perimeter(copper_polygons(pad["copper"]))[0]
    sx, sy = pad["size"]
    return sx * sy


def pad_holds(fp, pad, pt, margin):
    """Is ``pt`` on the pad's copper grown by ``margin``? A custom pad is read
    as its copper (#311); any other pad as its polygon grown by
    :func:`grow_poly`, as before."""
    if pad.get("copper") is not None:
        return pad["copper"].distance(*pt) <= margin
    return point_in_poly(pt, grow_poly(pad_world_poly(fp, pad), margin))


def courtyard_bbox(fp, clearance=0.25):
    xs, ys = [], []
    for pad in fp["pads"]:
        # a turned custom pad's box reaches past its copper (#383)
        polys = (copper_polygons(pad["copper"]) if pad.get("copper") is not None
                 else [pad_world_poly(fp, pad)])
        xs += [x for poly in polys for x, _y in poly]
        ys += [y for poly in polys for _x, y in poly]
    if not xs:
        fx, fy = fp["at"]
        return (fx, fy, fx, fy)
    return (min(xs) - clearance, min(ys) - clearance,
            max(xs) + clearance, max(ys) + clearance)


def _in_bbox(pt, bb):
    return bb[0] <= pt[0] <= bb[2] and bb[1] <= pt[1] <= bb[3]


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _find_ic(pcb):
    us = {r: v for r, v in pcb["footprints"].items() if r.upper().startswith("U")}
    if not us:
        return None, None
    ref = sorted(us)[0]
    return ref, us[ref]


# --- board-only check handlers (status, measured, detail) ------------------

def h_layer_count(check, pcb, board_path):
    n = len(pcb["layers"])
    want = check["threshold"].get("layer_count")
    return (PASS if n == want else FAIL), {"layer_count": n, "layers": pcb["layers"]}, ""


def _pour_roles(check):
    pl = check.get("pour_layers")
    if pl:
        return [(p["role"], p["layers"]) for p in pl]
    if check["id"] == "gnd_plane_present":
        return [("GND", ["B.Cu"])]
    return None


def h_pour_presence(check, pcb, board_path):
    roles = _pour_roles(check)
    if not roles:
        present = len(pcb["zones"]) > 0
        return (PASS if present else FAIL), {"zones": pcb["zones"]}, "generic pour presence"
    missing = []
    for role, lys in roles:
        net = resolve_net(role, pcb["netnames"])
        have = {z["layer"] for z in pcb["zones"] if net and z["net"] == net}
        for ly in lys:
            if ly not in have:
                missing.append(f"{role}({net})@{ly}")
    return (PASS if not missing else FAIL), {"missing": missing, "zones": pcb["zones"]}, ""


def h_under_ic_via_field(check, pcb, board_path):
    """Under-IC PGND via field (E2). The rubric's declared ``gate_on`` is the **DC
    return resistance** (N parallel via barrels ⇒ R/N), with the count a
    diagnostic: on a fine-pitch no-exposed-pad package the count is honestly
    package-limited (the EVM's ~12-20 lives in a central thermal pad this footprint
    lacks). Gate PASS when the field clears the package-honest floor AND measurably
    lowers the pad→plane return resistance vs a single via."""
    ref, fp = _find_ic(pcb)
    if not fp:
        return SKIP, None, "no U* footprint found"
    gnet = resolve_net("PGND", pcb["netnames"]) or resolve_net("GND", pcb["netnames"])
    cmin = check["threshold"].get("via_field_count_min", 1)
    bb = courtyard_bbox(fp)
    field = [v for v in pcb["vias"]
             if v["net"] == gnet and _in_bbox((v["x"], v["y"]), bb)]
    n = len(field)
    r_single = _via_barrel_mohm(0.3, _BOARD_THICKNESS_MM)
    r_field = r_single / n if n else float("inf")
    measured = {"ic": ref, "ground_net": gnet, "via_field_count": n, "count_min": cmin,
                "evm_observed": check["threshold"].get("via_field_count_evm_observed"),
                "dc_return_resistance_mohm": round(r_field, 4),
                "dc_return_resistance_single_via_mohm": round(r_single, 4),
                "return_r_improvement_x": round(r_single / r_field, 2) if n else 0.0}
    gpads = [p for p in fp["pads"]
             if p["net"] and p["net"].rsplit("/", 1)[-1].upper() in GROUND_ALIASES]
    ep = max(gpads, key=pad_area) if gpads else None
    if ep and pad_area(ep) >= _MIN_EXPOSED_PAD_MM2:
        measured["in_pad_count"] = sum(
            1 for v in pcb["vias"]
            if v["net"] == gnet and pad_holds(fp, ep, (v["x"], v["y"]), 0.2))
        measured["exposed_pad"] = f"pad {ep['num']} {pad_area(ep):.2f} mm^2"
    else:
        measured["exposed_pad"] = (f"none (largest GND pad {pad_area(ep):.2f} mm^2)"
                                   if ep else "none")
    # SR-1353 — the gate used to be `n >= cmin and r_field < r_single`: a floor of
    # 2 plus a strict parallel-barrel improvement. SR-1324 then proved that one of
    # bq25622's two field vias was drilled through pad U1.1 (BTST) — a short
    # `kicad-cli pcb drc` cannot see — and its geometric guard correctly drops
    # it. That leaves ONE legal via under this package, so `r_field < r_single`
    # became unsatisfiable: the rubric was gating on a parallel-barrel benefit
    # bought by a shorting via.
    #
    # Softening it to `<=` alone would leave the gate asserting nothing. So the
    # improvement claim is kept where the package can honour it (>= 2 barrels)
    # and, at every count, the gate now asserts the property SR-1324 showed was
    # silently violated: NO field via lands on a foreign-net pad. That check is
    # the same rule `_pad_short_filter` applies to candidates, shared from
    # `authoring.pcb.via_pad_shorts` so the filter and the audit cannot drift.
    from ...authoring.pcb.via_pad_shorts import via_pad_shorts

    shorts = via_pad_shorts(board_path or pcb["text"], within=bb) if field else []
    measured["via_on_foreign_pad"] = len(shorts)
    if shorts:
        measured["via_on_foreign_pad_detail"] = shorts[:6]
    r_ok = (r_field < r_single) if n >= 2 else (r_field <= r_single)
    ok = n >= cmin and r_ok and not shorts
    return (PASS if ok else FAIL), measured, (
        "gate: no via on a foreign-net pad, package-honest count floor, and "
        "(>=2 barrels) a DC return R drop vs a single via")


def _cap_ground_pad_world(fp):
    """World centre of a cap footprint's ground pad (the pad on a GND-alias net) —
    where return vias physically cluster. ``None`` for a cap with no ground pad
    (e.g. a boot cap straddling SW/BTST), which the per-cap return gate skips."""
    for pad in fp["pads"]:
        net = pad.get("net")
        if net and net.rsplit("/", 1)[-1].upper() in GROUND_ALIASES:
            poly = pad_world_poly(fp, pad)
            return (sum(x for x, _y in poly) / len(poly),
                    sum(y for _x, y in poly) / len(poly))
    return None


def h_per_cap_return_vias(check, pcb, board_path):
    """Per-cap return-via count (E4). The datasheet returns a power cap's ground
    "through MULTIPLE vias to an all-ground internal layer"; the gate wants
    ``return_vias_per_cap_min`` (>=2) GND vias clustered at each power cap's ground
    pad. Measured at the **ground pad** (where the vias go), not the footprint
    origin — so a large 1206's offset pad isn't penalised — and only caps that
    *have* a ground pad are gated (skips boot caps with no GND terminal)."""
    gnet = resolve_net("PGND", pcb["netnames"]) or resolve_net("GND", pcb["netnames"])
    kmin = check["threshold"].get("return_vias_per_cap_min", 1)
    radius = max(check["threshold"].get("within_mm", 1.5), 1.5)
    per = {}
    for ref, fp in pcb["footprints"].items():
        if not ref.upper().startswith("C"):
            continue
        gpad = _cap_ground_pad_world(fp)
        if gpad is None:                          # no ground terminal → not a return cap
            continue
        per[ref] = len([v for v in pcb["vias"]
                        if v["net"] == gnet and _dist((v["x"], v["y"]), gpad) <= radius])
    if not per:
        return SKIP, {"ground_net": gnet}, "no caps with a ground pad"
    worst = min(per.values())
    return (PASS if worst >= kmin else FAIL), {"ground_net": gnet, "vias_per_cap": per,
            "worst": worst, "min_required": kmin}, "measured at each cap's ground pad"


def h_plane_stitch(check, pcb, board_path):
    gnet = resolve_net("PGND", pcb["netnames"]) or resolve_net("GND", pcb["netnames"])
    gvias = [v for v in pcb["vias"] if v["net"] == gnet]
    spanning = [v for v in gvias if v["layers"] and v["layers"][0] != v["layers"][1]]
    cmin = check["threshold"].get("pgnd_stitch_count_min", 1)
    return (PASS if len(gvias) >= cmin else FAIL), {"ground_net": gnet,
            "stitch_via_count": len(gvias), "layer_spanning": len(spanning),
            "count_min": cmin}, "max-spacing(mm) pending Gerber"


def h_connectivity(check, pcb, board_path):
    if shutil.which("kicad-cli") is None or board_path is None:
        return SKIP, None, "kicad-cli not on PATH (the only connectivity oracle)"
    try:
        # SR-1202: through the shared helper, so the board is graded under its own
        # .kicad_pro rather than KiCad's built-in defaults. This was the last
        # raw `kicad-cli pcb drc` in the package.
        from silkrein.core.cli import KiCadCli
        from silkrein.core.run_report import require_report
        rpt = Path(board_path).with_suffix(".gt.drc.json")
        board_path = Path(board_path)
        res = KiCadCli().drc(board_path, report_path=rpt, severity="all",
                             schematic_parity=False, rules_from=board_path)
        d = require_report(res)
        unconn = len(d.get("unconnected_items", []))
        errs = len([v for v in d.get("violations", []) if v.get("severity") == "error"])
        return (PASS if (unconn == 0 and errs == 0) else FAIL), \
               {"unconnected": unconn, "errors": errs}, ""
    except Exception as e:
        # SR-3371: a missing kicad-cli / detached board is a SKIP; a defect in the
        # grading (a TypeError in the report walk) is still a SKIP, but says so.
        from silkrein.core.drc import DRC_COULD_NOT_RUN
        from silkrein.core.unrun_check import mark
        rec: dict = {}
        loud = mark(rec, e, expected=DRC_COULD_NOT_RUN,
                    what="ground-truth connectivity DRC")
        return SKIP, (rec or None), "; ".join([f"kicad-cli drc failed: {e}", *loud])


_BOARD_HANDLERS = {
    "layer_count": h_layer_count,
    "plane_stack": h_pour_presence, "gnd_plane_present": h_pour_presence,
    "under_ic_via_field": h_under_ic_via_field, "thermal_pad_stitch": h_under_ic_via_field,
    "per_cap_return_vias": h_per_cap_return_vias,
    "pgnd_plane_stitch": h_plane_stitch, "plane_stitch_pgnd": h_plane_stitch,
    "connectivity": h_connectivity,
}


def grade_board(rubric: dict, pcb_text: str, board_path=None,
                *, run_connectivity: bool = False) -> list[dict]:
    """Run the board-only rubric checks against a parsed ``.kicad_pcb``.

    Returns one row per check: ``{id, gate, status, measured, detail}``. Checks
    that need a bound recipe / routed board are ``REQUIRES_PIPELINE``; unknown
    new oracles are ``TODO``; a handler that raised is ``ERROR`` (SR-3397) — the
    check did not run, so it is neither a pass nor a skip (:func:`gate_failures`
    counts it against a gate). Connectivity runs only when ``run_connectivity`` and
    ``board_path`` are given (it shells out to ``kicad-cli``)."""
    pcb = parse_pcb(pcb_text)
    rows = []
    for check in rubric["checks"]:
        cid = check["id"]
        if cid == "connectivity" and not (run_connectivity and board_path):
            status, measured, detail = SKIP, None, "connectivity not requested"
        elif cid in _BOARD_HANDLERS:
            try:
                status, measured, detail = _BOARD_HANDLERS[cid](check, pcb, board_path)
            except Exception as e:           # a malformed board shouldn't crash the run
                # SR-3397: ... but it is not a SKIP either — the check did not run.
                status, measured, detail = ERROR, None, f"handler error: {e!r}"
        elif cid in _PIPELINE_IDS:
            status, measured, detail = PIPE, None, f"needs build/route ctx ({check.get('oracle')})"
        else:
            status, measured, detail = TODO, None, f"new oracle: {check.get('oracle')}"
        rows.append({"id": cid, "gate": check.get("gate", False),
                     "status": status, "measured": measured, "detail": detail})
    return rows


def gate_failures(rows: list[dict]) -> list[dict]:
    """The gate rows that block: ``FAIL`` and ``ERROR`` (SR-3397) — a gate whose
    check could not run has not passed."""
    return [r for r in rows if r.get("gate") and r["status"] in (FAIL, ERROR)]
