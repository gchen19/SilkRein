"""Characterization corpus for ``_generate_switcher_keepout_zones`` (#327, epic #9).

The function is being split into stages. This module pins what it returns
before the first edit: every case below is one direct call, and its whole
return value -- the zone strings and the area dicts -- is hashed. One digest
per spec lives in ``goldens/switcher_keepout_327/manifest.json``; the
extraction is behaviour-preserving exactly when that file does not change.

A case is ``(spec, pose, recipe, escape, layers)``:

* **spec** -- every ``datasets/hand_authored_references/*/spec.json``, plus the
  hand-built ``SYNTHETIC_SPECS`` below, which hold the shapes the references
  lack (a boot cap, a snubber on the switch node, an inductor land with a pad
  on its own centre, two phases).
* **pose** -- ``spec`` (the coordinates the spec carries) or a seeded scatter
  of all parts inside a square of the given half-width, each turned by a
  multiple of 90 degrees. The scatters are what reach the clip rules: they put
  inductor and boot-cap pads inside, outside and on the rim of the quiet zone.
  Positions come from SHA-256, not ``random``, so they cannot drift with the
  interpreter.
* **recipe** -- no recipe keep-outs, or a synthetic list that names the first
  inductor's nets and the busiest net as aggressors (it overrides a detected
  switcher's victims or synthesizes a keep-out), plus an aggressor no part is
  on and an entry with no victims.
* **escape** -- no inner-plane escape nets, or every net on an inductor.
* **layers** -- the two-layer or the four-layer copper stack.

A reference whose footprint only its own build script registers is parsed
non-strict: the part keeps no land pattern, which is how the corpus reaches
the "no catalog entry" branches.

Run it as a script to (re)write or check the manifest::

    python tests/switcher_keepout_corpus_327.py --write
    python tests/switcher_keepout_corpus_327.py --check
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS_DIR = HERE / "datasets" / "hand_authored_references"
MANIFEST = HERE / "goldens" / "switcher_keepout_327" / "manifest.json"

Pose = tuple[str, float | None, int]

# (label, half-width of the scatter square in mm, seed). ``None`` = the spec's own
# coordinates.
POSES: tuple[Pose, ...] = (
    ("spec", None, 0),
    *((f"tight-{seed}", 3.0, seed) for seed in range(8)),
    *((f"near-{seed}", 6.0, seed) for seed in range(8)),
    *((f"wide-{seed}", 12.0, seed) for seed in range(4)),
)
LAYER_SETS: dict[str, tuple[str, ...]] = {
    "2L": ("F.Cu", "B.Cu"),
    "4L": ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"),
}
# (recipe keep-outs?, inner escape nets?, layer set) -- the argument variants each
# posed circuit is called with.
VARIANTS: tuple[tuple[bool, bool, str], ...] = (
    (False, False, "4L"),
    (False, True, "2L"),
    (True, False, "2L"),
    (True, True, "4L"),
)


def _spec(parts: dict[str, str], nets: dict[str, list[str]], layers: int = 4) -> dict:
    """A spec from ``{ref: footprint}`` and ``{net: ["REF.pad", ...]}``."""
    return {
        "parts": [{"ref": ref, "value": ref, "footprint": fp}
                  for ref, fp in parts.items()],
        "nets": [{"name": name, "nodes": [node.split(".") for node in nodes]}
                 for name, nodes in nets.items()],
        "board": {"layers": layers, "size_mm": [50.0, 40.0]},
    }


_BUCK_PARTS = {"U1": "SOIC-8", "L1": "0805", "C1": "0805", "R1": "0402"}

SYNTHETIC_SPECS: dict[str, dict] = {
    # The plain buck of test_switcher_keepout: U1 drives SW into L1, RESET is
    # the victim.
    "syn_buck": _spec(_BUCK_PARTS, {
        "SW": ["U1.1", "L1.1"], "VOUT": ["L1.2", "C1.1"],
        "RESET": ["U1.4", "R1.1"], "GND": ["U1.5", "C1.2", "R1.2"]}),
    # A boot cap C5 from BST (U1.2) to SW, and a snubber R9 from SW to a net the
    # IC is not on.
    "syn_buck_bootcap": _spec(
        {**_BUCK_PARTS, "C5": "0402", "R9": "0402", "C9": "0402"}, {
            "SW": ["U1.1", "L1.1", "C5.2", "R9.1"], "VOUT": ["L1.2", "C1.1"],
            "BST": ["U1.2", "C5.1"], "SNUB": ["R9.2", "C9.1"],
            "RESET": ["U1.4", "R1.1"], "GND": ["U1.5", "C1.2", "R1.2", "C9.2"]}),
    # An inductor on a land with a pad at its own centre (pad 9 of SOIC-8-EP).
    "syn_buck_centre_pad": _spec({**_BUCK_PARTS, "L1": "SOIC-8-EP"}, {
        "SW": ["U1.1", "L1.1"], "VOUT": ["L1.9", "C1.1"],
        "RESET": ["U1.4", "R1.1"], "GND": ["U1.5", "C1.2", "R1.2"]}),
    # Two phases on one IC: SW into L1 and LX into L2, with a boot cap on LX.
    "syn_two_phase": _spec({**_BUCK_PARTS, "L2": "0805", "C6": "0402"}, {
        "SW": ["U1.1", "L1.1"], "LX": ["U1.8", "L2.1", "C6.2"],
        "VOUT": ["L1.2", "L2.2", "C1.1"], "BST2": ["U1.7", "C6.1"],
        "RESET": ["U1.4", "R1.1"], "GND": ["U1.5", "C1.2", "R1.2"]}),
    # No switch-named net at all: only a recipe keep-out can make a zone.
    "syn_no_switch_name": _spec({"U1": "SOIC-8", "L1": "0805", "C1": "0805"}, {
        "VA": ["U1.1", "L1.1"], "VB": ["L1.2", "C1.1"], "SDA": ["U1.4"],
        "GND": ["U1.5", "C1.2"]}, layers=2),
}


def _unit(*key: object) -> float:
    """A number in [0, 1) that depends only on ``key``."""
    digest = hashlib.sha256("/".join(map(str, key)).encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2.0 ** 64


def corpus_specs() -> list[tuple[str, dict]]:
    """``(name, spec)`` for every reference spec, then the synthetic ones."""
    refs = [(path.parent.name, json.loads(path.read_text()))
            for path in sorted(CORPUS_DIR.glob("*/spec.json"))]
    return refs + sorted(SYNTHETIC_SPECS.items())


def posed_circuit(name: str, spec: dict, pose: Pose):
    """Parse ``spec`` and, for a scatter pose, place every part."""
    from kicad_mcp.authoring.pcb_writer import parse_spec

    try:
        circuit = parse_spec(json.loads(json.dumps(spec)))
    except ValueError:
        circuit = parse_spec(json.loads(json.dumps(spec)), strict=False)
    _label, half, seed = pose
    if half is None:
        return circuit
    for part in circuit.parts:
        x = 100.0 + (2.0 * _unit(name, half, seed, part.ref, "x") - 1.0) * half
        y = 100.0 + (2.0 * _unit(name, half, seed, part.ref, "y") - 1.0) * half
        part.pcb_at_mm = (round(x, 2), round(y, 2))
        part.pcb_rotation_deg = 90.0 * int(4 * _unit(name, half, seed, part.ref, "r"))
    return circuit


def _inductor_refs(circuit) -> list[str]:
    return sorted(p.ref for p in circuit.parts if p.ref.startswith("L"))


def synthetic_recipe_keepouts(circuit) -> list[tuple[str, list]]:
    """Recipe keep-outs that reach every branch of the recipe merge."""
    net_names = [n.name for n in circuit.nets]
    if not net_names:
        return [("NO_SUCH_NET", ["X"])]
    inductors = set(_inductor_refs(circuit)[:1])
    on_inductor = [n.name for n in circuit.nets
                   if any(ref in inductors for ref, _pin in n.nodes)]
    busiest = max(circuit.nets, key=lambda n: (len(n.nodes), n.name)).name
    out: list[tuple[str, list]] = []
    for aggressor in dict.fromkeys([*on_inductor, busiest]):
        victims = [n for n in net_names if n != aggressor][:3]
        out.append((aggressor, [*victims, ""]))
    out.append(("NO_SUCH_NET", net_names[:1]))
    out.append((net_names[0], ["", None]))
    return out


def inductor_nets(circuit) -> set[str]:
    """Every net with a node on an inductor."""
    inductors = set(_inductor_refs(circuit))
    return {n.name for n in circuit.nets
            if any(ref in inductors for ref, _pin in n.nodes)}


def run_case(name: str, spec: dict, pose: Pose,
             recipe: bool, escape: bool, layers: str) -> dict:
    """One call's full return value (or the exception it raised), JSON-ready."""
    from kicad_mcp.authoring.pcb.stitching import _generate_switcher_keepout_zones

    circuit = posed_circuit(name, spec, pose)
    kwargs = {
        "layers": LAYER_SETS[layers],
        "recipe_keepouts": synthetic_recipe_keepouts(circuit) if recipe else None,
        "inner_escape_nets": inductor_nets(circuit) if escape else None,
    }
    try:
        zones, areas = _generate_switcher_keepout_zones(circuit, **kwargs)
    except Exception as exc:  # the corpus pins a refusal as well as a result
        return {"raised": type(exc).__name__, "message": str(exc)}
    return {"zones": zones, "areas": areas}


def spec_cases(name: str, spec: dict) -> dict[str, dict]:
    """``{case id: return value}`` for every pose and argument variant of a spec."""
    return {
        f"{pose[0]}|recipe={int(recipe)}|escape={int(escape)}|{layers}":
            run_case(name, spec, pose, recipe, escape, layers)
        for pose in POSES
        for recipe, escape, layers in VARIANTS
    }


def _sha(payload: object) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def collect(names: set[str] | None = None) -> dict[str, str]:
    """``{spec name: digest of all its cases}``, over the corpus or the named specs."""
    return {name: _sha(spec_cases(name, spec))
            for name, spec in corpus_specs()
            if names is None or name in names}


def census() -> dict[str, int]:
    """How much of the corpus is not a trivial "no switcher" answer."""
    calls = zones = specs_with_zone = raised = 0
    for name, spec in corpus_specs():
        cases = spec_cases(name, spec)
        calls += len(cases)
        made = sum(len(c.get("zones", ())) for c in cases.values())
        raised += sum("raised" in c for c in cases.values())
        zones += made
        specs_with_zone += bool(made)
    return {"specs": len(corpus_specs()), "calls": calls, "zones": zones,
            "specs_with_a_zone": specs_with_zone, "calls_that_raised": raised}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="rewrite the manifest")
    mode.add_argument("--check", action="store_true", help="compare with the manifest")
    mode.add_argument("--census", action="store_true", help="count calls and zones")
    args = parser.parse_args(argv)
    if args.census:
        print(json.dumps(census()))
        return 0
    got = collect()
    print(f"{len(got)} specs x {len(POSES) * len(VARIANTS)} calls, digest {_sha(got)}")
    if args.write:
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps(got, indent=0, sort_keys=True) + "\n")
        return 0
    want = json.loads(MANIFEST.read_text())
    moved = sorted(k for k in set(got) | set(want) if got.get(k) != want.get(k))
    for key in moved:
        print(f"  MOVED {key}")
    print("identical" if not moved else f"{len(moved)} spec(s) moved")
    return 1 if moved else 0


if __name__ == "__main__":
    sys.exit(main())
