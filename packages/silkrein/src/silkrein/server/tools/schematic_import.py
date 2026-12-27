"""MCP tool — an existing schematic as a circuit spec (#157).

Importing this module REGISTERS its tool on the shared ``mcp`` instance. It is
its own module because ``tools/authoring.py`` is size-ratcheted (SR-1665).
"""
from __future__ import annotations

import json
from pathlib import Path

from silkrein.schematic.authoring import sch_to_spec as _impl
from silkrein.server.mcp_app import mcp

#: A spec larger than this is not returned inline: ``out_path`` is required.
INLINE_LIMIT_BYTES = 256 * 1024


@mcp.tool()
def schematic_to_spec(sch_path: str, out_path: str | None = None,
                      nets_from: str = "kicad", hierarchy: bool = True,
                      embed_symbols: bool = True, check: bool = True,
                      pose_keys: str = "at_mm") -> dict:
    """Read an existing ``.kicad_sch`` into the JSON circuit spec
    ``build_project`` takes: ``{parts, nets, _lib_symbols}``. Read-only. Give
    the ROOT sheet for a whole hierarchical project.

    ``nets_from``:

    * ``"kicad"`` (default) — parts and nets are ``kicad-cli``'s netlist of the
      file: any hierarchy depth, a sheet drawn several times, buses and
      mirrored symbols are KiCad's own answer. Each part has ``ref``,
      ``value``, ``footprint``, ``symbol``, ``sheet`` (``None`` on the root;
      nested sheet names joined with ``__``) and ``unit`` for a multi-unit
      part. No poses. Needs kicad-cli.
    * ``"drawing"`` — connectivity rebuilt from wires and labels. Keeps what
      only the drawing says (``at_mm``, ``net_style``, ``direction``, intent
      properties) and round-trips sheets this server emitted. ⚠ NOT exact on
      human-drawn projects: it reads no buses, does not mirror symbols, walks
      only the root's own sheets (no nesting) and gives every instance of a
      repeated sheet the same references. ``hierarchy=False``
      reads the one file alone (``"drawing"`` only). ``pose_keys="sch"``
      writes the poses as ``sch_at_mm`` / ``sch_rotation_deg`` (symbol only).

    ⚠ Read ``netlist_check`` on every result: the spec against KiCad's netlist.
    ``exact`` false means the spec is wrong — ``nets.spec_shorts`` (a spec net
    joins separate KiCad nets), ``nets.spec_opens``, ``nets.pins_missing``,
    ``parts.missing_in_spec``, ``nets.ambiguous_pins`` (pins with one number, or
    none, on different nets) — and ``warnings`` says so. ``checked: false`` +
    ``reason`` when nothing was compared (no kicad-cli, ``check=False``).

    ``out_path`` writes the spec as JSON and returns ``spec_path``, not
    ``spec``; a spec over 256 kB is only returned so. ``sheets`` lists
    every sheet instance; ``spec._meta.missing_symbols`` the symbols no sheet
    embeds. ``embed_symbols=False`` leaves ``_lib_symbols`` out.

    A legacy KiCad 5 ``.sch`` is refused. The spec may not BUILD: ``build_project``
    refuses a footprint or symbol it cannot resolve.
    """
    res = _impl.sch_to_spec(sch_path, nets_from=nets_from, hierarchy=hierarchy,
                            lib_symbols=embed_symbols, check=check, pose_keys=pose_keys)
    if not res.get("ok"):
        return res
    spec = res["spec"]
    res["summary"] = {"parts": len({p["ref"] for p in spec["parts"]}),
                      "nets": len(spec["nets"]),
                      "lib_symbols": len(spec.get("_lib_symbols") or {})}
    body = json.dumps(spec, indent=1, sort_keys=True, default=list) + "\n"
    if out_path:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(body)
        res["spec_path"] = str(out)
        del res["spec"]
    elif len(body.encode()) > INLINE_LIMIT_BYTES:
        del res["spec"]
        res["ok"] = False
        res["reason"] = (f"the spec is {len(body.encode()) // 1024} kB, over the "
                         f"{INLINE_LIMIT_BYTES // 1024} kB inline limit: pass out_path "
                         "to have it written to a file (or embed_symbols=False)")
    return res
