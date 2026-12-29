"""#106 — a caller's string reaches a KiCad file through ``sexpr.escape``.

SR-3518 put every hand-written escape behind one writer. A second class was
only counted: f-strings that put a value straight between quotes,
``f'(property "X" "{value}"'``. A ``"``, a ``\\`` or a line break in the value
then gives a file KiCad cannot load. Each site was read; the ones that take a
caller's string (a value, a net or pad name, a reference, a material, a path)
now go through the shared writer. ``REVIEWED`` lists the ones left, with why.
The census test fails on a new unescaped site until it is escaped or listed.
"""
from __future__ import annotations

import re

from silkrein.core import sexpr

from tests.util.product_tree import product_files

NASTY = 'a"b\\c\nd'

# ``(head "{expr}"``, ``(head 3 "{expr}"`` or ``(head "Key" "{expr}"``
_HEADS = ("property|net|net_name|gr_text|fp_text|name|number|pad|pin|symbol|footprint"
          "|lib_id|model|material|type|text|text_box|label|global_label"
          "|hierarchical_label|reference|project|path|page|paper|uri|copper_finish"
          "|descr|sheet|title|comment|rule|condition")
_SITE = re.compile(r'\((?:' + _HEADS + r')\s+(?:[\w{}\[\].]+\s+)?(?:"[^"{}]*"\s+)?'
                   r'"\{([^{}"]+)\}"')
_ESCAPED = re.compile(r"\b(?:sexpr\.)?_?(?:escape|quote)\(")
# a uuid, a layer name, a module constant or a formatted number cannot hold a quote
_CANNOT = re.compile(
    r"^(?:[\w.]*u?uid\w*|_?u|[\w.]*u(?:uid\w*)?\(.*\)|[A-Z][A-Z0-9_]*(?:\[.*\])?"
    r"|[\w.]*lay(?:er)?s?\w*(?:\.name)?(?:\[\d\])?|.*:[.\d]*[gdf])$")

#: module -> {expression: why it is not escaped at this site}
_ALREADY = "escaped a line or two above, or read still escaped from a KiCad file"
_PATTERN = "a search or replace pattern over file text, not an emitter"
_LIB_ID = ("a symbol id that must equal the embedded lib_symbols name, which is "
           "copied from the library unescaped; a quote in it fails the lookup first")
_DRU = "a .kicad_dru rule name, built by re.sub to [A-Za-z0-9_] only"
_DRU_COND = ("a .kicad_dru condition: its literals are single-quoted and escaped by "
             "_dru_quote; a double quote in a net name is NOT handled (see the issue)")
_FIXED = "a value this module makes itself (a counter, a uuid path, a fixed table)"
REVIEWED: dict[str, dict[str, str]] = {
    "analysis/antenna_substrate.py": {"key": _FIXED},
    "analysis/layout_rules_crosstalk.py": {"name": _DRU},
    "analysis/layout_rules_impedance.py": {"rname": _DRU},
    "analysis/layout_rules_keepout.py": {"rname": _DRU, "cond": _DRU_COND},
    "analysis/layout_rules_length.py": {"rname": _DRU, "cond": _DRU_COND},
    "authoring/sch_gd/pcb_to_spec.py": {"lib_id": _LIB_ID},
    "analysis/mask_material.py": {"material": "a warning message, not a file"},
    "authoring/diff_pair_impedance.py": {"name": _DRU},
    "authoring/block_sheets/page.py": {
        "lib": _LIB_ID, "name": _LIB_ID, "paper": _FIXED, "path": _FIXED},
    "authoring/block_sheets/project.py": {"note": _ALREADY},
    "authoring/block_sheets/root.py": {"paper": _FIXED},
    "authoring/block_sheets/same_circuit.py": {
        "refs.get(m[1], m[1])": _ALREADY, "_QUOTED": _PATTERN},
    "authoring/dru_owned_rule.py": {"self.name": _FIXED, "self.condition": _FIXED},
    "authoring/own_npth_rule.py": {"rule_name(ref)": _DRU, "cond": _DRU_COND},
    "openems/ifa_lumped_match.py": {"_FOOTPRINT[kind]": _FIXED},
    "authoring/impedance_coupon.py": {"esc": _ALREADY},
    "authoring/isolation_rules.py": {
        "rule.clearance_rule_name": _DRU, "rule.creepage_rule_name": _DRU,
        "cond": _DRU_COND},
    "authoring/pcb/board_schematic_sync.py": {
        "name": _ALREADY, "n": _ALREADY, "new_name[i]": _ALREADY,
        "esc.get(m.group(1), m.group(1))": _ALREADY},
    "authoring/symbol_lib.py": {
        "lib_id": _PATTERN, "child_lib_id": _PATTERN, "parent_lib_id": _PATTERN},
    "symbols/derived.py": {"header": _ALREADY},
    "symbols/generators.py": {"name": _ALREADY, "number": _ALREADY},
    "authoring/sch/emit.py": {"lib_id": _LIB_ID, "path_str": _FIXED,
                                        "safe": _ALREADY},
    "authoring/sch/hierarchy.py": {"page": _FIXED},
    "authoring/sch/package_pin_numbers.py": {"lib_id": _PATTERN,
                                                       "variant": _PATTERN},
    "authoring/sch/power_symbols.py": {"lib_id": _LIB_ID},
    "authoring/sch_gd/ic_symbol_synth.py": {"lib_id": _LIB_ID},
    "authoring/sch_to_spec.py": {"sid": _PATTERN, "variant": _PATTERN},
}


def _census() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for rel, path in product_files().items():
        for m in _SITE.finditer(path.read_text()):
            expr = m.group(1)
            if not (_ESCAPED.search(expr) or _CANNOT.match(expr)):
                found.setdefault(rel, set()).add(expr)
    return found


def test_the_census_pattern_sees_an_unescaped_site_and_not_an_escaped_one():
    def hit(s):
        return [m.group(1) for m in _SITE.finditer(s) if not _ESCAPED.search(m.group(1))]
    assert hit("""f'(property "Value" "{value}"'""") == ["value"]
    assert hit("""f'(net {i} "{name}")'""") == ["name"]
    assert hit("""f'(pad "{num}" smd'""") == ["num"]
    assert hit("""f'(net {i} "{sexpr.escape(name)}")'""") == []
    assert hit("""f'(property "Value" "{_escape(v)}"'""") == []
    assert _CANNOT.match("pad_uuid") and _CANNOT.match("part.layer")
    assert _CANNOT.match("x:.4f") and not _CANNOT.match("value")


def test_no_product_module_writes_an_unreviewed_string_between_quotes():
    found = _census()
    new = {rel: sorted(exprs - set(REVIEWED.get(rel, {})))
           for rel, exprs in found.items() if exprs - set(REVIEWED.get(rel, {}))}
    assert new == {}, ("route these through silkrein.core.sexpr.escape, or add "
                       f"them to REVIEWED with the reason: {new}")


def test_the_reviewed_list_names_no_site_that_is_gone():
    found = _census()
    stale = {rel: sorted(set(exprs) - found.get(rel, set()))
             for rel, exprs in REVIEWED.items() if set(exprs) - found.get(rel, set())}
    assert stale == {}, stale


# --- the sites that are fixed: each one's output reads back as the value ------

def _strings(text: str) -> list:
    def walk(node):
        if isinstance(node, list):
            for child in node:
                yield from walk(child)
        elif isinstance(node, str):
            yield node
    return list(walk(sexpr.loads(text)))


def test_a_stackup_material_with_a_quote_reads_back():
    from silkrein.core.analysis.tline import dielectric_layer_sexpr
    text = dielectric_layer_sexpr("dielectric 1", thickness_mm=0.2, epsilon_r=4.3,
                                  loss_tangent=0.02, material=NASTY)
    assert "\n" not in text.replace("\\n", "")
    assert NASTY in _strings(text)


def test_a_pad_number_and_net_name_with_a_quote_read_back():
    from silkrein.parts.footprints import drc_runner
    pad = sexpr.loads(f'(pad {sexpr.quote(NASTY)} smd rect (at 0 0) (size 1 1) '
                      '(layers "F.Cu"))')
    text = drc_runner._pad_text(pad, 1, NASTY)
    assert _strings(text).count(NASTY) == 2


def test_a_library_path_with_a_quote_and_a_backslash_reads_back(tmp_path):
    from silkrein.parts.library_server import installer
    lib = tmp_path / 'my "libs"' / "sub\\dir"
    lib.mkdir(parents=True)
    plan = installer.build_install_plan(lib, server_url="http://localhost:1",
                                        library_name='lib "x"')
    for row, tail in ((plan.sym_lib_table_row, 'lib "x".kicad_sym'),
                      (plan.fp_lib_table_row, 'lib "x".pretty'),
                      (plan.httplib_lib_table_row, ".kicad_httplib")):
        uri = sexpr.value_of(sexpr.loads(row), "uri")
        assert uri.startswith(str(lib)) and uri.endswith(tail)
    assert sexpr.value_of(sexpr.loads(plan.sym_lib_table_row), "name") == 'lib "x"'


def test_a_3d_model_path_with_a_backslash_reads_back():
    from silkrein.parts.threed import attach
    ref = "C:\\models\\my \"part\".step"
    text = attach._format_model_block(
        model_ref=ref, offset_xyz=(0, 0, 0), rotate_xyz=(0, 0, 0),
        scale_xyz=(1, 1, 1), indent_unit="\t", base_indent="\t")
    assert sexpr.loads(text)[1] == ref


def test_a_synthesized_ic_symbol_keeps_a_value_and_a_pin_name_with_a_quote():
    from silkrein.schematic.authoring.sch_gd import ic_symbol_synth as synth
    text = synth.build_symbol_block("syn:U_X", NASTY, ["1", "2", "3", "4"],
                                    {"1": 'EN"1', "2": "GND", "3": "VIN", "4": "OUT"})
    got = _strings(text)
    assert NASTY in got and 'EN"1' in got
