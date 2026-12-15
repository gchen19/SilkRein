"""Routing intent → KiCad net classes in a ``.kicad_pro`` (#142).

The engines that read board rules — Trouting (KiCad's effective net class per
net, through pcbnew), KRT (``design_rules`` / ``list_nets`` read
``net_settings.classes`` + ``netclass_patterns``), and KiCad's own DSN export
that Freerouting routes from — all take a net's track width, clearance and via
from its net class. :func:`compile_intent_kicad_pro` writes the intent's net
classes there:

* **net class** → a ``net_settings.classes`` entry with the fields the intent
  sets (``track_width``, ``clearance``, ``via_diameter``, ``via_drill``) and a
  ``netclass_patterns`` entry per net and per pattern. A field the intent
  leaves unset is not written, so KiCad's class composition takes it from the
  net's other classes. Intent classes take KiCad precedence over the board's
  own (``priority`` 0..k-1; the board's non-Default classes move down by k).
* **diff pair** → a class ``dp_<name>`` with ``diff_pair_width`` /
  ``diff_pair_gap`` (and ``track_width`` = the pair width) for its two nets.

The KiCad DRC that grades every route reads the same file, so the routed board
is held to the intent's widths and clearances. Everything else goes to
``intent_ignored`` with a reason.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from .intent import RoutingIntent, ignored

TARGET = "kicad_pro"
DEFAULT_PRIORITY = 2147483647

# Fields of a KiCad class an intent writes, by intent attribute.
_CLASS_FIELDS = (("track_width_mm", "track_width"), ("clearance_mm", "clearance"),
                 ("via_diameter_mm", "via_diameter"), ("via_drill_mm", "via_drill"))
# Non-routing fields copied from Default so a new class is complete.
_COSMETIC = ("microvia_diameter", "microvia_drill", "wire_width", "bus_width",
             "line_style", "pcb_color", "schematic_color")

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
    ``board_nets``, when given, flags intent nets that are not on the board."""
    out: list[dict] = []
    new = copy.deepcopy(pro) if pro else {}
    if intent.is_empty():
        return KiCadProIntent(new, {}), out
    _ignore_rest(intent, reader, out)
    ns = new.setdefault("net_settings", {})
    classes = ns.setdefault("classes", [])
    patterns = ns.get("netclass_patterns") or []
    default = next((c for c in classes if c.get("name") == "Default"), {})
    planned: list[tuple[str, dict, list[str]]] = []
    for i, c in enumerate(intent.net_classes):
        vals = {k: getattr(c, a) for a, k in _CLASS_FIELDS if getattr(c, a) is not None}
        planned.append((c.name, vals, [*c.nets, *c.patterns]))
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
            planned.append(("dp_" + (dp.name or f"{dp.p}_{dp.n}"), vals, [dp.p, dp.n]))
    shift = len(planned)
    names = {n for n, _, _ in planned}
    for c in classes:
        if c.get("name") != "Default" and c.get("name") not in names:
            c["priority"] = int(c.get("priority") or 0) + shift
    applied: dict = {"classes": {}, "patterns": []}
    for prio, (name, vals, members) in enumerate(planned):
        entry = next((c for c in classes if c.get("name") == name), None)
        if entry is None:
            entry = {"name": name, **{k: default[k] for k in _COSMETIC if k in default}}
            classes.append(entry)
        entry.update(vals)
        if name != "Default":
            entry["priority"] = prio
        applied["classes"][name] = dict(vals)
        for m in members:
            row = {"netclass": name, "pattern": m}
            if row not in patterns:
                patterns.append(row)
            applied["patterns"].append(row)
    ns["netclass_patterns"] = patterns
    return KiCadProIntent(new, applied), out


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
