"""SR-2684 — fold pcbnew's ``<image>::N`` DSN copies of one footprint back together.

Since SR-2116 every catalog footprint carries a courtyard rectangle, and pcbnew's
Specctra export starts that outline at a different vertex on a rotated instance,
so two identical 0805s get two images. The split reorders what Freerouting reads
(rail_ladder_2: 0 -> 4 vias with placement identical). These tests pin the text
pass; ``test_pcb_toys.py::test_fr_floor_does_not_regress`` is the routed check.
"""
from __future__ import annotations

from kicad_mcp.autorouter import orchestrator
from kicad_mcp.autorouter.dsn import fold_split_dsn_images, fold_split_dsn_images_text

PAD = "RoundRect[T]Pad_1200.000000x1400.000000_301.142000_um_0.000000_0"

SPLIT = f"""(pcb x.dsn
  (placement
    (component kicad_mcp:C_0805
      (place C1 140325 -100425 front 90 (PN 10u))
      (place C21 156325 -100425 front 90 (PN 10u))
    )
    (component kicad_mcp:C_0805::1
      (place C2 142825 -110425 front 0 (PN 22u))
    )
    (component "Lib:Odd Name"
      (place U1 1 2 front 0 (PN x))
    )
  )
  (library
    (image kicad_mcp:C_0805
      (outline (polygon signal 0  -1795 -945  -1795 945  1795 945  1795 -945))
      (pin {PAD} 1 -950 0)
      (pin {PAD} 2 950 0)
    )
    (image kicad_mcp:C_0805::1
      (outline (polygon signal 0  1795 -945  -1795 -945  -1795 945  1795 945))
      (pin {PAD} 1 -950 0)
      (pin {PAD} 2 950 0)
    )
    (image "Lib:Odd Name"
      (pin {PAD} 1 0 0)
    )
  )
)
"""

FOLDED = f"""(pcb x.dsn
  (placement
    (component kicad_mcp:C_0805
      (place C1 140325 -100425 front 90 (PN 10u))
      (place C21 156325 -100425 front 90 (PN 10u))
      (place C2 142825 -110425 front 0 (PN 22u))
    )
    (component "Lib:Odd Name"
      (place U1 1 2 front 0 (PN x))
    )
  )
  (library
    (image kicad_mcp:C_0805
      (outline (polygon signal 0  -1795 -945  -1795 945  1795 945  1795 -945))
      (pin {PAD} 1 -950 0)
      (pin {PAD} 2 950 0)
    )
    (image "Lib:Odd Name"
      (pin {PAD} 1 0 0)
    )
  )
)
"""


def test_an_outline_only_split_folds_into_its_base_image():
    out, info = fold_split_dsn_images_text(SPLIT)
    assert info["folded"] == {"kicad_mcp:C_0805::1": "kicad_mcp:C_0805"}
    assert out == FOLDED


def test_the_fold_is_idempotent():
    out, info = fold_split_dsn_images_text(FOLDED)
    assert out == FOLDED and info["folded"] == {}


def test_a_split_with_different_pins_is_kept():
    """A genuinely different image (a pad moved) is a real footprint variant."""
    text = SPLIT.replace(f"(pin {PAD} 2 950 0)\n    )\n    (image \"Lib",
                         f"(pin {PAD} 2 1000 0)\n    )\n    (image \"Lib")
    assert text != SPLIT
    out, info = fold_split_dsn_images_text(text)
    assert out == text and info["folded"] == {}


def test_the_file_form_rewrites_only_on_a_change(tmp_path):
    p = tmp_path / "b.dsn"
    p.write_text(FOLDED)
    before = p.stat().st_mtime_ns
    assert fold_split_dsn_images(p)["folded"] == {}
    assert p.stat().st_mtime_ns == before
    p.write_text(SPLIT)
    fold_split_dsn_images(p)
    assert p.read_text() == FOLDED


def test_the_orchestrator_folds_right_after_export():
    """The pass must run on every exported DSN, before the clearance pad."""
    import inspect
    src = inspect.getsource(orchestrator)
    fold = src.index("fold_split_dsn_images(dsn_path)")
    pad = src.index("pad_dsn_clearances(dsn_path")
    assert src.index("export_dsn(pcb, dsn_path)") < fold < pad


def test_a_multi_line_outline_is_ignored_like_a_one_line_one():
    """pcbnew wraps a long outline path; the fold must not depend on the wrap."""
    wrapped = SPLIT.replace(
        "(outline (polygon signal 0  1795 -945  -1795 -945  -1795 945  1795 945))",
        "(outline (polygon signal 0  1795 -945  -1795 -945\n"
        "            -1795 945  1795 945))")
    assert wrapped != SPLIT
    out, info = fold_split_dsn_images_text(wrapped)
    assert info["folded"] == {"kicad_mcp:C_0805::1": "kicad_mcp:C_0805"}
    assert out == FOLDED


def test_every_identical_split_folds_and_its_place_rows_move_in_order():
    three = SPLIT.replace(
        "    (component \"Lib:Odd Name\"",
        "    (component kicad_mcp:C_0805::2\n"
        "      (place C3 1 1 back 270 (PN 1u))\n"
        "      (place C4 2 2 front 180 (PN 1u))\n"
        "    )\n"
        "    (component \"Lib:Odd Name\"", 1).replace(
        "    (image \"Lib:Odd Name\"",
        "    (image kicad_mcp:C_0805::2\n"
        f"      (outline (path signal 100  -1000 625  1000 625))\n"
        f"      (pin {PAD} 1 -950 0)\n"
        f"      (pin {PAD} 2 950 0)\n"
        "    )\n"
        "    (image \"Lib:Odd Name\"", 1)
    out, info = fold_split_dsn_images_text(three)
    assert info["folded"] == {"kicad_mcp:C_0805::1": "kicad_mcp:C_0805",
                              "kicad_mcp:C_0805::2": "kicad_mcp:C_0805"}
    assert "::1" not in out and "::2" not in out
    rows = [ln.split()[1] for ln in out.splitlines() if ln.strip().startswith("(place C")]
    assert rows == ["C1", "C21", "C2", "C3", "C4"]
    assert "(place C3 1 1 back 270 (PN 1u))" in out    # the row moves verbatim


def test_a_split_that_differs_only_in_a_keepout_is_kept():
    text = SPLIT.replace(
        f"(pin {PAD} 2 950 0)\n    )\n    (image \"Lib",
        f"(pin {PAD} 2 950 0)\n      (keepout \"\" (rect signal -1 -1 1 1))\n"
        "    )\n    (image \"Lib")
    assert text != SPLIT
    out, info = fold_split_dsn_images_text(text)
    assert out == text and info["folded"] == {}


def test_a_split_image_with_no_component_is_left_alone():
    text = SPLIT.replace(
        "    (component kicad_mcp:C_0805::1\n"
        "      (place C2 142825 -110425 front 0 (PN 22u))\n    )\n", "")
    out, info = fold_split_dsn_images_text(text)
    assert out == text and info["folded"] == {}
