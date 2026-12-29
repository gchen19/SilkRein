"""The name a person reads for each tool, sent to a client as its title (#1076).

A title is made from the tool's own name, so a new tool has one without a line here:
``analyze_ac_pdn_tool`` is "Analyze AC PDN". :data:`SPELLING` holds the words that are not
written in lower case, :data:`FAMILY` the prefixes that name what a tool works through, and
:data:`TITLES` the names whose own words would tell a person too little.
"""
from __future__ import annotations

#: A word of a tool name -> how it is written. All others stay in lower case.
SPELLING = {
    "3d": "3D", "ac": "AC", "bga": "BGA", "bom": "BOM", "carlo": "Carlo", "dft": "DFT",
    "dip": "DIP", "drc": "DRC", "erc": "ERC", "fmea": "FMEA", "frontend": "front end",
    "gerbers": "Gerbers", "ibis": "IBIS", "ifa": "IFA", "jlc": "JLCPCB", "kicad": "KiCad",
    "lcsc": "LCSC", "monte": "Monte", "mouser": "Mouser", "mpns": "MPNs", "nfc": "NFC",
    "openems": "openEMS", "pcb": "PCB", "pcba": "PCBA", "pdf": "PDF", "pdn": "PDN",
    "qfn": "QFN", "rf": "RF", "selftest": "self-test", "soic": "SOIC",
    "sparams": "S-parameters", "spice": "SPICE", "touchstone": "Touchstone", "vs": "vs.",
}

#: A first word that names what the tool works through -> what stands before the colon.
FAMILY = {"ipc": "Open KiCad board", "openems": "openEMS", "spice": "SPICE"}

TITLES = {
    "export": "Export with KiCad",
    "export_board_layers_pdf": "Export board layers as PDF",
    "export_pcb_3d": "Export PCB as 3D model",
    "fanout": "Fan out BGA and fine-pitch pads",
    "find_parts_all": "Find parts at several suppliers",
    "find_parts_mouser": "Find parts at Mouser",
    "generate_footprint_bga": "Generate BGA footprint",
    "generate_footprint_dip": "Generate DIP footprint",
    "generate_footprint_qfn": "Generate QFN footprint",
    "generate_footprint_soic": "Generate SOIC footprint",
    "generate_footprint_twopad": "Generate two-pad footprint",
    "ipc_check": "Open KiCad board: check connection",
    "lookup_parts_mouser": "Look up parts at Mouser",
    "price_bom_mouser": "Price BOM at Mouser",
    "route_feedback": "Unblock a net by moving parts",
    "server_info": "SilkRein server info",
    "verify": "Verify project",
}


def _first_upper(text: str) -> str:
    """``text`` with a capital, unless its first word has a spelling of its own."""
    return text if text.split()[0] in SPELLING.values() else text[:1].upper() + text[1:]


def title(tool: str) -> str:
    """The title of ``tool``, in sentence case."""
    if tool in TITLES:
        return TITLES[tool]
    words = tool.removesuffix("_tool").split("_")
    family = FAMILY.get(words[0]) if len(words) > 1 else None
    text = " ".join(SPELLING.get(w, w) for w in (words[1:] if family else words))
    return f"{family}: {text}" if family else _first_upper(text)
