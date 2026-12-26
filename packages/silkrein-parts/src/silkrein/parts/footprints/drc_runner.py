"""Run ``kicad-cli pcb drc`` against a single ``.kicad_mod`` file.

Builds a minimal synthetic ``.kicad_pcb`` that wraps the footprint, assigns
each pad to its own net (so DRC sees pin-to-pin clearance, not same-net
copper merging), then invokes KiCad's own DRC engine.

This is the authoritative complement to
:mod:`~silkrein.parts.footprints.validate` — slower (~1 s/footprint including
KiCad startup) but KiCad's own clearance, short-circuit, drill and mask rules.

The pads go onto the board as the file writes them: angle, corner radius, slot,
drill offset, custom primitives, chamfers and layers. They used to be rebuilt
from a few fields, so a turned pad was graded unturned and a custom pad as its
anchor alone (#575). Copper and mask drawn by the footprint itself, its mask
margins and its declared net ties go along too; silk, fab and text do not.

The board is graded against declared limits (:func:`_fab_rules`), written into a
``.kicad_pro`` beside it: what an advanced fab process can make, taken from the
repo's own fab profile. KiCad's built-in 0.2 mm clearance, used before, failed
every 0.4 mm pitch package KiCad itself ships.

Returns a :class:`DrcResult`. ``checked`` says whether DRC ran at all: a board
kicad-cli could not load is not a clean footprint, and not a bad one either.
"""
from __future__ import annotations

import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sexpdata
from silkrein.core import sexpr
from silkrein.core.authoring.board_spec_fabs import get_fab_profile
from silkrein.core.authoring.project_writer import build_pro
from silkrein.core.unrun_check import TOOL_FAILURES, unrun
from silkrein.parts.footprints.pad_land import pads_box
from silkrein.parts.footprints.parse import Pad, parse_kicad_mod
from silkrein.parts.footprints.shared_pads import may_coincide, pad_signals

_PCB_FORMAT_VERSION = 20241229
_SHEET_UUID = "00000000-0000-0000-0000-000000000001"

# The process a lone footprint is graded for. A footprint does not know its
# board, so the limit is the tightest process a normal buyer can order: 0.4 mm
# pitch parts are ordinary and leave under 0.2 mm between lands.
_FAB_PROFILE = "jlcpcb_hdi_6layer"

# What a pad node carries that DRC reads. ``net``, ``uuid``, pin names and
# tokens newer than the board format stay behind.
_PAD_TOKENS = frozenset({
    "at", "size", "rect_delta", "drill", "layers", "roundrect_rratio",
    "chamfer_ratio", "chamfer", "options", "primitives", "clearance",
    "solder_mask_margin", "solder_paste_margin", "solder_paste_margin_ratio"})
_FOOTPRINT_TOKENS = frozenset({
    "attr", "clearance", "solder_mask_margin", "solder_paste_margin",
    "solder_paste_margin_ratio", "net_tie_pad_groups"})
_DRAWN_LAYERS = frozenset({"F.Cu", "B.Cu", "F.Mask", "B.Mask"})
_SHAPES = frozenset({"fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_curve"})


_PCB_LAYERS = """\
  (layers
    (0 "F.Cu" signal)
    (31 "B.Cu" signal)
    (32 "B.Adhes" user "B.Adhesive")
    (33 "F.Adhes" user "F.Adhesive")
    (34 "B.Paste" user)
    (35 "F.Paste" user)
    (36 "B.SilkS" user "B.Silkscreen")
    (37 "F.SilkS" user "F.Silkscreen")
    (38 "B.Mask" user)
    (39 "F.Mask" user)
    (40 "Dwgs.User" user "User.Drawings")
    (41 "Cmts.User" user "User.Comments")
    (42 "Eco1.User" user "User.Eco1")
    (43 "Eco2.User" user "User.Eco2")
    (44 "Edge.Cuts" user)
    (45 "Margin" user)
    (46 "B.CrtYd" user "B.Courtyard")
    (47 "F.CrtYd" user "F.Courtyard")
    (48 "B.Fab" user)
    (49 "F.Fab" user)
  )
"""


@dataclass
class DrcViolation:
    """One reported DRC issue."""
    severity: str           # "error" | "warning" | "exclusion"
    kind: str               # KiCad's rule type ID, e.g. "clearance", "shorting_items"
    description: str
    items: list[dict] = field(default_factory=list)


@dataclass
class DrcResult:
    """Outcome of running KiCad's DRC engine on a synthetic PCB containing
    just the footprint under test.

    ``ok`` is True only when DRC ran and reported no error. ``checked`` is False
    when it did not run; ``error`` then says why, and ``check_error`` is set when
    the cause is a defect of this check (:mod:`silkrein.core.unrun_check`)."""
    ok: bool
    pcb_path: Path | None
    report: dict | None
    violations: list[DrcViolation] = field(default_factory=list)
    unconnected: int = 0
    parity: int = 0
    error: str | None = None
    checked: bool = True
    check_error: dict | None = None

    def hard_violations(self) -> list[DrcViolation]:
        """Filter to error-severity items only — warnings (e.g. silk-over-mask
        cosmetic issues we don't care about for a single footprint) are kept
        in ``violations`` but excluded here."""
        return [v for v in self.violations if v.severity == "error"]


def _dump(node: Any) -> str:
    # the emitter's writer; imported here because it pulls in the board emitter
    from silkrein.parts.authoring.library_footprint import _dump_node
    return _dump_node(node, 2)


def _pad_text(node: list, net_id: int, net_name: str) -> str:
    """A ``(pad …)`` node of a ``.kicad_mod`` as a board pad on one net."""
    kept = [c for c in node[4:] if sexpr.tag_of(c) in _PAD_TOKENS]
    net = [sexpdata.Symbol("net"), net_id, str(net_name)]
    return _dump([node[0], str(sexpr._sym(node[1]) or node[1]), *node[2:4], *kept, net])


def _footprint_extras(root: list) -> Iterable[str]:
    """The footprint-level nodes DRC reads: settings, and drawn copper / mask."""
    for child in root[1:]:
        tag = sexpr.tag_of(child)
        if tag in _FOOTPRINT_TOKENS or (
                tag in _SHAPES and str(sexpr._sym(sexpr.value_of(child, "layer"))
                                       or sexpr.value_of(child, "layer")) in _DRAWN_LAYERS):
            yield _dump([c for c in child if sexpr.tag_of(c) not in ("uuid", "tstamp")])


def _fab_rules() -> tuple[dict, dict]:
    """``(design rules, net settings)`` of the graded board, from the profile."""
    fab = get_fab_profile(_FAB_PROFILE)
    rules = {
        "min_clearance": fab.min_clearance_mm,
        "min_track_width": fab.min_track_width_mm,
        "min_through_hole_diameter": fab.min_hole_mm,
        "min_via_annular_width": fab.min_annular_ring_mm,
        "min_hole_clearance": fab.min_hole_clearance_floor_mm,
    }
    default = {"name": "Default", "clearance": fab.min_clearance_mm,
               "track_width": fab.min_track_width_mm,
               "via_diameter": fab.min_via_diameter_mm, "via_drill": fab.min_via_drill_mm}
    return rules, {"classes": [default], "meta": {"version": 4}}


def _build_synthetic_pcb(kicad_mod_path: Path) -> tuple[str, dict[str, int]]:
    """Construct the .kicad_pcb text. Returns (pcb_text, net_id_by_pad_number)."""
    text = Path(kicad_mod_path).read_text(encoding="utf-8")
    fp = parse_kicad_mod(kicad_mod_path, text=text)
    root = sexpr.loads(text)
    nodes = [c for c in root[1:] if sexpr.tag_of(c) == "pad"]
    if not fp.pads:
        raise ValueError(f"footprint has no pads: {kicad_mod_path}")

    # Stable net-id allocation: each distinct pad NUMBER gets one net,
    # UNLESS two differently-numbered pads share the same physical
    # position AND the same signal by standard (USB-C "A1 + B12 both at
    # x=-3.2 for GND" convention, ``shared_pads``) — those must share a net
    # so DRC doesn't spuriously flag them as shorts. Coincident pads of
    # different signals keep their own nets: that IS a short (SR-3051). The
    # grouping key is the (x, y) position to ±0.001 mm; pads on different
    # layers but at the same (x, y) still group together because most
    # multi-layer pads are physically through-holes.
    signals = pad_signals(fp)
    coords_to_canonical: dict[tuple[float, float], Pad] = {}
    canonical_number_for_pad: dict[int, str] = {}
    distinct_numbers: list[str] = []
    seen = set()
    for idx, pad in enumerate(fp.pads):
        if not pad.number:
            continue
        coord_key = (round(pad.position_mm[0], 3), round(pad.position_mm[1], 3))
        first = coords_to_canonical.get(coord_key)
        if first is None or not may_coincide(signals, first, pad):
            coords_to_canonical[coord_key] = first = pad
        canonical = first.number
        canonical_number_for_pad[idx] = canonical
        if canonical not in seen:
            seen.add(canonical)
            distinct_numbers.append(canonical)
    net_id_by_number = {n: i + 1 for i, n in enumerate(distinct_numbers)}

    # Board outline: bbox of all pads plus a 5mm margin.
    margin = 5.0
    left, top, right, bottom = pads_box(fp.pads)
    x_min, x_max = left - margin, right + margin
    y_min, y_max = top - margin, bottom + margin

    # Center the board around (50, 50) so it sits in a positive coord range.
    cx_shift = 50.0 - (x_min + x_max) / 2
    cy_shift = 50.0 - (y_min + y_max) / 2
    x_min, x_max = x_min + cx_shift, x_max + cx_shift
    y_min, y_max = y_min + cy_shift, y_max + cy_shift

    net_lines = ['  (net 0 "")', *(
        f"  (net {net_id_by_number[n]} {sexpr.quote(f'Net-(P1-{n})')})"
        for n in distinct_numbers)]

    # Pads with no pin number (mechanical mount tabs, shield pads) get net 0
    # — KiCad's "no net" sentinel. They still participate in clearance checks
    # but aren't bound to any signal. Matches KiCad's stock USB-C / FFC
    # convention (see Connector_USB.pretty/USB_C_Receptacle_GCT_*).
    pad_lines = []
    for idx, node in enumerate(nodes):
        number = canonical_number_for_pad.get(idx)
        pad_lines.append(
            _pad_text(node, 0, "") if number is None
            else _pad_text(node, net_id_by_number[number], f"Net-(P1-{number})"))

    edge_cuts = [
        (f'  (gr_line (start {x_min} {y_min}) (end {x_max} {y_min}) '
        f'(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))'),
        (f'  (gr_line (start {x_max} {y_min}) (end {x_max} {y_max}) '
        f'(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))'),
        (f'  (gr_line (start {x_max} {y_max}) (end {x_min} {y_max}) '
        f'(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))'),
        (f'  (gr_line (start {x_min} {y_max}) (end {x_min} {y_min}) '
        f'(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))'),
    ]

    pcb_text = (
        f'(kicad_pcb (version {_PCB_FORMAT_VERSION}) (generator "kicad_mcp_drc_wrapper")\n'
        f'  (general (thickness 1.6))\n'
        f'  (paper "A4")\n'
        f'{_PCB_LAYERS}'
        f'  (setup\n'
        f'    (pad_to_mask_clearance 0)\n'
        f'  )\n'
        + "\n".join(net_lines) + "\n"
        + "\n".join(edge_cuts) + "\n"
        + f'  (footprint {sexpr.quote(fp.name or "test")} (layer "F.Cu") (uuid "{_SHEET_UUID}") (at {cx_shift} {cy_shift})\n'
        + "\n".join(_footprint_extras(root)) + "\n"
        + "\n".join(pad_lines) + "\n"
        + "  )\n"
        + ")\n"
    )
    return pcb_text, net_id_by_number


def _unchecked(error: str, *, check_error: dict | None = None,
               pcb_path: Path | None = None) -> DrcResult:
    return DrcResult(ok=False, pcb_path=pcb_path, report=None, error=error,
                     checked=False, check_error=check_error)


def run_drc(
    kicad_mod_path: Path | str, *,
    work_dir: Path | None = None,
    keep_artifacts: bool = False,
) -> DrcResult:
    """Run ``kicad-cli pcb drc`` against a synthetic PCB containing only
    the given footprint. Each pad on its own net so any pad-to-pad
    clearance violation is reported as a hard short.

    A missing kicad-cli raises ``FileNotFoundError``; any other reason DRC did
    not run comes back as ``checked=False`` with the reason in ``error``.

    ``work_dir`` lets the caller pick where the synthetic .kicad_pcb +
    .drc.json land; defaults to a TemporaryDirectory cleaned up on
    return. Set ``keep_artifacts=True`` to retain them for inspection.
    """
    from silkrein.core.cli import KiCadCli

    kicad_mod_path = Path(kicad_mod_path)
    if not kicad_mod_path.is_file():
        return _unchecked(f"kicad_mod not found: {kicad_mod_path}")

    try:
        pcb_text, _ = _build_synthetic_pcb(kicad_mod_path)
    except Exception as e:  # noqa: BLE001 — unrun() tells a defect from a bad file
        rec = unrun(e, expected=(ValueError, UnicodeDecodeError, *TOOL_FAILURES),
                    what="footprint DRC board")
        return _unchecked(f"synthetic-PCB build failed: {rec['reason']}",
                          check_error=rec.get("check_error"))

    ctx = (
        tempfile.TemporaryDirectory()
        if work_dir is None and not keep_artifacts
        else None
    )
    if ctx is not None:
        work_root = Path(ctx.name)
    elif work_dir is not None:
        work_root = Path(work_dir)
        work_root.mkdir(parents=True, exist_ok=True)
    else:
        # SR-867 audit — reached only when ``keep_artifacts=True``: a DECLARED
        # keep, which is the shape the openEMS ``keep_sim_dir`` flag copies.
        # The default path above is a self-cleaning ``TemporaryDirectory``.
        work_root = Path(tempfile.mkdtemp(prefix="kicad_mcp_drc_"))

    try:
        pcb_path = work_root / f"{kicad_mod_path.stem}.kicad_pcb"
        pcb_path.write_text(pcb_text)
        rules, net_settings = _fab_rules()
        build_pro(pcb_path.with_suffix(".kicad_pro"), sheet_uuid=_SHEET_UUID,
                  design_rules=rules, net_settings=net_settings)
        kept = pcb_path if (keep_artifacts or work_dir is not None) else None
        cli = KiCadCli()        # FileNotFoundError when kicad-cli is missing
        try:
            result = cli.drc(pcb_path, schematic_parity=False, rules_from=pcb_path)
        except (*TOOL_FAILURES, ValueError) as e:
            return _unchecked(f"kicad-cli pcb drc did not run: {type(e).__name__}: {e}",
                              pcb_path=kept)
        report = result.report
        if not result.ok or not isinstance(report, dict):
            # Only a failure exits non-zero: violations alone do not.
            said = (result.stderr or result.stdout or "").strip()[-200:]
            return _unchecked(
                f"kicad-cli pcb drc gave no verdict (exit {result.returncode}): {said}",
                pcb_path=kept)

        violations_raw = report.get("violations") or []
        violations = [DrcViolation(
            severity=v.get("severity", "warning"),
            kind=v.get("type", "unknown"),
            description=v.get("description", ""),
            items=v.get("items", []) or [],
        ) for v in violations_raw]

        return DrcResult(
            ok=not any(v.severity == "error" for v in violations),
            pcb_path=kept,
            report=report,
            violations=violations,
            unconnected=len(report.get("unconnected_items") or []),
            parity=len(report.get("schematic_parity") or []),
        )
    finally:
        if ctx is not None:
            ctx.cleanup()
