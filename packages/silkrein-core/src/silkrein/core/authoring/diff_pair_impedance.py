"""SR-2641 — differential net classes carry a target impedance, and on a
controlled-impedance board their width is solved from the stackup.

Before: ``DiffPair_USB`` was the constant 0.20 mm width / 0.15 mm gap
(:mod:`..analysis.layout_rules_classes`) on every board. On a
``build_project`` 4-layer ``jlcpcb_4layer`` board that geometry on F.Cu is
101.5 Ω where USB 2.0 wants 90 Ω, and nothing in the project said 90 Ω was
meant, so ``generate_impedance_coupons`` could only report ``target_declared:
false`` and the analysis had no target to compare against.

Now, on a board with ``controlled_impedance``:

* every differential class with a target — ``DiffPair_USB`` defaults to 90 Ω
  (the USB 2.0 figure); any class or pair can be given one with a
  ``board.impedance_targets`` entry ``{"netclass": "DiffPair_USB" | "pair":
  ["P", "N"], "zdiff": 90, "gap_mm"?: 0.15, "layer"?: "F.Cu"}`` — has its
  ``diff_pair_width`` / ``track_width`` solved at its gap on the board's own
  stackup;
* the target is recorded in the ``.kicad_dru`` as a rule named
  ``zdiff<ohm>_<class>`` conditioned on the class, constraining ``track_width``
  (min = the class's narrowest pad, the SR-546 neck; opt = max = the solved
  width) and ``diff_pair_gap`` (opt = the gap), so KiCad's DRC checks the
  width and the coupon tool / analysis can read the target back
  (:func:`diff_targets_from_dru`). An ``opt`` alone is checked by nothing: the
  gap band, uncoupled-length and skew rules that hold the legs together are
  :mod:`.diff_pair_coupling`'s (#687).

A board without ``controlled_impedance`` is untouched: the fab does not hold
impedance there, so a solved width would be a claim nobody makes.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..sexpr_strings import dru_literal, read_dru_literal
from .impedance_width import DEFAULT_RULE_LAYER, DRU_LAYER_CLAUSE_RE, dru_layer_clause

#: Class -> default differential target (Ω) when the board declares
#: controlled impedance and names no target for it. USB 2.0 HS: 90 Ω ±15 %.
DEFAULT_DIFF_TARGETS: dict[str, float] = {"DiffPair_USB": 90.0}

_ZDIFF_KEYS = ("zdiff", "zdiff_ohm", "z_diff", "z_diff_ohm")


def is_differential_target(t) -> bool:
    """A ``board.impedance_targets`` entry that names a differential target —
    the single-ended stackup back-solve skips these."""
    return isinstance(t, dict) and (
        any(t.get(k) is not None for k in _ZDIFF_KEYS) or bool(t.get("pair")))


def _zdiff(t: dict):
    for k in _ZDIFF_KEYS:
        if t.get(k) is not None:
            return float(t[k])
    return None


def target_zdiff(t: dict) -> float | None:
    """The Zdiff a differential ``impedance_targets`` entry asks for (its
    ``zdiff`` key or an alias); ``None`` when it gives none or not a number."""
    try:
        return _zdiff(t)
    except (TypeError, ValueError):
        return None


def _diff_classes(classes: list[dict]) -> dict[str, dict]:
    return {str(c.get("name")): c for c in classes if c.get("diff_pair_gap")}


def diff_pair_targets(board, classes: list[dict], patterns: list[dict],
                      warnings: list[str] | None = None,
                      entries: dict[str, dict] | None = None) -> list[dict]:
    """The differential targets for this board: ``[{netclass, zdiff_ohm,
    gap_mm, layer, source}]``. Empty unless ``board.controlled_impedance``.
    Declared entries replace a class's default; one that names no differential
    class is skipped and said so in ``warnings``. ``entries``, when given, gets
    ``{netclass: the declared entry as the spec wrote it}`` (SR-2555)."""
    if not getattr(board, "controlled_impedance", False):
        return []
    diff = _diff_classes(classes)
    net_class = {p.get("pattern"): p.get("netclass") for p in patterns}
    out: dict[str, dict] = {name: {
        "netclass": name, "zdiff_ohm": z, "gap_mm": float(diff[name]["diff_pair_gap"]),
        "layer": "F.Cu", "source": "default"}
        for name, z in DEFAULT_DIFF_TARGETS.items() if name in diff}
    for t in getattr(board, "impedance_targets", None) or ():
        if not is_differential_target(t):
            continue
        cname = t.get("netclass")
        if cname is None and t.get("pair"):
            got = {net_class.get(str(n)) for n in t["pair"]}
            cname = got.pop() if len(got) == 1 else None
        z = _zdiff(t)
        if cname not in diff or z is None:
            if warnings is not None:
                warnings.append(
                    f"differential impedance target {t!r} skipped: it needs a "
                    f"'zdiff' and a 'netclass' (or a 'pair' of nets) that is a "
                    f"differential class ({sorted(diff) or 'none on this board'})")
            continue
        if entries is not None:
            entries[cname] = t
        out[cname] = {"netclass": cname, "zdiff_ohm": z,
                      "gap_mm": float(t.get("gap_mm") or diff[cname]["diff_pair_gap"]),
                      "layer": str(t.get("layer") or "F.Cu"), "source": "declared"}
    return list(out.values())


def _geometry(board, layer: str):
    from ..analysis.tline import layer_geometry
    from .board_spec_mask import analysis_stack
    return layer_geometry(analysis_stack(board), layer)


def zdiff_of(geo: dict, width: float, gap: float) -> float | None:
    """Zdiff of an edge-coupled pair on ``geo`` (:func:`layer_geometry`), at the
    trace's own offset between its planes (SR-3037); ``None`` outside the range
    the pair model was validated on. It is the LINE's Zdiff (SR-3120): under the
    solder mask on an outer layer whose stackup declares one, the figure the
    width solve targets."""
    from ..analysis.tline import OutsideModelRange, line_zdiff_for
    try:
        return line_zdiff_for(geo, width, gap)
    except OutsideModelRange:
        return None


def _solved_for(geo: dict, width: float, gap: float) -> dict:
    """``solved_for`` (``"masked"`` | ``"bare_copper"``) of an outer-layer pair
    and, under a declared mask, both figures (SR-3120)."""
    from ..analysis.tline import OutsideModelRange, line_reading, solved_for_fields
    try:
        return solved_for_fields(line_reading(geo, width, gap))
    except OutsideModelRange:
        return {}


def solve_diff_width(geo: dict, zdiff: float, gap: float) -> float:
    """The width that gives ``zdiff`` at ``gap`` (Zdiff falls with width). Not
    range-checked: ask :func:`zdiff_of` about the width that comes back."""
    from ..analysis.tline import solve_width_for_geometry
    return solve_width_for_geometry(geo, zdiff, gap)


def _r2(z: float | None) -> float | None:
    return None if z is None else round(z, 2)


def _unsolved(tgt: dict, geo: dict, width: float) -> dict | None:
    """The refusal record for a class whose solved pair misses its target or
    falls outside the pair model's range; ``None`` when the solve stands."""
    from ..analysis.tline import geometry_model, geometry_out_of_range
    bad = geometry_out_of_range(geo, width, tgt["gap_mm"])
    got = None if bad else zdiff_of(geo, width, tgt["gap_mm"])
    if got is not None and abs(got / tgt["zdiff_ohm"] - 1.0) <= 0.02:
        return None
    why = ("; ".join(bad) if bad else
           f"no width between 0.02 and 10 mm gives it (the nearest is {got:.1f} ohm)")
    return {**tgt, "kind": geo["kind"], "status": (
        "outside_model_range" if bad else "unreachable"), "warning": (
        f"differential target for {tgt['netclass']!r}: {tgt['zdiff_ohm']:g} ohm at a "
        f"{tgt['gap_mm']:g} mm gap on {tgt['layer']} is not solved — {why} "
        f"({geometry_model(geo, differential=True)}); the class keeps its "
        f"template width")}


def solve_diff_pair_classes(board, classes: list[dict], patterns: list[dict]) -> list[dict]:
    """Solve each targeted differential class IN PLACE (``diff_pair_width``,
    ``track_width``, ``diff_pair_gap``); one record per class:
    ``{netclass, zdiff_ohm, gap_mm, layer, kind, width_mm, template_width_mm,
    template_gap_mm, template_zdiff_ohm, achieved_zdiff_ohm, source}``. A target that could not
    be solved is a record with a ``warning`` and no ``width_mm``. A solved one
    also names the class's ``pairs`` and their ``max_uncoupled_mm`` /
    ``max_skew_mm`` (:func:`.diff_pair_coupling.note_pairs`).

    On an outer layer the record says which figure the width was solved for
    (SR-3120): ``solved_for: "masked"`` with ``mask``, ``achieved_bare_ohm`` and
    ``achieved_masked_ohm`` when the stackup declares a solder mask,
    ``"bare_copper"`` when it does not.

    SR-2555: with ``board.impedance_solve: "width"`` (the default) a DECLARED target goes
    through :mod:`.diff_pair_held` instead — gap from the caller or the fab's
    clearance, width and gap bounded by the fab's floors, a refusal that writes
    nothing. A class's built-in default target, and every target under
    ``"height"``, is solved as before — unless the solved width is below the fab's
    track floor or the gap below its clearance floor (SR-3161): then the target
    goes through the same bounded rule (:func:`.diff_pair_held.bounded_class_target`,
    record ``floor_bounded: True``), starting from the class gap, instead of
    writing a pair the fab cannot make and raising the gap after the solve."""
    from .diff_pair_held import bounded_class_target, pair_floors
    from .impedance_width import holds_stackup
    floors = None
    by_name = _diff_classes(classes)
    skipped: list[str] = []
    records: list[dict] = []
    entries: dict[str, dict] = {}
    held = holds_stackup(board)
    for tgt in diff_pair_targets(board, classes, patterns, skipped, entries):
        cls = by_name[tgt["netclass"]]
        if held and tgt["source"] == "declared":
            from .diff_pair_held import apply_declared_target
            records.append(apply_declared_target(
                board, tgt, entries[tgt["netclass"]], cls))
            continue
        geo = _geometry(board, tgt["layer"])
        if geo is None:
            records.append({**tgt, "warning": (
                f"differential target for {tgt['netclass']!r}: layer {tgt['layer']!r} "
                f"has no reference plane in the stackup — not solved")})
            continue
        old_w = float(cls.get("diff_pair_width") or cls.get("track_width"))
        old_gap = float(cls["diff_pair_gap"])
        # 1 um: the DSN Freerouting reads carries no finer width, and a 0.2579 rule
        # max flags its 0.258 track (rounding moves Zdiff < 0.2 ohm)
        w = round(solve_diff_width(geo, tgt["zdiff_ohm"], tgt["gap_mm"]), 3)
        floors = floors or pair_floors(board)
        if (w < floors["track_mm"] - 1e-9) or (tgt["gap_mm"] < floors["gap_mm"] - 1e-9):
            records.append(bounded_class_target(     # SR-3161: never below a floor
                board, tgt, entries.get(tgt["netclass"]), cls, floors))
            continue
        refused = _unsolved(tgt, geo, w)
        if refused is not None:
            records.append(refused)
            continue
        cls["diff_pair_width"] = cls["track_width"] = w
        cls["diff_pair_gap"] = tgt["gap_mm"]
        records.append({**tgt, "kind": geo["kind"], "width_mm": w,
                        "template_width_mm": old_w, "template_gap_mm": old_gap,
                        "template_zdiff_ohm": _r2(zdiff_of(geo, old_w, old_gap)),
                        "achieved_zdiff_ohm": _r2(zdiff_of(geo, w, tgt["gap_mm"])),
                        **_solved_for(geo, w, tgt["gap_mm"])})
    from .board_spec_rules import resolve_design_rules
    from .diff_pair_coupling import note_pairs
    from .wide_track import note_wide_pair
    for r in records:
        if "width_mm" in r:
            note_wide_pair(r, entries.get(r["netclass"]), _geometry(board, r["layer"]),
                           resolve_design_rules(board).default_track_width_mm, board.layers,
                           (floors or pair_floors(board))["gap_mm"])
            note_pairs(r, [str(p.get("pattern")) for p in patterns
                           if p.get("netclass") == r["netclass"]],
                       entries.get(r["netclass"]))
    return records + [{"netclass": None, "warning": w} for w in skipped]


def diff_pair_warnings(records: list[dict]) -> list[str]:
    """The skip warnings, plus one line per solved class whose template width
    missed its target by more than 10 % (what the board would have shipped)."""
    out = [r["warning"] for r in records if r.get("warning")]
    out.extend(n for r in records for n in r.get("notes") or ())
    missed = [r for r in records if "width_mm" in r
              and r["template_zdiff_ohm"] is not None
              and abs(r["template_zdiff_ohm"] - r["zdiff_ohm"]) > 0.1 * r["zdiff_ohm"]]
    out.extend(
        f"net class {r['netclass']!r}: {r['template_width_mm']:g} mm at a "
        f"{r['template_gap_mm']:g} mm gap is {r['template_zdiff_ohm']:g} ohm on "
        f"this stackup; solved to {r['width_mm']:g} mm at a {r['gap_mm']:g} mm "
        f"gap for the {r['zdiff_ohm']:g} ohm target ({r['source']})"
        for r in missed)
    return out


def diff_pair_dru_rules(records: list[dict], neck_for_class=None) -> list[str]:
    """One ``(rule "zdiff<ohm>_<class>" …)`` per solved class — the durable
    record of the target, and a width constraint KiCad's DRC enforces (the gap
    here is the router's aim; :mod:`.diff_pair_coupling` writes its limits).
    ``neck_for_class(name) -> float | None`` is the SR-546 neck at the pads.
    A class solved off F.Cu carries a ``(layer …)`` clause (SR-3162,
    :func:`.impedance_width.dru_layer_clause`)."""
    blocks = []
    for r in records:
        w = r["width_mm"]
        neck = neck_for_class(r["netclass"]) if neck_for_class else None
        lo = min(w, float(neck)) if neck else w
        name = re.sub(r"[^A-Za-z0-9]+", "_", f"zdiff{r['zdiff_ohm']:g}_{r['netclass']}")
        blocks.append(
            f'(rule "{name}"\n'
            f"\t(condition \"A.NetClass == '{dru_literal(r['netclass'])}'\")\n"
            + dru_layer_clause(r.get("layer"))
            + f"\t(constraint track_width (min {lo:.4g}mm) (opt {w:.4g}mm) (max {w:.4g}mm))\n"
            f"\t(constraint diff_pair_gap (opt {r['gap_mm']:.4g}mm)))")
    return blocks


_DRU_ZDIFF_RE = re.compile(
    r'\(rule\s+"zdiff(?P<z>\d+(?:_\d+)?)_[^"]*"\s*'
    r"\(condition\s+\"A\.NetClass\s*==\s*'(?P<cls>(?:[^'\\]|\\.)+)'\"\)\s*"
    + DRU_LAYER_CLAUSE_RE)


def diff_layers_from_dru(dru_path) -> dict[str, str]:
    """``{netclass: layer}`` for each ``zdiff`` rule in a ``.kicad_dru`` this
    module wrote — the layer the class was solved for (SR-3162): the rule's
    ``(layer …)`` clause, else F.Cu. ``{}`` when the file is missing."""
    try:
        text = Path(dru_path).read_text()
    except OSError:
        return {}
    return {read_dru_literal(m.group("cls")): m.group("layer") or DEFAULT_RULE_LAYER
            for m in _DRU_ZDIFF_RE.finditer(text)}


def diff_targets_from_dru(dru_path) -> dict[str, float]:
    """``{netclass: Zdiff Ω}`` recorded in a ``.kicad_dru`` this module wrote;
    ``{}`` when the file is missing or records none."""
    try:
        text = Path(dru_path).read_text()
    except OSError:
        return {}
    return {read_dru_literal(m.group("cls")): float(m.group("z").replace("_", "."))
            for m in _DRU_ZDIFF_RE.finditer(text)}
