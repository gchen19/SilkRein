"""Test-point / DFT coverage: which nets a test process can actually reach.

Issue SR-761, part of the assembly-DFM epic SR-758.

The ``test_pad`` placement role and ``TP*`` parts already existed — the emitter
would happily place a test point and the placer knew to keep it clear. What did
NOT exist was any *accounting*: nothing in the tree could answer "can the test
house reach net ``+3V0``?", and nothing could put a test point where the answer
was no. This module is that accounting plus the geometry behind it.

Three pieces, in the order the issue asks for them:

1. :func:`dft_coverage` — per-net probe-access report read straight off a
   ``.kicad_pcb``. Every net gets ``covered`` + a ``reason``, and the must-cover
   nets (power rails, ground, reset/boot-mode/enable control) are called out
   separately so "ERC-clean but untestable" stops being invisible. Counts AND
   full lists, per the repo rule for a young subsystem.
2. :func:`plan_test_points` / :func:`insert_test_points` — propose and emit test
   pads for the must-cover nets that came back dark, on a grid that honours the
   test profile's pitch floor, clear of every courtyard, mounting hole, keep-out
   and existing probe point.
3. The access checks inside (1): a test point shadowed by a tall neighbour, a
   test-point pitch below what the probes can be built at, a landing pad below
   the process minimum, and points split across both sides of a single-sided
   fixture.

**Everything here is read-only on the emitter.** :func:`insert_test_points`
writes a NEW file; ``build_pcb`` is untouched, so every existing board still
emits byte-for-byte as before. Nothing in this module runs unless a caller asks
for it (``validate_against_fab(check_test_coverage=True)`` is opt-in for exactly
the reason SR-760 made ``check_fiducials`` opt-in: a coverage check that ships
default-on turns fab pre-flight into a wall of red for every board that predates
it).

WHY THE VERDICT IS PROFILE-DRIVEN
---------------------------------
Nothing below hard-codes "a via counts" or "1.27 mm is the pitch floor". Both
come off :class:`~kicad_mcp.authoring.board_spec.TestProfile`, and the two
shipped profiles disagree on every field: a flying prober lands on vias, reaches
both sides, and works at 0.5 mm; a bed-of-nails fixture needs a dedicated
≥0.9 mm pad, one side, 1.27 mm apart. The same board therefore gets genuinely
different verdicts from the same code path — see
``tests/test_dft_coverage.py::test_flying_probe_and_bed_of_nails_disagree_on_solar_charger``
and ``::test_verdict_follows_the_profile_numbers``, which flips the verdict by
mutating a single profile field and nothing else.

HONEST BOUNDARIES
-----------------
* An inserted test point carries its net on the pad but no copper to it. That
  is what a pre-route test point IS in KiCad — the ratsnest picks it up and the
  router connects it. Insertion into an already-routed board therefore leaves a
  stub the router must still close; the result says so in ``notes``.
* Component heights come from :mod:`kicad_mcp.threed.heights`, which falls back
  to a package-family heuristic. The shadow check reports the height source per
  finding so a heuristic-driven flag is never presentable as a measurement.
* Via probeability assumes an untented via. KiCad's per-via tenting is not
  modelled here; ``can_probe_via`` is the process axis, not the mask axis.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import (
    _net_name_of,
    _net_ref_tokens,
    _net_tables,
    _require_named_pad_nets,
)
from silkrein.core.authoring.board_spec import (
    FabProfile,
    TestProfile,
    resolve_test_profile,
)
from silkrein.core.authoring.fab_profile_name import profile_for_board
from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net
from silkrein.core.board_load_check import with_board_load
from silkrein.core.drc import carry_project
from silkrein.core.pad_copper import is_custom_pad, pad_node_copper
from silkrein.core.pad_outline import copper_polygons, inscribed_disc
from silkrein.core.pad_rect import file_pad_rect, pad_shape_offset

from . import clearance_rules
from .clearance_rules import ClearanceRules

# --- must-cover net classification ------------------------------------------

#: Control nets a board is untestable without: you cannot bring a unit up on the
#: test fixture if you cannot hold it in reset or select its boot mode. Matched
#: as whole TOKENS of the net's basename (split on anything non-alphanumeric),
#: so ``Net-(J4-~{RESET})`` and ``/MCU_Touch_Display/BOOT0`` both resolve while
#: ``BTST`` (a switching regulator's BOOTSTRAP rail — a different ``BOOT``
#: entirely, see ``sch/net_roles.rail_role``) deliberately does not.
RESET_TOKENS: frozenset[str] = frozenset({
    "RESET", "NRESET", "RST", "NRST", "RESETN", "RSTN", "MCLR", "POR",
})
BOOT_TOKENS: frozenset[str] = frozenset({
    "BOOT0", "BOOT1", "BOOTSEL", "BOOTMODE", "NBOOT", "BOOTCFG",
})
#: Enable / shutdown straps. A regulator held off by a strap the fixture cannot
#: drive is a board that powers up in exactly one state, forever.
ENABLE_TOKENS: frozenset[str] = frozenset({
    "EN", "ENABLE", "NEN", "ENN", "SHDN", "NSHDN", "SHUTDOWN", "PWREN",
})

#: KiCad's placeholder nets for pins the schematic left deliberately open. They
#: are not nets anyone tests; reported as skipped rather than counted dark.
_PLACEHOLDER_RE = re.compile(r"^unconnected-", re.IGNORECASE)

#: Token set → class, checked in order (a name carrying both a reset and an
#: enable token is a reset net first — you hold reset before you strap enables).
_CONTROL_TOKEN_CLASSES: tuple[tuple[frozenset[str], str], ...] = (
    (RESET_TOKENS, "reset"),
    (BOOT_TOKENS, "boot"),
    (ENABLE_TOKENS, "enable"),
)

_TOKEN_SPLIT_RE = re.compile(r"[^A-Z0-9]+")

#: Geometry comparison slack, in mm. KiCad's internal unit IS 1 nm = 1e-6 mm, so
#: nothing finer than this is representable on a board and anything inside it is
#: float noise from the y-down rotation. Measured need: the 0.5 mm-pitch FPC
#: connector on ``solar_charger`` lands its pads at 0.49999999 mm centres, which
#: a 1e-9 slack reports as SEVEN pitch violations against a 0.5 mm floor the
#: board actually meets exactly.
_EPS_MM = 1e-6


def _basename(net_name: str) -> str:
    """Last segment of a hierarchical net name (``/sheet/BOOT0`` → ``BOOT0``)."""
    return net_name.rsplit("/", 1)[-1]


def _tokens(net_name: str) -> set[str]:
    return {t for t in _TOKEN_SPLIT_RE.split(_basename(net_name).upper()) if t}


def net_class_of(net_name: str) -> str:
    """DFT class of a net name: ``ground`` | ``power`` | ``reset`` | ``boot`` |
    ``enable`` | ``placeholder`` | ``signal``.

    Ground and power delegate to the shared ``sch/net_roles`` vocabulary (SR-407)
    so this module does not become the tree's fifth disagreeing rail table; the
    control classes are token-matched here because no existing table carries
    them (``net_roles.rail_role`` reads ``BOOT`` as *bootstrap*, which is the
    opposite of a boot-mode strap).
    """
    if _PLACEHOLDER_RE.match(net_name):
        return "placeholder"
    base = _basename(net_name)
    if is_ground_net(base):
        return "ground"
    if is_power_net(base):
        return "power"
    toks = _tokens(net_name)
    for tokens, cls in _CONTROL_TOKEN_CLASSES:
        if toks & tokens:
            return cls
    return "signal"


#: Classes the issue weights as must-cover.
MUST_COVER_CLASSES: frozenset[str] = frozenset({
    "ground", "power", "reset", "boot", "enable",
})


# --- board geometry ---------------------------------------------------------


@dataclass(frozen=True)
class ProbePoint:
    """One place on the board a probe could physically land.

    ``kind`` — ``test_pad`` | ``connector`` | ``via`` | ``component_pad``, in
    descending order of how much the test house wants to use it.
    ``sides`` — the copper sides the feature is reachable from
    (``{"F"}`` / ``{"B"}`` / both for a through feature).
    ``diameter_mm`` — the landing target's smaller dimension (a ``custom``
    pad: the diameter of the largest disc inside its copper, #311).
    """
    kind: str
    ref: str
    pad: str
    net: str
    at_mm: tuple[float, float]
    sides: frozenset[str]
    diameter_mm: float

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "ref": self.ref,
            "pad": self.pad,
            "net": self.net,
            "at_mm": [round(self.at_mm[0], 4), round(self.at_mm[1], 4)],
            "sides": sorted(self.sides),
            "diameter_mm": round(self.diameter_mm, 4),
        }


@dataclass
class BoardProbeGeometry:
    """Everything :func:`dft_coverage` needs, read once off a ``.kicad_pcb``."""
    pcb: Path
    net_names: dict[int, str] = field(default_factory=dict)
    points: list[ProbePoint] = field(default_factory=list)
    outline_bbox_mm: tuple[float, float, float, float] | None = None
    #: the outline as a polygon (``None``: its box) and the cutouts (#705).
    outline_shape: tuple[list | None, list] = (None, [])
    #: rule areas (``placement_board.BoardKeepout``): some bar footprints.
    keepouts: list = field(default_factory=list)
    #: ref → (world AABB, height_mm, height_source, side)
    parts: dict[str, tuple[tuple[float, float, float, float],
                           float | None, str | None, str]] = field(
        default_factory=dict)
    hole_points: list[tuple[float, float, float]] = field(default_factory=list)
    #: net name → the ``(net …)`` payload in the board's own dialect (SR-1905).
    net_tokens: dict[str, str] = field(default_factory=dict)
    #: electrical pads read (mechanical holes excluded), named or not.
    pads_seen: int = 0


_TP_REF_RE = re.compile(r"^TP\d*$", re.IGNORECASE)
_CONNECTOR_REF_RE = re.compile(r"^J\d+$", re.IGNORECASE)


def _num(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _at_of(node: list) -> tuple[float, float, float]:
    at = sexpr.first(node, "at")
    if at is None or len(at) < 3:
        return (0.0, 0.0, 0.0)
    return (_num(at[1]), _num(at[2]), _num(at[3]) if len(at) >= 4 else 0.0)


def _rotate(x: float, y: float, rot_deg: float) -> tuple[float, float]:
    """KiCad's board frame is y-DOWN, so a footprint ``(at … frot)`` lands a
    pad-local offset at ``R(-frot)``, NOT ``R(+frot)`` — the same convention
    ``analysis.pdn._parse_pads`` and ``footprint_geom._rotate2`` use."""
    if rot_deg == 0:
        return (x, y)
    r = math.radians(-rot_deg)
    c, s = math.cos(r), math.sin(r)
    return (x * c - y * s, x * s + y * c)


def _fp_ref(fp: list) -> str | None:
    for prop in sexpr.find_all(fp, "property"):
        if len(prop) >= 3 and str(prop[1]) == "Reference":
            return str(prop[2])
    return None


def _pad_sides(layers: Iterable[str]) -> frozenset[str]:
    out: set[str] = set()
    for raw in layers:
        s = str(raw).strip('"')
        if s.startswith("*."):
            out.update({"F", "B"})
        elif s.startswith("F."):
            out.add("F")
        elif s.startswith("B."):
            out.add("B")
    return frozenset(out)


def _point_kind(ref: str, lib_id: str, pad_type: str | None) -> str:
    """Classify a footprint pad into a probe-point kind."""
    if _TP_REF_RE.match(ref) or "TestPoint" in lib_id:
        return "test_pad"
    if _CONNECTOR_REF_RE.match(ref) or "Connector" in lib_id or "PinHeader" in lib_id:
        return "connector"
    if pad_type in ("thru_hole", "np_thru_hole"):
        # A through-hole lead is exposed metal on the solder side — a flying
        # probe's classic target — but it is still a component pad, not a
        # feature put there for test.
        return "component_pad"
    return "component_pad"


def _edge_cuts_bbox(doc: list) -> tuple[float, float, float, float] | None:
    """AABB of the board outline — the region an inserted pad must stay inside."""
    xs: list[float] = []
    ys: list[float] = []
    for tag in ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle"):
        for g in sexpr.find_all(doc, tag):
            if str(sexpr.value_of(g, "layer", "")) != "Edge.Cuts":
                continue
            for sub in ("start", "end", "mid", "center"):
                c = sexpr.first(g, sub)
                if c is not None and len(c) >= 3:
                    xs.append(_num(c[1]))
                    ys.append(_num(c[2]))
            poly = sexpr.first(g, "pts")
            if poly is not None:
                pts = [p for p in sexpr.find_all(poly, "xy") if len(p) >= 3]
                xs.extend(_num(p[1]) for p in pts)
                ys.extend(_num(p[2]) for p in pts)
    if not xs or not ys:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _read_footprint(fp: list, geo: BoardProbeGeometry) -> None:
    """Append one footprint's probe points (and mechanical holes) to ``geo``."""
    ref = _fp_ref(fp)
    if ref is None:
        return
    lib_id = str(fp[1]) if len(fp) >= 2 else ""
    fx, fy, frot = _at_of(fp)
    for pad in fp:
        if not isinstance(pad, list) or sexpr.tag_of(pad) != "pad" or len(pad) < 3:
            continue
        pad_type = sexpr._sym(pad[2])
        px, py, prot = _at_of(pad)
        wx, wy = _rotate(px, py, frot)
        layers = sexpr.first(pad, "layers")
        size = sexpr.first(pad, "size")
        dia = (min(_num(size[1]), _num(size[2]))
               if size is not None and len(size) >= 3 else 0.0)
        if pad_type == "np_thru_hole":
            # Mechanical hole: not a probe target, but a place a probe (and an
            # inserted test pad) must stay away from.
            drill = sexpr.first(pad, "drill")
            d = _num(drill[1]) if drill is not None and len(drill) >= 2 else dia
            geo.hole_points.append((fx + wx, fy + wy, d))
            continue
        geo.pads_seen += 1
        net_name = _net_name_of(pad, geo.net_names)
        if not net_name:
            continue
        at = (fx + wx, fy + wy)
        offset = pad_shape_offset(pad)
        if pad_type != "thru_hole" and (offset[0] or offset[1]):
            # SR-3531: a probe lands on COPPER. A surface pad whose drill node
            # carries an ``(offset …)`` has its land that far from its
            # position; a through-hole pad is probed at its lead, in the hole.
            rect = file_pad_rect((fx, fy, frot), (px, py, prot), (0.0, 0.0), offset)
            at = (rect.cx, rect.cy)
        if pad_type != "thru_hole" and is_custom_pad(pad):
            # #311: a custom pad's ``(size …)`` is only its anchor (5 µm on a
            # comb). The probe target is the largest disc inside the copper
            # (anchor ∪ primitives): its centre is where the probe lands.
            x, y, r = inscribed_disc(copper_polygons(pad_node_copper((fx, fy, frot), pad)))
            at, dia = (x, y), 2.0 * r
        geo.points.append(ProbePoint(
            kind=_point_kind(ref, lib_id, pad_type),
            ref=ref, pad=str(pad[1]), net=net_name,
            at_mm=at,
            sides=_pad_sides(layers[1:] if layers is not None else ()),
            diameter_mm=dia,
        ))


def read_probe_geometry(pcb_path: Path | str) -> BoardProbeGeometry:
    """Read every candidate probe point + the geometry the access checks need.

    Pure file parse — no live KiCad, no IPC. Vias are read from the board's
    ``(via …)`` items; footprint pads from each ``(footprint …)`` with the
    y-down rotation convention.
    """
    pcb = Path(pcb_path)
    doc = sexpr.load(pcb)
    geo = BoardProbeGeometry(pcb=pcb)

    # Both net dialects (SR-1905): our emitter's ``(net N "name")`` table, and a
    # KiCad 10 save's table-less ``(net "name")`` — the latter used to read as
    # ZERO probe points, i.e. a coverage report with nothing in it.
    geo.net_names, _ = _net_tables(doc)
    geo.net_tokens = _net_ref_tokens(doc)

    from .placement_board import _read_edges, _read_keepouts  # lazy: import cycle
    geo.outline_bbox_mm = _edge_cuts_bbox(doc)
    geo.outline_shape = _read_edges(doc)[1:]
    geo.keepouts = _read_keepouts(doc)
    for fp in sexpr.find_all(doc, "footprint"):
        _read_footprint(fp, geo)
    _require_named_pad_nets(geo.pads_seen, len(geo.points),
                            f"probe geometry of {pcb}")

    for i, via in enumerate(sexpr.find_all(doc, "via")):
        vx, vy, _ = _at_of(via)
        net_name = _net_name_of(via, geo.net_names)
        if not net_name:
            continue
        geo.points.append(ProbePoint(
            kind="via", ref=f"VIA{i + 1}", pad="", net=net_name,
            at_mm=(vx, vy), sides=frozenset({"F", "B"}),
            diameter_mm=_num(sexpr.value_of(via, "size", 0.0)),
        ))

    from silkrein.parts.threed.heights import part_heights  # lazy: STEP/heuristic machinery
    for ph in part_heights(pcb):
        if ph.xy_bbox_mm is None:
            continue
        geo.parts[ph.ref] = (ph.xy_bbox_mm, ph.height_mm, ph.height_source,
                             "B" if ph.side == "bottom" else "F")
    return geo


# --- coverage ---------------------------------------------------------------

#: Probe-point kinds in descending preference. A dedicated test pad beats a
#: connector pin beats a via beats an incidental component pad.
_KIND_RANK = {"test_pad": 0, "connector": 1, "via": 2, "component_pad": 3}


def _allowed_kinds(test: TestProfile) -> set[str]:
    kinds = {"test_pad", "connector"}
    if test.can_probe_via:
        kinds.add("via")
    if test.can_probe_component_pad:
        kinds.add("component_pad")
    return kinds


def _sides_of(test: TestProfile, accessible_sides: Iterable[str] | None) -> set[str]:
    if accessible_sides is not None:
        return {s.strip().upper()[0] for s in accessible_sides if s.strip()}
    if test.single_side_fixture:
        return {test.preferred_side.strip().upper()[0]}
    return {"F", "B"}


def _dark_reason(test: TestProfile, rejected: list[ProbePoint],
                 sides: set[str]) -> str:
    """Say WHY a net is dark — the profile axis that rejected each candidate."""
    if not rejected:
        return ("no test pad, connector pin, via or exposed pad carries this "
                "net anywhere on the board")
    bits: list[str] = []
    kinds = {p.kind for p in rejected}
    if "via" in kinds and not test.can_probe_via:
        bits.append(f"{test.key} cannot probe a bare via (can_probe_via=False)")
    if "component_pad" in kinds and not test.can_probe_component_pad:
        bits.append(f"{test.key} cannot probe an incidental component pad "
                    f"(can_probe_component_pad=False)")
    wrong_side = [p for p in rejected if p.kind in _allowed_kinds(test)
                  and not (p.sides & sides)]
    if wrong_side:
        bits.append("only access is on the inaccessible side "
                    f"({', '.join(sorted({s for p in wrong_side for s in p.sides}))}; "
                    f"fixture reaches {', '.join(sorted(sides))})")
    if not bits:
        bits.append("no candidate cleared the test profile")
    return "; ".join(bits)


def dft_coverage(
    pcb_path: Path | str,
    *,
    test_method: str | None = None,
    fab_profile: str | None = None,
    must_cover_nets: Iterable[str] | None = None,
    ignore_nets: Iterable[str] | None = None,
    accessible_sides: Iterable[str] | None = None,
    geometry: BoardProbeGeometry | None = None,
) -> dict:
    """Probeable-net coverage report for ``pcb_path`` under a test profile.

    Returns ``{ok, test_method, test_profile, fab_profile, counts, covered,
    uncovered, must_cover_uncovered, skipped, violations, warnings, nets}`` —
    ``counts`` for the summary, and the full net lists beside it (the repo's
    verbosity rule: a young subsystem returns counts AND lists).

    ``ok`` is False when a must-cover net is dark OR an access check fails.
    ``must_cover_nets`` adds names to the weighted set; ``ignore_nets`` removes
    them (both exact net names). ``accessible_sides`` overrides the profile's
    side reach (e.g. ``["B"]`` for a board that ships in a carrier).
    """
    fab: FabProfile | None = profile_for_board(fab_profile, pcb_path)  # #499
    test = resolve_test_profile(fab, test_method)
    geo = geometry if geometry is not None else read_probe_geometry(pcb_path)
    sides = _sides_of(test, accessible_sides)
    allowed = _allowed_kinds(test)
    forced = {str(n) for n in (must_cover_nets or ())}
    ignored = {str(n) for n in (ignore_nets or ())}

    by_net: dict[str, list[ProbePoint]] = {}
    for p in geo.points:
        by_net.setdefault(p.net, []).append(p)

    nets: list[dict] = []
    skipped: list[dict] = []
    selected: dict[str, ProbePoint] = {}
    for name in sorted(n for n in geo.net_names.values() if n):
        cls = net_class_of(name)
        if cls == "placeholder":
            skipped.append({"net": name, "reason": "KiCad unconnected-* placeholder net"})
            continue
        if name in ignored:
            skipped.append({"net": name, "reason": "caller-supplied ignore_nets"})
            continue
        cands = by_net.get(name, [])
        usable = [p for p in cands if p.kind in allowed and (p.sides & sides)]
        usable.sort(key=lambda p: (_KIND_RANK[p.kind], -p.diameter_mm,
                                   p.ref, p.pad))
        must = cls in MUST_COVER_CLASSES or name in forced
        entry = {
            "net": name,
            "net_class": cls,
            "must_cover": must,
            "covered": bool(usable),
            "access": [p.to_dict() for p in usable],
            "rejected": [p.to_dict() for p in cands if p not in usable],
        }
        if usable:
            selected[name] = usable[0]
            best = usable[0]
            entry["reason"] = (
                f"probeable via {best.kind} {best.ref}"
                f"{('.' + best.pad) if best.pad else ''} at "
                f"({best.at_mm[0]:.3f}, {best.at_mm[1]:.3f}) on "
                f"{'/'.join(sorted(best.sides))}")
        else:
            entry["reason"] = _dark_reason(test, cands, sides)
        nets.append(entry)

    violations, warnings = _access_checks(geo, test, selected, sides)
    warnings += _absent_must_cover(forced, geo)

    covered = [n["net"] for n in nets if n["covered"]]
    uncovered = [n["net"] for n in nets if not n["covered"]]
    must_dark = [n["net"] for n in nets if n["must_cover"] and not n["covered"]]
    for name in must_dark:
        entry = next(n for n in nets if n["net"] == name)
        violations.append({
            "rule": "must_cover_net_dark",
            "net": name,
            "net_class": entry["net_class"],
            "severity": "error",
            "message": (f"must-cover net {name!r} ({entry['net_class']}) is not "
                        f"probeable under {test.key}: {entry['reason']}"),
        })

    must_total = sum(1 for n in nets if n["must_cover"])
    return {
        "ok": not violations,
        "pcb": str(geo.pcb),
        "test_method": test.key,
        "test_profile": test.to_dict(),
        "fab_profile": fab.key if fab is not None else None,
        "accessible_sides": sorted(sides),
        "counts": {
            "nets": len(nets),
            "covered": len(covered),
            "uncovered": len(uncovered),
            "must_cover": must_total,
            "must_cover_covered": must_total - len(must_dark),
            "must_cover_uncovered": len(must_dark),
            "skipped": len(skipped),
            "probe_points": len(geo.points),
            "violations": len(violations),
            "warnings": len(warnings),
        },
        "covered": covered,
        "uncovered": uncovered,
        "must_cover_uncovered": must_dark,
        "skipped": skipped,
        "violations": violations,
        "warnings": warnings,
        "nets": nets,
    }


def _absent_must_cover(forced: set[str], geo: BoardProbeGeometry) -> list[dict]:
    """SR-3170: a ``must_cover_nets`` name that is no net on the board matches nothing
    — a spec name the board carries under KiCad's auto-name (SR-2943) among them —
    so it is named rather than passing as covered."""
    on_board = {n for n in geo.net_names.values() if n}
    return [{"rule": "must_cover_net_absent", "net": name, "severity": "warning",
             "message": (f"must_cover_nets names {name!r}, which is not a net on this "
                         "board, so nothing was checked for it (a spec's auto-named "
                         "net may be on the board under KiCad's name)")}
            for name in sorted(forced - on_board)]


def _access_checks(geo: BoardProbeGeometry, test: TestProfile,
                   selected: dict[str, ProbePoint],
                   sides: set[str]) -> tuple[list[dict], list[dict]]:
    """Probe-access geometry: pitch, landing-pad size, fixture side, shadow.

    Checked over the SELECTED points only — one per covered net, i.e. exactly
    the set of probes the fixture would be built with. Checking every candidate
    pad instead would flag the 0.5 mm pitch of every QFN on the board, which is
    not a test-access finding.
    """
    violations: list[dict] = []
    warnings: list[dict] = []
    pts = sorted(selected.items())

    # 1. Pitch floor — pairwise, deterministic order, distance reported.
    for i, (net_a, a) in enumerate(pts):
        for net_b, b in pts[i + 1:]:
            d = math.dist(a.at_mm, b.at_mm)
            if d < test.min_test_point_pitch_mm - _EPS_MM:
                violations.append({
                    "rule": "test_point_pitch",
                    "severity": "error",
                    "nets": [net_a, net_b],
                    "refs": [a.ref, b.ref],
                    "distance_mm": round(d, 4),
                    "minimum_mm": test.min_test_point_pitch_mm,
                    "message": (
                        f"probe points for {net_a!r} ({a.ref}) and {net_b!r} "
                        f"({b.ref}) are {d:.3f}mm apart, below the "
                        f"{test.min_test_point_pitch_mm}mm {test.key} floor"),
                })

    # 2. Landing pad big enough for the probe. Only dedicated test pads are held
    #    to it — a connector pin or via is whatever size it is, and demanding a
    #    0.9 mm connector pad would flag every fine-pitch header on the board.
    for net, p in pts:
        if p.kind != "test_pad":
            continue
        if p.diameter_mm < test.min_test_point_diameter_mm - _EPS_MM:
            violations.append({
                "rule": "test_point_diameter",
                "severity": "error",
                "net": net, "ref": p.ref,
                "diameter_mm": round(p.diameter_mm, 4),
                "minimum_mm": test.min_test_point_diameter_mm,
                "message": (
                    f"test pad {p.ref} on {net!r} is {p.diameter_mm:.3f}mm, "
                    f"below the {test.min_test_point_diameter_mm}mm "
                    f"{test.key} landing minimum"),
            })

    # 3. Fixture sides. A single-sided fixture only ever SELECTS points on its
    #    own side (``_sides_of`` restricts the reach, so a net reachable only
    #    from the other side comes back dark with that reason) — so the finding
    #    worth reporting here is the caller having overridden the reach to both
    #    sides, which means a clamshell fixture, a different and costlier
    #    process than the one whose numbers were just applied.
    if test.single_side_fixture and len(sides) > 1:
        warnings.append({
            "rule": "clamshell_fixture_implied",
            "severity": "warning",
            "sides": sorted(sides),
            "message": (
                f"{test.key} is a single-sided fixture (preferred side "
                f"{test.preferred_side}) but access was requested from "
                f"{sorted(sides)} — that is a clamshell fixture, quoted "
                f"separately from a plain bed-of-nails"),
        })

    # 4. Tall-neighbour shadow — a probe cannot stand next to a part taller than
    #    the process allows within its keep-out.
    from .footprint_geom import rect_gap  # lazy: import cycle via pcb_writer
    for net, p in pts:
        for ref, (bbox, height, source, part_side) in sorted(geo.parts.items()):
            if ref == p.ref or height is None:
                continue
            if height <= test.max_neighbour_height_mm + _EPS_MM:
                continue
            if part_side not in p.sides:
                continue
            pad_rect = (p.at_mm[0], p.at_mm[1], p.at_mm[0], p.at_mm[1])
            gap = rect_gap(pad_rect, bbox)
            if gap < test.probe_keepout_mm - _EPS_MM:
                violations.append({
                    "rule": "probe_shadow",
                    "severity": "error",
                    "net": net, "ref": p.ref, "shadowed_by": ref,
                    "neighbour_height_mm": round(height, 4),
                    "height_source": source,
                    "gap_mm": round(gap, 4),
                    "keepout_mm": test.probe_keepout_mm,
                    "max_neighbour_height_mm": test.max_neighbour_height_mm,
                    "message": (
                        f"probe point {p.ref} on {net!r} sits {gap:.3f}mm from "
                        f"{ref} ({height:.2f}mm tall, source={source}), inside "
                        f"the {test.probe_keepout_mm}mm {test.key} probe "
                        f"keep-out for parts over "
                        f"{test.max_neighbour_height_mm}mm"),
                })
    return violations, warnings


# --- auto-insertion ---------------------------------------------------------


@dataclass(frozen=True)
class TestPointProposal:
    """A test pad to add: which net, where, which side, how big."""
    __test__ = False   # not a pytest test class despite the Test* name

    ref: str
    net: str
    net_id: int
    at_mm: tuple[float, float]
    side: str            # "F" | "B"
    diameter_mm: float
    distance_to_net_mm: float

    def to_dict(self) -> dict:
        return {
            "ref": self.ref,
            "net": self.net,
            "net_id": self.net_id,
            "at_mm": [round(self.at_mm[0], 4), round(self.at_mm[1], 4)],
            "side": self.side,
            "diameter_mm": round(self.diameter_mm, 4),
            "distance_to_net_mm": round(self.distance_to_net_mm, 4),
        }


#: Candidate-grid step. Fine enough to find a slot in a dense floorplan, coarse
#: enough that a 100 x 80 mm board is ~32 k candidates, not millions.
_GRID_STEP_MM = 0.5
#: Keep inserted pads off the board edge by this much beyond their own radius.
_EDGE_MARGIN_MM = 1.0


def _next_tp_index(geo: BoardProbeGeometry) -> int:
    used = 0
    for p in geo.points:
        m = re.match(r"^TP(\d+)$", p.ref, re.IGNORECASE)
        if m:
            used = max(used, int(m.group(1)))
    return used + 1


def _blocked(x: float, y: float, radius: float, side: str,
             geo: BoardProbeGeometry, test: TestProfile) -> bool:
    """True when a pad of ``radius`` at ``(x, y)`` cannot be placed there."""
    from .board_shape import on_laminate
    from .footprint_geom import rect_gap  # lazy: import cycle via pcb_writer

    if not on_laminate((x, y), *geo.outline_shape, radius + _EDGE_MARGIN_MM):
        return True
    if not on_laminate((x, y), None, [k.outline for k in geo.keepouts
                                      if k.bars_footprints_on(side)], radius):
        return True

    pad_rect = (x - radius, y - radius, x + radius, y + radius)
    for hx, hy, hd in geo.hole_points:
        if math.dist((x, y), (hx, hy)) < radius + hd / 2.0 + test.probe_keepout_mm:
            return True
    for bbox, _height, _src, part_side in geo.parts.values():
        if part_side != side:
            continue
        if rect_gap(pad_rect, bbox) < test.probe_keepout_mm - _EPS_MM:
            return True
    return False


def _foreign_via_discs(geo: BoardProbeGeometry, net: str, radius: float,
                       rules: ClearanceRules) -> list[tuple[float, float, float]]:
    """``(x, y, reach)`` per via of another net: how near its centre a test pad's may come.

    KiCad's DRC does not report a pad put on a stitch via: loading the board moves
    the via onto the pad's net (#803)."""
    return [(*p.at_mm, radius + p.diameter_mm / 2.0 + rules.between(net, p.net))
            for p in geo.points if p.kind == "via" and p.net != net]


def _best_grid_position(
    grid: tuple[float, float, float, float],
    anchors: list[tuple[float, float]],
    occupied: list[tuple[float, float]],
    spacing: float,
    radius: float,
    side: str,
    geo: BoardProbeGeometry,
    test: TestProfile,
    foreign_vias: list[tuple[float, float, float]],
) -> tuple[float, float, float] | None:
    """``(score, x, y)`` of the legal grid slot CLOSEST to one of ``anchors``.

    ``score`` is the distance to the nearest anchor (a pad of the target net),
    so the test pad lands next to its own net rather than wherever there happens
    to be room. ``None`` when nothing on the grid is legal. Deterministic: the
    scan order is fixed and ties keep the first (lowest y, then lowest x) slot.
    """
    gx0, gy0, gx1, gy1 = grid
    nx = int((gx1 - gx0) / _GRID_STEP_MM) + 1 if gx1 > gx0 else 0
    ny = int((gy1 - gy0) / _GRID_STEP_MM) + 1 if gy1 > gy0 else 0
    best: tuple[float, float, float] | None = None
    for iy in range(ny):
        cy = gy0 + iy * _GRID_STEP_MM
        for ix in range(nx):
            cx = gx0 + ix * _GRID_STEP_MM
            score = min(math.dist((cx, cy), a) for a in anchors)
            if best is not None and score >= best[0]:
                continue
            if any(math.dist((cx, cy), o) < spacing for o in occupied):
                continue
            if any(math.dist((cx, cy), (vx, vy)) < reach - _EPS_MM
                   for vx, vy, reach in foreign_vias):
                continue
            if _blocked(cx, cy, radius, side, geo, test):
                continue
            best = (score, cx, cy)
    return best


def plan_test_points(
    pcb_path: Path | str,
    *,
    test_method: str | None = None,
    fab_profile: str | None = None,
    nets: Iterable[str] | None = None,
    must_cover_nets: Iterable[str] | None = None,
    ignore_nets: Iterable[str] | None = None,
    side: str | None = None,
    diameter_mm: float | None = None,
    geometry: BoardProbeGeometry | None = None,
) -> dict:
    """Propose test pads for the uncovered must-cover nets of ``pcb_path``.

    Placement is a deterministic grid search inside the Edge.Cuts extent: every
    candidate must clear the probe keep-out from every courtyard on the chosen
    side, clear every mounting hole and every via of another net, and sit at
    least the profile's pitch floor from every existing probe point AND every
    already-planned proposal. Among the survivors the one CLOSEST to a pad of
    the target net wins, so the test pad lands next to its own net rather than
    wherever there happens to be room.

    ``nets`` overrides the target set (otherwise: the coverage report's
    ``must_cover_uncovered``). ``side`` forces a copper side; the default is the
    profile's ``preferred_side`` for a single-sided fixture, else ``F``.

    Returns ``{proposals, skipped, counts, coverage_before, test_method, ...}``.
    The pads carry the net but no copper to it — see the module docstring.
    """
    geo = geometry if geometry is not None else read_probe_geometry(pcb_path)
    fab: FabProfile | None = profile_for_board(fab_profile, pcb_path)  # #499
    test = resolve_test_profile(fab, test_method)
    before = dft_coverage(pcb_path, test_method=test.key, fab_profile=fab_profile,
                          must_cover_nets=must_cover_nets,
                          ignore_nets=ignore_nets, geometry=geo)
    targets = ([str(n) for n in nets] if nets is not None
               else list(before["must_cover_uncovered"]))
    want_side = (side or (test.preferred_side if test.single_side_fixture
                          else "F")).strip().upper()[0]
    dia = diameter_mm if diameter_mm is not None else max(
        test.min_test_point_diameter_mm, test.probe_diameter_mm * 1.5)
    radius = dia / 2.0
    # Centre-to-centre spacing actually enforced. The profile's pitch floor is
    # the fixture constraint; the pads must ALSO not sit inside each other's
    # probe keep-out, which on a fine-pitch flying-probe profile is the binding
    # one. Taking the max means the emitted board honours both.
    spacing = max(test.min_test_point_pitch_mm, dia + test.probe_keepout_mm)

    if geo.outline_bbox_mm is None:
        msg = (f"{geo.pcb} has no Edge.Cuts outline; test-point insertion needs "
               f"a board extent to place inside")
        raise ValueError(msg)
    x0, y0, x1, y1 = geo.outline_bbox_mm
    inset = radius + _EDGE_MARGIN_MM
    gx0, gy0, gx1, gy1 = x0 + inset, y0 + inset, x1 - inset, y1 - inset

    name_to_id = {name: nid for nid, name in geo.net_names.items() if name}
    net_pads: dict[str, list[tuple[float, float]]] = {}
    for p in geo.points:
        net_pads.setdefault(p.net, []).append(p.at_mm)

    # Occupancy: every existing probe point plus every proposal so far. The
    # pitch floor is enforced against BOTH, so a run of insertions can never
    # build a fixture it could not then be tested on.
    occupied: list[tuple[float, float]] = [p.at_mm for p in geo.points
                                           if p.kind in ("test_pad", "connector")]
    proposals: list[TestPointProposal] = []
    skipped: list[dict] = []
    index = _next_tp_index(geo)

    grid = (gx0, gy0, gx1, gy1)
    rules = clearance_rules.for_board(geo.pcb)
    for net in sorted(targets):
        net_id = name_to_id.get(net)
        if net_id is None:
            skipped.append({"net": net, "reason": "net not present on the board"})
            continue
        anchors = net_pads.get(net) or []
        if not anchors:
            skipped.append({"net": net,
                            "reason": "net has no pad on the board to place near"})
            continue
        best = _best_grid_position(grid, anchors, occupied, spacing, radius,
                                   want_side, geo, test,
                                   _foreign_via_discs(geo, net, radius, rules))
        if best is None:
            skipped.append({
                "net": net,
                "reason": (f"no grid position on {want_side} clears the "
                           f"{test.probe_keepout_mm}mm probe keep-out, other nets' "
                           f"vias, the {spacing}mm centre spacing and the board outline"),
            })
            continue
        score, cx, cy = best
        ref = f"TP{index}"
        index += 1
        occupied.append((cx, cy))
        proposals.append(TestPointProposal(
            ref=ref, net=net, net_id=net_id, at_mm=(cx, cy), side=want_side,
            diameter_mm=dia, distance_to_net_mm=score))

    return {
        "pcb": str(geo.pcb),
        "test_method": test.key,
        "fab_profile": fab.key if fab is not None else None,
        "side": want_side,
        "diameter_mm": dia,
        "pitch_floor_mm": test.min_test_point_pitch_mm,
        "centre_spacing_mm": spacing,
        "counts": {
            "targets": len(targets),
            "proposed": len(proposals),
            "skipped": len(skipped),
        },
        "targets": sorted(targets),
        "proposals": [p.to_dict() for p in proposals],
        "skipped": skipped,
        "coverage_before": before,
    }


_escape = sexpr.escape          # the shared KiCad string writer (SR-3518)


def emit_test_point(p: TestPointProposal, *, name_only: bool = False) -> str:
    """One ``kicad_mcp:TestPoint`` footprint block.

    ``name_only`` writes the pad's net as KiCad 10 does — ``(net "name")`` —
    for a board that carries no net table (SR-1905); the default is our
    emitter's ``(net N "name")``.

    Shaped exactly like ``pcb_writer._emit_mounting_hole``: a synthetic,
    no-library footprint with a deterministic UUID, excluded from BOM and
    pick-and-place and marked ``board_only`` (#1163), carrying one pad.
    Deliberately NOT routed through ``register_footprint`` — that would drag the part through
    ``_compute_pad_bbox`` (growing the board outline) and the netlist.

    The pad is SMD copper + mask with **no paste**: a test pad is bare metal
    for a probe, not a land for a part (this is what KiCad's own
    ``TestPoint:TestPoint_Pad_*`` footprints do).
    """
    from ..pcb_writer import _deterministic_uuid  # lazy: import cycle

    x, y = p.at_mm
    cu = "F.Cu" if p.side == "F" else "B.Cu"
    mask = "F.Mask" if p.side == "F" else "B.Mask"
    fab_layer = "F.Fab" if p.side == "F" else "B.Fab"
    # Text on a BACK layer must carry ``(justify mirror)`` or KiCad's DRC raises
    # ``nonmirrored_text_on_back_layer`` — measured, not assumed: the first
    # bottom-side test pad emitted here added exactly that violation type.
    justify = "" if p.side == "F" else "\n\t\t\t\t(justify mirror)"
    seed = f"testpoint:{p.ref}:{p.net}:{x:.4f}:{y:.4f}:{p.side}"
    net_ref = (f'"{_escape(p.net)}"' if name_only
               else f'{p.net_id} "{_escape(p.net)}"')
    return (
        f'\t(footprint "kicad_mcp:TestPoint"\n'
        f'\t\t(layer "{cu}")\n'
        f'\t\t(uuid "{_deterministic_uuid(seed)}")\n'
        f"\t\t(at {x:.4f} {y:.4f})\n"
        f"\t\t(attr smd board_only exclude_from_pos_files exclude_from_bom "
        f"allow_missing_courtyard)\n"
        f'\t\t(property "Reference" "{_escape(p.ref)}"\n'
        f"\t\t\t(at 0 0 0)\n"
        f'\t\t\t(layer "{fab_layer}")\n'
        f'\t\t\t(uuid "{_deterministic_uuid(seed + ":ref")}")\n'
        f"\t\t\t(effects\n"
        f"\t\t\t\t(font (size 1 1) (thickness 0.15))"
        f"{justify}\n"
        f"\t\t\t)\n"
        f"\t\t)\n"
        f'\t\t(pad "1" smd circle\n'
        f"\t\t\t(at 0 0)\n"
        f"\t\t\t(size {p.diameter_mm:g} {p.diameter_mm:g})\n"
        f'\t\t\t(layers "{cu}" "{mask}")\n'
        f"\t\t\t(net {net_ref})\n"
        f'\t\t\t(uuid "{_deterministic_uuid(seed + ":pad")}")\n'
        f"\t\t)\n"
        f"\t\t(embedded_fonts no)\n"
        f"\t)"
    )


def insert_test_points(
    pcb_path: Path | str,
    out_path: Path | str,
    **plan_kwargs,
) -> dict:
    """Plan test points for ``pcb_path`` and write ``out_path`` with them added.

    The input board is never modified; its ``.kicad_pro`` / ``.kicad_dru`` are
    copied beside ``out_path`` (``pro_out``, SR-3263). Zero proposals ⇒ ``out_path`` is a
    byte-identical copy of the input (the emitter's default-off contract, held
    on this path too). ``plan_kwargs`` are :func:`plan_test_points`'s.
    """
    src = Path(pcb_path)
    dst = Path(out_path)
    geo = plan_kwargs.pop("geometry", None) or read_probe_geometry(src)
    plan = plan_test_points(src, geometry=geo, **plan_kwargs)
    text = src.read_text()
    proposals = [
        TestPointProposal(
            ref=d["ref"], net=d["net"], net_id=d["net_id"],
            at_mm=(d["at_mm"][0], d["at_mm"][1]), side=d["side"],
            diameter_mm=d["diameter_mm"],
            distance_to_net_mm=d["distance_to_net_mm"])
        for d in plan["proposals"]
    ]
    if proposals:
        idx = text.rstrip().rfind("\n)")
        if idx < 0:
            msg = f"{src} does not end with a closing ')' — not a .kicad_pcb?"
            raise ValueError(msg)
        # The board's own dialect (SR-1905): a name-only token ⇒ no net table.
        blocks = "\n".join(
            emit_test_point(p, name_only=geo.net_tokens.get(p.net, "")[:1] == '"')
            for p in proposals)
        text = text[:idx + 1] + blocks + "\n)\n"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text)

    out = dict(plan)
    out["out_pcb"] = str(dst)
    # SR-3263: the new board keeps the input's project, or the re-route it needs
    # next refuses it as a detached board.
    out["pro_out"] = carry_project(dst, src)["project"]
    out["inserted"] = len(proposals)
    out["notes"] = [
        ("inserted test pads carry their net but no copper to it — the "
         "ratsnest picks them up and the router closes them; re-run the "
         "autorouter (or route the stubs) before ordering"),
    ]
    if proposals:
        from .feature_outline import report_features
        off: list[str] = []
        report_features(out, dst, off)          # #901: DRC does not look
        out["notes"] += off
    # #107: KiCad's own answer to loading the board it is handed back.
    return with_board_load(out, dst)


__all__ = [
    "BOOT_TOKENS",
    "ENABLE_TOKENS",
    "MUST_COVER_CLASSES",
    "RESET_TOKENS",
    "BoardProbeGeometry",
    "ProbePoint",
    "TestPointProposal",
    "dft_coverage",
    "emit_test_point",
    "insert_test_points",
    "net_class_of",
    "plan_test_points",
    "read_probe_geometry",
]
