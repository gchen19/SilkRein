"""Routing intent → KiCad net classes in a ``.kicad_pro`` (#142).

The engines that read board rules — Trouting (KiCad's effective net class per
net, through pcbnew), KRT (``design_rules`` / ``list_nets`` read
``net_settings.classes`` + ``netclass_patterns``), and KiCad's own DSN export
that Freerouting routes from — all take a net's track width, clearance and via
from its net class. :func:`compile_intent_kicad_pro` writes the intent's net
classes there:

* **net class** → a ``net_settings.classes`` entry with the fields the intent
  sets (``track_width``, ``clearance``, ``via_diameter``, ``via_drill``) and a
  ``netclass_patterns`` entry per net and per pattern. The entry is
  **complete**: a field the intent leaves unset is copied from the class the
  board already gives those nets (an exact pattern shared by all of them), else
  from Default. A board's exact pattern that puts an intent net in another class
  is removed (``applied.replaced_patterns``). KiCad 10 measured on a converted
  board that names every net under Default: a partial entry, or a net matching
  both Default and the intent class, resolves to Default's width. Intent classes
  take KiCad precedence over the board's own (``priority`` 0..k-1; the board's
  non-Default classes move down by k). A board's *wildcard* pattern that also
  matches an intent net is left in place.
* **diff pair** → a class ``dp_<name>`` with ``diff_pair_width`` /
  ``diff_pair_gap`` (and ``track_width`` = the pair width) for its two nets.

The KiCad DRC that grades every route reads the same file, so the routed board
is held to the intent's widths and clearances. Everything else goes to
``intent_ignored`` with a reason.
"""
from __future__ import annotations

import copy
from collections.abc import Iterable
from dataclasses import dataclass, field

from silkrein.core.netclass_patterns import named_net, pattern_for

from .intent import RoutingIntent, ignored

TARGET = "kicad_pro"
DEFAULT_PRIORITY = 2147483647

# Fields of a KiCad class an intent writes, by intent attribute.
_CLASS_FIELDS = (("track_width_mm", "track_width"), ("clearance_mm", "clearance"),
                 ("via_diameter_mm", "via_diameter"), ("via_drill_mm", "via_drill"))
# Fields not to copy from a base class into a new intent class.
_NOT_COPIED = ("name", "priority")

# What each engine does NOT take from a .kicad_pro that the intent wrote there.
READER_DIFF_PAIRS = {
    "freerouting": "KiCad's DSN export carries no pair, and Freerouting has no coupled routing",
    "trouting": "Trouting reads width/clearance/via per net, not diff-pair fields",
    "krt": ("the krt engine routes the board single-ended; KRT's diff-pair router "
            "(route_diff_pairs) is a separate tool"),
}


@dataclass
class KiCadProIntent:
    """The compiled project dict and what landed (``applied``)."""

    pro: dict
    applied: dict = field(default_factory=dict)


def _ignore_rest(intent: RoutingIntent, reader: str, out: list[dict]) -> None:
    for i, c in enumerate(intent.net_classes):
        if c.priority:
            out.append(ignored(f"net_classes[{i}].priority", TARGET,
                               "KiCad's class priority is rule precedence, not routing "
                               "order (intent classes are written ahead of the board's)"))
        if c.preferred_layers:
            out.append(ignored(f"net_classes[{i}].preferred_layers", TARGET,
                               "a KiCad net class has no layer field"))
    if reader in READER_DIFF_PAIRS:
        for i, _ in enumerate(intent.diff_pairs):
            out.append(ignored(f"diff_pairs[{i}]", f"{TARGET}:{reader}",
                               "written to the .kicad_pro (KiCad DRC checks it), but "
                               + READER_DIFF_PAIRS[reader]))
    per_item = (("length_match", ("length rules live in a .kicad_dru, not a net class; "
                                  "use route_length_matched")),
                ("corridors", "a .kicad_pro holds no geometry"),
                ("keepouts", ("a .kicad_pro holds no geometry (a keep-out is a rule "
                              "area on the board)")))
    for name, reason in per_item:
        out.extend(ignored(f"{name}[{i}]", TARGET, reason)
                   for i in range(len(getattr(intent, name))))
    if intent.net_order:
        out.append(ignored("net_order", TARGET, "a .kicad_pro has no routing order"))
    if intent.protected_nets:
        out.append(ignored("protected_nets", TARGET, "a .kicad_pro cannot lock copper"))
    if intent.objective is not None:
        out.append(ignored("objective", TARGET, "a .kicad_pro has no routing objective"))


def compile_intent_kicad_pro(intent: RoutingIntent, pro: dict, *,
                             board_nets: list[str] | None = None,
                             reader: str = "kicad") -> tuple[KiCadProIntent, list[dict]]:
    """Return ``(KiCadProIntent(pro, applied), intent_ignored)``; ``pro`` is a
    new dict (the input is not mutated). ``reader`` (``freerouting`` |
    ``trouting`` | ``krt`` | ``kicad``) names the engine that will read it, for
    the fields that land in the file but that engine does not use.
    ``board_nets``, when given, flags intent nets that are not on the board, and the
    intent's nets are written so that each pattern holds its net alone of them (#1309). Its
    patterns, and the board's own, stay as they were written."""
    out: list[dict] = []
    new = copy.deepcopy(pro) if pro else {}
    if intent.is_empty():
        return KiCadProIntent(new, {}), out
    _ignore_rest(intent, reader, out)
    ns = new.setdefault("net_settings", {})
    classes = ns.setdefault("classes", [])
    patterns = ns.get("netclass_patterns") or []
    default = next((c for c in classes if c.get("name") == "Default"), {})
    planned: list[tuple[str, dict, dict[str, str]]] = []    # {member: the pattern for it}
    for i, c in enumerate(intent.net_classes):
        vals = {k: getattr(c, a) for a, k in _CLASS_FIELDS if getattr(c, a) is not None}
        planned.append((c.name, vals, _members(c.nets, board_nets, c.patterns)))
        for j, net in enumerate(c.nets):
            if board_nets is not None and net not in board_nets:
                out.append(ignored(f"net_classes[{i}].nets[{j}]", TARGET,
                                   f"no net {net!r} on the board"))
    for dp in intent.diff_pairs:
        vals = {}
        if dp.width_mm is not None:
            vals.update(track_width=dp.width_mm, diff_pair_width=dp.width_mm)
        if dp.gap_mm is not None:
            vals["diff_pair_gap"] = dp.gap_mm
        if vals:
            planned.append(("dp_" + (dp.name or f"{dp.p}_{dp.n}"), vals,
                            _members([dp.p, dp.n], board_nets)))
    shift = len(planned)
    names = {n for n, _, _ in planned}
    for c in classes:
        if c.get("name") != "Default" and c.get("name") not in names:
            c["priority"] = int(c.get("priority") or 0) + shift
    applied: dict = {"classes": {}, "patterns": [], "replaced_patterns": []}
    for prio, (name, vals, members) in enumerate(planned):
        entry = next((c for c in classes if c.get("name") == name), None)
        if entry is None:
            base = _base_class(classes, patterns, members, default)
            entry = {"name": name, **{k: v for k, v in copy.deepcopy(base).items()
                                      if k not in _NOT_COPIED}}
            classes.append(entry)
        entry.update(vals)
        patterns = _drop_exact_patterns(patterns, members, name, applied)
        if name != "Default":
            entry["priority"] = prio
        applied["classes"][name] = dict(vals)
        for pattern in members.values():
            row = {"netclass": name, "pattern": pattern}
            if row not in patterns:
                patterns.append(row)
            applied["patterns"].append(row)
    ns["netclass_patterns"] = patterns
    return KiCadProIntent(new, applied), out


def _members(nets: Iterable[str], board_nets: list[str] | None,
             patterns: Iterable[str] = ()) -> dict[str, str]:
    """``{net: the pattern that holds it alone}``, and each of ``patterns`` as it is. A name
    the board does not have (``USB_*``) is reported by the caller and written as it is."""
    named = {n: pattern_for(n, board_nets or ()) if board_nets is None or n in board_nets else n
             for n in nets}
    return named | {p: p for p in patterns if p not in named}


def _name(row: dict) -> str:
    """The net a row names, or its pattern."""
    return named_net(str(row.get("pattern") or ""))


def _base_class(classes: list[dict], patterns: list[dict], members: Iterable[str],
                default: dict) -> dict:
    """The class to fill a new intent class's unset fields from: the board class
    every member is already assigned to by an exact pattern, else Default."""
    owners = {row.get("netclass") for m in members for row in patterns
              if _name(row) == m}
    if len(owners) == 1:
        (owner,) = owners
        found = next((c for c in classes if c.get("name") == owner), None)
        if found is not None and all(any(_name(row) == m for row in patterns)
                                     for m in members):
            return found
    return default


def _drop_exact_patterns(patterns: list[dict], members: Iterable[str], name: str,
                         applied: dict) -> list[dict]:
    """Remove a board pattern that names a member exactly but another class."""
    kept = []
    for row in patterns:
        if _name(row) in members and row.get("netclass") != name:
            applied["replaced_patterns"].append(dict(row))
        else:
            kept.append(row)
    return kept


def read_intent_kicad_pro(pro: dict, names: list[str]) -> dict:
    """Read back the classes ``names`` from a project dict: ``{classes: {name:
    {field: value}}, members: {name: [pattern…]}}`` (routing fields only)."""
    ns = (pro or {}).get("net_settings") or {}
    keep = {k for _, k in _CLASS_FIELDS} | {"diff_pair_width", "diff_pair_gap"}
    classes = {c["name"]: {k: v for k, v in c.items() if k in keep}
               for c in ns.get("classes") or [] if c.get("name") in names}
    members: dict[str, list[str]] = {}
    for row in ns.get("netclass_patterns") or []:
        if row.get("netclass") in names:
            members.setdefault(row["netclass"], []).append(row.get("pattern"))
    return {"classes": classes, "members": members}
