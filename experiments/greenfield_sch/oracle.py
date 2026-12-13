"""Semantic / convention ORACLE for the constructive schematic motifs.

WHY THIS EXISTS: the geometric lex (collisions) + ERC/netlist say a schematic is
VALID; they are BLIND to CONVENTION. A decap hung on a feedback pin, a bypass cap on
a control pin, a doubled wire — all electrically fine and (often) non-colliding, so
they sail through the geometric oracle. A human catches them by eye; this module turns
each such catch into an automated RULE that runs on every build, so a convention defect
can never silently ship twice (the ratchet the project already uses for geometric
floors — applied here to SEMANTICS).

Layer 1 (HERE): universal circuit-convention rules — derivable from design knowledge,
confirmed by the solar_charger hand schematic, NOT corpus-limited. Each rule is a small
query over the recogniser PLAN (which caps are decaps + their anchor pins, via pin
NAMES from the catalog) and the emitted geometry.

Layer 2 (NEXT): reference-conformance — score generated-vs-hand-schematic for the parts
that have a hand ref. That layer IS corpus-bounded; this one is not.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.geometry import pin_world_position, body_world_bbox
from kicad_mcp.authoring.sch_gd._util import _lib_id

# --- pin-role classification (the convention hinges on what a pin IS) ---------------
# A DECAP (bypass cap, pin→GND) belongs on a POWER pin. The defects the human flagged
# are decaps anchored on SENSE / CONTROL pins (FB, EN), which carry the feedback/control
# network, not a rail. Use a SENSE/CONTROL deny-set (+ prefixes) rather than a power
# allow-list, so a legit bias-rail decap (REGN/PMID/BIAS/VREF…) is NOT false-flagged.
# Layer-2 pin-role classifier = NAME + the symbol's declared pin TYPE (reference data).
# Neither alone is robust (the 2026-06-20 probe): pin_type marks AUX=power_in (resolves
# the ambiguous "does AUX get a decap" → yes) but leaves FB=unspecified (miss) and
# mis-types power IN/OUT as input/output (false-flag). Combining them is robust.
#
# NAME deny-set: pins that NEVER carry a bypass decap by convention (feedback /
# compensation / enable / timing / program / status). Catches FB even when its pin_type
# is lazy ('unspecified').
_SENSE_CONTROL = {
    "FB", "FEEDBACK", "VFB", "COMP", "VC", "EN", "ENABLE", "NEN", "SHDN", "ONOFF",
    "VSENSE", "SENSE", "FREQ", "RT", "FSET", "SS", "SOFTSTART",
    "ILIM", "ISET", "RSEL", "MSEL", "ADJ", "SYNC", "MODE", "SEL", "CTRL",
    "PG", "PGOOD", "STAT", "INT", "FAULT", "FLT", "CC", "CC1", "CC2",
}
_SENSE_PREFIX = ("FB", "COMP", "VSENSE", "ISET", "ILIM", "FREQ", "PGOOD", "FAULT")
# NAME power-hint: names that ARE power pins (decap OK) even when the symbol mis-types
# them as input/output (the MAX38641 IN/OUT case) — incl. reference pins, which ARE
# conventionally bypassed (resolves REF/VREF), and switch nodes.
_POWER_HINT = {
    "IN", "VIN", "OUT", "VOUT", "VDD", "VCC", "AVDD", "DVDD", "PVDD", "AVCC", "VDDA",
    "VBAT", "VBATT", "VSYS", "VBUS", "PMID", "SYS", "BAT", "VS", "VP", "VN", "V+", "V-",
    "SW", "LX", "PH", "BIAS", "REGN", "REF", "VREF", "AUX", "PVIN", "AVIN", "VINA",
}
_POWER_PREFIX = ("VIN", "VOUT", "VDD", "VCC", "AVDD", "PVDD", "VBUS", "PVIN")
_GND_NAMES = {"GND", "VSS", "VSSA", "AGND", "DGND", "PGND", "GNDA", "GNDD"}
_CTRL_TYPES = {"input", "output", "open_collector", "open_emitter", "tri_state",
               "bidirectional"}


def _name_is_power(u: str) -> bool:
    return u in _POWER_HINT or u.startswith(_POWER_PREFIX)


def pin_role(name: str, ptype: str | None = None) -> str:
    """'ground' | 'sense' (feedback/control — NO decap) | 'power' (decap OK). Combines
    the pin NAME and the symbol's electrical TYPE — see _SENSE_CONTROL / _POWER_HINT."""
    u = (name or "").upper().strip()
    if u in _GND_NAMES or u.startswith("GND") or u.startswith("PGND"):
        return "ground"
    if ptype in ("power_in", "power_out"):
        return "power"                       # symbol DECLARES power (resolves AUX)
    if u in _SENSE_CONTROL or u.startswith(_SENSE_PREFIX):
        return "sense"                       # name says control (catches FB@unspecified)
    if ptype in _CTRL_TYPES:
        return "power" if _name_is_power(u) else "sense"   # input/output: power IN/OUT vs EN
    return "power"                           # unspecified/passive, non-sense name → power


# --- RULE 1: a decap must not anchor on a feedback / control pin --------------------
def check_decap_on_sense_pin(plan, parts, cat):
    """A decoupling cap drawn on a SENSE/CONTROL pin (FB, EN, COMP…) violates the
    convention — that node carries the feedback/control network; a cap there is a
    feedforward/filter element, not a rail bypass, and must not get the decap glyph.
    (The C14-on-FB / C23-on-EN defects.)"""
    viols = []
    for anchor, aps in plan.items():
        lid = _lib_id(parts[anchor])
        for a in aps:
            if a.get("kind") != "decap" or a.get("pin") is None:
                continue
            name = cat.pin_name(lid, a["pin"])
            try:
                ptype = cat.pin_type(lid, a["pin"])
            except Exception:
                ptype = None
            if pin_role(name, ptype) == "sense":
                viols.append({
                    "rule": "decap_on_sense_pin", "cap": a.get("ref"),
                    "anchor": anchor, "pin": a["pin"], "pin_name": name, "pin_type": ptype,
                    "detail": f"decap {a.get('ref')} on {anchor}.{a['pin']} "
                              f"('{name}', type={ptype}) — sense/control pin, not a power rail",
                })
    return viols


# --- RULE 2: no same-net doubled / collinear wire span -----------------------------
def _seg(w):
    return (w.a, w.b, getattr(w, "net", None))


def _collinear_overlap(a1, b1, a2, b2, *, tol=0.05, min_mm=1.0):
    """True if two segments lie on the SAME axis-aligned line and their spans overlap
    by >= ``min_mm`` (a doubled wire, not a shared endpoint)."""
    # both horizontal at the same y, or both vertical at the same x
    if abs(a1[1] - b1[1]) <= tol and abs(a2[1] - b2[1]) <= tol and abs(a1[1] - a2[1]) <= tol:
        lo1, hi1 = sorted((a1[0], b1[0]))
        lo2, hi2 = sorted((a2[0], b2[0]))
    elif abs(a1[0] - b1[0]) <= tol and abs(a2[0] - b2[0]) <= tol and abs(a1[0] - a2[0]) <= tol:
        lo1, hi1 = sorted((a1[1], b1[1]))
        lo2, hi2 = sorted((a2[1], b2[1]))
    else:
        return False
    return min(hi1, hi2) - max(lo1, lo2) >= min_mm


def check_doubled_wires(geom):
    """Two SAME-net wire segments drawn collinearly over a shared span — a doubled
    wire. The geometric scorer demotes same-net overlap to COSMETIC (it's not an
    electrical short), but visually it reads as a defect (the u4 doubled vertical
    wire). Flag spans >= 1 mm."""
    viols, seen = [], set()
    ws = list(geom.wires)
    for i in range(len(ws)):
        for j in range(i + 1, len(ws)):
            a1, b1, n1 = _seg(ws[i])
            a2, b2, n2 = _seg(ws[j])
            if n1 != n2:
                continue                       # cross-net is the geometric scorer's job
            if _collinear_overlap(a1, b1, a2, b2):
                key = (n1, round(min(a1[0], b1[0], a2[0], b2[0]), 1),
                       round(min(a1[1], b1[1], a2[1], b2[1]), 1))
                if key in seen:
                    continue                   # one report per overlapping span
                seen.add(key)
                viols.append({
                    "rule": "doubled_wire", "net": n1,
                    "detail": f"same-net '{n1}' wire doubled (collinear overlap) "
                              f"near {tuple(round(x,1) for x in a1)}",
                })
    return viols


# --- RULE 3: the switching inductor must BRIDGE the switch node to its power rail ----
def _near(p, q, tol=0.30):
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def _point_tied(geom, pt) -> bool:
    """True if ``pt`` is touched by a wire endpoint, a power symbol, or a net label — i.e.
    the node is connected there, not dangling."""
    for w in geom.wires:
        if _near(w.a, pt) or _near(w.b, pt):
            return True
    for ps in geom.power_symbols:
        if _near(ps.at, pt):
            return True
    for lb in geom.labels:
        if _near(lb.at, pt):
            return True
    return False


def check_inductor_bridge(plan, geom, parts, cat):
    """The DC-DC convention: a recognised switching stage's inductor must BRIDGE the switch
    node (SW/LX) to its adjacent POWER pin (VIN for a boost, VOUT for a buck), drawn as a
    horizontal TOP bridge above the IC. Flags when the inductor is dangling (an end not
    tied), its rail end isn't a power pin, or (full stage) it isn't drawn above the IC body.
    Encodes the aesthetic so the redraw is VERIFIABLE — the geometric lex is blind to it."""
    viols = []
    for anchor, aps in plan.items():
        for a in aps:
            if a.get("kind") != "buck_out":
                continue
            l_ref = a.get("l")
            if l_ref is None or l_ref not in parts:
                continue
            # both inductor ends must be tied (not floating)
            for pn in ("1", "2"):
                try:
                    pt = pin_world_position(parts[l_ref], pn, cat)
                except Exception:
                    continue
                if not _point_tied(geom, pt):
                    viols.append({
                        "rule": "inductor_bridges_sw", "l": l_ref, "anchor": anchor,
                        "detail": f"inductor {l_ref}.{pn} is dangling — the SW→L→rail node "
                                  f"is not connected ({a.get('topology', '?')} stage)",
                    })
            if not a.get("bridge"):
                continue                              # cut-SW inline draw: no top-bridge check
            # rail end must land on a POWER pin (VIN boost / VOUT buck)
            rail_pin = a.get("rail_pin")
            if rail_pin is not None:
                rname = cat.pin_name(_lib_id(parts[anchor]), rail_pin)
                try:
                    rtype = cat.pin_type(_lib_id(parts[anchor]), rail_pin)
                except Exception:
                    rtype = None
                if pin_role(rname, rtype) == "sense":
                    viols.append({
                        "rule": "inductor_bridges_sw", "l": l_ref, "anchor": anchor,
                        "detail": f"inductor {l_ref} rail end on {anchor}.{rail_pin} "
                                  f"('{rname}') — a sense pin, not a power rail",
                    })
            # the inductor must sit ABOVE the IC body (a top bridge), not inline beside it
            pose = geom.part_poses.get(l_ref)
            ly = pose[0][1] if pose else parts[l_ref].at_mm[1]
            body_top = body_world_bbox(parts[anchor], _lib_id(parts[anchor]), cat)[1]
            if ly >= body_top:
                viols.append({
                    "rule": "inductor_bridges_sw", "l": l_ref, "anchor": anchor,
                    "detail": f"inductor {l_ref} at y={ly:.1f} is not drawn as a TOP bridge "
                              f"(IC body top y={body_top:.1f}) — switch node not bridged over",
                })
    return viols


# --- RULE 4: an indicator diode must not be drawn REVERSE-BIASED for its topology -------
_ANODE_NAMES = {"A", "ANODE", "+"}
_CATHODE_NAMES = {"K", "C", "CATHODE", "-"}


def check_reversed_indicator_diode(plan, parts, cat):
    """An LED/diode in a RAIL-anode indicator chain (rail → LED → R → IC sink pin) must have its
    ANODE on the rail (higher-potential) side — the IC pin sinks current FROM the rail THROUGH the
    diode to light it. If the rail pad is the CATHODE the diode is drawn reverse-biased and would
    never conduct: a real defect the geometric lex + netlist gate are blind to (the netlist gate
    compares against the same wrong spec, so it passes). This is the gate that catches the D4/D6
    extractor pin-swap (rail pad = cathode) BEFORE it ships.

    Reads the catalog A/K pin NAMES — never infers polarity from the pad number (the bug was
    exactly a pad-number swap). ``rail_is_anode`` is computed in analyze() from those names;
    re-derive here from the rail pad name as the authoritative check so the rule is independent
    of the recogniser's bookkeeping."""
    viols = []
    for anchor, aps in plan.items():
        for a in aps:
            if a.get("kind") != "indicator" or a.get("variant") != "rail_anode":
                continue
            led = a.get("led")
            rail_pin = a.get("led_rail_pin")
            if led is None or rail_pin is None or led not in parts:
                continue
            lid = _lib_id(parts[led])
            try:
                name = (cat.pin_name(lid, rail_pin) or "").upper()
            except Exception:
                name = ""
            # rail pad is the cathode -> reverse-biased for a rail-anode topology
            if name in _CATHODE_NAMES:
                viols.append({
                    "rule": "reversed_indicator_diode", "led": led, "anchor": anchor,
                    "rail_pin": rail_pin, "rail_pin_name": name, "rail": a.get("rail"),
                    "detail": f"indicator {led} rail pad pin{rail_pin} is the CATHODE "
                              f"('{name}') on rail '{a.get('rail')}' — drawn reverse-biased "
                              f"(anode must be on the rail for a rail-anode indicator)",
                })
    return viols


# --- RULE 5: a recognised part must be PLACED, not left floating at its board position ----
def check_floating_unplaced_part(unhandled, parts, cat):
    """A part the recogniser doesn't handle keeps its SPEC (PCB) position instead of being
    laid out by a motif — it floats wherever it sat on the board, usually overlapping the
    synthesized cluster (u3's status LEDs + series-R + bootstrap cap). This rule tracks every
    such part so recogniser COVERAGE is ratcheted: the count may only shrink as recognisers
    are added. The geometric lex catches the SYMPTOM (wire_through_body, body_overlap…); this
    catches the CAUSE. (DNP placeholder connectors with no in-cluster net still count — a real
    build either places or explicitly drops them.)"""
    return [{"rule": "floating_unplaced_part", "ref": ref,
             "detail": f"{ref} unplaced ({reason}) — kept its board position, not laid out"}
            for ref, reason in (unhandled or ())]


# --- RULE 6: an appendage's connection leg must not run through a SIBLING's body --------
def _appendage_part_refs(a):
    """Every PART ref an appendage dict owns (the bodies it draws). Covers each motif's
    bookkeeping keys (decap/pull = ``ref``; indicator = ``r``/``led``; divider = ``rtop``/
    ``rbot``; bridge = ``ref``; buck = ``l`` + its out_caps)."""
    refs = set()
    for k in ("ref", "r", "led", "rtop", "rbot", "cap", "l"):
        v = a.get(k)
        if isinstance(v, str):
            refs.add(v)
    for v in (a.get("out_caps") or []):
        refs.add(v)
    for v in (a.get("caps") or []):                 # decap_band's internal-rail bypass stack
        refs.add(v)
    return refs


def _appendage_pins(a):
    """The IC pin(s) an appendage hangs off (a bridge / divider can carry two)."""
    pins = []
    for k in ("pin", "pin_a", "pin_b"):
        v = a.get(k)
        if v is not None:
            pins.append(str(v))
    return pins


def _seg_crosses_box(a, b, box, *, margin=0.30):
    """True if segment a-b passes through the INTERIOR of axis-aligned ``box`` (inflated by
    ``margin`` to ignore a leg that merely grazes a body edge). Clips the segment to the box's
    x/y slabs (Liang-Barsky); an empty clip span = no interior crossing."""
    x0, y0, x1, y1 = box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-9:
            if q < 0:
                return False                      # parallel and outside this slab
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    # A clip span with positive length that isn't just the shared endpoints = interior pass.
    return (t1 - t0) > 1e-6


def _ap_nets(a):
    """Every net an appendage dict carries on its pins (for the same-net leg exemption)."""
    return {a.get(k) for k in ("net", "io", "rail", "drive_net", "mid", "top_net",
                               "sw_net", "rail_net", "btst_net", "net_a", "net_b") if a.get(k)}


def check_leg_through_sibling_body(plan, geom, parts, cat):
    """A placement (not routing) wire from an IC pin to its OWN appendage that crosses ANOTHER
    appendage's BODY — the precise signature of the u3 saturated-edge staircase cram (an
    outer-lane appendage's connection leg runs at its pin-Y straight through an inner-lane
    sibling's body). The generic geometric measure logs this only as the undifferentiated
    ``wire_through_body``; promoting it to a first-class oracle rule makes the Slice-3 fan's win
    (driving u3's count down) gate-visible and prevents a silent regression.

    Build-INDEPENDENT: it measures any emitted geometry against the recogniser plan, so it is
    safe to add before the fan is wired. For each appendage we take its connection LEG wires
    (those touching its IC pin tip) and its NET wires, and test them against every SIBLING
    appendage's body bbox on the same anchor (an appendage never flags its own body)."""
    viols = []
    for anchor, aps in plan.items():
        if anchor not in parts:
            continue
        lid = _lib_id(parts[anchor])
        # per-appendage: its own part refs + the IC pin tips it connects to
        info = []
        for a in aps:
            refs = _appendage_part_refs(a)
            tips = []
            for pn in _appendage_pins(a):
                try:
                    tips.append(_snap_pt_local(pin_world_position(parts[anchor], pn, cat)))
                except Exception:
                    pass
            info.append((a, refs, tips))
        # sibling bodies, keyed by the appendage index that owns them
        bodies = []
        for idx, (a, refs, _tips) in enumerate(info):
            for r in refs:
                if r not in parts:
                    continue
                try:
                    bodies.append((idx, r, body_world_bbox(parts[r], _lib_id(parts[r]), cat)))
                except Exception:
                    pass
        for idx, (a, refs, tips) in enumerate(info):
            if not tips:
                continue
            # this appendage's LEG wires = wires with an endpoint AT one of its IC pin tips
            legs = [w for w in geom.wires
                    if any(_near(w.a, T) or _near(w.b, T) for T in tips)]
            reported = set()
            for w in legs:
                wnet = getattr(w, "net", None)
                for bidx, r, box in bodies:
                    if bidx == idx or r in reported:   # never flag the appendage's own body
                        continue
                    # SAME-NET sibling body = a legitimate connection, not a cram. A pin shared by
                    # two appendages (u3 PG: pull-up R9 + indicator D5) makes one's drive wire look
                    # like the other's leg; if that wire's net is one the through-body's appendage
                    # carries, the wire is wiring TO it, not crossing it. Only FOREIGN legs cram.
                    if wnet is not None and wnet in _ap_nets(info[bidx][0]):
                        continue
                    if _seg_crosses_box(w.a, w.b, box):
                        reported.add(r)
                        viols.append({
                            "rule": "leg_through_sibling_body", "anchor": anchor,
                            "appendage": a.get("kind"), "appendage_refs": sorted(refs),
                            "through": r, "net": getattr(w, "net", None),
                            "detail": f"{a.get('kind')} leg ({getattr(w, 'net', '?')}) on "
                                      f"{anchor}.{','.join(_appendage_pins(a))} runs through "
                                      f"sibling body {r}",
                        })
    return viols


def _snap_pt_local(p):
    from motifs import _snap_pt
    return _snap_pt(p)


# --- aggregate report --------------------------------------------------------------
_RULES_PLAN = [check_decap_on_sense_pin, check_reversed_indicator_diode]
_RULES_GEOM = [check_doubled_wires]
_RULES_FULL = [check_inductor_bridge, check_leg_through_sibling_body]


def semantic_check(plan, geom, parts, cat, *, unhandled=()):
    """Run all semantic rules; return ``{rule: [violations]}`` + a flat list. The
    convention oracle's verdict, separate from the geometric lex. ``unhandled`` is
    ``analyze``'s list of (ref, reason) for parts no recogniser claimed."""
    out = []
    for rule in _RULES_PLAN:
        out += rule(plan, parts, cat)
    for rule in _RULES_GEOM:
        out += rule(geom)
    for rule in _RULES_FULL:
        out += rule(plan, geom, parts, cat)
    out += check_floating_unplaced_part(unhandled, parts, cat)
    by_rule = {}
    for v in out:
        by_rule.setdefault(v["rule"], []).append(v)
    return {"violations": out, "by_rule": by_rule, "n": len(out)}
