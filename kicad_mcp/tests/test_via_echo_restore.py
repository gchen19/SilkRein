"""SR-2320: a via Freerouting only echoed keeps its pre-route size after the SES import."""
from kicad_mcp.autorouter.via_echo import restore_echoed_via_sizes

_HEAD = '(kicad_pcb\n\t(version 20241229)\n'


def _via(x, y, size, drill=0.3, net='"GPIO8"', layers='"F.Cu" "B.Cu"'):
    return (f'\t(via\n\t\t(at {x} {y})\n\t\t(size {size})\n\t\t(drill {drill})\n'
            f'\t\t(layers {layers})\n\t\t(net {net})\n\t\t(uuid "u-{x}-{y}")\n\t)\n')


def _seg():
    return ('\t(segment\n\t\t(start 31.35 9.775)\n\t\t(end 32.37 10.795)\n\t\t(width 0.3)\n'
            '\t\t(layer "F.Cu")\n\t\t(net "+3V3")\n\t\t(uuid "s1")\n\t)\n')


def test_echoed_via_shrinks_back_new_via_untouched(tmp_path):
    before = tmp_path / "in.kicad_pcb"
    routed = tmp_path / "out.kicad_pcb"
    before.write_text(_HEAD + _seg() + _via(32.3, 9.85, 0.6) + ")\n")
    # the import: same via grown by the guard's padstack, net now id-form,
    # plus a via the router placed itself
    routed.write_text(_HEAD + _seg() + _via(32.3, 9.85, 0.645, net="7")
                      + _via(40.0, 12.0, 0.645, net="7") + ")\n")
    r = restore_echoed_via_sizes(before, routed)
    assert r["restored"] == 1
    assert r["vias"] == [{"at": [32.3, 9.85], "from": 0.645, "to": 0.6}]
    text = routed.read_text()
    assert "(at 32.3 9.85)\n\t\t(size 0.6)\n" in text
    assert "(at 40.0 12.0)\n\t\t(size 0.645)\n" in text
    assert text.count("(segment") == 1


def test_different_drill_or_span_is_not_the_same_via(tmp_path):
    before = tmp_path / "in.kicad_pcb"
    routed = tmp_path / "out.kicad_pcb"
    before.write_text(_HEAD + _via(1, 1, 0.6) + _via(2, 2, 0.6) + ")\n")
    routed.write_text(_HEAD + _via(1, 1, 0.645, drill=0.35)
                      + _via(2, 2, 0.645, layers='"F.Cu" "In1.Cu"') + ")\n")
    original = routed.read_text()
    assert restore_echoed_via_sizes(before, routed)["restored"] == 0
    assert routed.read_text() == original


def test_never_grows_a_via_and_no_change_is_byte_identical(tmp_path):
    before = tmp_path / "in.kicad_pcb"
    routed = tmp_path / "out.kicad_pcb"
    before.write_text(_HEAD + _via(1, 1, 0.8) + _via(2, 2, 0.6) + ")\n")
    routed.write_text(_HEAD + _via(1, 1, 0.6) + _via(2, 2, 0.6) + ")\n")
    original = routed.read_text()
    assert restore_echoed_via_sizes(before, routed) == {"restored": 0, "vias": []}
    assert routed.read_text() == original
