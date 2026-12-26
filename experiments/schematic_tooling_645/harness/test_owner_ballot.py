"""The owner's ballot: blind, reproducible, and counted as DEVIATIONS.md 9, 10 and 12 say."""
import argparse
import json
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import owner_ballot as B

NAMES = {"opus": ["afe4ch", "c1", "c2", "c3", "c4", "c5"], "sonnet": ["afe4ch", "c1", "c2", "c3", "c4", "c5"]}


def made(tmp_path, name="out"):
    for c, names in NAMES.items():
        for n, f in enumerate(names):
            for arm, shade in (("P", 10), ("A", 200)):
                d = tmp_path / c / "sides" / f"{arm}_{c}"
                d.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (40 + n, 30), (shade, n, len(c))).save(d / f"{f}.png")
    out = tmp_path / name
    B.build(argparse.Namespace(out=out, pairs=[f"{c}={tmp_path / c}" for c in NAMES]))
    return out, json.loads((out / "key.json").read_text())


def test_key_matches_the_pictures_and_the_page_tells_nothing(tmp_path):
    out, key = made(tmp_path)
    assert len(key) == 13
    assert not [k for k in key if (k["caller"], k["fixture"]) == ("opus", "afe4ch")]
    for k in key:
        for side in "AB":
            shade = Image.open(out / "page/img" / f"{k['id']}{side.lower()}.png").getpixel((0, 0))[0]
            assert shade == {"P": 10, "A": 200}[k[side]]
    page = (out / "page/index.html").read_text()
    assert not B.TELLS.search(page.split("const BALLOT = ")[1].split("\n")[0])
    assert not any(n in page for n in ("afe4ch", "sonnet", "repeat_of"))
    assert made(tmp_path, "again")[1] == key


def test_repeats_come_back_swapped_and_later(tmp_path):
    key = {k["id"]: k for k in made(tmp_path)[1]}
    again = [k for k in key.values() if k["repeat_of"]]
    assert len(again) == 2
    for k in again:
        old = key[k["repeat_of"]]
        assert (old["A"], old["B"], old["fixture"], old["caller"]) == (k["B"], k["A"], k["fixture"], k["caller"])
        assert int(k["id"][1:]) - int(old["id"][1:]) >= 3


def test_score(tmp_path, capsys):
    out, key = made(tmp_path)
    side = {k["id"]: {k["A"]: "A", k["B"]: "B"} for k in key}
    first = [k for k in key if not k["repeat_of"]]
    want = {k["id"]: "P" if i < 4 else "TIE" if i < 7 else "A" for i, k in enumerate(first)}
    ans = {}
    for k in key:
        w = want[k["repeat_of"] or k["id"]]
        ans[k["id"]] = {"vote": w if w == "TIE" else side[k["id"]][w], "ok" + side[k["id"]]["P"]: "yes", "ok" + side[k["id"]]["A"]: "no"}
    (tmp_path / "a.json").write_text(json.dumps({"answers": ans}))
    (tmp_path / "p.json").write_text(json.dumps({f"{k['caller']}/{k['fixture']}": "A" for k in first}))
    r = B.score(argparse.Namespace(key=out / "key.json", answers=tmp_path / "a.json", panel=tmp_path / "p.json"))
    assert (r["all"]["P"], r["all"]["A"], r["all"]["TIE"], r["all"]["P_wins_ties_half_down"]) == (4, 4, 3, 5)
    assert r["all"]["usable"] == {"P": "11 of 11", "A": "0 of 11"}
    assert r["repeats_same"] == [True, True]
    assert [len(r[x]) for x in ("panel_has_a_preference_owner_none", "opposite", "agree")] == [3, 4, 4]
