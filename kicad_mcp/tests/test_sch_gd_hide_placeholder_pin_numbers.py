"""Fix A (+ S4 broadening): hide connector-as-IC placeholder pin NUMBERS in the lib_symbol.

`circuit_to_spec.map_ic_footprint` emits `Connector_Generic:Conn_01xNN` for an
unmapped part package — a single N-pin column whose pin NAMES are hidden but whose
sequential 1..N pin NUMBERS render on top of the net labels (the
`label_over_pin_text` mass, SR-181). Those numbers are placeholder noise, not the
part's real pin functions. Fix A drops `(pin_numbers (hide yes))` into the block for
those (and only those) lib_symbols.

S4 (2026-07-08) broadened the gate from `ref==U*` to `ref not in {J*, P*}`: it also
hides unmapped MULTI-PIN PARTS rendered as connectors — MOSFETs (`Q*`, e.g. tps59124's
Q1-Q4 as `Conn_01x06`), etc. Only a REAL connector (`J*`/`P*` ref) keeps its numbers —
those ARE its real pins.
"""
import re

from kicad_mcp.authoring.sch_gd.serialize import (
    _connector_as_ic_libs,
    _hide_pin_numbers_in_blocks,
)


class _Part:
    def __init__(self, ref, symbol):
        self.ref = ref
        self.symbol = symbol


def _parts(*pairs):
    return {ref: _Part(ref, sym) for ref, sym in pairs}


def test_ic_ref_connector_symbol_is_a_placeholder():
    libs = _connector_as_ic_libs(_parts(("U1", "Connector_Generic:Conn_01x49")))
    assert libs == {"Connector_Generic:Conn_01x49"}


def test_real_connector_j_or_p_ref_is_left_alone():
    # A genuine connector keeps its numbers — J* / P* ref (S4: both excluded).
    assert _connector_as_ic_libs(_parts(("J1", "Connector_Generic:Conn_01x04"))) == set()
    assert _connector_as_ic_libs(_parts(("P1", "Connector_Generic:Conn_01x02"))) == set()


def test_mosfet_q_ref_placeholder_is_hidden():
    # S4: an unmapped MOSFET rendered as a connector (tps59124's Q1-Q4) is a placeholder,
    # NOT a real connector — its 1..N pad numbers are noise and must be hidden too.
    libs = _connector_as_ic_libs(_parts(("Q1", "Connector_Generic:Conn_01x06")))
    assert libs == {"Connector_Generic:Conn_01x06"}


def test_normal_ic_symbol_not_matched():
    # A properly-mapped IC uses a real symbol, never the generic connector.
    libs = _connector_as_ic_libs(_parts(("U2", "Regulator_Linear:LT3045")))
    assert libs == set()


def test_mixed_bag_only_placeholders_selected():
    libs = _connector_as_ic_libs(_parts(
        ("U1", "Connector_Generic:Conn_01x49"),   # IC placeholder -> hide
        ("Q1", "Connector_Generic:Conn_01x06"),   # MOSFET placeholder (S4) -> hide
        ("J1", "Connector_Generic:Conn_01x04"),   # real connector -> keep
        ("P1", "Connector_Generic:Conn_01x02"),   # real connector -> keep
        ("U2", "Regulator_Linear:LT3045"),        # real IC symbol -> n/a
        ("R1", "Device:R"),
    ))
    assert libs == {"Connector_Generic:Conn_01x49", "Connector_Generic:Conn_01x06"}


_STOCK_CONN_BLOCK = (
    '\t\t(symbol "Connector_Generic:Conn_01x49"\n'
    '\t\t\t(pin_names\n\t\t\t\t(offset 1.016)\n\t\t\t\t(hide yes)\n\t\t\t)\n'
    '\t\t\t(in_bom yes)\n'
    '\t\t)\n'
)
_DEVICE_C_BLOCK = (
    '\t\t(symbol "Device:C"\n'
    '\t\t\t(pin_numbers\n\t\t\t\t(hide yes)\n\t\t\t)\n'
    '\t\t)\n'
)


def test_inserts_hide_into_placeholder_block():
    out = _hide_pin_numbers_in_blocks(
        [_STOCK_CONN_BLOCK], {"Connector_Generic:Conn_01x49"})
    assert "(pin_numbers" in out[0]
    assert re.search(r"\(pin_numbers\s*\n\s*\(hide yes\)", out[0])
    # inserted right after the symbol header, before the existing pin_names
    assert out[0].index("(pin_numbers") < out[0].index("(pin_names")


def test_leaves_block_untouched_when_not_selected():
    out = _hide_pin_numbers_in_blocks([_STOCK_CONN_BLOCK], set())
    assert out[0] == _STOCK_CONN_BLOCK


def test_idempotent_on_block_that_already_has_pin_numbers():
    # Device:C already hides numbers; even if (wrongly) selected, don't double-insert.
    out = _hide_pin_numbers_in_blocks([_DEVICE_C_BLOCK], {"Device:C"})
    assert out[0].count("(pin_numbers") == 1
    assert out[0] == _DEVICE_C_BLOCK


def test_empty_lib_set_is_a_noop():
    blocks = [_STOCK_CONN_BLOCK, _DEVICE_C_BLOCK]
    assert _hide_pin_numbers_in_blocks(blocks, set()) == blocks
