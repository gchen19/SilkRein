import re,sys
t=open(sys.argv[1]).read()
for m in re.finditer(r'\(symbol\s*\(lib_id "([^"]+)"\)\s*\(at ([-\d. ]+)\)(.*?)\(property "Reference" "([^"]+)"',t,re.S):
    mir=re.search(r'\(mirror (\w)\)',m.group(3))
    print(m.group(4), m.group(1).split(':')[1], m.group(2), 'mirror='+(mir.group(1) if mir else '-'))
