"""VALIDATE-AT-SCALE: run the motif recogniser (auto.analyze + auto_build) on REAL
solar_charger clusters it was never shaped around. INVESTIGATION ONLY — measures gaps,
modifies no product/recogniser code.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py <cluster> [label]

Source of truth: solar_charger/extracted_with_purposes.json (115 parts, 132 nets, full
(ref,pin) net membership) + cluster_assignments.json (net-affinity cluster ids). A sub-spec
is built by taking a cluster's parts and the nets RESTRICTED to those parts (external nets
become 1-node stubs → exit ports, which is the right modelling for a sub-circuit cut out of
a bigger board). Project-local IC symbols (BQ25622, TPS25810, MAX38641, TPS61235) live in
solar_charger/ul_*/KiCADv6/*.kicad_sym; we preload their blocks into _lib_symbols so the
catalog resolves their pins.
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# This worktree's OWN solar_charger (was a hardcoded main-worktree path, which desynced
# whenever the two checkouts' cluster_assignments diverged — e.g. the D4→cluster_u5 fix lived
# only on this branch). Resolve relative to the file so the floors read the data committed HERE.
SOLAR = Path(__file__).resolve().parents[2] / "solar_charger"
EXTRACTED = SOLAR / "extracted_with_purposes.json"
CLUSTERS = SOLAR / "cluster_assignments.json"

from kicad_mcp.authoring.symbol_lib import _matching_close, parse_pins_from_symbol_block
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for, _lib_id
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch.geometry import pin_world_position

from harness import measure, electrical
from motifs import snap_parts_to_grid, destack_pwr_flags
from auto import auto_build, auto_build_best, analyze

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

# project-local IC symbol files (lib_id -> (.kicad_sym path, symbol-name-in-file)).
_CUSTOM = {
    "BQ25622RYKR:BQ25622RYKR": ("ul_BQ25622RYKR/KiCADv6/2025-05-18_23-55-37.kicad_sym", "BQ25622RYKR"),
    "TPS25810RVCR:TPS25810RVCR": ("ul_TPS25810RVCR/KiCADv6/2025-05-18_23-07-59.kicad_sym", "TPS25810RVCR"),
    "TPS61235PRWLR:TPS61235PRWLR": ("ul_TPS61235PRWLR/KiCADv6/2025-05-18_22-56-04.kicad_sym", "TPS61235PRWLR"),
    "MAX38641AELT-:MAX38641AELT+": ("ul_MAX38641AELT-/KiCADv6/2025-05-18_23-59-48.kicad_sym", "MAX38641AELT+"),
}


def _extract_block(sym_file: Path, sym_name: str, lib_id: str) -> str:
    text = sym_file.read_text()
    m = re.search(r'(?m)^(\s*)\(symbol\s+"' + re.escape(sym_name) + r'"', text)
    if not m:
        raise RuntimeError(f"symbol {sym_name!r} not found in {sym_file}")
    open_idx = text.index("(", m.start())
    end = _matching_close(text, open_idx)
    block = text[m.start():end + 1]
    return re.sub(r'\(symbol\s+"' + re.escape(sym_name) + r'"',
                  f'(symbol "{lib_id}"', block, count=1)


def _preloaded_for(lib_ids) -> dict:
    out = {}
    for lid in lib_ids:
        if lid in _CUSTOM:
            rel, name = _CUSTOM[lid]
            out[lid] = _extract_block(SOLAR / rel, name, lid)
    return out


def _which_sheet(cluster: str) -> str:
    ca = json.loads(CLUSTERS.read_text())["sheets"]
    for sh, mp in ca.items():
        if cluster in mp.values():
            return sh
    raise SystemExit(f"cluster {cluster!r} not found in any sheet")


def reconcile_split_pin_nets(spec):
    """Repair the extraction artifact where an IC SIGNAL pin sits on an isolated auto-named
    net (``Net-(<ref>-Pad<n>)`` with only that pin) while its REAL net — named
    ``<ICprefix>_<pinfunction>`` by the schematic — carries the rest of the network.

    The BQ status pins are the case: U3.STAT is on ``Net-(U3-Pad10)`` but the R7 pull-up +
    R30/D6 status indicator live on ``BQ25622_STAT`` (which has NO U3 pin); likewise
    U3.CE / ``BQ25622_CE`` (R8 pull-down). On the real board these are ONE net — the extractor
    split the pin's wire from the label. Merge each isolated pin net into its matching named
    net so the recognisers see the true connectivity (this is the u3-floaters root cause,
    diagnosed in ``design/greenfield/u3_floaters/U3_FLOATERS.md``).

    Match (conservative): an anchor IC's pin whose net is a single-node ``Net-(<ref>-Pad<n>)``
    AND a named net ``<P>_<pinname>`` exists whose prefix ``<P>`` the IC's symbol starts with.
    A pin with no matching named net (a genuine exit port like INT/SDA) is left untouched.
    Returns ``(spec, merges)`` where ``merges`` is ``[(isolated_net, target_net), ...]``."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    by_name = {n["name"]: n for n in spec["nets"]}
    pin_net = {(r, str(p)): n["name"] for n in spec["nets"] for r, p in n["nodes"]}
    named = list(by_name)
    merges = []
    for p in spec["parts"]:
        ref, lid = p["ref"], p["symbol"]
        try:
            pins = cat.pin_numbers(lid)
        except Exception:
            continue
        if len(pins) < 3:                                  # anchors (multi-pin ICs) only
            continue
        base = lid.split(":")[-1].upper()                  # e.g. BQ25622RYKR
        for pn in pins:
            net = pin_net.get((ref, str(pn)))
            nd = by_name.get(net) if net else None
            if not (nd and re.fullmatch(rf"Net-\({re.escape(ref)}-Pad\d+\)", net)
                    and len(nd["nodes"]) == 1):
                continue                                   # not an isolated pin stub
            try:
                pinname = cat.pin_name(lid, pn).upper()
            except Exception:
                continue
            for cand in named:                             # a named net <P>_<pinname>
                cu = cand.upper()
                if cand != net and cu.endswith("_" + pinname) \
                        and base.startswith(cu[: len(cu) - len(pinname) - 1]):
                    merges.append((net, cand, [ref, str(pn)]))
                    break
    iso = {m[0] for m in merges}
    for _iso, target, node in merges:
        by_name[target]["nodes"].append(node)
    spec["nets"] = [n for n in spec["nets"] if n["name"] not in iso]
    return spec, [(m[0], m[1]) for m in merges]


# Switch-node names — kept in sync with auto._SW_NAMES / _BOOT_NAMES (the recogniser).
_SW_PIN_NAMES = {"SW", "LX", "PH", "SWITCH", "SWN", "LXN", "BOOST_SW"}
_BOOT_PIN_NAMES = {"BTST", "BOOT", "BST", "BOOTSTRAP", "CBOOT", "VBOOT"}


def reconcile_switch_node_nets(spec):
    """Repair the extraction artifact where a switching IC's SW/LX/PH pin sits on an isolated
    single-node ``Net-(<ref>-Pad<n>)`` while the REAL switch node — the inductor's switch-side
    pad + the bootstrap cap's low pad — carries an auto-named net (e.g. ``Net-(C4-Pad1)``).

    On the real board the SW pin, the inductor's switch pad, and the bootstrap-cap bottom are
    ONE node (the buck/boost switch node); the extractor split the IC pin's wire from the
    inductor/cap net, leaving the SW pin a single-node stub. This is the same class of split as
    the STAT/CE case (``reconcile_split_pin_nets``), but the target is auto-named, not
    ``<P>_<pinfunc>``, so that matcher can't catch it. Here we find the switch node by its
    canonical signature — a net carrying BOTH a ``Device:L`` pad AND a ``Device:C`` pad whose
    OTHER pad lands on an IC pin named BTST/BOOT (the bootstrap cap) — and merge each isolated
    SW-named IC pin net into it.

    Concrete case (u3 BQ25622): U3.16 (SW) is on ``Net-(U3-Pad16)`` alone; L1.2 + C4.1 are on
    ``Net-(C4-Pad1)`` (C4.2→U3.1 BTST). Merge ``Net-(U3-Pad16)`` → ``Net-(C4-Pad1)`` so the buck
    recogniser sees SW→L→SYS whole and the SW pin binds the inductor's labelled stub.
    Returns ``(spec, merges)`` where ``merges`` is ``[(isolated_net, target_net), ...]``."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    by_name = {n["name"]: n for n in spec["nets"]}
    pin_net = {(r, str(p)): n["name"] for n in spec["nets"] for r, p in n["nodes"]}
    lib_of = {p["ref"]: p["symbol"] for p in spec["parts"]}

    def _pin_name(ref, pn):
        try:
            return cat.pin_name(lib_of[ref], str(pn)).upper().strip()
        except Exception:
            return ""

    # The switch node: a net with an inductor pad AND a bootstrap-cap pad (cap whose other pad is
    # on a BTST-named IC pin). Map net -> True for the switch node(s).
    switch_nets = set()
    for nd in spec["nets"]:
        members = [(r, str(p)) for r, p in nd["nodes"]]
        has_l = any(lib_of.get(r) == "Device:L" for r, _ in members)
        if not has_l:
            continue
        boot = False
        for r, p in members:                                  # a cap on this net...
            if not lib_of.get(r, "").endswith(":C"):
                continue
            for op in (q for rr, q in pin_net if rr == r):     # ...whose OTHER pad is on BTST
                onet = pin_net.get((r, op))
                if onet == nd["name"]:
                    continue
                for rr, pp in (by_name.get(onet, {}).get("nodes", []) if onet else []):
                    if str(rr) != r and _pin_name(rr, pp) in _BOOT_PIN_NAMES:
                        boot = True
        if boot:
            switch_nets.add(nd["name"])

    merges = []
    for p in spec["parts"]:
        ref, lid = p["ref"], p["symbol"]
        try:
            pins = cat.pin_numbers(lid)
        except Exception:
            continue
        if len(pins) < 3:                                     # anchor ICs only
            continue
        for pn in pins:
            net = pin_net.get((ref, str(pn)))
            nd = by_name.get(net) if net else None
            if not (nd and re.fullmatch(rf"Net-\({re.escape(ref)}-Pad\d+\)", net)
                    and len(nd["nodes"]) == 1 and _pin_name(ref, pn) in _SW_PIN_NAMES):
                continue                                      # not an isolated SW pin stub
            # exactly one switch node → unambiguous merge target
            if len(switch_nets) == 1:
                target = next(iter(switch_nets))
                if target != net:
                    merges.append((net, target, [ref, str(pn)]))

    iso = {m[0] for m in merges}
    for _iso, target, node in merges:
        by_name[target]["nodes"].append(node)
    spec["nets"] = [n for n in spec["nets"] if n["name"] not in iso]
    # Rename the merged switch node to the short canonical "SW". The auto name (e.g.
    # ``Net-(C4-Pad1)``, 13 chars) is wider than the SW pin → inductor gap, so its label can't sit
    # on the switch-side stub without grazing the inductor body + adjacent pin texts (the u3
    # sw_stub clutter: 1 label_in_body + 3 label_over_pin, all that ONE label). "SW" fits the gap.
    # Netlist-safe: the gate compares pin-set PARTITIONS, not net names. Only the merged switch
    # node renames, and only when "SW" is free (it always is on an isolated-SW-stub cut).
    if merges and "SW" not in by_name:
        tgt = merges[0][1]
        for n in spec["nets"]:
            if n["name"] == tgt:
                n["name"] = "SW"
        merges = [(i, ("SW" if t == tgt else t), node) for i, t, node in merges]
    return spec, [(m[0], m[1]) for m in merges]


# Ground pin names — kept in sync with auto._GND_NAMES (the recogniser).
_GND_PIN_NAMES = {"GND", "GNDA", "AGND", "DGND", "VSS", "VSSA", "PGND"}


def reconcile_ground_pin_nets(spec):
    """Repair the artifact where an IC GROUND pin (name GND/VSS/AGND/PGND/…) sits on an isolated
    single-node ``Net-(<ref>-Pad<n>)`` instead of the GND rail — the extractor split the pin's
    wire from GND, leaving the pin a floating stub the gnd recogniser can't glyph (it keys off
    ``_is_gnd(net)``, and the stub net is not a GND name). Merge each such isolated ground-pin
    stub into the cluster's GND net so the pin gets its GND symbol. u3: ``Net-(U3-Pad15)`` (U3.15
    GND) → ``GND``. Conservative — only fires on a single-node stub whose pin NAME is a ground
    name; an IC GND pin already on the GND rail is untouched.
    Returns ``(spec, merges)`` with ``merges`` = ``[(isolated_net, target_net), ...]``."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    by_name = {n["name"]: n for n in spec["nets"]}
    pin_net = {(r, str(p)): n["name"] for n in spec["nets"] for r, p in n["nodes"]}
    gnd_name = next((nm for nm in by_name if nm.upper() in _GND_PIN_NAMES), None)
    if gnd_name is None:                                   # no GND rail in this cut → nothing to do
        return spec, []
    merges = []
    for p in spec["parts"]:
        ref, lid = p["ref"], p["symbol"]
        try:
            pins = cat.pin_numbers(lid)
        except Exception:
            continue
        if len(pins) < 3:                                 # anchor ICs only
            continue
        for pn in pins:
            net = pin_net.get((ref, str(pn)))
            nd = by_name.get(net) if net else None
            if not (nd and re.fullmatch(rf"Net-\({re.escape(ref)}-Pad\d+\)", net)
                    and len(nd["nodes"]) == 1):
                continue                                  # not an isolated pin stub
            try:
                nm = cat.pin_name(lid, pn).upper().strip()
            except Exception:
                continue
            if nm in _GND_PIN_NAMES and net != gnd_name:
                merges.append((net, gnd_name, [ref, str(pn)]))
    iso = {m[0] for m in merges}
    for _iso, target, node in merges:
        by_name[target]["nodes"].append(node)
    spec["nets"] = [n for n in spec["nets"] if n["name"] not in iso]
    return spec, [(m[0], m[1]) for m in merges]


def reconcile_decap_purpose_nets(spec):
    """Repair the artifact where a bypass cap is split from the IC pin it decouples: the cap sits
    on its own auto-named net (+ GND) while the IC pin is an isolated single-node stub. The
    extraction's PURPOSE annotation names the binding — e.g. *'10µF decoupling cap on U3's PMID
    voltage'*. Parse ``(ic_ref, pin_function)`` from each ``Device:C`` purpose; if that IC pin is
    itself an isolated stub AND the cap's non-GND net is an orphan (no anchor pin on it), merge the
    cap net into the IC pin's net so the decap recogniser anchors the cap on that pin.

    u3: C2 (10µF) + C3 (0.1µF) carry purpose *"... on U3's PMID voltage"* and share the orphan net
    ``Net-(C2-Pad1)``; U3.17 (PMID) is the isolated stub ``Net-(U3-Pad17)`` → merge so PMID = {U3.17,
    C2.1, C3.1}. Conservative — fires only when BOTH the pin and the cap net are split stubs, so an
    already-connected decap (C5/C6/C7/C8 here) is never touched, and the purpose must name the IC
    by ref + an existing pin function. (Pairs with the C2/C3 → cluster_u3 reassignment in
    ``cluster_assignments.json``; the cut otherwise wouldn't include them.)
    Returns ``(spec, merges)`` with ``merges`` = ``[(cap_orphan_net, ic_pin_net), ...]``."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    by_name = {n["name"]: n for n in spec["nets"]}
    pin_net = {(r, str(p)): n["name"] for n in spec["nets"] for r, p in n["nodes"]}
    lib_of = {p["ref"]: p["symbol"] for p in spec["parts"]}

    def _is_gnd(nm):
        return nm is not None and nm.upper() in _GND_PIN_NAMES

    def _pin_by_name(lid, want):
        try:
            for pn in cat.pin_numbers(lid):
                if cat.pin_name(lid, pn).upper().strip() == want:
                    return str(pn)
        except Exception:
            pass
        return None

    def _has_anchor(net):
        return any(r in lib_of and (lambda lid: _safe_npins(lid) >= 3)(lib_of[r])
                   for r, _ in by_name.get(net, {}).get("nodes", []))

    def _safe_npins(lid):
        try:
            return len(cat.pin_numbers(lid))
        except Exception:
            return 0

    targets = {}                                          # cap_orphan_net -> ic_pin_net
    for p in spec["parts"]:
        if not p["symbol"].endswith(":C"):
            continue
        m = re.search(r"\b(U\d+|[A-Z]{1,4}\d+)'s\s+([A-Z][A-Z0-9_]+)\b", p.get("purpose", ""))
        if not m:
            continue
        ic_ref, pinfn = m.group(1), m.group(2)
        if ic_ref not in lib_of:
            continue
        pin = _pin_by_name(lib_of[ic_ref], pinfn)
        if pin is None:
            continue
        pin_net_name = pin_net.get((ic_ref, str(pin)))
        nd_pin = by_name.get(pin_net_name) if pin_net_name else None
        if not (nd_pin and re.fullmatch(rf"Net-\({re.escape(ic_ref)}-Pad\d+\)", pin_net_name)
                and len(nd_pin["nodes"]) == 1):
            continue                                      # the IC pin must itself be a split stub
        # the cap's non-GND pad net — must be an orphan (no anchor pin on it)
        cnet = next((pin_net.get((p["ref"], str(q)))
                     for q in cat.pin_numbers(p["symbol"])
                     if not _is_gnd(pin_net.get((p["ref"], str(q))))), None)
        if cnet is None or cnet == pin_net_name or _has_anchor(cnet):
            continue
        targets[cnet] = pin_net_name

    for cnet, pnet in targets.items():
        by_name[pnet]["nodes"].extend(by_name[cnet]["nodes"])
    drop = set(targets)
    spec["nets"] = [n for n in spec["nets"] if n["name"] not in drop]
    return spec, list(targets.items())


# --- D4 polarity bug: the extractor SWAPS pin->net for parts at rot 90/270 -----------
# The extraction (extracted_with_purposes.json) carries a rotation-direction (CW vs CCW)
# sign error: for a part placed at rot 90 or 270 it assigns each pin to the WRONG pin's
# net. On a symmetric 2-pin passive (R/C) this is invisible — both pins are interchangeable.
# On a POLARISED 2-pin part (Device:LED / Device:D*) it draws the diode REVERSE-BIASED.
# Corpus evidence (charger_and_usb_pd sheet, +3V0 rail indicators, Device:LED pin1=K/pin2=A):
#   D4 (rot 90 ) extraction: pin1(K)->+3V0, pin2(A)->Net   REAL board: pin2(A)->+3V0  => SWAPPED
#   D5 (rot 180) extraction: pin2(A)->+3V0, pin1(K)->Net   REAL board: pin2(A)->+3V0  => OK
#   D6 (rot 270) extraction: pin1(K)->+3V0, pin2(A)->Net   REAL board: pin2(A)->+3V0  => SWAPPED
# 180 deg is identical CW or CCW, so only 90/270 are corrupted — exactly the diagnosis.
#
# We correct it in the SPEC LAYER (surgical, idempotent, no corpus regen). The ROBUST method
# RE-DERIVES each polarised part's pin->net from the REAL .kicad_sch by tracing: compute the
# part's pin world positions with the catalog (correct rotation), find the net at each pin
# position by walking the real schematic's wires/labels/power-symbols, and if the extracted
# spec's pin->net disagrees, swap to match the real board. The trace VALIDATES the simpler
# rot-90/270 swap rule (verified D4/D5/D6 above); the trace is authoritative.

_POLAR_LIBS = ("Device:LED",)          # 2-pin polarised parts the extractor can reverse
_POLAR_PREFIX = ("Device:D",)          # Device:D, Device:D_Schottky, Device:D_Zener, ...


def _is_polarised_2pin(lib_id: str) -> bool:
    return lib_id in _POLAR_LIBS or lib_id.startswith(_POLAR_PREFIX)


def _parse_real_sch(text: str):
    """Parse the real .kicad_sch into (wires, labels, powers) for net tracing.
    wires: [((x1,y1),(x2,y2))]; labels: [(name,(x,y))]; powers: [(value,(x,y))]."""
    wires = []
    for m in re.finditer(
        r'\(wire\s*\(pts\s*\(xy\s+([-\d.]+)\s+([-\d.]+)\)\s*\(xy\s+([-\d.]+)\s+([-\d.]+)\)',
        text):
        x1, y1, x2, y2 = map(float, m.groups())
        wires.append(((x1, y1), (x2, y2)))
    labels = []
    for m in re.finditer(
        r'\((?:global_label|hierarchical_label|label)\s+"([^"]+)"[^()]*?\(at\s+([-\d.]+)\s+([-\d.]+)',
        text):
        labels.append((m.group(1), (float(m.group(2)), float(m.group(3)))))
    powers = []
    for sm in re.finditer(r'\(symbol\b', text):
        seg = text[sm.start():sm.start() + 400]
        lm = re.search(r'\(lib_id\s+"power:([^"]+)"\)', seg)
        am = re.search(r'\(at\s+([-\d.]+)\s+([-\d.]+)', seg)
        if lm and am:
            powers.append((lm.group(1), (float(am.group(1)), float(am.group(2)))))
    return wires, labels, powers


def _net_names_at(pt, wires, labels, powers, tol=0.30):
    """Union-find walk from ``pt`` over collinear-connected wires; return the set of label /
    power-symbol names touching ANY point of the connected wire net. Empty if the pin tip sits
    on an auto-named net (a wire with no label/glyph) — that's the MID node of an indicator and
    is fine; the rail pin is what anchors the swap decision."""
    def near(a, b):
        return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol
    seen = {(round(pt[0], 2), round(pt[1], 2))}
    frontier = [pt]
    while frontier:
        cur = frontier.pop()
        for a, b in wires:
            for end, other in ((a, b), (b, a)):
                if near(cur, end):
                    key = (round(other[0], 2), round(other[1], 2))
                    if key not in seen:
                        seen.add(key)
                        frontier.append(other)
    coords = list(seen)
    names = set()
    for name, lp in labels:
        if any(abs(lp[0] - c[0]) <= tol and abs(lp[1] - c[1]) <= tol for c in coords):
            names.add(name)
    for val, pp in powers:
        if any(abs(pp[0] - c[0]) <= tol and abs(pp[1] - c[1]) <= tol for c in coords):
            names.add(val)
    return names


def correct_polarised_pin_nets(spec, sheet: str):
    """Repair the extractor's rot-90/270 pin->net SWAP for POLARISED 2-pin parts (LEDs/diodes)
    in this cut, by tracing the REAL .kicad_sch. For each LED/diode, compute its pin world
    positions with the catalog (correct rotation), trace the real net touching each pin, and if
    the extracted spec's pin->net assignment is REVERSED relative to the real board, swap the two
    pins' net membership. Data-only, idempotent: a second pass finds the spec already matches the
    real board and does nothing. Returns ``(spec, fixes)`` with ``fixes`` = [(ref, rot, reason)].

    Only swaps when the trace gives an UNAMBIGUOUS disagreement (exactly one pin traces to a
    named/power net and the spec has that net on the OTHER pin). A part whose real net can't be
    traced (no label/glyph reaches either pin) is left untouched — never guess."""
    sch_path = SOLAR / f"{sheet}.kicad_sch"
    if not sch_path.exists():
        return spec, []
    wires, labels, powers = _parse_real_sch(sch_path.read_text())
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    by_part = {p["ref"]: p for p in spec["parts"]}
    # net membership index: (ref, padstr) -> net name
    pin_net = {}
    net_by_name = {n["name"]: n for n in spec["nets"]}
    for n in spec["nets"]:
        for r, p in n["nodes"]:
            pin_net[(r, str(p))] = n["name"]

    fixes = []
    for p in spec["parts"]:
        lid = p["symbol"]
        if not _is_polarised_2pin(lid):
            continue
        try:
            pins = cat.pin_numbers(lid)
        except Exception:
            continue
        if len(pins) != 2:
            continue
        ref = p["ref"]
        # build a placement view the geometry helper understands
        circ = parse_spec({"parts": [p], "nets": []}, strict=False)
        part_obj = circ.parts[0]
        real = {}                       # padstr -> set(real net names traced)
        for pn in pins:
            try:
                wp = pin_world_position(part_obj, pn, cat)
            except Exception:
                wp = None
            real[str(pn)] = _net_names_at(wp, wires, labels, powers) if wp else set()
        # decide whether the spec is reversed: find a pad whose real-traced name matches the
        # spec net on the OTHER pad (a clean cross-over) AND the spec name on THIS pad doesn't
        # appear in this pad's real trace.
        a, b = str(pins[0]), str(pins[1])
        net_a, net_b = pin_net.get((ref, a)), pin_net.get((ref, b))
        if net_a is None or net_b is None:
            continue
        reversed_ = False
        # spec net on pad a is actually the real net at pad b (and vice-versa where traceable)
        if (net_a in real[b] and net_a not in real[a]) or \
           (net_b in real[a] and net_b not in real[b]):
            reversed_ = True
        if not reversed_:
            continue
        # swap pad a <-> pad b net membership: in net_a's node list, change (ref,a)->(ref,b);
        # in net_b's node list, change (ref,b)->(ref,a).
        def _swap_node(net_name, old_pad, new_pad):
            for nd in net_by_name[net_name]["nodes"]:
                if nd[0] == ref and str(nd[1]) == old_pad:
                    nd[1] = new_pad
                    return
        _swap_node(net_a, a, b)
        _swap_node(net_b, b, a)
        pin_net[(ref, a)], pin_net[(ref, b)] = net_b, net_a
        rot = by_part[ref].get("rotation_deg", 0.0)
        an_pad = next((pn for pn in pins if cat.pin_name(lid, pn).upper() in ("A", "ANODE")), None)
        fixes.append((ref, rot,
                      f"{lid} pin{a}<->pin{b} swapped to match real board "
                      f"(anode pad={an_pad} now on {pin_net.get((ref, an_pad)) if an_pad else '?'})"))
    return spec, fixes


def build_subspec(cluster: str, *, reconcile=True, fix_polarity=True):
    """Cut a self-contained spec dict for one cluster from the solar_charger corpus.

    ``reconcile`` runs ``reconcile_split_pin_nets`` to repair the BQ STAT/CE split-pin
    extraction artifact — the u3-floaters root cause. It touches ONLY u3 (merges
    Net-(U3-Pad10)→BQ25622_STAT, Net-(U3-Pad14)→BQ25622_CE); u2/u4/u5 have no matching named
    net and are unchanged. Verified to make R7/R8 genuine pulls + D5/D6/R30 a real STAT
    indicator (floater 8→6, recognised motifs pullup 3→5 / indicator 1→2).

    DEFAULT ON (barrier landed 2026-06-21): the merge is correct data. It became safe to
    enable once the IO-label spurious-label SUPPRESSION (E-B1a/B1b) + the E-A2 far-end label
    relocation landed on this branch — they keep the new pull/indicator labels off the pins so
    the old clutter regression (u3 label_in_body 2→4 / label_over_pin 6→8) does NOT occur:
    reconciled u3 measures clutter {1,3,4} (value_overlap 5→4) and oracle floating 8→6 (R7/R8
    become placed pulls, D5/D6/R30 a real STAT indicator). u2/u4/u5 are unchanged (no matching
    named net). NOTE u3 is the data-blocked cluster and stays netlist-broken either way (raw
    cut: shorts=1/unconnected=9; reconciled: shorts=2/unconnected=7 — fewer unconnected, the
    SAME 7 wire-defect lethals, +1 short from the saturated-edge merged STAT net). The residual
    break needs upstream data repair + more recognisers, NOT reconcile. Pass ``reconcile=False``
    (CLI ``--no-reconcile``) to compare the raw split-net cut."""
    ca = json.loads(CLUSTERS.read_text())["sheets"]
    ex = json.loads(EXTRACTED.read_text())["sheets"]
    sheet = _which_sheet(cluster)
    refs = {r for r, cl in ca[sheet].items() if cl == cluster}
    parts_src = {p["ref"]: p for p in ex[sheet]["parts"] if p["ref"] in refs}

    # nets restricted to the cluster's parts. A node on an external part is DROPPED — the
    # net survives as long as >=1 in-cluster node remains. A net reduced to a single
    # in-cluster (ref,pin) is kept (becomes an exit port / rail). Pure-external nets vanish.
    nets_out = []
    for n in ex[sheet]["nets"]:
        kept = [[r, p] for r, p in n["nodes"] if r in refs]
        if kept:
            nets_out.append({"name": n["name"], "nodes": kept})

    parts_spec = []
    for r in sorted(parts_src):
        p = parts_src[r]
        parts_spec.append({
            "ref": r, "value": p["value"], "symbol": p["lib_id"],
            "footprint": p.get("footprint", ""), "subsystem": cluster, "sheet": "main",
            "at_mm": p["at_mm"], "rotation_deg": p.get("rotation_deg", 0.0),
            "purpose": p.get("purpose", ""),
        })

    lib_ids = {p["symbol"] for p in parts_spec}
    spec = {
        "_comment": f"solar_charger cluster {cluster} ({sheet}) cut into a self-contained sub-spec",
        "_lib_symbols": _preloaded_for(lib_ids),
        "parts": parts_spec,
        "nets": nets_out,
    }
    if reconcile:   # repair the BQ STAT/CE split-pin nets (off by default — see docstring)
        spec, _merges = reconcile_split_pin_nets(spec)
        # repair the split BUCK SWITCH node (u3 BQ: U3.16 SW isolated from L1/C4) so the buck
        # recogniser sees SW→L→SYS whole and the SW pin binds the inductor's labelled stub.
        spec, _swmerges = reconcile_switch_node_nets(spec)
        # repair split IC GROUND pins (u3 BQ: U3.15 GND isolated → GND) so they get a GND glyph.
        spec, _gndmerges = reconcile_ground_pin_nets(spec)
        # repair split decoupling nodes (u3 BQ: C2/C3 PMID decaps isolated from U3.17 PMID),
        # using each cap's extracted purpose as the binding authority.
        spec, _decapmerges = reconcile_decap_purpose_nets(spec)
    if fix_polarity:  # repair the extractor's rot-90/270 pin->net swap on LEDs/diodes (D4/D6)
        spec, _fixes = correct_polarised_pin_nets(spec, sheet)
    return spec, sheet


def run(cluster: str, label: str, orientation: str = "radial", reconcile: bool = True):
    spec, sheet = build_subspec(cluster, reconcile=reconcile)
    print(f"  [reconcile {'ON — BQ STAT/CE split-pin nets merged' if reconcile else 'OFF'}]")
    print(f"\n########## cluster {cluster} (sheet {sheet}) ##########")
    print(f"  parts: {len(spec['parts'])}   nets: {len(spec['nets'])}")
    by_lib = defaultdict(list)
    for p in spec["parts"]:
        by_lib[p["symbol"]].append(p["ref"])
    for lib, rs in sorted(by_lib.items()):
        print(f"     {lib:40s} {' '.join(sorted(rs))}")

    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circ.parts}

    # report which parts the catalog sees as ANCHORS (>=3 pins) — the recogniser's hinge.
    anchors = [r for r in parts if len(cat.pin_numbers(_lib_id(parts[r]))) >= 3]
    print(f"  anchors (>=3 pins): {sorted(anchors)}")

    # single-anchor fold (mirrors build_auto.run)
    from dataclasses import replace as _replace
    if len(anchors) == 1:
        sub = parts[anchors[0]].subsystem
        for r in list(parts):
            if parts[r].subsystem != sub:
                parts[r] = _replace(parts[r], subsystem=sub)

    # --- analyze() on its own, to dump the recognised plan BEFORE placement ---
    plans, ports, rails, ncs, unhandled = analyze(spec, parts, cat)
    print("\n  --- RECOGNISER PLAN (analyze) ---")
    motif_counts = defaultdict(int)
    for a, aps in plans.items():
        for ap in aps:
            motif_counts[ap["kind"]] += 1
    print(f"  recognised motif kinds: {dict(sorted(motif_counts.items()))}")
    for a, aps in sorted(plans.items()):
        kinds = defaultdict(list)
        for ap in aps:
            kinds[ap["kind"]].append(ap.get("ref") or ap.get("xtal") or ap.get("q")
                                     or ap.get("led") or ap.get("rtop") or "-")
        print(f"     anchor {a}: " + ", ".join(f"{k}x{len(v)}" for k, v in sorted(kinds.items())))
    print(f"  ports (signal exits): {len(ports)}")
    print(f"  rails (bare supply pins): {len(rails)} -> {[ (a,p,n) for a,p,n in rails][:12]}")
    print(f"  NC pins: {sum(len(v) for v in ncs.values())}")
    print(f"  UNHANDLED ({len(unhandled)}):")
    for ref, reason in unhandled:
        val = next((p['value'] for p in spec['parts'] if p['ref'] == ref), '?')
        print(f"        {ref} ({val}): {reason}")

    # --- full build (spread/no-spread MEASURE-AND-CHOOSE) + measure + render ---
    try:
        geom, parts, unhandled2, used_spread = auto_build_best(
            spec, cat, orientation=orientation, ser_kw=SER_KW)
    except Exception as e:
        import traceback
        print("\n  !!! auto_build RAISED:")
        traceback.print_exc()
        return {"error": repr(e), "unhandled": unhandled}
    print(f"  density spread chosen: {used_spread}")

    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")

    print("\n  --- BUILD RESULT ---")
    print(f"  AUTO lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        diff = e["netlist_diff"]
        print(f"        netlist_diff (truncated): {str(diff)[:800]}")
    # SEMANTIC / convention oracle — catches what the geometric lex + ERC miss.
    from oracle import semantic_check
    sem = semantic_check(plans, geom, parts, cat, unhandled=unhandled2)
    print(f"  SEMANTIC (convention oracle): {sem['n']} violation(s){'  <<<' if sem['n'] else ''}")
    for v in sem["violations"]:
        print(f"        {v['rule']}: {v['detail']}")
    print(f"  PNG:  {m['png']}")
    return {"spec": spec, "plans": plans, "ports": ports, "rails": rails, "ncs": ncs,
            "unhandled": unhandled, "measure": m, "elec": e, "semantic": sem}


if __name__ == "__main__":
    # reconcile is ON by default (the barrier landed 2026-06-21 with E-A1 fan + E-A2
    # suppression); pass --no-reconcile to compare the raw split-net cut. --reconcile is
    # accepted but redundant.
    args = [a for a in sys.argv[1:] if a not in ("--reconcile", "--no-reconcile")]
    reconcile = "--no-reconcile" not in sys.argv
    cl = args[0] if args else "cluster_u3"
    lbl = args[1] if len(args) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(cl, f"{lbl}-solar-{cl}", reconcile=reconcile)
