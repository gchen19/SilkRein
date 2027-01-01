"""Unknown keys in a circuit spec: named at every level, never dropped in silence (#684).

``parse_spec`` reads the keys it knows with ``.get`` and never looked at the rest, so a
net written with ``pins`` for ``nodes`` built an unconnected board and a part marked
``DNP`` was populated. Two answers, by what the key most likely is:

* **Refused** (:class:`SpecKeyError`): a key that is a known key misspelled — another
  case or separator (``DNP``), a missing or different unit (``current``, ``at``), a typo
  (``footprnt``), or a listed synonym (``pins``, ``do_not_populate``). The author's
  intent is known and the board would not carry it. A net with no nodes is refused too.
* **Warned about**: any other unknown key (``tolerance``, ``width_mm``), with the
  nearest key or where that intent does belong. Specs in circulation carry notes and
  records under keys of their own (``name`` on a board, an extractor's ``draft``), and
  a key that resembles nothing cannot be told from one of those.

A key that starts with ``_`` is the caller's own (``_lib_symbols``, ``_comment``) and is
never reported. ``sheets``, ``clusters``, ``placement``, ``parts[].ratings`` and ``parts[].spice``
refuse unknown keys in their own parsers; ``properties`` is free-form.

A parser that learns a new key adds it to :data:`KEYS`;
``tests/test_spec_unknown_keys_684.py`` compares the two.
"""
from __future__ import annotations

import difflib
import functools
import re
import warnings

TOP, PART, NET, BOARD = "spec", "parts[]", "nets[]", "board"


def _keys(text: str) -> frozenset[str]:
    return frozenset(text.split())


#: Level → the keys something reads there. Some are read off the raw dict rather than by
#: ``parse_spec``: ``draw`` / ``synth_ic_symbols`` (the schematic writer), ``rf`` (the RF
#: front end), ``parts[].type`` / ``package`` / ``unit_price`` / ``stock`` (the
#: part-number resolver reads the first two and writes the last three), ``parts[].units`` /
#: ``pins`` (the rule layout: the units of a package to draw, which ``layout_spec`` writes
#: for a part listed once per unit, and ``{pad: {name, type}}``). ``_by_shape`` is left by
#: ``apply_placement_plan``, not written by hand (#162), ``_decoupling`` by the build (#1305),
#: and ``_lib_symbols`` holds the symbols that come with the spec (#1254), so no message
#: offers them.
KEYS: dict[str, frozenset[str]] = {
    TOP: _keys("""parts nets metadata annotations junctions review_strictness board
        placement placement_prefs isolation clusters sheets draw rf synth_ic_symbols _by_shape
        _lib_symbols _decoupling"""),
    PART: _keys("""ref value footprint symbol unit layer at_mm rotation_deg pcb_at_mm
        pcb_rotation_deg sch_at_mm sch_rotation_deg sheet subsystem properties mpn
        manufacturer datasheet_url distributor_pns role edge dnp purpose placement_hint
        criticality decouples spice label_pins pin_labels pin_map no_connect unwired power_role
        keepout_diameter_mm isolation_domain
        isolation_rating ratings type package unit_price stock units pins"""),
    NET: _keys("""name nodes net_style direction purpose show_purpose length_class driver
        consumers current_a pwr_flag driven_external isolation_domain diff_pair_with
        impedance_ohm max_length_mm net_class voltage_v"""),
    BOARD: _keys("""layers size_mm outline_polygon corner_radius_mm cutouts origin_mm
        mounting_holes fiducials
        keepouts stackup fab_stackup stackup_source design_rules fab_profile
        controlled_impedance impedance_targets impedance_solve target_thickness_mm
        copper_weight_oz inner_copper_weight_oz surface_finish mask_thickness_mm
        mask_epsilon_r mask_over_laminate_mm density tech_class backside_decouplers
        backside_decoupler_plan ground_pour enforce_antenna_corners silk_references"""),
    "board.mounting_holes[]": _keys("""at_mm diameter_mm ref plated pad_diameter_mm
        keepout_diameter_mm"""),
    "board.cutouts[]": _keys("""name rect_mm polygon at_mm diameter_mm
        corner_radius_mm"""),
    "board.fiducials[]": _keys("at_mm ref copper_dia_mm mask_dia_mm kind owner"),
    "board.keepouts[]": _keys("""name rect_mm layers allow_nets tracks vias pads
        copperpour footprints"""),
    "board.stackup[]": _keys("""name kind thickness_mm material epsilon_r loss_tangent
        dielectric_type copper_weight_oz"""),
    "board.design_rules": _keys("""min_track_width_mm min_clearance_mm min_via_diameter_mm
        min_via_drill_mm min_annular_ring_mm min_hole_mm min_hole_clearance_mm
        default_track_width_mm default_clearance_mm default_via_diameter_mm
        default_via_drill_mm"""),
    "board.impedance_targets[]": _keys("""net name z0 z0_ohm impedance_ohm kind layer
        width_mm width pad_width_mm taper_len_mm netclass pair zdiff zdiff_ohm z_diff
        z_diff_ohm gap_mm solve max_uncoupled_mm max_skew_mm"""),
    "metadata": _keys("title date rev company comments"),
    "annotations[]": _keys("text at_mm about rotation_deg style size_mm font_size_mm"),
    "placement_prefs": _keys("""density silk_room edge_connectors keep_together group_by
        reseat_decouplers"""),
    "isolation": _keys("pairs"),
    "isolation.pairs[]": _keys("""domain_a domain_b insulation working_voltage_v
        working_voltage_basis pollution_degree material_group altitude_m"""),
    "parts[].isolation_rating": _keys("""type insulation sides creepage_mm clearance_mm
        dti_mm working_voltage_v working_voltage_basis impulse_voltage_v
        transient_voltage_v withstand_voltage_v"""),
}

#: Nested blocks per level: ``(key, level)``; a list's items and a dict are both walked.
_NESTED: dict[str, tuple[tuple[str, str], ...]] = {
    TOP: (("parts", PART), ("nets", NET), ("board", BOARD), ("metadata", "metadata"),
          ("annotations", "annotations[]"), ("placement_prefs", "placement_prefs"),
          ("isolation", "isolation")),
    PART: (("isolation_rating", "parts[].isolation_rating"),),
    BOARD: (("design_rules", "board.design_rules"),
            *((k, f"board.{k}[]") for k in ("mounting_holes", "cutouts", "fiducials",
                                            "keepouts", "stackup",
                                            "impedance_targets"))),
    "isolation": (("pairs", "isolation.pairs[]"),),
}

#: Other names for a known key: refused like a misspelling of it.
_SYNONYMS: dict[str, dict[str, str]] = {
    NET: dict.fromkeys(("pins", "pads", "connections", "members"), "nodes"),
    PART: dict.fromkeys(("do_not_populate", "do_not_place", "do_not_fit", "dnf"), "dnp"),
}

#: The levels whose unknown keys are only ever warned about: their consumers read
#: several spellings and report an entry they cannot use themselves.
_WARN_ONLY = frozenset({"board.impedance_targets[]"})

_IMPEDANCE = "impedance is 'impedance_ohm', or a board.impedance_targets entry"
_WIDTH = ("no width is set from a net; it follows from 'current_a', 'impedance_ohm' or "
          "board.impedance_targets")
_CLASSES = "a net names its class in 'net_class'; widths follow from 'current_a' / 'impedance_ohm'"
#: Where an intent with no key of that name does belong.
_ELSEWHERE: dict[tuple[str, str], str] = {
    **{(NET, k): _IMPEDANCE for k in ("impedance", "z0")},
    **{(NET, k): _WIDTH for k in ("width_mm", "width")},
    **{(NET, k): "a pair is 'diff_pair_with': '<the other net>'"
       for k in ("diff_pair", "differential", "pair")},
    ("board.impedance_targets[]", "nets"): "a pair is 'pair': [P, N], one net is 'net'",
    (PART, "tolerance"): "write it in the part's 'properties'",
    (TOP, "net_classes"): _CLASSES,
    **{(BOARD, k): "the outline is 'size_mm': [width, height]"
       for k in ("width_mm", "height_mm", "width", "height")},
    ("board.design_rules", "min_hole_to_hole_mm"): (
        "it is not read from a spec; the fab profile sets it"),
}

_UNIT = re.compile(r"_(mm|mil|um|in|inch|deg|a|ma|ohm|ohms|oz|v)$")
_TYPO_RATIO = 0.85      # "footprnt" / "footprint" 0.94; "name" / "nets" 0.50
_HINT_RATIO = 0.7


class SpecKeyError(ValueError):
    """The spec has a misspelled key or a net with no nodes. ``problems`` lists them."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


def _bare(key: str) -> str:
    """``key`` without case, unit suffix and separators."""
    snake = re.sub(r"[\s\-]+", "_", key.strip()).lower()
    return _UNIT.sub("", snake).replace("_", "")


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b).ratio()


@functools.lru_cache(maxsize=1024)
def classify(level: str, key: str) -> tuple[bool, str]:
    """``(refused, hint)`` for a ``key`` that :data:`KEYS` does not list at ``level``."""
    known = sorted(k for k in KEYS[level] if not k.startswith("_"))
    note = _ELSEWHERE.get((level, key.lower()))
    if note:
        return False, note
    meant = _SYNONYMS.get(level, {}).get(key.lower())
    if meant is None:
        meant = next((k for k in known if _bare(k) == _bare(key)), None)
    nearest = max(known, key=lambda k: _ratio(key, k))
    if meant is None and _ratio(key, nearest) >= _TYPO_RATIO:
        meant = nearest
    if meant is not None:
        return level not in _WARN_ONLY, f"did you mean {meant!r}?"
    home = next((lv for lv, keys in KEYS.items() if "[]" not in lv and key in keys), None)
    if home is not None:
        return False, f"it belongs {'at the top level' if home == TOP else f'in {home!r}'}"
    if _ratio(key, nearest) >= _HINT_RATIO:
        return False, f"nearest accepted key: {nearest!r}"
    return False, f"accepted: {known}"


def _label(level: str, where: str, item: dict) -> str:
    name = item.get("ref" if level == PART else "name")
    return f"{where} ({name!r})" if level in (PART, NET) and name is not None else where


def _walk(level: str, where: str, raw, out: dict) -> None:
    """Collect ``{(level, key): [where, …]}`` from ``raw``; malformed items are the
    parser's to refuse."""
    if not isinstance(raw, dict):
        return
    for key in raw:
        if isinstance(key, str) and key not in KEYS[level] and not key.startswith("_"):
            out.setdefault((level, key), []).append((_label(level, where, raw), raw))
    for key, inner in _NESTED.get(level, ()):
        value = raw.get(key)
        path = key if level == TOP else f"{where}.{key}"
        if isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                _walk(inner, f"{path}[{i}]", item, out)
        else:
            _walk(inner, path, value, out)


def _names(items: list[dict], key: str) -> list[str]:
    return [str(item[key]) for item in items if item.get(key) is not None]


def _empty_nets(spec: dict) -> list[dict]:
    nets = spec.get("nets")
    rows = nets if isinstance(nets, list) else ()
    return [{"level": NET, "key": "nodes", "empty_net": True, "where": [where],
             "refused": True, "refs": [], "nets": _names([n], "name"),
             "message": f"{where} has no nodes: give it 'nodes': [[ref, pad], ...] or "
                        "delete it"}
            for where, n in ((_label(NET, f"nets[{i}]", n), n) for i, n in enumerate(rows)
                             if isinstance(n, dict) and not n.get("nodes"))]


def _findings(level: str, raw) -> list[dict]:
    seen: dict[tuple[str, str], list[tuple[str, dict]]] = {}
    _walk(level, "the top level" if level == TOP else level, raw, seen)
    out = []
    for (lv, key), hits in seen.items():
        where, items = [w for w, _item in hits], [item for _w, item in hits]
        refused, hint = classify(lv, key)
        at = ", ".join(where[:4]) + (f" and {len(where) - 4} more" if len(where) > 4 else "")
        verdict = "unknown key" if refused else "unknown key, ignored:"
        out.append({"level": lv, "key": key, "empty_net": False, "where": where,
                    "refused": refused,
                    "refs": _names(items, "ref") if lv == PART else [],
                    "nets": _names(items, "name") if lv == NET else [],
                    "message": f"{at}: {verdict} {key!r} - {hint}"})
    return out


def spec_key_findings(spec) -> list[dict]:
    """Every unknown key and every net with no nodes in ``spec``, one row per level and
    key: ``{level, key, empty_net, where, refused, refs, nets, message}``. Reads only;
    never raises."""
    if not isinstance(spec, dict):
        return []
    return [*_findings(TOP, spec), *_empty_nets(spec)]


def _report(found: list[dict], stacklevel: int) -> None:
    refused = [f["message"] for f in found if f["refused"]]
    if refused:
        raise SpecKeyError(refused)
    if found:
        warnings.warn("; ".join(f["message"] for f in found), UserWarning,
                      stacklevel=stacklevel + 1)


def check_spec_keys(spec: dict) -> None:
    """``parse_spec``'s gate: raise :class:`SpecKeyError` naming every refused key, else
    warn once naming the ignored ones (``parse_board_spec`` warns about its own)."""
    _report([f for f in spec_key_findings(spec)
             if f["refused"] or not f["level"].startswith(BOARD)], stacklevel=3)


def check_board_keys(board: dict) -> None:
    """:func:`check_spec_keys` for a ``board`` block on its own."""
    _report(_findings(BOARD, board), stacklevel=3)


def ignored_key_warnings(spec) -> list[str]:
    """The warned-about keys as build-result strings (``[]`` for a clean spec)."""
    return [f"spec: {f['message']}" for f in spec_key_findings(spec) if not f["refused"]]
