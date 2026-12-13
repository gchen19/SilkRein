import sys,re
sys.path.insert(0,'/home/user/SilkRoute/kicad_mcp')
lib,name=sys.argv[1].split(':')
t=open(f'/home/user/.local/opt/AppDir/share/kicad/symbols/{lib}.kicad_symdir/{name}.kicad_sym').read()
i=t.index(f'(symbol "{name}"')
# find end by paren matching
d=0;j=i
while True:
    c=t[j]
    if c=='(':d+=1
    elif c==')':
        d-=1
        if d==0:break
    j+=1
s=t[i:j]
# extends?
m=re.search(r'\(extends "([^"]+)"',s)
if m: print("extends",m.group(1))
for p in re.finditer(r'\(pin (\w+) \w+\s*\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)\s*\(length ([-\d.]+)\)\s*(?:\(hide yes\)\s*)?\(name "([^"]*)".*?\(number "([^"]*)"',s,re.S):
    print(p.group(7),p.group(6),p.group(1),p.group(2),p.group(3),p.group(4))
