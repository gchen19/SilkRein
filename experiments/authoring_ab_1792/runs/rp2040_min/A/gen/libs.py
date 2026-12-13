import os, copy
from sx import parse, find, findall, Sym
SYMDIR = '/home/user/.local/opt/AppDir/share/kicad/symbols'
FPDIR = '/home/user/.local/opt/AppDir/share/kicad/footprints'

def load_sym(libid):
    lib, name = libid.split(':')
    t = parse(open(os.path.join(SYMDIR, lib + '.kicad_symdir', name + '.kicad_sym')).read())
    s = find(t, 'symbol')
    ext = find(s, 'extends')
    if ext:
        parent = load_sym(lib + ':' + ext[1])
        # flatten: parent's body, child's properties
        body = copy.deepcopy(parent)
        pname = parent[1].split(':')[1]
        body[1] = libid
        cprops = {p[1]: p for p in findall(s, 'property')}
        newb = [body[0], body[1]]
        for x in body[2:]:
            if isinstance(x, list) and x[0] == 'property' and x[1] in cprops:
                newb.append(cprops.pop(x[1]))
            elif isinstance(x, list) and x[0] == 'symbol':
                x = copy.deepcopy(x)
                x[1] = x[1].replace(pname, name, 1)
                newb.append(x)
            else:
                newb.append(x)
        # insert any remaining child props after last property
        idx = max(i for i, x in enumerate(newb) if isinstance(x, list) and x[0] == 'property')
        for p in cprops.values():
            idx += 1
            newb.insert(idx, p)
        return newb
    s = copy.deepcopy(s)
    s[1] = libid
    return s

def sym_pins(symexpr):
    """returns list of dicts: number,name,type,x,y,angle,length,unit,hidden"""
    out = []
    name = symexpr[1].split(':')[1]
    for sub in findall(symexpr, 'symbol'):
        parts = sub[1].rsplit('_', 2)
        unit = int(parts[1]); style = int(parts[2])
        for p in findall(sub, 'pin'):
            at = find(p, 'at'); ln = find(p, 'length')
            hidden = any((x == 'hide') or (isinstance(x, list) and x[0] == 'hide' and x[1] == 'yes') for x in p)
            out.append(dict(number=find(p, 'number')[1], name=find(p, 'name')[1], type=str(p[1]),
                            x=float(at[1]), y=float(at[2]), angle=float(at[3]) if len(at) > 3 else 0,
                            length=float(ln[1]), unit=unit, style=style, hidden=hidden))
    return out

def load_fp(fpid):
    lib, name = fpid.split(':')
    return parse(open(os.path.join(FPDIR, lib + '.pretty', name + '.kicad_mod')).read())
