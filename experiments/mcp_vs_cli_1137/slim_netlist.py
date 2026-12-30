"""Cut a kicadxml netlist to its nets (names, pins, pin types): no paths, dates or tool names.
usage: slim_netlist.py FILE.xml ..."""
import sys
import xml.etree.ElementTree as ET

for f in sys.argv[1:]:
    r = ET.parse(f).getroot(); out = ET.Element("export"); out.append(r.find("nets"))
    ET.ElementTree(out).write(f, encoding="unicode")
