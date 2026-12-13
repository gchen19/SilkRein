import json, sys
s=json.load(open('/tmp/scratch'))
PITCH=float(sys.argv[2]); ROWGAP=float(sys.argv[3]); BLOCKGAP=float(sys.argv[5]); BIG=float(sys.argv[4])
rows=[['C150','C155','C153','C156'],
 ['C174','C175','C178','C179','C182'],['C183','C180','C181','C184','C185'],
 ['C194','C195','C198','C199','C202'],['C203','C200','C201','C204','C205']]
d=[{"place":"C150","relative_to":"sheet","side":"left","rotation":90}]
prev=None
for i,row in enumerate(rows):
    if i>0:
        d.append({"place":row[0],"relative_to":rows[i-1][0],"side":"below","gap_mm":(BLOCKGAP if i in (1,3) else ROWGAP),"rotation":90})
    for a,b in zip(row,row[1:]):
        g = BIG if a=='C153' else PITCH
        d.append({"place":b,"relative_to":a,"side":"right","gap_mm":g,"rotation":90})
for e in d: e["override"]=True
s['draw']=d
json.dump(s,open(sys.argv[1],'w'),indent=1)
