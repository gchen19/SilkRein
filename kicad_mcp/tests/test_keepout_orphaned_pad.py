"""SR-547 ask 2 — warn when a keep-out orphans a pad of what it protects.

The asset tag's first antenna keep-out covered ``x < 21.5``, which swallowed
``E1`` pad 2 at x = 19.1 — the monopole's **counterpoise**. The pour then
could not reach it, and the only symptom was one

    Zone [GND] on F.Cu  <->  PTH pad 2 [GND] of E1     (missing connection)

line among many unconnected items: an antenna with no ground reference,
reported as unremarkable.
"""
from __future__ import annotations

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec


def _spec(rect, allow_nets=None) -> dict:
    return {
        "parts": [
            {"ref": "E1", "value": "ANT", "footprint": "0402",
             "at_mm": [19, 9], "pcb_at_mm": [19, 9]},
            {"ref": "U1", "value": "MOD", "footprint": "0805",
             "at_mm": [34, 9], "pcb_at_mm": [34, 9]},
        ],
        "nets": [
            {"name": "RF_ANT", "nodes": [["E1", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["E1", "2"], ["U1", "2"]]},
        ],
        "board": {
            "layers": 2, "size_mm": [60, 34],
            "keepouts": [{
                "name": "ANTENNA", "rect_mm": rect,
                "copperpour": "not_allowed", "tracks": "not_allowed",
                "vias": "not_allowed",
                "allow_nets": list(allow_nets or []),
            }],
        },
    }


def _warnings(tmp_path, spec) -> list[str]:
    res = build_pcb(parse_spec(spec), tmp_path / "b.kicad_pcb")
    return [w for w in res.get("warnings", []) if "keepout" in w]


def test_swallowed_ground_pad_is_reported(tmp_path):
    warns = _warnings(tmp_path, _spec([0, 0, 21.5, 13.0],
                                      allow_nets=["RF_ANT"]))
    assert any("E1" in w and "GND" in w for w in warns), warns


def test_the_feed_it_exists_for_is_not_reported(tmp_path):
    """RF_ANT is in ``allow_nets`` — the keep-out is designed to let it in, so
    warning about it would be noise."""
    warns = _warnings(tmp_path, _spec([0, 0, 21.5, 13.0],
                                      allow_nets=["RF_ANT"]))
    assert not any("RF_ANT" in w for w in warns), warns


def test_a_correctly_sized_keepout_is_silent(tmp_path):
    """Shrinking the region off the pad is the fix the warning asks for."""
    assert _warnings(tmp_path, _spec([0, 0, 18.0, 13.0],
                                     allow_nets=["RF_ANT"])) == []


def test_pour_allowing_keepout_does_not_warn(tmp_path):
    """The warning is about the POUR not reaching a pad; a keep-out that
    permits copper pour orphans nothing."""
    spec = _spec([0, 0, 21.5, 13.0], allow_nets=["RF_ANT"])
    spec["board"]["keepouts"][0]["copperpour"] = "allowed"
    assert _warnings(tmp_path, spec) == []


def test_no_keepouts_no_warnings(tmp_path):
    spec = _spec([0, 0, 21.5, 13.0])
    spec["board"].pop("keepouts")
    assert _warnings(tmp_path, spec) == []
