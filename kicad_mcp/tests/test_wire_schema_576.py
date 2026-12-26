"""#576: the request schema stays inside the structured-output limits, and what
comes back becomes a FootprintExtraction with a source for every number."""
from __future__ import annotations

import ast
import importlib
from types import SimpleNamespace

import pytest

pytest.importorskip("anthropic")
pytest.importorskip("pypdf")

import silkrein.parts.extraction as extraction_package
from silkrein.parts.extraction.evidence import _numbers, check_citations
from silkrein.parts.extraction.extractor import SYSTEM_PROMPT, extract_footprint_dims
from silkrein.parts.extraction.land_pattern_check import check_land_pattern
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.wire import (
    MAX_OPTIONAL_PARAMETERS,
    MAX_UNION_PARAMETERS,
    PinFunction,
    WireDimension,
    WireExtraction,
    WireLandPatternCheck,
    schema_parameters,
    to_extraction,
)

from tests._text_pdf import write_text_pdf
from tests.util.product_tree import product_files


def _request_schemas() -> list[tuple[str, str]]:
    """``(module, model name)`` for every ``output_format=<Model>`` and
    ``output_format(<Model>)`` in the package."""
    found = set()
    for path in product_files("extraction", recursive=False).values():
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.keyword) and node.arg == "output_format":
                asked = [node.value]
            elif isinstance(node, ast.Call) and getattr(node.func, "id", "") == "output_format":
                asked = node.args
            else:
                continue
            found |= {(path.stem, a.id) for a in asked
                      if isinstance(a, ast.Name) and a.id[0].isupper()}
    return sorted(found)


def _dim(quantity, nom=(), *, lo=(), hi=(), text="", page=1):
    return {"quantity": quantity, "min": list(lo), "nom": list(nom), "max": list(hi),
            "printed_text": text or " ".join(map(str, (*lo, *nom, *hi))), "page": page}


def _soic8(**changes) -> dict:
    pads = [{"number": str(i + 1), "x": -2.7, "y": -1.905 + 1.27 * i, "w": 1.55, "h": 0.6,
             "shape": "roundrect", "drill": []} for i in range(4)]
    pads += [{**p, "number": str(9 - int(p["number"])), "x": 2.7} for p in pads]
    out = {
        "part_number": "XY358", "package_family": "SOIC-8", "drawing_code": "D0008A",
        "pin_count": 8,
        "geometry": {"dimensions": [_dim("pitch", [1.27]), _dim("body_width", [3.9]),
                                    _dim("body_length", lo=[4.8], hi=[5.0])],
                     "pads": pads, "exposed_pad": [], "ball_grid": []},
        "lead_form": "gull_wing", "density": "B", "keepouts": [], "mechanical_holes": [],
        "pins": [{"number": "1", "name": "OUT1", "function": "analog_out", "confidence": "high"},
                 {"number": "2", "name": "", "function": "unclassified", "confidence": "low"}],
        "source_page": 1, "overall_confidence": "high", "notes": "",
    }
    out.update(changes)
    return out


def _wire(**changes) -> WireExtraction:
    return WireExtraction.model_validate(_soic8(**changes))


class _Client:
    """Answers one request with ``reply``, streamed as the SDK does without an
    ``output_format``: the text and the stop reason, nothing parsed. The real SDK is
    in test_model_reply_576."""

    def __init__(self, reply, stop_reason="end_turn"):
        self.kwargs = None
        self.reply, self.stop_reason = reply, stop_reason
        self.messages = self

    def schema(self):
        """The title of the schema that was asked for."""
        return self.kwargs["output_config"]["format"]["schema"]["title"]

    def stream(self, **kwargs):
        self.kwargs = kwargs
        response = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.reply.model_dump_json())],
            parsed_output=None, stop_reason=self.stop_reason,
            usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=None,
                                  cache_creation_input_tokens=0))

        class _Stream:
            def __enter__(self):
                return SimpleNamespace(get_final_message=lambda: response)

            def __exit__(self, *_exc):
                return False

        return _Stream()


class _ParsedClient:
    """A stand-in without ``stream`` that hands over a model of its own."""

    def __init__(self, reply):
        self.messages = SimpleNamespace(parse=lambda **_kw: SimpleNamespace(
            parsed_output=reply, stop_reason="end_turn", usage=None))


# --- the limits ----------------------------------------------------------------


def test_every_request_schema_of_the_package_is_found():
    names = {name for _module, name in _request_schemas()}
    assert {"WireExtraction", "WireLandPatternCheck", "PinoutExtraction", "CircuitExtraction",
            "PinLimitExtraction", "PinFunctionExtraction", "ECExtraction"} <= names
    assert "FootprintExtraction" not in names


@pytest.mark.parametrize(("module", "name"), _request_schemas())
def test_request_schema_is_inside_the_api_limits(module, name):
    model = getattr(importlib.import_module(f"{extraction_package.__name__}.{module}"), name)
    optional, unions = schema_parameters(model)
    assert optional <= MAX_OPTIONAL_PARAMETERS, f"{name}: {optional} optional parameters"
    assert unions <= MAX_UNION_PARAMETERS, f"{name}: {unions} union-typed parameters"


@pytest.mark.parametrize("model", [WireExtraction, WireLandPatternCheck])
def test_wire_schemas_have_no_optional_and_no_union(model):
    assert schema_parameters(model) == (0, 0)


def test_the_counter_expands_references():
    """FootprintExtraction reuses Toleranced six times; the grammar holds six copies."""
    optional, unions = schema_parameters(FootprintExtraction)
    assert optional > MAX_OPTIONAL_PARAMETERS
    assert unions > MAX_UNION_PARAMETERS


def test_the_sdk_accepts_the_schema_unchanged():
    from anthropic.lib._parse._transform import transform_schema
    sent = transform_schema(WireExtraction.model_json_schema())
    assert set(sent["required"]) == set(WireExtraction.model_fields)


# --- conversion ----------------------------------------------------------------


def test_conversion_keeps_every_field():
    wire = _wire(
        geometry={**_soic8()["geometry"], "exposed_pad": [
            {"x": 0.1, "y": 0, "w": 2.4, "h": 3.1, "number": "9", "connects_to": "GND",
             "thermal_vias": "yes", "mask_opening": []}]},
        keepouts=[{"name": "antenna", "polygon": [{"x": 0, "y": 0}, {"x": 1, "y": 0},
                                                  {"x": 1, "y": 1}],
                   "layers": [], "forbids": ["tracks", "copper_pour"], "max_height": [2.5],
                   "page": 1}],
        mechanical_holes=[{"x": 3, "y": 4, "drill": [1.0, 2.0], "plated": True,
                           "copper": [2.0, 3.0], "number": ""}])
    ex, notes = to_extraction(wire)
    assert notes == []
    assert ex.pitch_mm == 1.27
    assert (ex.body_mm.width, ex.body_mm.length, ex.body_mm.height) == (3.9, 4.9, None)
    assert ex.pads[0].position_mm == [-2.7, -1.905]
    assert ex.pads[0].drill_mm is None
    assert (ex.exposed_pad.number, ex.exposed_pad.net_hint) == ("9", "GND")
    assert ex.exposed_pad.thermal_via_recommended is True
    area = ex.keepouts[0]
    assert (area.no_tracks, area.no_vias, area.no_copperpour) == (True, False, True)
    assert (area.layers, area.max_height_mm) == (["*.Cu"], 2.5)
    assert ex.mechanical_holes[0].pad_size_mm == [2.0, 3.0]
    assert ex.pins[1].name is None
    assert ex.package_drawing is None


def test_ball_grid_takes_its_pitch_from_the_dimensions():
    geometry = {"dimensions": [_dim("ball_pitch", [0.8]), _dim("ball_diameter", [0.4])],
                "pads": [], "exposed_pad": [],
                "ball_grid": [{"rows": "A-P", "cols": "1-14", "depopulated_balls": ["A1"]}]}
    ex, _notes = to_extraction(_wire(geometry=geometry, package_family="BGA-196", pin_count=196))
    assert (ex.ball_grid.pitch_mm, ex.ball_grid.ball_diameter_mm) == (0.8, 0.4)
    assert ex.pitch_mm is None
    geometry["dimensions"] = []
    ex, notes = to_extraction(_wire(geometry=geometry))
    assert ex.ball_grid is None
    assert "ball pitch" in notes[0]


def test_drawing_without_land_pattern_keeps_its_tolerances():
    geometry = {"dimensions": [_dim("lead_span", lo=[5.8], hi=[6.2]),
                               _dim("terminal_width", lo=[0.31], hi=[0.51])],
                "pads": [], "exposed_pad": [], "ball_grid": []}
    ex, notes = to_extraction(_wire(geometry=geometry))
    assert notes == []
    assert ex.package_drawing.lead_form == "gull_wing"
    assert (ex.package_drawing.lead_span_mm.min, ex.package_drawing.lead_span_mm.max) == (5.8, 6.2)
    geometry["dimensions"].pop()
    ex, notes = to_extraction(_wire(geometry=geometry))
    assert ex.package_drawing is None
    assert "terminal width" in notes[0]


def test_nominal_is_the_middle_of_a_range():
    assert WireDimension(**_dim("pitch", lo=[0.3], hi=[0.5])).nominal() == 0.4
    assert WireDimension(**_dim("pitch", hi=[0.5])).nominal() == 0.5
    assert WireDimension(**_dim("pitch")).nominal() is None


# --- the pass ------------------------------------------------------------------


@pytest.fixture
def datasheet(tmp_path):
    return write_text_pdf(tmp_path / "ds.pdf", [
        ("EXAMPLE BOARD LAYOUT\nD0008A  SOIC (8)\n6X (1.27)  8X (1.55)  8X (0.6)\n"
        "3.9  4.8  5.0  (5.4)\nLINEAR DIMENSIONS IN MILLIMETERS")])


def test_pass_asks_for_the_wire_schema_and_returns_a_footprint_extraction(datasheet):
    client = _Client(_wire())
    res = extract_footprint_dims(datasheet, client=client, part_number_hint="XY358DR")
    assert client.schema() == "WireExtraction"
    assert client.kwargs["model"] == "claude-opus-5-6"
    assert res.ok, res.error
    assert isinstance(res.extraction, FootprintExtraction)
    assert res.review_reasons == []
    assert [c["check"] for c in res.citations] == ["found"] * 3
    assert res.to_dict()["citations"][0]["printed_text"] == "1.27"
    assert res.to_dict()["pages_sent"] == [1]


def test_client_that_returns_a_footprint_extraction_still_works(datasheet):
    old, _notes = to_extraction(_wire())
    res = extract_footprint_dims(datasheet, client=_ParsedClient(old))
    assert res.ok
    assert res.extraction.pads == old.pads
    assert res.citations == []


def test_number_that_is_not_printed_is_a_review_reason(datasheet):
    geometry = _soic8()["geometry"]
    geometry["dimensions"] = [_dim("pitch", [1.25]), _dim("land_width", [0.7], text="0.6")]
    res = extract_footprint_dims(datasheet, client=_Client(_wire(geometry=geometry)))
    assert [c["check"] for c in res.citations] == ["not_found", "value_differs"]
    assert any("'1.25' is not printed on page 1" in r for r in res.review_reasons)
    assert any("does not follow" in r for r in res.review_reasons)


def test_inches_and_mils_follow_from_their_printed_text(tmp_path):
    pdf = write_text_pdf(tmp_path / "in.pdf", ["OUTLINE .050 BSC  .228 .244  61 mil  8 leads"])
    geometry = {**_soic8()["geometry"], "dimensions": [
        _dim("pitch", [1.27], text=".050 BSC"),
        _dim("lead_span", lo=[5.79], hi=[6.2], text=".228-.244"),
        _dim("land_length", [1.55], text="61 mil")]}
    res = extract_footprint_dims(pdf, client=_Client(_wire(geometry=geometry)))
    assert [c["check"] for c in res.citations] == ["found"] * 3


def test_drawing_that_is_a_picture_is_not_reported_as_wrong(tmp_path):
    pdf = write_text_pdf(tmp_path / "scan.pdf", ["Figure"])
    res = extract_footprint_dims(pdf, client=_Client(_wire()))
    assert {c["check"] for c in res.citations} == {"no_text"}
    assert res.review_reasons == []


@pytest.mark.parametrize("stop", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_reply_that_stopped_early_is_not_used(datasheet, stop):
    """A cut-off reply can parse and still miss half the pads."""
    res = extract_footprint_dims(datasheet, client=_Client(_wire(), stop_reason=stop))
    assert not res.ok
    assert stop in res.error
    assert (res.input_tokens, res.output_tokens) == (10, 5)


# --- what is given more than once --------------------------------------------------


def _ep(x, number="", connects_to="", w=1.0):
    return {"x": x, "y": 0, "w": w, "h": 1.5, "number": number, "connects_to": connects_to,
            "thermal_vias": "yes", "mask_opening": []}


def _exposed(eps, exposed_pins=(), pads=None):
    base = _soic8()
    pins = base["pins"] + [{"number": n, "name": f"P{n}", "function": "exposed_pad",
                            "confidence": "high"} for n in exposed_pins]
    geometry = {**base["geometry"], "exposed_pad": eps}
    if pads:
        geometry["pads"] = geometry["pads"] + pads
    return to_extraction(_wire(geometry=geometry, pins=pins))


@pytest.mark.parametrize(("eps", "pins", "first", "further", "noted"), [
    ([_ep(-1, "9", "VIN"), _ep(1, "10", "SW")], ("9", "10"), "9", ["10"], False),
    ([_ep(-1, "9", "VIN"), _ep(1, "10", "SW")], (), "9", ["10"], False),
    ([_ep(-1), _ep(1)], ("9", "10"), "9", ["10"], True),        # which is which is a guess
    ([_ep(-1), _ep(1)], (), "9", ["10"], True),
    ([_ep(-1, "9"), _ep(1), _ep(2)], ("9",), "9", ["10", "11"], True),
    ([_ep(-1, "9"), _ep(1, "9")], ("9",), "9", ["9"], False),   # one pad in two pieces
    ([_ep(0, "9")], ("9",), "9", [], False),
    ([_ep(0)], (), None, [], False),            # one alone gets its number from the build
])
def test_every_exposed_pad_keeps_its_land_and_its_pin(eps, pins, first, further, noted):
    ext, notes = _exposed(eps, pins)
    assert ext.exposed_pad.number == first
    assert [p.number for p in ext.pads[8:]] == further
    assert [p.position_mm[0] for p in ext.pads[8:]] == [e["x"] for e in eps[1:]]
    exposed = [p.number for p in ext.pins if p.function == "exposed_pad"]
    assert set(exposed) >= set(further) and len(exposed) == len(set(exposed))
    assert ext.pin_count == 8
    assert any("exposed pads" in n for n in notes) is noted


def test_an_exposed_pad_drawn_without_its_vias_is_said():
    """Pad 9 got its vias; pad 10 was one plain land and nothing said so."""
    def asked(eps, **kw):
        return [n.split(":")[0] for n in _exposed(eps, **kw)[1] if "thermal vias" in n]
    plain = {**_ep(2, "11"), "thermal_vias": "no"}
    assert asked([_ep(-1, "9"), _ep(1, "10"), plain]) == ["exposed pad 10"]
    assert asked([_ep(-1), _ep(1)]) == ["exposed pad 10"]
    same = {"number": "10", "x": 1.0, "y": 0, "w": 1.0, "h": 1.5, "shape": "rect", "drill": []}
    assert asked([_ep(-1, "9"), _ep(1, "10")], pads=[same]) == ["exposed pad 10"]
    assert asked([_ep(0, "9")]) == []


def test_a_missing_exposed_pin_takes_the_net_as_its_name():
    ext, _notes = _exposed([_ep(-1, "9", "VIN"), _ep(1, "10", "SW"),
                            _ep(2, "11", "connect to the ground plane")])
    assert [(p.number, p.name) for p in ext.pins[2:]] == [("10", "SW"), ("11", None)]


def test_an_exposed_pad_listed_twice_is_one_land():
    same = {"number": "10", "x": 1.0, "y": 0, "w": 1.0, "h": 1.5, "shape": "rect", "drill": []}
    ext, _notes = _exposed([_ep(-1, "9"), _ep(1, "10")], ("9", "10"), [same])
    assert [p.number for p in ext.pads[8:]] == ["10"]


def test_two_exposed_pads_reach_the_footprint_and_the_symbol(tmp_path):
    from silkrein.parts.extraction.generate import build_footprint_from_extraction
    from silkrein.parts.extraction.symbol_build import build_symbol_from_extraction
    from silkrein.parts.footprints.parse import parse_kicad_mod
    base = _soic8(package_family="DFN-8", lead_form="no_lead")
    base["geometry"]["exposed_pad"] = [_ep(-0.8, "9", "VIN"), _ep(0.8, "10", "SW")]
    base["pins"] = [{"number": str(i), "name": f"IO{i}", "function": "digital_io",
                     "confidence": "high"} for i in range(1, 9)]
    ext, _notes = to_extraction(WireExtraction.model_validate(base))
    built = build_footprint_from_extraction(ext, tmp_path / "x.kicad_mod")
    assert built.ok, built.error
    assert {"9", "10"} <= {p.number for p in parse_kicad_mod(built.path).pads}
    symbol = build_symbol_from_extraction(ext, tmp_path / "x.kicad_sym")
    assert symbol.ok, symbol.error
    text = symbol.path.read_text()
    assert '"10"' in text and '"SW"' in text


def test_the_check_pass_keeps_both_exposed_pads(datasheet):
    geometry = {**_soic8()["geometry"], "exposed_pad": [_ep(-1, "9"), _ep(1, "10")]}
    original, _notes = to_extraction(_wire(geometry=geometry))
    _client, res = _check(datasheet, original, {
        **geometry, "exposed_pad": [_ep(-1, "9"), _ep(1, "10", w=1.2)]})
    assert res.ok, res.error
    assert [c["field"] for c in res.changed_fields] == ["pads[10].size_mm"]


def test_a_slot_is_said_and_gets_a_hole_the_lead_fits():
    pads = _soic8()["geometry"]["pads"]
    pads[0]["drill"], pads[1]["drill"] = [1.0, 2.2], [0.8]
    ext, notes = to_extraction(_wire(geometry={**_soic8()["geometry"], "pads": pads}))
    assert [p.drill_mm for p in ext.pads[:3]] == [2.2, 0.8, None]
    assert len(notes) == 1 and "pad 1 has a slot of 1 x 2.2 mm" in notes[0]


GRID = {"rows": "A-B", "cols": "1-2", "depopulated_balls": []}


@pytest.mark.parametrize(("changes", "said"), [
    ({"ball_grid": [GRID, GRID], "dimensions": [
        _dim("ball_pitch", [0.5]), _dim("ball_diameter", [0.3])]}, "2 ball grids"),
    ({"ball_grid": [GRID], "dimensions": [
        _dim("ball_pitch", [0.5]), _dim("ball_pitch", [0.4]), _dim("ball_diameter", [0.3])]},
     "ball pitch more than once, as 0.4 and 0.5 mm"),
    ({"pads": [], "dimensions": [
        _dim("lead_span", [6.0]), _dim("lead_span", lo=[4.9], hi=[5.1]),
        _dim("terminal_width", [0.4])]}, "lead span more than once"),
    ({"pads": [], "dimensions": [            # the same value in inches
        _dim("lead_span", [6.0]), _dim("lead_span", [5.994]), _dim("terminal_width", [0.4])]},
     None),
    ({"dimensions": [_dim("body_width", [3.9]), _dim("body_width", [5.3])]}, None),
])
def test_a_value_given_twice_is_said_where_a_land_depends_on_it(changes, said):
    _ext, notes = to_extraction(_wire(geometry={**_soic8()["geometry"], "pads": [], **changes}
                                      if "ball_grid" in changes else
                                      {**_soic8()["geometry"], **changes}))
    assert any(said in n for n in notes) if said else notes == []


# --- where a number was read ---------------------------------------------------------


@pytest.mark.parametrize(("pages", "page", "check"), [
    (["1.27 3.90 4.90 6.00 0.41"], 1, "not_found"),
    (["1.27 3.90 4.90 6.00 0.41"], 45, "not_found"),    # the page number printed on it
    (["1.27 3.90 4.90 6.00 0.41", "Figure"], 2, "no_text"),
    (["1.27 3.90 4.90 6.00 0.41", "Figure"], 45, "not_found"),
    (["Figure"], 45, "no_text"),
])
def test_an_invented_number_is_reported_wherever_it_claims_to_be(tmp_path, pages, page, check):
    pdf = write_text_pdf(tmp_path / "x.pdf", pages)
    geometry = {**_soic8()["geometry"], "dimensions": [_dim("pitch", [8.88], page=page)]}
    res = extract_footprint_dims(pdf, client=_Client(_wire(geometry=geometry)))
    assert [c["check"] for c in res.citations] == [check]
    assert any("8.88" in r for r in res.review_reasons) is (check == "not_found")


# --- the check pass --------------------------------------------------------------


def _check(datasheet, original, corrected):
    client = _Client(WireLandPatternCheck.model_validate(
        {"corrected": corrected, "changes": [], "notes": ""}))
    return client, check_land_pattern(datasheet, original, client=client)


def test_check_reply_keeps_what_it_leaves_out(datasheet):
    geometry = {**_soic8()["geometry"], "exposed_pad": [
        {"x": 0, "y": 0, "w": 2.4, "h": 3.1, "number": "9", "connects_to": "GND",
         "thermal_vias": "yes", "mask_opening": []}]}
    original, _notes = to_extraction(_wire(geometry=geometry))
    ep = {**geometry["exposed_pad"][0], "w": 2.5, "number": "", "connects_to": "",
          "thermal_vias": "not_stated", "mask_opening": []}
    client, res = _check(datasheet, original, {
        **geometry, "dimensions": [_dim("body_width", [3.9])], "exposed_pad": [ep]})
    assert client.schema() == "WireLandPatternCheck"
    assert res.ok, res.error
    assert res.extraction.pitch_mm == 1.27
    assert res.extraction.body_mm.length == 4.9
    assert (res.extraction.exposed_pad.number, res.extraction.exposed_pad.net_hint) == ("9", "GND")
    assert [c["field"] for c in res.changed_fields] == ["exposed_pad.size_mm"]
    assert res.citations[0]["check"] == "found"


def test_check_reply_corrects_a_drawing_and_a_ball_grid(datasheet):
    geometry = {"dimensions": [_dim("lead_span", [6.0]), _dim("terminal_width", [0.4])],
                "pads": [], "exposed_pad": [], "ball_grid": []}
    original, _notes = to_extraction(_wire(geometry=geometry))
    _client, res = _check(datasheet, original,
                          {**geometry, "dimensions": [_dim("terminal_width", [0.45])]})
    assert res.extraction.package_drawing.terminal_width_mm.nom == 0.45
    assert res.extraction.package_drawing.lead_span_mm.nom == 6.0

    grid = {"rows": "A-H", "cols": "1-8", "depopulated_balls": []}
    balls = {**geometry, "ball_grid": [grid],
             "dimensions": [_dim("ball_pitch", [0.5]), _dim("ball_diameter", [0.3])]}
    original, _notes = to_extraction(_wire(geometry=balls))
    _client, res = _check(datasheet, original, {
        **balls, "dimensions": [], "ball_grid": [{**grid, "depopulated_balls": ["A1"]}]})
    assert res.ok, res.error
    assert res.extraction.ball_grid.pitch_mm == 0.5
    assert res.extraction.ball_grid.depopulated_balls == ["A1"]


# --- the prompt -------------------------------------------------------------------


def test_prompt_names_every_function_the_schema_allows():
    missing = [w for w in PinFunction.__args__ if w not in SYSTEM_PROMPT]
    assert missing == []


def test_every_function_word_has_a_kicad_pin_type():
    from silkrein.parts.symbols.pin_functions import FUNCTION_TO_ELECTRICAL
    assert set(PinFunction.__args__) <= set(FUNCTION_TO_ELECTRICAL)


@pytest.mark.parametrize("phrase", [
    "SOT-23 (3, 5 or 6 leads) has pitch \n0.95", "I = in, O = out", "exposed_pad", "keepouts",
    "mechanical_holes", "TO-220 / TO-247 is not a land", "List EVERY pad", "drawing_code"])
def test_prompt_covers(phrase):
    assert phrase.replace("\n", "") in SYSTEM_PROMPT.replace("\n", "")


@pytest.mark.parametrize(("printed", "nom", "page"), [
    ("(R0.05) TYP", 0.05, "(1.325) (R0.05) TYP 20X (0.31) 4.65"),
    ("(\u00d80.2) VIA TYP", 0.2, "20X (0.31) (\u00d80.2) VIA TYP 4.65 0.75"),
    ("(\u00d80.2) TYP VIA", 0.2, "( 0.2) TYP VIA 12X (0.5) (2.8) (2.8)"),
    ("\u00d83", 3.0, "4X \u00d83 5.1 7.62 2.54"),
    ("1.4 1.2", 1.3, "3.04 2.80 B1.4 1.2 (0.95)"),
    ("44x0,5", 0.5, "44x0,5 0,27 0,17 7,00"),
])
def test_a_dimension_with_a_letter_against_it_is_found(printed, nom, page):
    """#793: a radius, a diameter, a count or a datum letter hid the number."""
    cited = [{"quantity": "other", "printed_text": printed, "page": 1,
              "min": None, "nom": nom, "max": None}]
    out, reasons = check_citations(cited, _Page(page), [1])
    assert (out[0]["check"], reasons) == ("found", [])


@pytest.mark.parametrize(("printed", "nom", "check"), [
    ("(R0.07) TYP", 0.07, "not_found"), ("(\u00d80.3) TYP", 0.3, "not_found"),
    ("2.3", 2.3, "not_found"),              # SOT23 and its like hold no dimension
    ("(R0.05) TYP", 0.5, "value_differs"),
])
def test_a_wrong_dimension_is_still_reported(printed, nom, check):
    page = _Page("SOT23 VQFN16 HTQFP48 (R0.05) TYP (\u00d80.2) 4.65 0.75 0.31 1.325")
    cited = [{"quantity": "other", "printed_text": printed, "page": 1,
              "min": None, "nom": nom, "max": None}]
    out, reasons = check_citations(cited, page, [1])
    assert out[0]["check"] == check and len(reasons) == 1


def test_digits_inside_a_name_are_no_numbers():
    assert _numbers("SOT23 TPS62130 VQFN16 A3 REV2.1") == []


class _Page:
    """A one-page datasheet with this text."""
    total = 1

    def __init__(self, text: str):
        self.text = text

    def plain(self, index: int) -> str:
        return self.text
