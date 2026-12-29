#!/usr/bin/env python3
"""SR-801 — generate the three LARGE sch_gd corpus fixtures from solar_charger.

The corpus tops out at 34 parts (``adp5052``), against a SR-708 size-gate ceiling
of 30. That leaves SR-708 slice 3 ("validate a raised ceiling against larger
fixtures") with nothing to validate against, and leaves SR-710's criterion 3
unfinalisable — a *selected* sch_gd pass above 34 parts has never been observed.

solar_charger is the donor: both its sheets already extract cleanly and both are
netlist-verified under sch_gd (SR-796), so they are known-good targets rather than
guesses.

    solar_mcu_display    47 parts   from mcu_touch_display.kicad_sch
    solar_charger_pd     68 parts   from charger_and_usb_pd.kicad_sch
    solar_charger_full  115 parts   the two merged

The merge is sound because the sheets are ref-disjoint and the 20 net names they
share are all genuine cross-sheet globals (``GND``, ``+3V0``, ``+5V``, ``+VSYS``,
``VBUS``, and the BQ25622 / TPS25810 / TPS61235P control signals) — so a
merge-by-name reproduces the real board's connectivity rather than inventing it.

That is checked, not assumed (#571): every run, ``--check`` included, compares the
three net partitions with kicad-cli's netlist of the real project and refuses to
write a fixture that differs. Until then the specs carried 18 of the board's nets
split in two or more, because the extractor did not read ``(mirror …)`` and nothing
compared. So the script needs kicad-cli.

``at_mm`` / ``rotation_deg`` are dropped. sch_gd never reads them off the spec
(verified byte-identical A/B on ``led_bank4``), every existing large fixture
omits them, and carrying them would imply a placement hint that is not honoured.

Usage:  python kicad_mcp/scripts/gen_solar_charger_fixtures.py [--check]

``--check`` regenerates into memory and diffs against the committed fixtures,
failing if they have drifted. Run it from the repo root.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]          # .../kicad_mcp
SOLAR = REPO.parent / "solar_charger"
ROOT_SCH = SOLAR / "solar_charger.kicad_sch"
CORPUS = REPO / "tests" / "datasets" / "hand_authored_references"

# Fields kept off each extracted part. ``at_mm``/``rotation_deg`` are dropped
# (see module docstring); ``subsystem`` is real design intent read off the
# source sheet's labelled rectangles and IS consumed by the cluster path.
_PART_FIELDS = ("ref", "value", "footprint", "symbol", "subsystem")

_SHEETS = {
    "solar_mcu_display": "mcu_touch_display",
    "solar_charger_pd": "charger_and_usb_pd",
}

_COMMENTS = {
    "solar_mcu_display":
        "solar_charger's mcu_touch_display sheet (47 parts) — STM32 + 24-pin "
        "display connector + touch controller, extracted verbatim via "
        "sch_extractor.extract_spec. SR-801 LARGE fixture: above the SR-708 "
        "size-gate ceiling of 30, so the lever auto-selector skips it unless "
        "the gate is lifted. Netlist-verified under sch_gd in SR-796.",
    "solar_charger_pd":
        "solar_charger's charger_and_usb_pd sheet (68 parts) — BQ25622 charger "
        "+ TPS25810 USB-PD source + TPS61235P boost, extracted verbatim via "
        "sch_extractor.extract_spec. SR-801 LARGE fixture (see solar_mcu_display). "
        "Netlist-verified under sch_gd in SR-796.",
    "solar_charger_full":
        "The WHOLE solar_charger board, 115 parts — mcu_touch_display (47) and "
        "charger_and_usb_pd (68) merged. The sheets are ref-disjoint; the 20 net "
        "names they share are genuine cross-sheet globals (GND, +3V0, +5V, "
        "+VSYS, VBUS, and the BQ25622/TPS25810/TPS61235P control signals) and are "
        "merged by name, so this is the real board's connectivity (checked against "
        "kicad-cli's netlist by the generator, #571), not a synthetic union. "
        "SR-801 LARGE fixture — the largest in the corpus and the only one "
        "at the scale CLAUDE.md calls the integration testbed.",
}

_STATUS = (
    "LARGE (SR-801). Excluded from every routine tier by ``_tier: large`` — see "
    "verification/golden.list_fixtures. MEASURED single UNSELECTED emit "
    "(fixed-combo _run_once, 2026-08-02, loaded box, on the nets before #571): "
    "133.9 s @ 47 parts, 479.3 s @ 68, 1897.1 s @ 115 — all three netlist-GREEN on both the "
    "in-process and kicad-cli tiers. Cost goes ~N^3.0 over this range, NOT the "
    "N^2.4 fitted below 68 parts, so a SELECTED 115-part pass is >=7 h rather "
    "than the ~5 h previously projected. These belong to the ``slow`` marker "
    "and nowhere else. Regenerate with "
    "kicad_mcp/scripts/gen_solar_charger_fixtures.py."
)


# SR-2621 — pin electrical types the donor's symbols get wrong for THIS board, re-typed in
# the fixture's ``_lib_symbols`` copy: ``{lib_id: {pin number: (as drawn, as fixed)}}``.
# Each is a KiCad ``pin_to_pin`` ERROR the real project ships too (solar_charger.erc.json),
# and no schematic of these symbols can clear it — the netlist is right, the type is not:
#
# * MAX38641 ``OUT`` (Ultra Librarian) is typed ``output``. It is the buck-boost's output
#   and the only source of +3V0, whose consumers are ``power_in``: as ``output`` it cannot
#   drive them (``power_pin_not_driven``), and the PWR_FLAG that would is a power output
#   on an output (``pin_to_pin``). A regulator output is ``power_out``.
# * TPS22917 ``QOD`` (KiCad stock) is ``open_collector``. The datasheet's own option is to
#   tie it straight to ``VOUT`` (the internal discharge resistor), which this board does;
#   KiCad's matrix makes open collector on power output an error. ``passive`` is the pin
#   as used: a resistor to ground.
# * BQ25622 and MAX38641 ``GND`` (Ultra Librarian) are typed ``power_out`` (#1078). Both
#   are the chip's ground return, on one GND net: two power outputs tied together. A
#   ground pin is ``power_in``, as KiCad's own symbols have it.
_PIN_TYPE_FIXES = {
    "BQ25622RYKR:BQ25622RYKR": {"15": ("power_out", "power_in")},
    "MAX38641AELT-:MAX38641AELT+": {"3": ("power_out", "power_in"),
                                    "5": ("output", "power_out")},
    "Power_Management:TPS22917DBV": {"5": ("open_collector", "passive")},
}


def _retype_pin(block: str, number: str, was: str, now: str) -> str:
    """``block`` with the electrical type of pin ``number`` changed ``was`` -> ``now``;
    refuses (SystemExit) unless exactly one pin has that number and it is drawn as
    ``was`` — the donor changed, so the fix must be re-read against it."""
    hits = [m.start() for m in re.finditer(r'\(number "' + re.escape(number) + '"', block)]
    head = block.rfind("(pin ", 0, hits[0]) if len(hits) == 1 else -1
    if head < 0 or not block.startswith(f"(pin {was} ", head):
        raise SystemExit(f"pin {number} is not drawn once as {was!r}: "
                         "re-check _PIN_TYPE_FIXES against the donor symbol")
    return block[:head] + f"(pin {now} " + block[head + len(f"(pin {was} "):]


def _fix_pin_types(lib_symbols: dict) -> dict:
    out = dict(lib_symbols)
    for lib_id, pins in _PIN_TYPE_FIXES.items():
        if lib_id in out:
            for number, (was, now) in pins.items():
                out[lib_id] = _retype_pin(out[lib_id], number, was, now)
    return out


def _extract(sheet: str) -> dict:
    from kicad_mcp.authoring.sch_extractor import extract_spec
    return extract_spec(SOLAR / f"{sheet}.kicad_sch")


#: The sheet's embedded USB-C symbol numbers its shield pin S1; KiCad's footprint calls
#: those pads SH, and a build refuses a net on a pin with no pad (#693).
_PIN_MAPS = {"Connector:USB_C_Receptacle_USB2.0_16P": {"S1": "SH"}}


def _slim_part(p: dict) -> dict:
    slim = {k: p[k] for k in _PART_FIELDS if k in p and p[k] is not None}
    pin_map = _PIN_MAPS.get(slim.get("symbol"))
    return {**slim, "pin_map": dict(pin_map)} if pin_map else slim


def _fixture_from(raw: dict, name: str) -> dict:
    return {
        "_comment": _COMMENTS[name],
        "_status": _STATUS,
        "_tier": "large",
        "_lib_symbols": _fix_pin_types(raw.get("_lib_symbols", {})),
        "parts": [_slim_part(p) for p in raw["parts"]],
        "nets": [{"name": n["name"], "nodes": [list(x) for x in n["nodes"]]}
                 for n in raw["nets"]],
    }


def _merge(a: dict, b: dict) -> dict:
    """Union the two sheets. Asserts ref-disjointness and merges nets by name."""
    refs_a = {p["ref"] for p in a["parts"]}
    refs_b = {p["ref"] for p in b["parts"]}
    clash = refs_a & refs_b
    if clash:
        raise SystemExit(
            f"refusing to merge: sheets share refs {sorted(clash)}; a rename pass "
            "would be needed and the net nodes would have to move with it")

    nets: dict[str, list] = {}
    for src in (a, b):
        for n in src["nets"]:
            nets.setdefault(n["name"], []).extend(list(x) for x in n["nodes"])

    # A merged net must not have gained a duplicate (ref, pin) — that would mean
    # the two sheets each claimed the same physical pin, i.e. the merge is wrong.
    for name, nodes in nets.items():
        seen = {tuple(x) for x in nodes}
        if len(seen) != len(nodes):
            raise SystemExit(f"refusing to merge: net {name!r} has duplicate nodes")

    merged = {
        "_comment": _COMMENTS["solar_charger_full"],
        "_status": _STATUS,
        "_tier": "large",
        "_lib_symbols": {**a.get("_lib_symbols", {}), **b.get("_lib_symbols", {})},
        "parts": a["parts"] + b["parts"],
        "nets": [{"name": k, "nodes": nets[k]} for k in sorted(nets)],
    }
    return merged


def build() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for name, sheet in _SHEETS.items():
        out[name] = _fixture_from(_extract(sheet), name)
    out["solar_charger_full"] = _merge(out["solar_mcu_display"],
                                       out["solar_charger_pd"])

    # Every net node must name a part that exists in the same fixture, or the
    # netlist-equivalence gate is comparing against a partition it cannot emit.
    for name, spec in out.items():
        refs = {p["ref"] for p in spec["parts"]}
        dangling = sorted({r for n in spec["nets"] for r, _ in n["nodes"]} - refs)
        if dangling:
            raise SystemExit(f"{name}: net nodes reference absent parts {dangling}")
    return out


def partition_diff(spec: dict, nl) -> dict[str, list]:
    """How ``spec``'s nets differ from KiCad's netlist ``nl`` of the whole project,
    as pin groups over the parts ``spec`` has: ``{"kicad_only", "spec_only"}``, both
    empty when they agree.

    Names are not compared (KiCad's carry the sheet path). A pin KiCad calls
    ``unconnected-(…)`` may be absent from the spec: a no-connect pin is left
    un-netted there. A one-pin net the other sheet continues is one pin on both
    sides, since KiCad's nets are cut down to the spec's parts."""
    import kicad_mcp  # noqa: F401 — puts the silkrein packages on the path
    from silkrein.schematic.authoring.sch_to_spec import kicad_nets

    refs = {p["ref"] for p in spec["parts"]}
    theirs = {}
    for name, pins in kicad_nets(nl).items():
        group = frozenset(pin for pin in pins if pin[0] in refs)
        if group:
            theirs[group] = name
    ours = {frozenset((r, p) for r, p in n["nodes"]): n["name"] for n in spec["nets"]}

    def rows(groups: dict, other: dict) -> list:
        return sorted((name, [f"{r}.{p}" for r, p in sorted(g)])
                      for g, name in groups.items() if g not in other)

    return {
        "kicad_only": [row for row in rows(theirs, ours)
                       if not row[0].startswith("unconnected-(")],
        "spec_only": rows(ours, theirs),
    }


def verify(built: dict[str, dict]) -> None:
    """Refuse (SystemExit) unless every fixture connects its pins as KiCad says the
    real project does, and the merged one has every part of it (#571)."""
    import kicad_mcp  # noqa: F401 — puts the silkrein packages on the path
    from silkrein.core.authoring.netlist_partition import export_netlist

    try:
        nl = export_netlist(ROOT_SCH)
    except RuntimeError as e:
        raise SystemExit(f"cannot check the fixtures against KiCad: {e}") from e

    wrong = []
    on_board = {c.get("ref") for c in nl.findall(".//components/comp")}
    lost = on_board ^ {p["ref"] for p in built["solar_charger_full"]["parts"]}
    if lost:
        wrong.append(f"solar_charger_full: parts differ from KiCad's: {sorted(lost)}")
    for name, spec in built.items():
        for side, rows in partition_diff(spec, nl).items():
            wrong.extend(f"{name}: {side} {net}: {' '.join(pins)}" for net, pins in rows)
    if wrong:
        raise SystemExit("the fixtures do not match KiCad's netlist of "
                         f"{ROOT_SCH.name}:\n  " + "\n  ".join(wrong))


def _dump(spec: dict) -> str:
    return json.dumps(spec, indent=2, sort_keys=False) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true",
                    help="diff against the committed fixtures instead of writing")
    args = ap.parse_args()

    built = build()
    verify(built)
    drift = []
    for name, spec in built.items():
        dest = CORPUS / name / "spec.json"
        text = _dump(spec)
        if args.check:
            if not dest.exists():
                drift.append(f"{name}: MISSING")
            elif dest.read_text() != text:
                drift.append(f"{name}: DRIFTED")
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text)
        print(f"{name}: {len(spec['parts'])} parts, {len(spec['nets'])} nets"
              f"{'' if args.check else ' -> ' + str(dest)}")

    if drift:
        print("\nFIXTURES OUT OF DATE:\n  " + "\n  ".join(drift), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
