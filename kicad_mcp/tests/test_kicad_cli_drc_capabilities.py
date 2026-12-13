"""What this box's ``kicad-cli`` DRC actually enforces (SR-769).

Our via generators use ``kicad-cli pcb drc`` as an **acceptance oracle** —
propose a via, ask DRC, keep it if the report is clean. That makes every
via/routing floor in the repo a statement about *this CLI's* DRC, not about
KiCad in general. When the oracle is blind to a check, the generators cannot
see the defect either, and the floor records the blindness as if it were
cleanliness.

That is not hypothetical. Measured on one identical board:

    kicad-cli 10.0.0 -> 0 error violations
    kicad-cli 10.0.4 -> 3 `items_not_allowed`, all of them vias sitting inside
                        a zone whose keepout block declares `(vias not_allowed)`

The CI pool is version-skewed and was never declared: `silkroute-local` 10.0.0,
the macOS runner 10.0.1, wsl-runner 10.0.4. So "N unconnected" or "DRC-clean"
is only meaningful with the CLI version named.

These tests turn that from an invisible assumption into a **declared,
version-conditional expectation**: on a CLI that is known-blind the probe
xfails with the reason attached, and it flips to a plain pass the moment the
box is upgraded — no ledger entry to remember, no silent drift either way.
`strict=True` means a blind-listed CLI that *does* enforce is also loud.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import _emit_keepout_zone
from kicad_mcp.cli import KiCadCli

# kicad-cli releases known NOT to enforce zone `(keepout …)` flags in DRC.
# Measured, not assumed — see the module docstring. 10.0.1 is listed on the
# strength of SR-594's macOS runner sharing 10.0.0's behaviour on the tests that
# would have exposed it; drop it here the moment someone probes a 10.0.1 box
# directly.
_KEEPOUT_BLIND_CLI = ("10.0.0", "10.0.1", "10.0.2", "10.0.3")


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _board_with_via_in_keepout(tmp_path: Path, **flags) -> Path:
    """A minimal board: one keep-out rule area with a via sitting inside it."""
    poly = [(10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)]
    zone = _emit_keepout_zone("cap_probe_ko", poly, ("F.Cu", "B.Cu"), **flags)
    pcb = tmp_path / "probe.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb\n\t(version 20241229)\n\t(generator "t")\n'
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        '\t(net 0 "")\n\t(net 1 "GND")\n'
        "\t(via (at 15 15) (size 0.6) (drill 0.3) (layers \"F.Cu\" \"B.Cu\")"
        ' (net 1) (uuid "00000000-0000-0000-0000-0000000000aa"))\n'
        f"{zone}\n"
        "\t(gr_rect (start 0 0) (end 40 30) (stroke (width 0.1) (type solid))"
        ' (layer "Edge.Cuts"))\n)\n')
    return pcb


def _enforces_keepout_vias(cli: KiCadCli, tmp_path: Path) -> bool:
    pcb = _board_with_via_in_keepout(tmp_path, vias="not_allowed")
    # allow_builtin_rules (SR-1202): the probe board is synthesised here with
    # its own .kicad_dru and no project — the question is what THIS kicad-cli
    # enforces, not what any board declares.
    rep = cli.drc(pcb, report_path=tmp_path / "probe.drc.json",
                  schematic_parity=False, allow_builtin_rules=True).report
    return any(v.get("type") == "items_not_allowed"
               and v.get("severity") == "error"
               for v in rep.get("violations", []))


def test_drc_enforces_zone_keepout_vias(cli: KiCadCli, tmp_path: Path, request):
    """A via inside `(vias not_allowed)` must be reported as a violation.

    xfails (declared, not silent) on the CLI releases measured to ignore zone
    keepout flags. When the runner is upgraded this turns green on its own.
    """
    ver = cli.version()
    if any(ver.startswith(v) for v in _KEEPOUT_BLIND_CLI):
        request.node.add_marker(pytest.mark.xfail(
            strict=True,
            reason=(f"SR-769: kicad-cli {ver} does not enforce zone keepout "
                    "flags, so the DRC acceptance oracle our via generators "
                    "rely on is blind here. Upgrade to >= 10.0.4 to gate on "
                    "it.")))
    assert _enforces_keepout_vias(cli, tmp_path), (
        f"kicad-cli {ver} did not report a via inside a `(vias not_allowed)` "
        "keep-out — the DRC acceptance oracle is blind to this check")


def test_keepout_probe_is_clean_when_the_flag_permits_vias(
        cli: KiCadCli, tmp_path: Path):
    """Control: the SAME board with `(vias allowed)` must be clean on EVERY CLI.

    Without this, `test_drc_enforces_zone_keepout_vias` could pass for the
    wrong reason — some unrelated violation on the probe board would look like
    keepout enforcement. This pins that the probe measures the flag and
    nothing else, and it is the shape SR-798 relies on for the switcher
    keep-out (its own vias are legal there).
    """
    pcb = _board_with_via_in_keepout(tmp_path, vias="allowed")
    # allow_builtin_rules (SR-1202): the probe board is synthesised here with
    # its own .kicad_dru and no project — the question is what THIS kicad-cli
    # enforces, not what any board declares.
    rep = cli.drc(pcb, report_path=tmp_path / "control.drc.json",
                  schematic_parity=False, allow_builtin_rules=True).report
    bad = [v for v in rep.get("violations", [])
           if v.get("type") == "items_not_allowed"]
    assert bad == [], f"control board is not clean on kicad-cli {cli.version()}: {bad}"


def test_cli_version_is_reported(cli: KiCadCli):
    """The version must be knowable — a floor without its CLI version is not
    reproducible, and that is precisely what let SR-769 hide across a pool
    running 10.0.0 / 10.0.1 / 10.0.4."""
    ver = cli.version()
    assert ver and ver[0].isdigit(), f"unusable kicad-cli version string: {ver!r}"
    print(f"\nkicad-cli under test: {ver}")
