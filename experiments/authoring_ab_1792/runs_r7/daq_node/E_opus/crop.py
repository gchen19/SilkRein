import sys
from PIL import Image
im=Image.open(sys.argv[1]); W,H=im.size
x0,y0,x1,y1=[float(v) for v in sys.argv[3:7]]
im.crop((int(x0*W),int(y0*H),int(x1*W),int(y1*H))).save(sys.argv[2])
