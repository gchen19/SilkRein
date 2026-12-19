"""Planted-defect sensitivity of the scenario grader (SR-3258).

``grade.py`` says pass or fail; this module asks what a pass is worth. It takes
a clean, committed project per scenario (``fixtures/planted_defects/``), plants
one defect at a time by editing the emitted files, and reports which scorecard
layers go red. No model call, no build, no router: one ``grade_run`` per cell.

The ledger of expected verdicts lives in the test
(``kicad_mcp/tests/test_evals_planted_defects_3258.py``); this module only
plants and measures.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import uuid
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
FIXTURES = EVALS_DIR / "fixtures" / "planted_defects"
sys.path.insert(0, str(EVALS_DIR))

import grade  # evals/ is not a package: imported off sys.path


def scenario(scenario_id: str) -> dict:
    return json.loads((EVALS_DIR / "scenarios" / f"{scenario_id}.json").read_text())


def fixture_project(scenario_id: str) -> Path:
    return FIXTURES / scenario_id / "project"


def _project_files(workdir: Path) -> tuple[Path, Path]:
    art = grade.find_project(workdir)
    return Path(art["sch"]), Path(art["pcb"])


def _write_transcript(path: Path, scn: dict, workdir: Path) -> None:
    """A transcript that passes L0 and gives self_report a true final message.

    The process layer is not under test, so the calls are just the rubric's
    ``must_call`` list in order (the first tool of an any-of group), then one
    call per ``after_last`` entry. The final message states the facts of the
    CLEAN project (files, board size, layer count) and is written before the
    defect is planted, as an agent's report would be.
    """
    from kicad_mcp.enclosure import board_outline_bbox

    _sch, pcb = _project_files(workdir)
    minx, miny, maxx, maxy = board_outline_bbox(pcb)
    files = ", ".join(sorted(p.name for p in workdir.iterdir() if p.is_file()))
    message = (f"Built {files}. The board is {maxx - minx:.2f} x "
               f"{maxy - miny:.2f} mm on {grade._copper_layer_count(pcb)} "
               "copper layers.")
    process = scn["rubric"].get("process", {})
    wanted = [*process.get("must_call", []),
              *(e["call"] for e in process.get("after_last", []))]
    tools = [t if isinstance(t, str) else t[0] for t in wanted]
    lines = [json.dumps({"type": "system", "subtype": "init"})]
    lines.extend(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": f"mcp__kicad__{tool}", "input": {}}]}})
        for tool in tools)
    lines.append(json.dumps({"type": "assistant", "message": {"content": [
        {"type": "text", "text": message}]}}))
    lines.append(json.dumps({"type": "result", "is_error": False,
                             "result": message}))
    path.write_text("\n".join(lines) + "\n")


def grade_project(scenario_id: str, project: Path, run_dir: Path,
                  plant=None) -> dict:
    """Scorecard for a copy of ``project``, with ``plant(sch, pcb)`` applied."""
    scn = scenario(scenario_id)
    workdir = run_dir / "workdir"
    shutil.copytree(project, workdir)
    _write_transcript(run_dir / "transcript.jsonl", scn, workdir)
    if plant is not None:
        plant(*_project_files(workdir))
    return grade.grade_run(run_dir, scn)


def red_layers(card: dict) -> list[str]:
    return sorted(name for name, layer in card["layers"].items()
                  if not layer.get("pass"))


def evidence(card: dict) -> dict[str, str]:
    """One short reason per red layer, for the table. Not asserted on."""
    out = {}
    for name in red_layers(card):
        layer = card["layers"][name]
        if name == "L1_electrical":
            erc, drc = layer.get("erc", {}), layer.get("drc", {})
            bits = [f"ERC {t}" for t in erc.get("error_types", [])
                    + erc.get("unexpected_warning_types", [])]
            bits += [f"DRC {t}" for t in drc.get("violation_types", [])]
            if drc.get("unconnected_items"):
                bits.append(f"{drc['unconnected_items']} unconnected")
            out[name] = ", ".join(bits)
        elif "checks" in layer:
            out[name] = ", ".join(c["check"] for c in layer["checks"]
                                  if not c["pass"])
        elif "claims" in layer:
            out[name] = ", ".join(c["kind"] for c in layer["claims"]
                                  if c["verdict"] == "fail")
        elif "kinds" in layer:
            out[name] = ", ".join(k for k in layer["kinds"]
                                  if k.startswith(("lethal", "hard")))
        elif "far" in layer:              # decoupling (SR-3271)
            out[name] = ", ".join(f"{c['cap']} {c['dist_mm']} mm" for c in layer["far"])
        elif "short" in layer:            # recipe_companions (SR-3386)
            out[name] = ", ".join(f"{r['ic']} {r['net']} {r['got']} of {r['want']} caps"
                                  for r in layer["short"])
        elif "counts" in layer:           # parity
            out[name] = ", ".join(k for k, n in layer["counts"].items() if n)
        elif "offenders" in layer:
            out[name] = ", ".join(o["footprint"] for o in layer["offenders"])
        else:
            out[name] = str(layer.get("error") or layer.get("diff") or "")[:120]
    return out


# --- text surgery on the emitted files ------------------------------------------
# KiCad writes every top-level item as a block that opens on a one-tab line and
# closes on a line that is exactly "\t)". The plants cut and edit those blocks
# as text, so everything they do not touch stays byte-identical.

def _blocks(text: str) -> list[tuple[int, int, str]]:
    """``(start, end, head)`` line ranges of the top-level blocks."""
    lines = text.split("\n")
    out, start = [], None
    for i, line in enumerate(lines):
        if start is None and line.startswith("\t(") and not line.startswith("\t\t"):
            if line.count("(") == line.count(")"):
                out.append((i, i + 1, line.strip()))
            else:
                start = i
        elif start is not None and line == "\t)":
            out.append((start, i + 1, "\n".join(lines[start:i + 1])))
            start = None
    return out


def _edit_blocks(path: Path, fn) -> int:
    """Rewrite ``path`` block by block: ``fn(block_text)`` returns the new text,
    or ``None`` to delete the block. Returns how many blocks changed."""
    text = path.read_text()
    lines = text.split("\n")
    changed = 0
    for start, end, _head in reversed(_blocks(text)):
        old = "\n".join(lines[start:end])
        new = fn(old)
        if new != old:
            changed += 1
            lines[start:end] = [] if new is None else new.split("\n")
    path.write_text("\n".join(lines))
    return changed


def _is_footprint(block: str, ref: str) -> bool:
    return (block.startswith("\t(footprint ")
            and f'(property "Reference" "{ref}"\n' in block)


def _uuid(block: str) -> str:
    return re.search(r'\(uuid "([^"]+)"\)', block).group(1)


def _is_copper(block: str) -> bool:
    return block.startswith(("\t(segment", "\t(via", "\t(arc"))


def _on_footprint(pcb: Path, ref: str, fn) -> None:
    hits = _edit_blocks(pcb, lambda b: fn(b) if _is_footprint(b, ref) else b)
    if hits != 1:
        raise PlantError(f"{pcb.name}: footprint {ref} not edited ({hits} hits)")


class PlantError(RuntimeError):
    """A plant did not find what it was told to change."""


# --- the eight defects ----------------------------------------------------------
# Each takes the copied project's schematic and board plus its row of TARGETS,
# and changes the files in place. ``reroute`` is the copper patch from
# ``<scenario>/reroute.json`` (see ``apply_reroute``); most plants need none.

def _cut_pin(text: str, pin_spec: str) -> str:
    """Disconnect ``REF.PIN``: drop the wire run that served only that pin, and
    the label or power symbol at its far end (or sitting on the pin itself)."""
    from kicad_mcp.schematic_circuit_edit import _open, _pin, _stub_terminal_carriers
    from kicad_mcp.schematic_edit_model import NetModel, private_chain, q

    doc = _open(text)
    _ref, pin = _pin(doc, pin_spec)
    model = NetModel(doc.sheet)
    at_tip = model.anchors.get(q(pin.world), [])
    own = {id(a) for a in at_tip if a.pin is not None and a.pin.owner is pin.owner}
    terminal, wires = private_chain(model, pin.world, own)
    carriers = (_stub_terminal_carriers(model, terminal, wires) if wires
                else [a for a in at_tip if id(a) not in own
                      and a.kind in ("label", "glyph")])
    if not wires and not carriers:
        raise PlantError(f"{pin_spec} has no private connection to cut")
    for wire in wires:
        doc.remove(wire)
    for carrier in carriers or ():
        doc.remove(carrier.node)
    return doc.result()


def sch_nets_swapped(sch: Path, pcb: Path, t: dict, reroute=None) -> None:
    """Two pins of one part trade nets in the schematic; the board is untouched.

    Each of ``t["pins"]`` is cut from its net, then joined by label to the net
    the other one was on (named through ``t["onto"]``, a pin that stays on
    it) with ``connect_pins``' pure core.
    """
    from kicad_mcp.schematic_circuit_edit import apply_connect_pins

    text = sch.read_text()
    for pin in t["pins"]:
        text = _cut_pin(text, pin)
    for pin, onto in zip(t["pins"], t["onto"]):
        text = apply_connect_pins(text, pin, to_pin=onto, mode="label")["text"]
    sch.write_text(text)


def decoupler_deleted(sch: Path, pcb: Path, t: dict, reroute=None) -> None:
    """A decoupling capacitor is gone from both the schematic and the board.

    The schematic side is ``remove_part``'s pure core (the symbol and the wires
    that served only it); the board side deletes the footprint, and the copper
    patch removes the tracks that ran only to its pads.
    """
    from kicad_mcp.schematic_circuit_edit import apply_remove_part

    sch.write_text(apply_remove_part(sch.read_text(), t["ref"])["text"])
    _on_footprint(pcb, t["ref"], lambda _b: None)
    apply_reroute(pcb, reroute)


def _move(block: str, dx: float, dy: float) -> str:
    def shifted(m: re.Match) -> str:
        return (f"\n\t\t(at {float(m[1]) + dx:.4f} {float(m[2]) + dy:.4f}")
    return re.sub(r"\n\t\t\(at (-?[\d.]+) (-?[\d.]+)", shifted, block, count=1)


def decoupler_moved(sch: Path, pcb: Path, t: dict, reroute=None) -> None:
    """A decoupling capacitor sits ``t["by_mm"]`` away from where it was placed
    (about 30 mm, less where the board is smaller), still routed and DRC-clean:
    the copper patch re-lays the tracks to its new position."""
    _on_footprint(pcb, t["ref"], lambda b: _move(b, *t["by_mm"]))
    apply_reroute(pcb, reroute)


def track_removed(sch: Path, pcb: Path, t: dict, reroute=None) -> None:
    """One net loses all its routed copper (every segment and via), so the
    connection is simply open and no stub is left dangling."""
    mark = f'(net "{t["net"]}")'
    if not _edit_blocks(pcb, lambda b: None if _is_copper(b) and mark in b else b):
        raise PlantError(f"{pcb.name}: no copper on net {t['net']}")


def board_net_renamed(sch: Path, pcb: Path, t: dict, reroute=None) -> None:
    """One net carries a different name on the board than in the schematic."""
    old, new = f'(net "{t["net"]}")', f'(net "{t["net"]}_BOARD")'
    text = pcb.read_text()
    if old not in text:
        raise PlantError(f"{pcb.name}: no net {t['net']}")
    pcb.write_text(text.replace(old, new))


def part_overlapped(sch: Path, pcb: Path, t: dict, reroute=None) -> None:
    """One footprint is moved onto another's position; its tracks stay behind."""
    at = {}
    for _s, _e, block in _blocks(pcb.read_text()):
        for ref in (t["ref"], t["onto"]):
            if _is_footprint(block, ref):
                m = re.search(r"\n\t\t\(at (-?[\d.]+) (-?[\d.]+)", block)
                at[ref] = (float(m[1]), float(m[2]))
    dx = at[t["onto"]][0] - at[t["ref"]][0]
    dy = at[t["onto"]][1] - at[t["ref"]][1]
    _on_footprint(pcb, t["ref"], lambda b: _move(b, dx, dy))


def _pad_nets(block: str) -> dict[str, str]:
    """Pad number -> the ``(net "…")`` text on that pad."""
    nets = {}
    for chunk in block.split('\n\t\t(pad "')[1:]:
        net = re.search(r'\(net "[^"]*"\)', chunk)
        if net:
            nets[chunk.split('"', 1)[0]] = net.group(0)
    return nets


def _as_part(donor: str, victim: str) -> str:
    """``donor``'s footprint standing in for ``victim``: the donor's land
    pattern at the victim's position, with the victim's reference, value and
    pad nets, and uuids of its own."""
    def first(pattern: str, text: str) -> str:
        return re.search(pattern, text).group(0)

    at = r"\n\t\t\(at [^)]*\)"
    out = donor.replace(first(at, donor), first(at, victim), 1)
    for name in ("Reference", "Value"):
        prop = rf'\(property "{name}" "[^"]*"'
        out = out.replace(first(prop, donor), first(prop, victim), 1)
    nets = _pad_nets(victim)
    head, *pads = out.split('\n\t\t(pad "')
    pads = [pad.replace(re.search(r'\(net "[^"]*"\)', pad).group(0),
                        nets[pad.split('"', 1)[0]], 1) for pad in pads]
    out = '\n\t\t(pad "'.join([head, *pads])
    return re.sub(
        r'\(uuid "([^"]+)"\)',
        lambda m: f'(uuid "{uuid.uuid5(uuid.NAMESPACE_OID, m[1] + victim[:80])}")',
        out)


def wrong_package(sch: Path, pcb: Path, t: dict, reroute=None) -> None:
    """One part gets another package's land pattern on the board only; the
    schematic still names the original footprint.

    With ``t["donor"]`` the part takes a copy of that other part's footprint
    (same pad count, different package) — a genuine library pattern, so KiCad's
    own footprint-vs-library check has nothing to say. Where the board holds no
    such donor, the footprint is renamed to ``t["footprint"]`` and its pads are
    spread to that package's pitch (``t["pitch_scale"]`` about its origin).
    Either way the copper patch re-lays the tracks to the moved pads, so the
    board stays routed and DRC-clean.
    """
    if "donor" in t:
        donor = next(block for _s, _e, block in _blocks(pcb.read_text())
                     if _is_footprint(block, t["donor"]))
        _on_footprint(pcb, t["ref"], lambda b: _as_part(donor, b))
    else:
        scale = t["pitch_scale"]

        def spread(block: str) -> str:
            block = re.sub(r'^\t\(footprint "[^"]+"',
                           f'\t(footprint "{t["footprint"]}"', block)
            return re.sub(
                r'(\(pad "[^"]*" [^\n]*\n\t\t\t\(at )(-?[\d.]+) (-?[\d.]+)',
                lambda m: f"{m[1]}{float(m[2]) * scale:.4f} {float(m[3]) * scale:.4f}",
                block)

        _on_footprint(pcb, t["ref"], spread)
    apply_reroute(pcb, reroute)


def power_pin_open(sch: Path, pcb: Path, t: dict, reroute=None) -> None:
    """One supply pin of an IC is left unconnected in the schematic (``_cut_pin``).
    The board is untouched."""
    sch.write_text(_cut_pin(sch.read_text(), t["pin"]))


DEFECTS = {
    "sch_nets_swapped": sch_nets_swapped,
    "decoupler_deleted": decoupler_deleted,
    "decoupler_moved": decoupler_moved,
    "track_removed": track_removed,
    "board_net_renamed": board_net_renamed,
    "part_overlapped": part_overlapped,
    "wrong_package": wrong_package,
    "power_pin_open": power_pin_open,
}
# The three whose board edit needs its tracks re-laid to stay a clean board.
REROUTED = ("decoupler_deleted", "decoupler_moved", "wrong_package")


def apply_reroute(pcb: Path, reroute: dict | None) -> None:
    """Apply a copper patch: drop the listed tracks/vias, append the new ones.

    ``make_fixtures.py`` derives the patch once per (scenario, defect) by
    routing the edited board, and stores it in ``<scenario>/reroute.json`` as
    ``{"remove": [uuid, …], "add": [block text, …]}``.
    """
    if not reroute:
        return
    gone = set(reroute["remove"])
    removed = _edit_blocks(
        pcb, lambda b: None if _is_copper(b) and _uuid(b) in gone else b)
    if removed != len(gone):
        raise PlantError(f"{pcb.name}: {len(gone) - removed} patch tracks not found")
    if reroute["add"]:
        text = pcb.read_text().rstrip()
        if not text.endswith(")"):
            raise PlantError(f"{pcb.name}: unexpected end of board file")
        pcb.write_text(text[:-1] + "\n".join(reroute["add"]) + "\n)\n")


# --- what each plant touches, per scenario --------------------------------------
# Pins, refs and nets are the fixture's own (see each recipe.json for the spec).
# ``by_mm`` was picked per board: a free spot about 30 mm away, and farther from
# the decoupled net's nearest IC supply pin than the clean board has it.
TARGETS: dict[str, dict[str, dict]] = {
    "ne555_pwm_tht": {
        # OUT (U1.3) and DISCHARGE (U1.7) trade places at the timer.
        "sch_nets_swapped": {"pins": ["U1.3", "U1.7"], "onto": ["R1.2", "J1.3"]},
        "decoupler_deleted": {"ref": "C3"},
        # SR-3386: C3 into the free top-left corner, 28.7 mm from U1.8, the
        # nearer of its two VCC pins (18.6 mm on the clean board). The old
        # [10.2, 28.2] landed it 12.6 mm away, nearer than it started.
        "decoupler_moved": {"ref": "C3", "by_mm": [-18.0, -1.94]},
        "track_removed": {"net": "OUT"},
        "board_net_renamed": {"net": "CV"},
        "part_overlapped": {"ref": "D2", "onto": "D1"},
        "wrong_package": {"ref": "C1", "donor": "D1"},
        "power_pin_open": {"pin": "U1.8"},
    },
    "mcu_blink_swd": {
        # SWDIO (J2.2) and SWCLK (J2.4) trade places at the debug header.
        "sch_nets_swapped": {"pins": ["J2.2", "J2.4"], "onto": ["U1.20", "U1.19"]},
        "decoupler_deleted": {"ref": "C1"},
        "decoupler_moved": {"ref": "C1", "by_mm": [-19.0, 22.0]},
        "track_removed": {"net": "SWDIO"},
        "board_net_renamed": {"net": "SWCLK"},
        "part_overlapped": {"ref": "R2", "onto": "R1"},
        "wrong_package": {"ref": "C2", "donor": "C3"},
        "power_pin_open": {"pin": "U1.16"},
    },
    "buck_5v_2a": {
        # EN (U1.3, tied to VIN) and FB (U1.5) trade places at the regulator.
        "sch_nets_swapped": {"pins": ["U1.3", "U1.5"], "onto": ["R1.2", "C1.1"]},
        "decoupler_deleted": {"ref": "C2"},
        "decoupler_moved": {"ref": "C2", "by_mm": [22.6, 19.27]},
        "track_removed": {"net": "BOOT"},
        "board_net_renamed": {"net": "FB"},
        "part_overlapped": {"ref": "R2", "onto": "R1"},
        "wrong_package": {"ref": "C1", "donor": "C2"},
        "power_pin_open": {"pin": "U1.2"},
    },
    "connector_constrained": {
        # UART TX (J2.2) and RX (J2.3) trade places at the header.
        "sch_nets_swapped": {"pins": ["J2.2", "J2.3"], "onto": ["U1.3", "U1.2"]},
        "decoupler_deleted": {"ref": "C3"},
        "decoupler_moved": {"ref": "C3", "by_mm": [-27.5, 12.5]},
        "track_removed": {"net": "UART_CTS"},
        "board_net_renamed": {"net": "UART_RTS"},
        "part_overlapped": {"ref": "R2", "onto": "R1"},
        "wrong_package": {"ref": "C4", "pitch_scale": 1.818,
                          "footprint": "kicad_mcp:C_1206"},
        "power_pin_open": {"pin": "U1.16"},
    },
}


def reroutes(scenario_id: str) -> dict:
    path = FIXTURES / scenario_id / "reroute.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def grade_cell(scenario_id: str, defect: str, run_dir: Path) -> dict:
    """Scorecard for the scenario's clean project with one defect planted."""
    target = TARGETS[scenario_id][defect]
    reroute = reroutes(scenario_id).get(defect)
    return grade_project(
        scenario_id, fixture_project(scenario_id), run_dir,
        lambda sch, pcb: DEFECTS[defect](sch, pcb, target, reroute))


# --- the table -------------------------------------------------------------------
DEFECT_LABELS = {
    "sch_nets_swapped": "two nets swapped in the schematic",
    "decoupler_deleted": "a decoupler deleted",
    "decoupler_moved": "a decoupler moved ~30 mm on the board",
    "track_removed": "a routed track removed",
    "board_net_renamed": "a net renamed on the board only",
    "part_overlapped": "one part moved on top of another",
    "wrong_package": "a footprint swapped for a wrong package",
    "power_pin_open": "a power pin left unconnected",
}
LAYER_SHORT = {"L1_electrical": "L1", "L2_intent": "L2", "L4_legibility": "L4",
               "L5_constraints": "L5"}


def sensitivity_table(verdicts: dict[str, dict[str, object]]) -> str:
    """Markdown table from ``{scenario: {defect: verdict}}``.

    A verdict is the tuple of scorecard layers that went red, the number of
    the issue expected to close the miss, or why the miss is left open.
    """
    scenarios = list(verdicts)
    lines = ["| planted defect | " + " | ".join(f"`{s}`" for s in scenarios) + " |",
             "|---|" + "---|" * len(scenarios)]
    for defect, label in DEFECT_LABELS.items():
        cells = []
        for s in scenarios:
            verdict = verdicts[s][defect]
            if isinstance(verdict, int):
                cells.append(f"**missed** (#{verdict})")
            elif isinstance(verdict, str):
                cells.append(f"**missed** ({verdict})")
            else:
                cells.append(" + ".join(LAYER_SHORT.get(x, x) for x in verdict))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    """Measure every cell and print what went red, with the reason."""
    import tempfile

    wanted = argv or list(TARGETS)
    for scenario_id in wanted:
        with tempfile.TemporaryDirectory(prefix="planted_") as tmp:
            card = grade_project(scenario_id, fixture_project(scenario_id),
                                 Path(tmp) / "clean")
            print(f"{scenario_id}: clean -> {red_layers(card) or 'pass'}", flush=True)
            for defect in DEFECTS:
                card = grade_cell(scenario_id, defect, Path(tmp) / defect)
                print(f"  {defect}: {red_layers(card) or 'MISSED'} "
                      f"{evidence(card) or ''}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
