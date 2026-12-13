"""Write the SR-2674 Doorstop fixture with Doorstop's own API.

Run with a Python that has ``doorstop`` (3.2 was used):
``python -I make_tree.py <empty dir>``. The item files under ``reqs/`` here are
its output; ``test_real_doorstop_writes_the_committed_tree`` re-runs it.
"""
import os
import subprocess
import sys
from pathlib import Path

import doorstop


def item(doc, level, text, **attrs):
    new = doc.add_item(level=level)
    new.text = text
    for key in ("normative", "active", "header"):
        if key in attrs:
            setattr(new, key, attrs.pop(key))
    for link in attrs.pop("links", ()):
        new.link(link)
    for key, value in attrs.items():
        new.set(key, value)
    new.save()
    return new


def main(root: Path) -> None:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True, stdin=subprocess.DEVNULL)
    os.chdir(root)
    tree = doorstop.build(cwd=str(root), root=str(root))
    sys_doc = tree.create_document(str(root / "reqs" / "sys"), "SYS")
    hw_doc = tree.create_document(str(root / "reqs" / "hw"), "HW", parent="SYS")
    item(sys_doc, "1.0", "Power requirements", normative=False, header="Power")
    a = item(sys_doc, "1.1", "The board shall run from 5 V ± 5 %.",
             verification_method="test", rationale="USB supply")
    b = item(sys_doc, "1.2", "Ripple shall stay below 50 mV\nat full load (§3).",
             verification_method="analysis", kind="pdn", parameters={"ripple_mv": 50})
    item(sys_doc, "1.3", "Old requirement.", active=False, verification_method="inspection")
    item(hw_doc, "1.1", "LDO output capacitor >= 10 uF.", links=[a.uid],
         verification_method="inspection")
    item(hw_doc, "1.2", "Bulk capacitor ESR below 20 mOhm.", links=[b.uid, a.uid])
    tree = doorstop.build(cwd=str(root), root=str(root))
    print("valid:", tree.validate())


if __name__ == "__main__":
    main(Path(sys.argv[1]))
