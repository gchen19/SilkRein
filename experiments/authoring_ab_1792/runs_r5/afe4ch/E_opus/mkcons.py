import json,sys
P={}
P['J1']=(4,14,0); P['J2']=(56,14,0)
chs=[('R1','C1','D2','R2','R3','R4','C2'),('R5','C3','D3','R6','R7','R8','C4'),
     ('R9','C5','D4','R10','R11','R12','C6'),('R13','C7','D5','R14','R15','R16','C8')]
for k,(rin,cin,d,rfb,rg,rout,cout) in enumerate(chs):
    y=5.5+10*k
    P[rin]=(9,y,0); P[d]=(14,y,0); P[cin]=(9,y+4.5,0); P[rg]=(14,y+4.5,0)
    P[rfb]=(19,y,0); P[rout]=(19,y+4.5,0); P[cout]=(24,y+4.5,0)
P['U1']=(30,20.5,0); P['C9']=(30,12,0)
P['U2']=(44,24,0); P['C10']=(44,20,0)
P['R18']=(50.5,18.0,0); P['R19']=(50.5,21.5,0); P['R20']=(50.5,25.0,0)
P['U3']=(44,37,0); P['C11']=(37.5,38,0); P['C12']=(50.5,38,0)
P['R17']=(52,31,0); P['D1']=(55.5,31,0)
out=sys.argv[1]
fixed=[{"ref":r,"x_mm":x,"y_mm":y,"rotation_deg":a,"lock":True} for r,(x,y,a) in sorted(P.items())]
json.dump({"version":1,"fixed":fixed},open(out,'w'),indent=1)
print(len(fixed))
