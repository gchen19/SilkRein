"""dict -> ``BoardSpec`` parsing.

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

import math
from typing import Optional

from . import antenna_corners, silk_references
from .board_spec_density import (
    normalize_density,
)
from .board_spec_fabs import (
    get_fab_profile,
)
from .board_spec_impedance import (
    resolve_stackup,
)
from .board_spec_model import (
    _MATERIALS,
    BoardSpec,
    DesignRules,
    Fiducial,
    Keepout,
    MountingHole,
    StackupLayer,
)
from .board_spec_stackup import (
    _OZ_COPPER_MM,
    copper_layer_names,
)
from .board_spec_validate import (
    validate_against_fab,
)
from .fab_profile_name import resolve_fab_profile_name
from .impedance_width import parse_impedance_solve
from .outline_shape import has_arcs, parse_cutouts, parse_outline
from .spec_keys import check_board_keys

# --- dict → BoardSpec parsing ----------------------------------------------

# Any even copper count up to KiCad's 32-copper-layer ceiling. Per-fab
# reality is still enforced by FabProfile.supported_layers at compile time.
_MAX_COPPER_LAYERS = 32


_KEEPOUT_FLAG_NAMES = ("tracks", "vias", "pads", "copperpour", "footprints")


#: The spellings of "every copper layer" a keep-out may use.
_ALL_COPPER = ("all_copper", "*.Cu", "all")


def _keepout_layers(where: str, value, board_layers: int) -> str:
    """#1199: the copper layers of a keep-out, one comma-separated text whichever way the
    spec gives them (text or a list). A name the board does not have is refused: the zone
    would be on a layer that does not exist, and bar nothing."""
    if value is None or value == "":
        return "all_copper"
    if isinstance(value, str):
        names = [n for n in map(str.strip, value.split(",")) if n]
    else:
        listed = value if isinstance(value, (list, tuple)) else [value]
        names = [n.strip() if isinstance(n, str) else n for n in listed]
    if not names:
        msg = f"{where}.layers names no layer; leave it out for every copper layer"
        raise ValueError(msg)
    copper = copper_layer_names(board_layers)
    unknown = [n for n in names if n not in copper and n not in _ALL_COPPER]
    if unknown:
        msg = (f"{where}.layers: {', '.join(map(repr, unknown))} is no copper layer of this "
               f"{board_layers}-layer board ({', '.join(copper)}, or 'all_copper')")
        raise ValueError(msg)
    if any(n in _ALL_COPPER for n in names):
        return "all_copper"
    return ",".join(dict.fromkeys(names))


def _parse_keepout(i: int, raw: dict, board_layers: int = 2) -> Keepout:
    if not isinstance(raw, dict):
        raise ValueError(f"board.keepouts[{i}] must be a dict")
    if "name" not in raw or "rect_mm" not in raw:
        raise ValueError(f"board.keepouts[{i}] needs 'name' and 'rect_mm'")
    rect = raw["rect_mm"]
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        raise ValueError(
            f"board.keepouts[{i}].rect_mm must be [x0, y0, x1, y1]")
    x0, y0, x1, y1 = (float(v) for v in rect)
    if x0 == x1 or y0 == y1:
        raise ValueError(
            f"board.keepouts[{i}].rect_mm is degenerate (zero width or height)")
    flags = {}
    for key in _KEEPOUT_FLAG_NAMES:
        if key not in raw:
            continue
        val = str(raw[key])
        if val not in ("allowed", "not_allowed"):
            raise ValueError(
                f"board.keepouts[{i}].{key} must be 'allowed' or "
                f"'not_allowed', got {val!r}")
        flags[key] = val
    allow = raw.get("allow_nets") or []
    if not isinstance(allow, (list, tuple)):
        raise ValueError(f"board.keepouts[{i}].allow_nets must be a list")
    return Keepout(
        name=str(raw["name"]),
        rect_mm=(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)),
        layers=_keepout_layers(f"board.keepouts[{i}] ({str(raw['name'])!r})",
                               raw.get("layers"), board_layers),
        allow_nets=[str(n) for n in allow],
        **flags,
    )


def _parse_mounting_hole(i: int, raw: dict) -> MountingHole:
    if not isinstance(raw, dict):
        raise ValueError(f"board.mounting_holes[{i}] must be a dict")
    if "at_mm" not in raw or "diameter_mm" not in raw:
        raise ValueError(
            f"board.mounting_holes[{i}] needs 'at_mm' and 'diameter_mm'")
    at = raw["at_mm"]
    dia = float(raw["diameter_mm"])
    if dia <= 0:
        raise ValueError(f"board.mounting_holes[{i}].diameter_mm must be > 0")
    pad_d = raw.get("pad_diameter_mm")
    keepout = raw.get("keepout_diameter_mm")
    hole = MountingHole(
        at_mm=(float(at[0]), float(at[1])),
        diameter_mm=dia,
        ref=str(raw["ref"]) if raw.get("ref") is not None else None,
        plated=bool(raw.get("plated", False)),
        pad_diameter_mm=float(pad_d) if pad_d is not None else None,
        keepout_diameter_mm=float(keepout) if keepout is not None else None,
    )
    if keepout is not None and not (math.isfinite(hole.keepout_diameter_mm)
                                    and hole.keepout_diameter_mm >= hole.copper_diameter_mm):
        msg = (f"board.mounting_holes[{i}].keepout_diameter_mm ({keepout}) must be at least "
               f"the hole's own {hole.copper_diameter_mm:g} mm")
        raise ValueError(msg)
    return hole


def _parse_fiducial(i: int, raw: dict) -> Fiducial:
    if not isinstance(raw, dict):
        msg = f"board.fiducials[{i}] must be a dict"
        raise TypeError(msg)
    if "at_mm" not in raw:
        msg = f"board.fiducials[{i}] needs 'at_mm'"
        raise ValueError(msg)
    at = raw["at_mm"]
    copper = float(raw.get("copper_dia_mm", 1.0))
    mask = float(raw.get("mask_dia_mm", 2.0))
    if copper <= 0:
        msg = f"board.fiducials[{i}].copper_dia_mm must be > 0"
        raise ValueError(msg)
    # The mask opening has to be strictly larger than the dot or there is no
    # contrast ring at all — the camera would be looking at bare mask.
    if mask <= copper:
        msg = (f"board.fiducials[{i}].mask_dia_mm ({mask}) must exceed "
               f"copper_dia_mm ({copper}) — the mask opening has to clear "
               f"the dot")
        raise ValueError(msg)
    kind = str(raw.get("kind", "global"))
    if kind not in ("global", "local"):
        msg = f"board.fiducials[{i}].kind must be 'global' or 'local'"
        raise ValueError(msg)
    return Fiducial(
        at_mm=(float(at[0]), float(at[1])),
        ref=str(raw["ref"]) if raw.get("ref") is not None else None,
        copper_dia_mm=copper,
        mask_dia_mm=mask,
        kind=kind,
        owner=str(raw["owner"]) if raw.get("owner") is not None else None,
    )


def _parse_stackup_layer(i: int, raw: dict) -> StackupLayer:
    if not isinstance(raw, dict):
        raise ValueError(f"board.stackup[{i}] must be a dict")
    kind = str(raw.get("kind", ""))
    if kind not in ("copper", "dielectric"):
        raise ValueError(
            f"board.stackup[{i}].kind {kind!r} must be 'copper' or 'dielectric'")
    oz = raw.get("copper_weight_oz")
    if oz is not None:
        if kind != "copper":
            raise ValueError(
                f"board.stackup[{i}]: copper_weight_oz only applies to "
                f"copper layers")
        oz = float(oz)
        if oz <= 0:
            raise ValueError(
                f"board.stackup[{i}].copper_weight_oz must be > 0")
    # A copper layer may declare its weight instead of an explicit thickness
    # (the thickness is derived, 0.035 mm/oz, at resolve time).
    required = ["name", "kind"]
    if not (kind == "copper" and oz is not None):
        required.append("thickness_mm")
    for k in required:
        if k not in raw:
            raise ValueError(f"board.stackup[{i}] missing {k!r}")
    thickness = (float(raw["thickness_mm"]) if raw.get("thickness_mm") is not None
                 else round(_OZ_COPPER_MM * oz, 4))
    eps = raw.get("epsilon_r")
    mat = raw.get("material")
    preset = _MATERIALS.get(str(mat)) if mat is not None else None
    if kind == "dielectric" and eps is None and preset is None:
        raise ValueError(
            f"board.stackup[{i}] is a dielectric and must carry 'epsilon_r' "
            f"(explicitly, or via a known 'material' preset — one of "
            f"{sorted(_MATERIALS)}) so parse_stackup can classify it")
    return StackupLayer(
        name=str(raw["name"]), kind=kind,
        thickness_mm=thickness,
        material=str(raw["material"]) if raw.get("material") is not None else None,
        epsilon_r=float(eps) if eps is not None else None,
        loss_tangent=(float(raw["loss_tangent"])
                      if raw.get("loss_tangent") is not None else None),
        dielectric_type=str(raw.get("dielectric_type", "core")),
        copper_weight_oz=oz,
    )


def _parse_design_rules(raw: dict) -> DesignRules:
    if not isinstance(raw, dict):
        raise ValueError("board.design_rules must be a dict")
    def f(k: str) -> Optional[float]:
        v = raw.get(k)
        return float(v) if v is not None else None
    return DesignRules(
        min_track_width_mm=f("min_track_width_mm"),
        min_clearance_mm=f("min_clearance_mm"),
        min_via_diameter_mm=f("min_via_diameter_mm"),
        min_via_drill_mm=f("min_via_drill_mm"),
        min_annular_ring_mm=f("min_annular_ring_mm"),
        min_hole_mm=f("min_hole_mm"),
        # SR-2550: the resolver and the emitter always honoured this field; the
        # parser dropped it, so a spec could not ask for the fab's published
        # copper-to-hole floor (validate_against_fab holds it to that floor).
        min_hole_clearance_mm=f("min_hole_clearance_mm"),
        default_track_width_mm=f("default_track_width_mm"),
        default_clearance_mm=f("default_clearance_mm"),
        default_via_diameter_mm=f("default_via_diameter_mm"),
        default_via_drill_mm=f("default_via_drill_mm"),
    )


_DECOUPLER_PLANS = ("ref_order", "pitch_first")


def _decoupler_plan(raw) -> str:
    """SR-2947: ``board.backside_decoupler_plan``, default ``"ref_order"``."""
    plan = "ref_order" if raw is None else str(raw)
    if plan not in _DECOUPLER_PLANS:
        msg = f"board.backside_decoupler_plan must be one of {_DECOUPLER_PLANS}, got {raw!r}"
        raise ValueError(msg)
    return plan


def parse_stackup_source(raw: dict) -> str | None:
    """``board.stackup_source`` (SR-3112): ``"recommended"`` says ``recommend_stackup``
    picked ``board.fab_stackup``. It is a record, so it needs the name it records."""
    source = raw.get("stackup_source")
    if source is None:
        return None
    if source != "recommended":
        msg = f"board.stackup_source must be 'recommended' or absent, got {source!r}"
        raise ValueError(msg)
    if raw.get("fab_stackup") is None:
        msg = "board.stackup_source 'recommended' needs board.fab_stackup: it records who chose it"
        raise ValueError(msg)
    return "recommended"


def _ground_pour(raw) -> bool | None:
    """#163: ``board.ground_pour`` — ``true`` / ``false``, or absent for the default."""
    if raw is None or isinstance(raw, bool):
        return raw
    msg = f"board.ground_pour must be true or false, got {raw!r}"
    raise ValueError(msg)


def parse_board_spec(raw: dict, *, validate_fab: bool = True) -> BoardSpec:
    """Validate a ``board`` dict into a :class:`BoardSpec`.

    Raises ``ValueError`` on structural errors AND (when ``validate_fab``) on
    hard fab violations (sub-minimum trace etc.) — a bad board should fail at
    parse, not at fab time, matching how ``parse_spec`` rejects unknown
    footprints. Pass ``validate_fab=False`` to build the spec without the fab
    raise, e.g. when a validation tool wants to *report* the violations.
    """
    if not isinstance(raw, dict):
        raise ValueError(f"'board' must be a dict, got {type(raw).__name__}")
    check_board_keys(raw)

    layers = int(raw.get("layers", 2))
    if layers < 2 or layers % 2 != 0 or layers > _MAX_COPPER_LAYERS:
        raise ValueError(
            f"board.layers {layers} unsupported "
            f"(accepted: even counts 2-{_MAX_COPPER_LAYERS})")

    size = raw.get("size_mm")
    size_mm: Optional[tuple[float, float]] = None
    if size is not None:
        if not isinstance(size, (list, tuple)) or len(size) != 2:
            raise ValueError("board.size_mm must be [w, h]")
        size_mm = (float(size[0]), float(size[1]))
        if size_mm[0] <= 0 or size_mm[1] <= 0:
            raise ValueError("board.size_mm dimensions must be > 0")

    poly_raw = raw.get("outline_polygon")
    outline_polygon: Optional[list[tuple[float, float]]] = None
    if poly_raw is not None and not has_arcs(poly_raw):
        if not isinstance(poly_raw, (list, tuple)) or len(poly_raw) < 3:
            raise ValueError(
                "board.outline_polygon must be a list of >= 3 [x, y] vertices")
        pts: list[tuple[float, float]] = []
        for i, pt in enumerate(poly_raw):
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                raise ValueError(
                    f"board.outline_polygon[{i}] must be [x, y]")
            pts.append((float(pt[0]), float(pt[1])))
        outline_polygon = pts

    origin = raw.get("origin_mm", (0.0, 0.0))
    if not isinstance(origin, (list, tuple)) or len(origin) != 2:
        raise ValueError("board.origin_mm must be [x, y]")
    origin_mm = (float(origin[0]), float(origin[1]))
    rect = None if size_mm is None else (
        *origin_mm, origin_mm[0] + size_mm[0], origin_mm[1] + size_mm[1])
    outline_polygon, outline_edges = parse_outline(raw, outline_polygon, rect)
    cutouts = parse_cutouts(raw.get("cutouts"), outline_polygon, rect)

    mh_raw = raw.get("mounting_holes") or []
    if not isinstance(mh_raw, list):
        raise ValueError("board.mounting_holes must be a list")
    mounting_holes = [_parse_mounting_hole(i, m) for i, m in enumerate(mh_raw)]
    fid_raw = raw.get("fiducials") or []
    if not isinstance(fid_raw, list):
        msg = "board.fiducials must be a list"
        raise TypeError(msg)
    fiducials = [_parse_fiducial(i, f) for i, f in enumerate(fid_raw)]
    ko_raw = raw.get("keepouts") or []
    if not isinstance(ko_raw, list):
        raise ValueError("board.keepouts must be a list")
    keepouts = [_parse_keepout(i, k, layers) for i, k in enumerate(ko_raw)]

    stack_raw = raw.get("stackup")
    stackup: Optional[list[StackupLayer]] = None
    if stack_raw is not None:
        if not isinstance(stack_raw, list):
            raise ValueError("board.stackup must be a list")
        stackup = [_parse_stackup_layer(i, s) for i, s in enumerate(stack_raw)]

    dr_raw = raw.get("design_rules")
    design_rules = _parse_design_rules(dr_raw) if dr_raw is not None else None

    fab_profile = raw.get("fab_profile")
    if fab_profile is not None:
        # #499: a fab's name resolves to its profile for these layers.
        fab_profile = resolve_fab_profile_name(str(fab_profile), layers).key
        profile = get_fab_profile(fab_profile)
        if layers not in profile.supported_layers:
            raise ValueError(
                f"board.layers {layers} not supported by fab_profile "
                f"{fab_profile!r} (supports {list(profile.supported_layers)})")

    imp_targets = raw.get("impedance_targets") or []
    if not isinstance(imp_targets, list):
        raise ValueError("board.impedance_targets must be a list")

    def _positive(key: str) -> Optional[float]:
        v = raw.get(key)
        if v is None:
            return None
        v = float(v)
        if v <= 0:
            raise ValueError(f"board.{key} must be > 0")
        return v

    # SR-352: density / technology class. Accepts "tech_class" as an alias;
    # normalize_density raises on anything outside PASSIVE_DENSITY_LEVELS.
    density_raw = raw.get("density", raw.get("tech_class"))
    density = normalize_density(density_raw)

    board = BoardSpec(
        layers=layers,
        size_mm=size_mm,
        outline_polygon=outline_polygon,
        outline_edges=outline_edges,
        cutouts=cutouts,
        origin_mm=origin_mm,
        mounting_holes=mounting_holes,
        fiducials=fiducials,
        keepouts=keepouts,
        stackup=stackup,
        fab_stackup=(str(raw["fab_stackup"])
                     if raw.get("fab_stackup") is not None else None),
        design_rules=design_rules,
        fab_profile=fab_profile,
        controlled_impedance=bool(raw.get("controlled_impedance", False)),
        impedance_targets=[dict(t) for t in imp_targets],
        impedance_solve=parse_impedance_solve(raw),
        layers_declared=raw.get("layers") is not None,
        fab_profile_requested=(None if raw.get("fab_profile") is None
                               else str(raw["fab_profile"])),
        stackup_source=parse_stackup_source(raw),
        target_thickness_mm=_positive("target_thickness_mm"),
        copper_weight_oz=_positive("copper_weight_oz"),
        inner_copper_weight_oz=_positive("inner_copper_weight_oz"),
        surface_finish=str(raw.get("surface_finish", "None")),
        mask_thickness_mm=(_positive("mask_thickness_mm")
                           if raw.get("mask_thickness_mm") is not None else 0.01),
        mask_epsilon_r=_positive("mask_epsilon_r"),
        mask_over_laminate_mm=_positive("mask_over_laminate_mm"),
        density=density,
        backside_decouplers=bool(raw.get("backside_decouplers", False)),
        backside_decoupler_plan=_decoupler_plan(raw.get("backside_decoupler_plan")),
        ground_pour=_ground_pour(raw.get("ground_pour")),
        enforce_antenna_corners=antenna_corners.parse(raw.get("enforce_antenna_corners")),
        silk_references=silk_references.parse(raw.get("silk_references")),
    )

    # An infeasible thickness target (or a stackup that can't resolve at all)
    # should fail at parse, not at emit — resolve once to surface it.
    # (SR-2553: likewise a ``fab_stackup`` the profile does not offer.)
    if board.target_thickness_mm is not None or board.fab_stackup is not None:
        resolve_stackup(board)

    # Fail loudly on hard fab violations at parse time.
    if validate_fab:
        report = validate_against_fab(board)
        if report["violations"]:
            msgs = "; ".join(v["message"] for v in report["violations"])
            raise ValueError(
                f"board violates fab profile {report['profile']}: {msgs}")

    return board
